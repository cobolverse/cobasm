//! An x86-64 computer for the web page. It loads the binary that cobasm made, runs it, and can go
//! back: it keeps a snapshot now and then, and plays a run again from the nearest one.
pub mod cpu;
pub mod decode;
pub mod mem;
pub mod system;
mod web;

use cpu::{Cpu, Next};
use decode::{decode, Ins};
use mem::{Access, Mem, Region, PAGE, STACK_LOW, STACK_SIZE, STACK_TOP};
use std::rc::Rc;
use system::{Answer, System, Terminal};

type Page = Rc<[u8]>;

struct Snapshot { steps: u64, cpu: Cpu, sys: System, pages: [Vec<Page>; 3], counts: Rc<Vec<u32>>, }

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum State { Ready, Waiting, Ended, Broken }

/// A place in the code: bit 0, a COBOL statement begins here; bit 1, stop here.
pub const STATEMENT: u8 = 1;
pub const BREAKPOINT: u8 = 2;
const EVERY: u64 = 1 << 16; // steps between the first snapshots
const MOST: usize = 96;     // snapshots kept: then every other one goes, and they come half as often

pub struct Machine {
    pub cpu: Cpu,
    pub mem: Mem,
    pub sys: System,
    pub term: Terminal,
    pub state: State,
    pub why: String,
    pub code: i32,
    pub steps: u64,
    pub entry: u64,
    pub text: (u64, u64), // where the code is
    pub segments: Vec<[u64; 5]>, // address, bytes in the file, bytes in memory, flags, place in the file
    at: Vec<u32>, // code address to instruction, once decoded
    ins: Vec<Ins>,
    pub counts: Vec<u32>, // how often each code address ran
    pub marks: Vec<u8>,
    snaps: Vec<Snapshot>,
    every: u64,
    pub known: u64, // the furthest step there has been
    args: Vec<Vec<u8>>,
    env: Vec<Vec<u8>>,
    elf: Vec<u8>,
}

fn le(b: &[u8], at: usize, n: usize) -> Result<u64, String> {
    let v = b.get(at..at + n).ok_or("the file is cut short")?;
    Ok(v.iter().rev().fold(0, |s, &c| s << 8 | c as u64))
}

impl Machine {
    /// Load a static Linux binary. Files can be put in `sys.files` before the first step.
    pub fn new(elf: &[u8], args: &[&[u8]], env: &[&[u8]]) -> Result<Machine, String> {
        if elf.get(..5) != Some(b"\x7fELF\x02") || le(elf, 18, 2)? != 62 { return Err("not an x86-64 binary".into()); }
        let (phoff, phnum) = (le(elf, 32, 8)? as usize, le(elf, 56, 2)? as usize);
        let mut segments = vec![];
        for k in 0..phnum {
            let p = phoff + k * 56;
            if le(elf, p, 4)? == 1 { segments.push([le(elf, p + 16, 8)?, le(elf, p + 32, 8)?, le(elf, p + 40, 8)?, le(elf, p + 4, 4)?, le(elf, p + 8, 8)?]); }
        }
        let low = segments.iter().map(|s| s[0]).min().ok_or("nothing to load")? & !(PAGE as u64 - 1);
        let high = segments.iter().map(|s| s[0] + s[2]).max().unwrap();
        if high - low > 1 << 29 { return Err("the program needs more than 512 MB".into()); }
        let code = segments.iter().find(|s| s[3] & 1 != 0).ok_or("no code")?;
        let text = (code[0], code[0] + code[1]);
        let n = (text.1 - text.0) as usize;
        let mut m = Machine {
            cpu: Cpu::default(), sys: System::default(), term: Terminal { input: vec![], closed: false, out: vec![], clock: system::CLOCK },
            mem: Mem { image: Region::new(low, (high - low) as usize), stack: Region::new(STACK_LOW, STACK_SIZE), heap: Region::default(), fault: None, seen: vec![] },
            state: State::Ready, why: String::new(), code: 0, steps: 0, entry: le(elf, 24, 8)?, text, segments,
            at: vec![u32::MAX; n], ins: vec![], counts: vec![0; n], marks: vec![0; n], snaps: vec![], every: EVERY, known: 0,
            args: args.iter().map(|a| a.to_vec()).collect(), env: env.iter().map(|a| a.to_vec()).collect(), elf: elf.to_vec(),
        };
        m.boot()?;
        Ok(m)
    }

