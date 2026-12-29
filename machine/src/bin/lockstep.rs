//! Hold this machine to a real processor: run a binary on both, an instruction at a time, and stop at
//! the first register or flag that differs. Linux on x86-64 only.
//!
//!     lockstep PROGRAM [MOST-STEPS]
use machine::{decode::Op::*, Machine, State};
use std::ffi::{c_int, c_long, c_void};
use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};

extern "C" {
    fn ptrace(req: c_long, pid: c_int, addr: usize, data: usize) -> c_long;
    fn waitpid(pid: c_int, status: *mut c_int, opts: c_int) -> c_int;
    fn kill(pid: c_int, sig: c_int) -> c_int;
}
// user_regs_struct: r15 r14 r13 r12 rbp rbx r11 r10 r9 r8 rax rcx rdx rsi rdi orig_rax rip cs eflags rsp ss ...
const ORDER: [usize; 16] = [10, 11, 12, 5, 19, 4, 13, 14, 9, 8, 7, 6, 3, 2, 1, 0];

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let most: u64 = args.get(2).map_or(200_000, |v| v.parse().unwrap());
    let elf = std::fs::read(&args[1]).unwrap();
    let mut m = Machine::new(&elf, &[args[1].as_bytes()], &[]).unwrap();
    m.term.closed = true;
    let mut child = Command::new(&args[1]);
    child.env_clear().stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    unsafe { child.pre_exec(|| { ptrace(0, 0, 0, 0); Ok(()) }); }
    let pid = child.spawn().expect("the program to start").id() as c_int;
    let mut status = 0;
    let mut u = [0u64; 27];
    let mut fp = [0u64; 64];
    unsafe { waitpid(pid, &mut status, 0); }
    let regs = |u: &mut [u64; 27]| unsafe { ptrace(12, pid, 0, u.as_mut_ptr() as *mut c_void as usize) };
    regs(&mut u);
    // the same place in a page, or sums of %rsp would have another parity
    let down = m.cpu.r[4].wrapping_sub(u[19]) & 4095;
    let from = (m.cpu.r[4] - m.mem.stack.low) as usize;
    m.mem.stack.bytes.copy_within(from..from + 48, from - down as usize);
    m.cpu.r[4] -= down;
    let delta = u[19].wrapping_sub(m.cpu.r[4]);
    let mut unsure = 0u32; // flags the processor's book leaves undefined, until something defines them
    let mut done = 0;
    let fail = |m: &Machine, what: String, was: u64, i: &machine::decode::Ins| -> ! {
        println!("{}: step {} at 0x{was:x}: {}: {what}", args[1], m.steps, i.text(&|_| None));
        unsafe { kill(pid, 9); }
        std::process::exit(1)
    };
    while done < most && m.state == State::Ready {
        let at = m.cpu.rip;
        let i = m.instruction(at).expect("code");
        let by_cl = if matches!(i.op, Shld | Shrd) { i.from == 1 } else { i.form == machine::decode::Form::RmReg };
        let count = if by_cl { m.cpu.r[1] as i64 } else { i.imm } & if i.size == 8 { 63 } else { 31 };
        let left = m.cpu.r[1];
        m.step();
        done += 1;
        if m.state != State::Ready { break; }
        // the real one stops at every turn of a rep: past a long one it goes to a breakpoint after it
        if i.rep != 0 && left > 200 {
            let next = (at + i.len as u64) as usize;
            unsafe {
                let there = ptrace(2, pid, next, 0) as usize;
                ptrace(5, pid, next, there & !0xff | 0xcc);
                ptrace(7, pid, 0, 0); waitpid(pid, &mut status, 0);
                ptrace(5, pid, next, there);
                regs(&mut u); u[16] -= 1;
                ptrace(13, pid, 0, u.as_mut_ptr() as usize);
            }
            if u[16] != next as u64 { fail(&m, "the real one stopped elsewhere".into(), at, &i) }
        } else { loop {
            unsafe { ptrace(9, pid, 0, 0); waitpid(pid, &mut status, 0); }
            if status & 0x7f == 0 { fail(&m, "the real one ended".into(), at, &i) }
            regs(&mut u);
            if i.rep == 0 || u[16] != at { break; }
        } }
        let (cf, pf, zf, sf, of) = (1u32, 4u32, 0x40u32, 0x80u32, 0x800u32);
        let all = cf | pf | zf | sf | of;
        let (sets, vague) = match i.op {
            Add | Adc | Sub | Sbb | Cmp | Neg | And | Or | Xor | Test => (all, 0),
            Inc | Dec => (pf | zf | sf | of, 0),
            Mul | Imul1 | Imul2 | Imul3 => (all, pf | zf | sf),
            Div | Idiv => (all, all),
            Shl | Shr | Sar if count != 0 => (all, if count > 1 { of } else { 0 } | if count >= 8 * i.size as i64 { cf } else { 0 }),
            Rol | Ror if count != 0 => (cf | of, if count > 1 { of } else { 0 }),
            Shld | Shrd if count != 0 => (all, of),
            Bsf | Bsr => (all, cf | pf | sf | of),
            Bt | Bts | Btr | Btc => (cf, pf | sf | of),
            Scas | Cmps if i.rep == 0 || left != 0 => (all, 0),
            _ => (0, 0),
        };
        unsure = unsure & !sets | vague;
        for (k, &o) in ORDER.iter().enumerate() {
            let (a, b) = (m.cpu.r[k], u[o]);
            if a == b || b.wrapping_sub(a) == delta { continue; }
            if i.op == Syscall { // %r11 has flags that are the system's, and numbers may differ: go on with the real ones
                if k == 0 || k == 11 { m.cpu.r[k] = b; continue; }
            }
            if matches!(i.op, Bsf | Bsr) && m.cpu.res == 0 { m.cpu.r[k] = b; continue; }
            fail(&m, format!("{} is {a:x}, really {b:x}", machine::decode::reg_name(k as u8, 8)), at, &i);
        }
        for a in m.mem.seen.clone() {
            for k in (0..a.len as u64).step_by(8).filter(|_| a.write == 1 && i.op != Syscall) {
                let at = a.addr + k;
                let there = if at > 0x7000_0000_0000 { at.wrapping_add(delta) } else { at };
                let real = unsafe { ptrace(2, pid, there as usize, 0) } as u64;
                let mine = (0..8).fold(0, |s, b| s | (m.byte(at + b).unwrap_or(0) as u64) << (8 * b));
                if real.wrapping_sub(mine) == delta { continue; } // an address in the stack
                for b in 0..(a.len as u64 - k).min(8) {
                    let (x, y) = (m.byte(at + b).unwrap(), (real >> (8 * b)) as u8);
                    // the stack holds addresses in the stack, which are not the same
                    if x != y && at < 0x7000_0000_0000 { fail(&m, format!("wrote {x:x} at 0x{:x}, really {y:x}", at + b), at, &i) }
                }
            }
        }
        if m.cpu.rip != u[16] { fail(&m, format!("goes to {:x}, really {:x}", m.cpu.rip, u[16]), at, &i) }
        let wrong = (m.cpu.flags() ^ u[18] as u32) & all & !unsure;
        if wrong != 0 { fail(&m, format!("flags {:x}, really {:x}", m.cpu.flags() & all, u[18] as u32 & all), at, &i) }
        if i.size == 16 || matches!(i.op, MovdTo | MovqLoad | MovqStore) {
            unsafe { ptrace(14, pid, 0, fp.as_mut_ptr() as usize); }
            for k in 0..16 {
                let real = fp[20 + 2 * k] as u128 | (fp[21 + 2 * k] as u128) << 64;
                if m.cpu.x[k] != real { fail(&m, format!("%xmm{k} is {:x}, really {real:x}", m.cpu.x[k]), at, &i) }
            }
        }
    }
    unsafe { kill(pid, 9); }
    println!("{}: {done} steps the same", args[1]);
}
