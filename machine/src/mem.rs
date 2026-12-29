//! Memory: the program as it was loaded, its stack, and what it asks the system for later.
//! Everything written marks its page, which is what makes going back cheap, and warms its byte, which
//! is what the page draws.

pub const PAGE: usize = 4096;
pub const STACK_SIZE: usize = 1 << 20;
pub const STACK_TOP: u64 = 0x7ffd_0000_0000;
pub const STACK_LOW: u64 = STACK_TOP - STACK_SIZE as u64;
pub const HEAP_LOW: u64 = 0x7f00_0000_0000;

#[derive(Default)]
pub struct Region { pub low: u64, pub bytes: Vec<u8>, pub dirty: Vec<u8>, pub wrote: Vec<u8>, pub read: Vec<u8> }

impl Region {
    pub fn new(low: u64, size: usize) -> Region {
        let mut r = Region { low, ..Default::default() };
        r.grow(size);
        r
    }
    pub fn grow(&mut self, size: usize) {
        let size = (size + PAGE - 1) / PAGE * PAGE;
        self.bytes.resize(size, 0);
        self.wrote.resize(size, 0);
        self.read.resize(size, 0);
        self.dirty.resize(size / PAGE, 1);
    }
}

/// One read or write, for the page to show and for finding who wrote a byte.
#[derive(Clone, Copy, Default)]
#[repr(C)]
pub struct Access { pub addr: u64, pub len: u32, pub write: u32 }

pub struct Mem {
    pub image: Region,
    pub stack: Region,
    pub heap: Region,
    pub fault: Option<u64>,
    pub seen: Vec<Access>,
}

macro_rules! place { ($self:ident, $addr:expr, $n:expr) => {{
    let a: u64 = $addr;
    let k = a.wrapping_sub($self.image.low) as usize;
    if k < $self.image.bytes.len() && $n <= $self.image.bytes.len() - k { Some((&mut $self.image, k)) }
    else {
        let k = a.wrapping_sub(STACK_LOW) as usize;
        if k < STACK_SIZE && $n <= STACK_SIZE - k { Some((&mut $self.stack, k)) }
        else {
            let k = a.wrapping_sub(HEAP_LOW) as usize;
            if k < $self.heap.bytes.len() && $n <= $self.heap.bytes.len() - k { Some((&mut $self.heap, k)) } else { None }
        }
    }
}} }

impl Mem {
    #[inline(always)]
    pub fn get<const N: usize, const T: bool>(&mut self, addr: u64) -> [u8; N] {
        if T { self.seen.push(Access { addr, len: N as u32, write: 0 }) }
        match place!(self, addr, N) {
            Some((r, k)) => {
                r.read[k] = 255;
                if T { r.read[k..k + N].fill(255) }
                r.bytes[k..k + N].try_into().unwrap()
            }
            None => { self.fault = Some(addr); [0; N] }
        }
    }
    #[inline(always)]
    pub fn put<const N: usize, const T: bool>(&mut self, addr: u64, v: [u8; N]) {
        if T { self.seen.push(Access { addr, len: N as u32, write: 1 }) }
        match place!(self, addr, N) {
            Some((r, k)) => {
                r.bytes[k..k + N].copy_from_slice(&v);
                r.wrote[k] = 255;
                if T { r.wrote[k..k + N].fill(255) }
                r.dirty[k / PAGE] = 1;
                r.dirty[(k + N - 1) / PAGE] = 1;
            }
            None => self.fault = Some(addr),
        }
    }
    /// A copy of `n` bytes, for system calls.
    pub fn slice(&mut self, addr: u64, n: usize) -> Option<&[u8]> {
        match place!(self, addr, n) {
            Some((r, k)) => { r.read[k..k + n].fill(255); Some(&r.bytes[k..k + n]) }
            None => None,
        }
    }
    pub fn slice_mut(&mut self, addr: u64, n: usize) -> Option<&mut [u8]> {
        match place!(self, addr, n) {
            Some((r, k)) => {
                if n > 0 { r.dirty[k / PAGE..=(k + n - 1) / PAGE].fill(1); }
                r.wrote[k..k + n].fill(255);
                Some(&mut r.bytes[k..k + n])
            }
            None => None,
        }
    }
    /// rep movsb and rep stosb, as one step.
    pub fn copy(&mut self, to: u64, from: u64, n: usize) -> bool {
        let Some(src) = self.slice(from, n) else { self.fault = Some(from); return false };
        // forwards, a byte at a time, is what the processor does when the two overlap
        if to > from && to < from + n as u64 {
            let mut v = src.to_vec();
            let gap = (to - from) as usize;
            for i in gap..n { v[i] = v[i - gap]; }
            // the first `gap` bytes that arrive are the source's own
            let Some(dst) = self.slice_mut(to, n) else { self.fault = Some(to); return false };
            dst.copy_from_slice(&v);
            return true;
        }
        let v = src.to_vec();
        let Some(dst) = self.slice_mut(to, n) else { self.fault = Some(to); return false };
        dst.copy_from_slice(&v);
        true
    }
    pub fn regions(&mut self) -> [&mut Region; 3] { [&mut self.image, &mut self.stack, &mut self.heap] }
}