    fn boot(&mut self) -> Result<(), String> {
        for s in &self.segments {
            let data = self.elf.get(s[4] as usize..(s[4] + s[1]) as usize).ok_or("the file is cut short")?;
            let k = (s[0] - self.mem.image.low) as usize;
            self.mem.image.bytes[k..k + data.len()].copy_from_slice(data);
        }
        // the stack as Linux leaves it: how many arguments, where they are, and the environment
        let mut at = STACK_SIZE - 64;
        let mut places = vec![];
        for a in self.args.iter().chain(&self.env).rev() {
            at -= a.len() + 1;
            self.mem.stack.bytes[at..at + a.len()].copy_from_slice(a);
            places.push(STACK_LOW + at as u64);
        }
        places.reverse();
        let mut words = vec![self.args.len() as u64];
        words.extend(&places[..self.args.len()]);
        words.push(0);
        words.extend(&places[self.args.len()..]);
        words.extend([0, 0, 0]);
        at = (at - words.len() * 8) & !15;
        for (k, w) in words.iter().enumerate() { self.mem.stack.bytes[at + k * 8..][..8].copy_from_slice(&w.to_le_bytes()); }
        self.cpu = Cpu { rip: self.entry, ..Cpu::default() };
        self.cpu.r[4] = STACK_LOW + at as u64;
        Ok(())
    }

    /// Change bytes of the program itself, and begin again.
    pub fn patch(&mut self, addr: u64, bytes: &[u8]) -> Result<(), String> {
        let s = self.segments.iter().find(|s| s[0] <= addr && addr + bytes.len() as u64 <= s[0] + s[1]).ok_or("that byte is not in the file")?;
        let at = (addr - s[0] + s[4]) as usize;
        self.elf[at..at + bytes.len()].copy_from_slice(bytes);
        self.at.fill(u32::MAX);
        self.ins.clear();
        self.restart()
    }
    pub fn file(&self) -> &[u8] { &self.elf }

    /// Back to before the first step, keeping the input and the first files.
    fn restart(&mut self) -> Result<(), String> {
        let first = self.snaps.first().map(|s| s.sys.files.clone());
        for r in self.mem.regions() { r.bytes.fill(0); r.dirty.fill(1); r.wrote.fill(0); r.read.fill(0); }
        self.mem.heap = Region::default();
        let files = first.unwrap_or_else(|| std::mem::take(&mut self.sys.files));
        self.sys = System::default();
        self.sys.files = files;
        self.term.out.clear();
        self.counts.fill(0);
        self.snaps.clear();
        self.every = EVERY;
        self.steps = 0;
        self.known = 0;
        self.state = State::Ready;
        self.boot()
    }

    fn index(&mut self, rip: u64) -> Option<usize> {
        let k = rip.wrapping_sub(self.text.0) as usize;
        let have = *self.at.get(k)?;
        if have != u32::MAX { return Some(have as usize); }
        let from = (rip - self.mem.image.low) as usize;
        let to = (from + 15).min((self.text.1 - self.mem.image.low) as usize);
        self.ins.push(decode(&self.mem.image.bytes[from..to], rip));
        self.at[k] = self.ins.len() as u32 - 1;
        Some(self.ins.len() - 1)
    }
    pub fn instruction(&mut self, addr: u64) -> Option<Ins> { self.index(addr).map(|k| self.ins[k]) }

