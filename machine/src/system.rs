//! What the programs ask Linux for: a terminal, files that live in memory, memory and the time.
//! Nothing here depends on the world outside, so a run can be played again exactly.
use crate::mem::{Mem, HEAP_LOW, PAGE};
use std::rc::Rc;

pub const CLOCK: u64 = 1_767_225_600; // the first second of 2026: the machine's clock starts here, unless it is set

#[derive(Clone)]
pub struct File { pub name: Rc<[u8]>, pub data: Rc<Vec<u8>> }
#[derive(Clone, Copy)]
struct Open { file: usize, at: usize, append: bool }

/// Everything a program can change outside its memory. It is copied into every snapshot.
#[derive(Clone, Default)]
pub struct System {
    pub files: Vec<File>,
    open: Vec<Option<Open>>,
    pub input_at: usize,
    pub out: usize, // how much of the terminal's text there is
    pub heap: usize,
}

pub struct Terminal { pub input: Vec<u8>, pub closed: bool, pub out: Vec<u8>, /* when it was switched on, in seconds */ pub clock: u64 }

pub enum Answer { Value(i64), Exit(i32), Wait }
use Answer::*;

const ENOENT: i64 = -2;
const EBADF: i64 = -9;
const EFAULT: i64 = -14;
const EINVAL: i64 = -22;
const ENOTTY: i64 = -25;
const ENOSYS: i64 = -38;

impl System {
    fn name(mem: &mut Mem, mut at: u64) -> Option<Rc<[u8]>> {
        let mut v = vec![];
        loop {
            match mem.slice(at, 1)?[0] { 0 => return Some(v.into()), c => v.push(c) }
            at += 1;
        }
    }
    fn find(&self, name: &[u8]) -> Option<usize> { self.files.iter().position(|f| *f.name == *name) }
    fn fd(&mut self, fd: u64) -> Option<&mut Open> { self.open.get_mut((fd as usize).wrapping_sub(3))?.as_mut() }

    fn write(&mut self, mem: &mut Mem, term: &mut Terminal, fd: u64, buf: u64, n: usize) -> i64 {
        let Some(data) = mem.slice(buf, n) else { return EFAULT };
        if fd == 1 || fd == 2 {
            // text a snapshot has seen already is there: write over it, it is the same
            term.out.truncate(self.out);
            term.out.extend_from_slice(data);
            self.out = term.out.len();
            return n as i64;
        }
        let data = data.to_vec();
        let Some(o) = self.fd(fd) else { return EBADF };
        let mut o2 = *o;
        let file = Rc::make_mut(&mut self.files[o2.file].data);
        if o2.append { o2.at = file.len(); }
        if file.len() < o2.at + n { file.resize(o2.at + n, 0); }
        file[o2.at..o2.at + n].copy_from_slice(&data);
        o2.at += n;
        *self.fd(fd).unwrap() = o2;
        n as i64
    }

