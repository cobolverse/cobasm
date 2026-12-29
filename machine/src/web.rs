//! What JavaScript calls. Numbers go over as numbers, addresses and steps as doubles (they are all
//! below 2^53), and everything else as a place in this module's memory.
use crate::mem::Region;
use crate::system::File;
use crate::{decode::decode, Machine, State};
use std::cell::RefCell;

#[derive(Default)]
struct Page { m: Option<Machine>, text: Vec<u8>, room: Vec<u8>, args: Vec<Vec<u8>>, files: Vec<File>, symbols: Vec<(u64, String)>, regs: Vec<u64> }
thread_local! { static PAGE: RefCell<Page> = RefCell::default(); }
fn with<R>(f: impl FnOnce(&mut Page) -> R) -> R { PAGE.with(|p| f(&mut p.borrow_mut())) }
fn machine<R: Default>(f: impl FnOnce(&mut Machine) -> R) -> R { with(|p| p.m.as_mut().map(f).unwrap_or_default()) }

/// Room for JavaScript to put something in, for the next call to take.
#[no_mangle] pub extern "C" fn room(n: usize) -> *mut u8 { with(|p| { p.room = vec![0; n]; p.room.as_mut_ptr() }) }
/// The text the last call that says something left.
#[no_mangle] pub extern "C" fn text() -> *const u8 { with(|p| p.text.as_ptr()) }
#[no_mangle] pub extern "C" fn text_len() -> usize { with(|p| p.text.len()) }

#[no_mangle] pub extern "C" fn clear() { with(|p| { p.args.clear(); p.files.clear(); p.symbols.clear(); }) }
#[no_mangle] pub extern "C" fn add_arg() { with(|p| { let a = std::mem::take(&mut p.room); p.args.push(a) }) }
/// A file: its name is the first `name` bytes of the room.
#[no_mangle] pub extern "C" fn add_file(name: usize) { with(|p| { let a = std::mem::take(&mut p.room); p.files.push(File { name: a[..name].into(), data: std::rc::Rc::new(a[name..].to_vec()) }) }) }
#[no_mangle] pub extern "C" fn load(clock: f64) -> bool {
    with(|p| {
        let elf = std::mem::take(&mut p.room);
        let args: Vec<&[u8]> = p.args.iter().map(|a| &a[..]).collect();
        match Machine::new(&elf, &args, &[]) {
            Ok(mut m) => { m.sys.files = p.files.clone(); m.term.clock = clock as u64; p.m = Some(m); true }
            Err(e) => { p.text = e.into_bytes(); p.m = None; false }
        }
    })
}
#[no_mangle] pub extern "C" fn symbol(addr: f64) { with(|p| { let a = std::mem::take(&mut p.room); p.symbols.push((addr as u64, String::from_utf8_lossy(&a).into())); }) }
#[no_mangle] pub extern "C" fn mark(addr: f64, bits: u8, on: bool) { machine(|m| if let Some(k) = m.marks.get_mut((addr as u64).wrapping_sub(m.text.0) as usize) { if on { *k |= bits } else { *k &= !bits } }) }
#[no_mangle] pub extern "C" fn input(close: bool) { with(|p| { let a = std::mem::take(&mut p.room); if let Some(m) = &mut p.m { m.term.input.extend(a); m.term.closed |= close } }) }

#[no_mangle] pub extern "C" fn run(most: f64, stop: u8) -> f64 { machine(|m| m.run(most as u64, stop) as f64) }
#[no_mangle] pub extern "C" fn step() -> usize { machine(|m| { m.step(); m.mem.seen.len() }) }
#[no_mangle] pub extern "C" fn seen() -> *const u8 { with(|p| p.m.as_ref().map_or(std::ptr::null(), |m| m.mem.seen.as_ptr() as *const u8)) }
#[no_mangle] pub extern "C" fn seek(to: f64) { machine(|m| m.seek(to as u64)) }
#[no_mangle] pub extern "C" fn last_mark(before: f64, stop: u8) -> f64 { machine(|m| m.last_mark(before as u64, stop).map_or(-1.0, |v| v as f64)) }
#[no_mangle] pub extern "C" fn who_wrote(addr: f64, before: f64) -> f64 { machine(|m| m.who_wrote(addr as u64, before as u64).map_or(-1.0, |v| v as f64)) }
/// Put the room over the program at `addr` and begin again.
#[no_mangle] pub extern "C" fn patch(addr: f64) -> bool { with(|p| { let a = std::mem::take(&mut p.room); p.m.as_mut().is_some_and(|m| m.patch(addr as u64, &a).is_ok()) }) }
#[no_mangle] pub extern "C" fn file() -> *const u8 { with(|p| p.m.as_ref().map_or(std::ptr::null(), |m| m.file().as_ptr())) }
#[no_mangle] pub extern "C" fn file_len() -> usize { machine(|m| m.file().len()) }