    fn snapshot(&mut self) {
        let before = self.snaps.last();
        let mut pages: [Vec<Page>; 3] = Default::default();
        for (k, r) in [&mut self.mem.image, &mut self.mem.stack, &mut self.mem.heap].into_iter().enumerate() {
            pages[k] = r.dirty.iter_mut().enumerate().map(|(p, dirty)| match before.and_then(|s| s.pages[k].get(p)) {
                Some(old) if *dirty == 0 => old.clone(),
                _ => { *dirty = 0; Rc::from(&r.bytes[p * PAGE..(p + 1) * PAGE]) }
            }).collect();
        }
        self.snaps.push(Snapshot { steps: self.steps, cpu: self.cpu.clone(), sys: self.sys.clone(), pages, counts: Rc::new(self.counts.clone()) });
        if self.snaps.len() > MOST {
            let mut k = 0;
            self.snaps.retain(|_| { k += 1; k % 2 == 1 });
            self.every *= 2;
        }
    }

    fn restore(&mut self, k: usize) {
        let s = &self.snaps[k];
        self.cpu = s.cpu.clone();
        self.sys = s.sys.clone();
        self.counts.copy_from_slice(&s.counts);
        self.steps = s.steps;
        for (n, r) in [&mut self.mem.image, &mut self.mem.stack, &mut self.mem.heap].into_iter().enumerate() {
            for (p, page) in s.pages[n].iter().enumerate() {
                let now = &mut r.bytes[p * PAGE..(p + 1) * PAGE];
                if *now != **page { now.copy_from_slice(page); }
            }
            // The next snapshot leans on the last one there is, which may be a later one than this.
            r.dirty.fill(1);
        }
        self.mem.fault = None;
        self.state = State::Ready;
        self.why.clear();
    }

    /// Run up to `most` steps, or to a place marked with one of `stop`. Says how many it did.
    pub fn run(&mut self, most: u64, stop: u8) -> u64 {
        if self.state == State::Waiting && (self.sys.input_at < self.term.input.len() || self.term.closed) { self.state = State::Ready; }
        let begin = self.steps;
        let end = begin.saturating_add(most);
        if self.snaps.is_empty() { self.snapshot(); }
        while self.state == State::Ready && self.steps < end {
            let next = self.snaps.last().map_or(0, |s| s.steps + self.every);
            if self.steps >= next { self.snapshot(); continue; }
            let to = end.min(next);
            let stopped = if stop == 0 { self.go::<false, false>(to, 0) } else { self.go::<false, true>(to, stop) };
            if stopped { break; }
        }
        self.known = self.known.max(self.steps);
        self.steps - begin
    }

    /// The loop. T: remember the memory touched. S: look for marks, but not at the first step.
    fn go<const T: bool, const S: bool>(&mut self, to: u64, stop: u8) -> bool {
        let mut first = true;
        while self.steps < to {
            let Some(k) = self.index(self.cpu.rip) else {
                self.end(State::Broken, format!("nothing to run at 0x{:x}", self.cpu.rip));
                return true;
            };
            let place = (self.cpu.rip - self.text.0) as usize;
            if S && !first && self.marks[place] & stop != 0 { return true; }
            first = false;
            let i = &self.ins[k];
            let next = self.cpu.step::<T>(&mut self.mem, i);
            if let Next::System = next {
                let a = [self.cpu.r[7], self.cpu.r[6], self.cpu.r[2], self.cpu.r[10], self.cpu.r[8], self.cpu.r[9]];
                match self.sys.call(&mut self.mem, &mut self.term, self.cpu.r[0], a, self.steps) {
                    Answer::Value(v) => self.cpu.r[0] = v as u64,
                    Answer::Exit(code) => { self.code = code; self.steps += 1; self.counts[place] += 1; self.end(State::Ended, String::new()); return true }
                    Answer::Wait => { self.cpu.rip -= 2; self.state = State::Waiting; return true }
                }
            } else if let Next::Stop(why) = next {
                self.cpu.rip = self.text.0 + place as u64;
                self.end(State::Broken, why.into());
                return true;
            }
            if let Some(a) = self.mem.fault.take() {
                self.cpu.rip = self.text.0 + place as u64;
                self.end(State::Broken, format!("there is no memory at 0x{a:x}"));
                return true;
            }
            self.counts[place] = self.counts[place].wrapping_add(1);
            self.steps += 1;
        }
        false
    }
    fn end(&mut self, state: State, why: String) { self.state = state; self.why = why; }