    pub fn call(&mut self, mem: &mut Mem, term: &mut Terminal, nr: u64, a: [u64; 6], steps: u64) -> Answer {
        let now = term.clock * 1_000_000_000 + steps; // an instruction a nanosecond
        Value(match nr {
            0 => {
                let n = a[2] as usize;
                if a[0] == 0 {
                    let left = &term.input[self.input_at.min(term.input.len())..];
                    if left.is_empty() && !term.closed && n > 0 { return Wait; }
                    // a terminal hands over a line at a time
                    let line = left.iter().position(|&c| c == b'\n').map_or(left.len(), |k| k + 1);
                    let n = n.min(if term.closed { left.len() } else { line });
                    let Some(to) = mem.slice_mut(a[1], n) else { return Value(EFAULT) };
                    to.copy_from_slice(&left[..n]);
                    self.input_at += n;
                    return Value(n as i64);
                }
                let Some(o) = self.fd(a[0]) else { return Value(EBADF) };
                let (f, at) = (o.file, o.at);
                let data = self.files[f].data.clone();
                let n = n.min(data.len().saturating_sub(at));
                let Some(to) = mem.slice_mut(a[1], n) else { return Value(EFAULT) };
                to.copy_from_slice(&data[at.min(data.len())..][..n]);
                self.fd(a[0]).unwrap().at += n;
                n as i64
            }
            1 => self.write(mem, term, a[0], a[1], a[2] as usize),
            20 => {
                let mut sum = 0;
                for k in 0..a[2] {
                    let Some(v) = mem.slice(a[1] + k * 16, 16) else { return Value(EFAULT) };
                    let (p, n) = (u64::from_le_bytes(v[..8].try_into().unwrap()), u64::from_le_bytes(v[8..].try_into().unwrap()));
                    let r = self.write(mem, term, a[0], p, n as usize);
                    if r < 0 { return Value(r); }
                    sum += r;
                }
                sum
            }
            2 => {
                let Some(name) = Self::name(mem, a[0]) else { return Value(EFAULT) };
                let flags = a[1];
                let file = match self.find(&name) {
                    Some(k) => { if flags & 0x200 != 0 { self.files[k].data = Rc::default(); } k }
                    None if flags & 0x40 != 0 || *name == *b"/dev/null" => { self.files.push(File { name, data: Rc::default() }); self.files.len() - 1 }
                    None => return Value(ENOENT),
                };
                let slot = self.open.iter().position(|o| o.is_none()).unwrap_or(self.open.len());
                if slot == self.open.len() { self.open.push(None); }
                self.open[slot] = Some(Open { file, at: 0, append: flags & 0x400 != 0 });
                slot as i64 + 3
            }
            3 => match self.open.get_mut((a[0] as usize).wrapping_sub(3)) {
                Some(o @ Some(_)) => { *o = None; 0 }
                _ => if a[0] < 3 { 0 } else { EBADF },
            },
            8 => {
                let Some(o) = self.fd(a[0]) else { return Value(if a[0] < 3 { -29 } else { EBADF }) };
                let (f, at) = (o.file, o.at);
                let to = a[1] as i64 + match a[2] { 0 => 0, 1 => at as i64, _ => self.files[f].data.len() as i64 };
                if to < 0 { return Value(EINVAL); }
                self.fd(a[0]).unwrap().at = to as usize;
                to
            }
            17 | 18 => { // pread64, pwrite64
                let Some(o) = self.fd(a[0]) else { return Value(EBADF) };
                let was = *o;
                o.at = a[3] as usize;
                o.append = false;
                let r = self.call(mem, term, nr - 17, a, steps);
                *self.fd(a[0]).unwrap() = was;
                return r;
            }
            9 | 25 => { // mmap of nothing, and mremap: memory that wasn't there before
                let (want, old) = if nr == 9 { (a[1] as usize, None) } else { (a[2] as usize, Some((a[0], a[1] as usize))) };
                if nr == 9 && a[3] & 0x20 == 0 || want == 0 || want > 1 << 28 { return Value(-12); }
                let at = self.heap;
                self.heap += (want + PAGE - 1) / PAGE * PAGE;
                if mem.heap.bytes.len() < self.heap { mem.heap.grow(self.heap); }
                let low = HEAP_LOW + at as u64;
                mem.slice_mut(low, want).unwrap().fill(0);
                if let Some((from, n)) = old { mem.copy(low, from, n.min(want)); }
                low as i64
            }
            10 | 11 | 24 | 35 | 13 | 14 => 0, // mprotect, munmap, sched_yield, nanosleep, signals
            16 => ENOTTY,
            39 | 186 => 1234,
            204 => { // one processor
                let Some(to) = mem.slice_mut(a[2], (a[1] as usize).min(8)) else { return Value(EFAULT) };
                to.fill(0);
                if let Some(b) = to.first_mut() { *b = 1; }
                8
            }
            201 => { if a[0] != 0 { if let Some(t) = mem.slice_mut(a[0], 8) { t.copy_from_slice(&(now / 1_000_000_000).to_le_bytes()) } } (now / 1_000_000_000) as i64 }
            228 | 96 => {
                let unit = if nr == 96 { 1000 } else { 1 };
                let Some(t) = mem.slice_mut(if nr == 96 { a[0] } else { a[1] }, 16) else { return Value(EFAULT) };
                t[..8].copy_from_slice(&(now / 1_000_000_000).to_le_bytes());
                t[8..].copy_from_slice(&(now % 1_000_000_000 / unit).to_le_bytes());
                0
            }
            60 | 231 => return Exit(a[0] as i32 & 255),
            _ => ENOSYS,
        })
    }
}