/// The file whose name is in the room goes into the room. Says how long it is, or -1 if there is none.
#[no_mangle] pub extern "C" fn made() -> f64 {
    with(|p| {
        let name = std::mem::take(&mut p.room);
        let Some(f) = p.m.as_ref().and_then(|m| m.sys.files.iter().find(|f| *f.name == *name)) else { return -1.0 };
        p.room = f.data.to_vec();
        p.room.len() as f64
    })
}
#[no_mangle] pub extern "C" fn room_at() -> *const u8 { with(|p| p.room.as_ptr()) }

#[no_mangle] pub extern "C" fn steps() -> f64 { machine(|m| m.steps as f64) }
#[no_mangle] pub extern "C" fn known() -> f64 { machine(|m| m.known as f64) }
/// 0 ready, 1 waiting for input, 2 ended, 3 broken: `text` says why
#[no_mangle] pub extern "C" fn state() -> u32 { with(|p| match &p.m { None => 3, Some(m) => { p.text = m.why.clone().into_bytes(); match m.state { State::Ready => 0, State::Waiting => 1, State::Ended => 2, State::Broken => 3 } } }) }
#[no_mangle] pub extern "C" fn exit_code() -> i32 { machine(|m| m.code) }
/// The registers, %rip, the flags, then %xmm0 to %xmm15, eight bytes each and sixteen for the last.
#[no_mangle] pub extern "C" fn registers() -> *const u64 {
    with(|p| {
        if let Some(m) = &p.m {
            p.regs = m.cpu.r[..16].to_vec();
            p.regs.extend([m.cpu.rip, m.cpu.flags() as u64]);
            for x in m.cpu.x { p.regs.extend([x as u64, (x >> 64) as u64]) }
        }
        p.regs.as_ptr()
    })
}
#[no_mangle] pub extern "C" fn terminal() -> *const u8 { with(|p| p.m.as_ref().map_or(std::ptr::null(), |m| m.term.out.as_ptr())) }
#[no_mangle] pub extern "C" fn terminal_len() -> usize { machine(|m| m.sys.out.min(m.term.out.len())) }

fn region(m: &Machine, k: u32) -> &Region { match k { 0 => &m.mem.image, 1 => &m.mem.stack, _ => &m.mem.heap } }
/// A part of memory (0 the program, 1 the stack, 2 the heap): `what` 0 its bytes, 1 warmth of writes, 2 of reads.
#[no_mangle] pub extern "C" fn memory_(k: u32, what: u32) -> *const u8 { with(|p| p.m.as_ref().map_or(std::ptr::null(), |m| { let r = region(m, k); match what { 0 => r.bytes.as_ptr(), 1 => r.wrote.as_ptr(), _ => r.read.as_ptr() } })) }
/// Forget what was just touched: the page has seen it.
#[no_mangle] pub extern "C" fn cool() { machine(|m| for r in [&mut m.mem.image, &mut m.mem.stack, &mut m.mem.heap] { r.wrote.fill(0); r.read.fill(0); }) }
#[no_mangle] pub extern "C" fn memory_len(k: u32) -> usize { machine(|m| region(m, k).bytes.len()) }
#[no_mangle] pub extern "C" fn memory_low(k: u32) -> f64 { machine(|m| region(m, k).low as f64) }
#[no_mangle] pub extern "C" fn counts() -> *const u32 { with(|p| p.m.as_ref().map_or(std::ptr::null(), |m| m.counts.as_ptr())) }
#[no_mangle] pub extern "C" fn code_from() -> f64 { machine(|m| m.text.0 as f64) }
#[no_mangle] pub extern "C" fn code_to() -> f64 { machine(|m| m.text.1 as f64) }

/// What an instruction is: the one at `addr`, or with `addr` -1 the bytes in the room, as if they were at 0.
/// `text` is then: its words, and after a line feed its length, seven part lengths, registers read, registers
/// written, its operation, and the address of its memory operand now (or -1).
#[no_mangle] pub extern "C" fn describe(addr: f64) {
    with(|p| {
        let (i, ea) = if addr < 0.0 { (decode(&p.room, 0), -1.0) } else {
            let Some(m) = &mut p.m else { return };
            let Some(i) = m.instruction(addr as u64) else { p.text.clear(); return };
            (i, if i.mem && i.op != crate::decode::Op::Lea { m.cpu.ea(&i) as f64 } else { -1.0 })
        };
        let symbols = &p.symbols;
        let name = |a: u64| {
            // the nearest name at or before an address, and how far past it: data only as far as the next name
            let k = symbols.partition_point(|s| s.0 <= a);
            let (at, s) = symbols.get(k.checked_sub(1)?)?;
            if a - at > 1 << 24 || a < 0x400000 { return None; }
            Some(if a == *at { s.clone() } else { format!("{s}+{}", a - at) })
        };
        let words = i.text(&name);
        let (r, w) = i.registers();
        let q = i.parts;
        p.text = format!("{words}\n{} {} {} {} {} {} {} {} {r} {w} {:?} {ea}", i.len, q[0], q[1], q[2], q[3], q[4], q[5], q[6], i.op).into_bytes();
    })
}