    /// One step, remembering in `mem.seen` the memory it touched.
    pub fn step(&mut self) {
        self.mem.seen.clear();
        if self.steps >= self.snaps.last().map_or(0, |s| s.steps + self.every) || self.snaps.is_empty() { self.snapshot(); }
        if self.state == State::Waiting && (self.sys.input_at < self.term.input.len() || self.term.closed) { self.state = State::Ready; }
        if self.state == State::Ready { self.go::<true, false>(self.steps + 1, 0); }
        self.known = self.known.max(self.steps);
    }

    /// Go to a step, before or after now.
    pub fn seek(&mut self, to: u64) {
        let best = self.snaps.iter().rposition(|s| s.steps <= to);
        if to < self.steps || best.is_some_and(|k| self.snaps[k].steps > self.steps) {
            let Some(k) = best else { return };
            self.restore(k);
        }
        if to > self.steps { self.run(to - self.steps, 0); }
    }

    /// The last step before `before` that is at a place marked with one of `stop`.
    pub fn last_mark(&mut self, before: u64, stop: u8) -> Option<u64> {
        self.search(before, |m, end| {
            let mut found = None;
            while m.steps < end && m.state == State::Ready {
                let k = m.cpu.rip.wrapping_sub(m.text.0) as usize;
                if m.marks.get(k).is_some_and(|v| v & stop != 0) { found = Some(m.steps); }
                if m.go::<false, false>(m.steps + 1, 0) { break; }
            }
            found
        })
    }

    /// The step that last wrote the byte at `addr`, before step `before`: the one to go to, to see it happen.
    pub fn who_wrote(&mut self, addr: u64, before: u64) -> Option<u64> {
        self.search(before, |m, end| {
            let mut found = None;
            while m.steps < end && m.state == State::Ready {
                let at = m.steps;
                m.mem.seen.clear();
                let page = |m: &Machine| m.byte(addr);
                let (was, system) = (page(m), m.index(m.cpu.rip).map(|k| m.ins[k].op) == Some(decode::Op::Syscall));
                let stopped = m.go::<true, false>(at + 1, 0);
                let hit = |a: &Access| a.write == 1 && addr.wrapping_sub(a.addr) < a.len as u64;
                if m.mem.seen.iter().any(hit) || system && page(m) != was { found = Some(at); }
                if stopped { break; }
            }
            found
        })
    }

    /// Play the stretches between snapshots again, the latest first, until one has what is looked for.
    /// The machine is then where it was.
    fn search(&mut self, before: u64, mut look: impl FnMut(&mut Machine, u64) -> Option<u64>) -> Option<u64> {
        let here = self.steps;
        let mut end = before;
        let mut found = None;
        while found.is_none() {
            let Some(k) = self.snaps.iter().rposition(|s| s.steps < end) else { break };
            self.restore(k);
            let begin = self.steps;
            found = look(self, end);
            end = begin;
        }
        // back to where it was, through the nearest snapshot: `steps` may be on either side of it
        if let Some(k) = self.snaps.iter().rposition(|s| s.steps <= here) { self.restore(k); }
        if here > self.steps { self.run(here - self.steps, 0); }
        self.mem.seen.clear();
        found
    }

    pub fn byte(&self, addr: u64) -> Option<u8> {
        [&self.mem.image, &self.mem.stack, &self.mem.heap].iter().find_map(|r| r.bytes.get(addr.wrapping_sub(r.low) as usize).copied())
    }
    pub fn snapshots(&self) -> usize { self.snaps.len() }
    pub fn stack_top() -> u64 { STACK_TOP }
}
