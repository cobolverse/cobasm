//! Machine code to instructions, and back to the words an assembler would read.
//! It knows the instructions cobasm writes, and their neighbours, so that a flipped bit usually
//! becomes some other instruction and not an error.

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
#[repr(u8)]
pub enum Op {
    Bad,
    Add, Or, Adc, Sbb, And, Sub, Xor, Cmp, // in the order of the opcode map
    Test, Mov, Movabs, Lea, Push, Pop, Xchg, Movzx, Movsx, Imul2, Imul3,
    Inc, Dec, Not, Neg, Mul, Imul1, Div, Idiv,
    Rol, Ror, Rcl, Rcr, Shl, Shr, Sar, Shld, Shrd,
    Jcc, Jmp, JmpInd, Call, CallInd, Ret, Jrcxz, Setcc, Cmov,
    Cbw, Cwd, Bsf, Bsr, Tzcnt, Lzcnt, Popcnt, Bswap, Bt, Bts, Btr, Btc,
    Movs, Stos, Lods, Scas, Cmps, Cld, Std, Nop, Syscall, Leave, Int3, Ud2,
    // sixteen bytes at a time
    MovX, MovXq, MovdTo, MovdFrom, MovqLoad, MovqStore,
    Pcmpeqb, Pcmpeqw, Pcmpeqd, Pminub, Pmaxub, Por, Pand, Pandn, Pxor, Psubb, Paddb, Psadbw,
    Pmovmskb, Pshufd, Psrldq, Pslldq, Punpcklbw,
}
use Op::*;

/// Where the operands are. `rm` is a register or the memory at base + index * 2^scale + disp.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
#[repr(u8)]
pub enum Form { None, RmReg, RegRm, RmImm, Rm, Reg, RegImm, AccImm, Imm }

pub const NOREG: u8 = 16;
/// Added to a byte register's number for %ah, %ch, %dh and %bh.
pub const HIGH: u8 = 32;

#[derive(Clone, Copy, Debug)]
pub struct Ins {
    pub op: Op,
    pub form: Form,
    pub size: u8,  // bytes of the operands
    pub from: u8,  // movzb and its like: bytes of the source
    pub mem: bool, // rm is memory
    pub rm: u8,
    pub reg: u8,
    pub base: u8,
    pub index: u8,
    pub scale: u8,
    pub cond: u8,
    pub rep: u8, // 0, 0xf3 or 0xf2
    pub len: u8,
    pub rip: bool, // disp counts from the next instruction (it is already added)
    pub disp: i64,
    pub imm: i64, // for a jump, where it goes
    /// Bytes of each part, in order: prefixes, REX, opcode, ModRM, SIB, displacement, immediate
    pub parts: [u8; 7],
    pub aligned: bool,
}

pub const BAD: Ins = Ins {
    op: Bad, form: Form::None, size: 0, from: 0, mem: false, rm: 0, reg: 0, base: NOREG, index: NOREG,
    scale: 0, cond: 0, rep: 0, len: 1, rip: false, disp: 0, imm: 0, parts: [0, 0, 1, 0, 0, 0, 0], aligned: false,
};

struct Rd<'a> { b: &'a [u8], at: usize, short: bool }
impl Rd<'_> {
    fn u8(&mut self) -> u8 {
        match self.b.get(self.at) {
            Some(&v) if self.at < 15 => { self.at += 1; v }
            _ => { self.short = true; 0 }
        }
    }
    fn signed(&mut self, n: u8) -> i64 {
        let mut v = 0u64;
        for i in 0..n { v |= (self.u8() as u64) << (8 * i); }
        if n == 0 || n >= 8 { v as i64 } else { let s = 64 - 8 * n as u32; ((v << s) as i64) >> s }
    }
}

/// The instruction at `addr`, whose bytes `b` begins with.
pub fn decode(b: &[u8], addr: u64) -> Ins {
    let mut r = Rd { b, at: 0, short: false };
    let mut i = BAD;
    let (mut p66, mut rex) = (false, 0u8);
    let mut op = r.u8();
    while matches!(op, 0x66 | 0xf2 | 0xf3 | 0x2e) {
        match op { 0x66 => p66 = true, 0x2e => {}, _ => i.rep = op }
        op = r.u8();
    }
    let prefixes = r.at - 1;
    if op & 0xf0 == 0x40 { rex = op; op = r.u8(); }
    let has_rex = rex != 0;
    let wide = rex & 8 != 0;
    let full: u8 = if wide { 8 } else if p66 { 2 } else { 4 };
    let two = op == 0x0f;
    if two { op = r.u8(); }
    let opcode_end = r.at;
    let (mut modrm, mut sib, mut dlen, mut ilen) = (0u8, 0u8, 0u8, 0u8);
    
    macro_rules! modrm { () => {{
        let m = r.u8();
        modrm = 1;
        i.reg = m >> 3 & 7 | (rex & 4) << 1;
        let (md, low) = (m >> 6, m & 7);
        if md == 3 { i.rm = low | (rex & 1) << 3; }
        else {
            i.mem = true;
            let mut base = low | (rex & 1) << 3;
            if low == 4 {
                let s = r.u8();
                sib = 1;
                base = s & 7 | (rex & 1) << 3;
                let x = s >> 3 & 7 | (rex & 2) << 2;
                if x != 4 { i.index = x; i.scale = s >> 6; }
                if s & 7 == 5 && md == 0 { base = NOREG; dlen = 4; }
            } else if low == 5 && md == 0 { base = NOREG; dlen = 4; i.rip = true; }
            i.base = base;
            if md == 1 { dlen = 1 } else if md == 2 { dlen = 4 }
            i.disp = r.signed(dlen);
        }
        #[allow(clippy::let_and_return)]
        let more = m >> 3 & 7; more // the reg field, which some opcodes use as more opcode
    }}}
    macro_rules! imm { ($n:expr) => {{ ilen = $n; i.imm = r.signed(ilen); }} }
    macro_rules! set { ($op:expr, $form:ident, $size:expr) => {{ i.op = $op; i.form = Form::$form; i.size = $size; }} }
    const ALU: [Op; 8] = [Add, Or, Adc, Sbb, And, Sub, Xor, Cmp];
    const SHIFT: [Op; 8] = [Rol, Ror, Rcl, Rcr, Shl, Shr, Shl, Sar];
    let szb = if op & 1 == 0 { 1 } else { full }; // the low bit of many opcodes: a byte or not
    if !two { match op {
        0x00..=0x3f if op & 7 < 6 => {
            let k = ALU[(op >> 3) as usize];
            match op & 7 {
                0 | 1 => { modrm!(); set!(k, RmReg, szb) }
                2 | 3 => { modrm!(); set!(k, RegRm, szb) }
                _ => { set!(k, AccImm, szb); imm!(szb.min(4)) }
            }
        }
        0x50..=0x5f => { i.rm = op & 7 | (rex & 1) << 3; set!(if op < 0x58 { Push } else { Pop }, Rm, 8) }
        0x63 => { modrm!(); set!(Movsx, RegRm, full); i.from = 4 }
        0x68 => { set!(Push, Imm, 8); imm!(4) }
        0x6a => { set!(Push, Imm, 8); imm!(1) }
        0x69 => { modrm!(); set!(Imul3, RegRm, full); imm!(full.min(4)) }
        0x6b => { modrm!(); set!(Imul3, RegRm, full); imm!(1) }
        0x70..=0x7f => { set!(Jcc, Imm, 8); i.cond = op & 15; imm!(1) }
        0x80 | 0x81 => { let ext = modrm!(); set!(ALU[ext as usize], RmImm, szb); imm!(szb.min(4)) }
        0x83 => { let ext = modrm!(); set!(ALU[ext as usize], RmImm, full); imm!(1) }
        0x84 | 0x85 => { modrm!(); set!(Test, RmReg, szb) }
        0x86 | 0x87 => { modrm!(); set!(Xchg, RmReg, szb) }
        0x88 | 0x89 => { modrm!(); set!(Mov, RmReg, szb) }
        0x8a | 0x8b => { modrm!(); set!(Mov, RegRm, szb) }
        0x8d => { modrm!(); if i.mem { set!(Lea, RegRm, full) } }
        0x8f => { let ext = modrm!(); if ext == 0 { set!(Pop, Rm, 8) } }
        0x90 if rex & 1 == 0 => set!(Nop, None, 0),
        0x90..=0x97 => { i.rm = op & 7 | (rex & 1) << 3; i.reg = 0; set!(Xchg, RmReg, full) }
        0x98 => set!(Cbw, None, full),
        0x99 => set!(Cwd, None, full),
        0xa4 | 0xa5 => set!(Movs, None, szb),
        0xa6 | 0xa7 => set!(Cmps, None, szb),
        0xa8 | 0xa9 => { set!(Test, AccImm, szb); imm!(szb.min(4)) }
        0xaa | 0xab => set!(Stos, None, szb),
        0xac | 0xad => set!(Lods, None, szb),
        0xae | 0xaf => set!(Scas, None, szb),
        0xb0..=0xb7 => { i.rm = op & 7 | (rex & 1) << 3; set!(Mov, RegImm, 1); imm!(1) }
        0xb8..=0xbf => {
            i.rm = op & 7 | (rex & 1) << 3;
            set!(if wide { Movabs } else { Mov }, RegImm, full);
            imm!(full)
        }
        0xc0 | 0xc1 => { let ext = modrm!(); set!(SHIFT[ext as usize], RmImm, szb); imm!(1) }
        0xd0 | 0xd1 => { let ext = modrm!(); set!(SHIFT[ext as usize], RmImm, szb); i.imm = 1 }
        0xd2 | 0xd3 => { let ext = modrm!(); i.reg = 1; set!(SHIFT[ext as usize], RmReg, szb) }
        0xc2 => { set!(Ret, Imm, 8); imm!(2) }
        0xc3 => set!(Ret, None, 8),
        0xc6 | 0xc7 => { let ext = modrm!(); if ext == 0 { set!(Mov, RmImm, szb) } imm!(szb.min(4)) }
        0xc9 => set!(Leave, None, 8),
        0xcc => set!(Int3, None, 0),
        0xe3 => { set!(Jrcxz, Imm, 8); imm!(1) }
        0xe8 => { set!(Call, Imm, 8); imm!(4) }
        0xe9 => { set!(Jmp, Imm, 8); imm!(4) }
        0xeb => { set!(Jmp, Imm, 8); imm!(1) }
        0xf6 | 0xf7 => {
            let ext = modrm!();
            match ext {
                0 | 1 => { set!(Test, RmImm, szb); imm!(szb.min(4)) }
                _ => set!([Bad, Bad, Not, Neg, Mul, Imul1, Div, Idiv][ext as usize], Rm, szb),
            }
        }
        0xfc => set!(Cld, None, 0),
        0xfd => set!(Std, None, 0),
        0xfe | 0xff => {
            let ext = modrm!();
            match ext {
                0 => set!(Inc, Rm, szb),
                1 => set!(Dec, Rm, szb),
                2 if op == 0xff => set!(CallInd, Rm, 8),
                4 if op == 0xff => set!(JmpInd, Rm, 8),
                6 if op == 0xff => set!(Push, Rm, 8),
                _ => {}
            }
        }
        _ => {}
    } } else { match op {
        0x05 => set!(Syscall, None, 0),
        0x0b => set!(Ud2, None, 0),
        0x10 | 0x11 | 0x28 | 0x29 | 0x6f | 0x7f => {
            modrm!();
            if op == 0x6f || op == 0x7f || i.rep == 0 {
                if (op == 0x6f || op == 0x7f) && !p66 && i.rep == 0 { /* MMX */ }
                else if matches!(op, 0x11 | 0x29 | 0x7f) { set!(MovX, RmReg, 16) } else { set!(MovX, RegRm, 16) }
            }
            i.aligned = matches!(op, 0x28 | 0x29) || (op == 0x6f || op == 0x7f) && p66 && i.rep == 0;
            // the name the assembler would give it
            i.cond = match op { 0x10 | 0x11 => p66 as u8, 0x28 | 0x29 => 2 + p66 as u8, _ => if i.aligned { 4 } else { 5 } };
        }
        0x1f => { modrm!(); set!(Nop, Rm, full) }
        0x40..=0x4f => { modrm!(); set!(Cmov, RegRm, full); i.cond = op & 15 }
        0x60 if p66 => { modrm!(); set!(Punpcklbw, RegRm, 16) }
        0x64 if false => {}
        0x6e if p66 => { modrm!(); set!(MovdTo, RegRm, if wide { 8 } else { 4 }) }
        0x7e if p66 => { modrm!(); set!(MovdFrom, RmReg, if wide { 8 } else { 4 }) }
        0x7e if i.rep == 0xf3 => { modrm!(); set!(MovqLoad, RegRm, 8) }
        0xd6 if p66 => { modrm!(); set!(MovqStore, RmReg, 8) }
        0x70 if p66 => { modrm!(); set!(Pshufd, RegRm, 16); ilen = 1; i.imm = r.u8() as i64 }
        0x73 if p66 => {
            let ext = modrm!();
            if !i.mem && ext == 3 { set!(Psrldq, RmImm, 16) }
            if !i.mem && ext == 7 { set!(Pslldq, RmImm, 16) }
            ilen = 1; i.imm = r.u8() as i64
        }
        0x74 | 0x75 | 0x76 | 0xda | 0xde | 0xdb | 0xdf | 0xeb | 0xef | 0xf6 | 0xf8 | 0xfc if p66 => {
            modrm!();
            set!(match op { 0x74 => Pcmpeqb, 0x75 => Pcmpeqw, 0x76 => Pcmpeqd, 0xda => Pminub, 0xde => Pmaxub, 0xdb => Pand,
                0xdf => Pandn, 0xeb => Por, 0xef => Pxor, 0xf6 => Psadbw, 0xf8 => Psubb, _ => Paddb }, RegRm, 16)
        }
        0xd7 if p66 => { modrm!(); if !i.mem { set!(Pmovmskb, RegRm, 4) } }
        0x80..=0x8f => { set!(Jcc, Imm, 8); i.cond = op & 15; imm!(4) }
        0x90..=0x9f => { modrm!(); set!(Setcc, Rm, 1); i.cond = op & 15 }
        0xa3 | 0xab | 0xb3 | 0xbb => {
            modrm!();
            if !i.mem { set!([Bt, Bts, Btr, Btc][(op >> 3 & 3) as usize], RmReg, full) }
        }
        0xba => { let ext = modrm!(); if ext >= 4 { set!([Bt, Bts, Btr, Btc][(ext - 4) as usize], RmImm, full) } imm!(1) }
        0xa4 | 0xac => { modrm!(); set!(if op == 0xa4 { Shld } else { Shrd }, RmReg, full); imm!(1) }
        0xa5 | 0xad => { modrm!(); set!(if op == 0xa5 { Shld } else { Shrd }, RmReg, full); i.from = 1 } // by %cl
        0xaf => { modrm!(); set!(Imul2, RegRm, full) }
        0xb6 | 0xb7 => { modrm!(); set!(Movzx, RegRm, full); i.from = if op == 0xb6 { 1 } else { 2 } }
        0xbe | 0xbf => { modrm!(); set!(Movsx, RegRm, full); i.from = if op == 0xbe { 1 } else { 2 } }
        0xb8 if i.rep == 0xf3 => { modrm!(); set!(Popcnt, RegRm, full) }
        0xbc => { modrm!(); set!(if i.rep == 0xf3 { Tzcnt } else { Bsf }, RegRm, full) }
        0xbd => { modrm!(); set!(if i.rep == 0xf3 { Lzcnt } else { Bsr }, RegRm, full) }
        0xc8..=0xcf => { i.rm = op & 7 | (rex & 1) << 3; set!(Bswap, Rm, full) }
        _ => {}
    } }
    if i.op == Bad || r.short { return BAD; }
    if !matches!(i.op, Movs | Stos | Lods | Scas | Cmps) { i.rep = 0; }
    // without REX, byte registers 4 to 7 are %ah, %ch, %dh and %bh
    if !has_rex {
        if i.size == 1 && i.form != Form::AccImm {
            if !i.mem && (4..8).contains(&i.rm) { i.rm += HIGH; }
            if (4..8).contains(&i.reg) && matches!(i.form, Form::RmReg | Form::RegRm) { i.reg += HIGH; }
        }
        if i.from == 1 && matches!(i.op, Movzx | Movsx) && !i.mem && (4..8).contains(&i.rm) { i.rm += HIGH; }
    }
    i.len = r.at as u8;
    let next = addr.wrapping_add(r.at as u64) as i64;
    if i.rip { i.disp = i.disp.wrapping_add(next); }
    if matches!(i.op, Jcc | Jmp | Call | Jrcxz) { i.imm = i.imm.wrapping_add(next); }
    i.parts = [prefixes as u8, has_rex as u8, (opcode_end - prefixes) as u8 - has_rex as u8, modrm, sib, dlen, ilen];
    i
}

const R64: [&str; 16] = ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"];
const R32: [&str; 8] = ["eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi"];
const R16: [&str; 8] = ["ax", "cx", "dx", "bx", "sp", "bp", "si", "di"];
const R8: [&str; 8] = ["al", "cl", "dl", "bl", "spl", "bpl", "sil", "dil"];
pub const COND: [&str; 16] = ["o", "no", "b", "ae", "e", "ne", "be", "a", "s", "ns", "p", "np", "l", "ge", "le", "g"];

pub fn reg_name(r: u8, size: u8) -> String {
    if r >= HIGH { return ["%ah", "%ch", "%dh", "%bh"][(r - HIGH - 4) as usize].into(); }
    let k = (r & 15) as usize;
    match size {
        16 => format!("%xmm{k}"),
        8 => format!("%{}", R64[k]),
        4 if k < 8 => format!("%{}", R32[k]),
        2 if k < 8 => format!("%{}", R16[k]),
        1 if k < 8 => format!("%{}", R8[k]),
        4 => format!("%r{k}d"),
        2 => format!("%r{k}w"),
        _ => format!("%r{k}b"),
    }
}

fn letter(size: u8) -> &'static str { match size { 1 => "b", 2 => "w", 4 => "l", _ => "q" } }

impl Ins {
    /// The memory operand. `name` gives an address a symbol, if it has one.
    pub fn mem_text(&self, name: &dyn Fn(u64) -> Option<String>) -> String {
        let mut s = String::new();
        if self.rip { return format!("{}(%rip)", name(self.disp as u64).unwrap_or_else(|| format!("0x{:x}", self.disp))); }
        match name(self.disp as u64) {
            Some(n) if self.disp > 0xffff => s += &n,
            _ if self.base == NOREG && self.index == NOREG => s += &format!("0x{:x}", self.disp),
            _ if self.disp != 0 => s += &format!("{}", self.disp),
            _ => {}
        }
        if self.base == NOREG && self.index == NOREG { return s; }
        s += "(";
        if self.base != NOREG { s += &reg_name(self.base, 8); }
        if self.index != NOREG { s += &format!(",{},{}", reg_name(self.index, 8), 1 << self.scale); }
        s + ")"
    }

    /// As the assembler reads it: `addq $1, %rax`.
    pub fn text(&self, name: &dyn Fn(u64) -> Option<String>) -> String {
        let sz = self.size;
        let rm = |size| if self.mem { self.mem_text(name) } else { reg_name(self.rm, size) };
        let reg = |size| reg_name(self.reg, size);
        let to = || name(self.imm as u64).unwrap_or_else(|| format!("0x{:x}", self.imm));
        let low = format!("{:?}", self.op).to_lowercase();
        let rep = match self.rep { 0 => "", 0xf3 if matches!(self.op, Scas | Cmps) => "repe ", 0xf3 => "rep ", _ => "repne " };
        match self.op {
            Bad => "(bad)".into(),
            Nop | Syscall | Leave | Int3 | Ud2 | Cld | Std => low,
            Ret => if self.form == Form::Imm { format!("ret ${}", self.imm & 0xffff) } else { "ret".into() },
            Cbw => match sz { 2 => "cbtw", 4 => "cwtl", _ => "cltq" }.into(),
            Cwd => match sz { 2 => "cwtd", 4 => "cltd", _ => "cqto" }.into(),
            Movs | Stos | Lods | Scas | Cmps => format!("{rep}{low}{}", letter(sz)),
            Jcc => format!("j{} {}", COND[self.cond as usize], to()),
            Jmp | Call | Jrcxz => format!("{low} {}", to()),
            JmpInd => format!("jmp *{}", rm(8)),
            CallInd => format!("call *{}", rm(8)),
            Setcc => format!("set{} {}", COND[self.cond as usize], rm(1)),
            Cmov => format!("cmov{}{} {}, {}", COND[self.cond as usize], letter(sz), rm(sz), reg(sz)),
            Movzx => format!("movz{}{} {}, {}", letter(self.from), letter(sz), rm(self.from), reg(sz)),
            Movsx => format!("movs{}{} {}, {}", letter(self.from), letter(sz), rm(self.from), reg(sz)),
            Imul3 => format!("imul{} ${}, {}, {}", letter(sz), self.imm, rm(sz), reg(sz)),
            Shld | Shrd => if self.from == 1 { format!("{low}{} %cl, {}, {}", letter(sz), reg(sz), rm(sz)) }
                else { format!("{low}{} ${}, {}, {}", letter(sz), self.imm, reg(sz), rm(sz)) },
            MovX => {
                let n = ["movups", "movupd", "movaps", "movapd", "movdqa", "movdqu"][self.cond as usize];
                if self.form == Form::RmReg { format!("{n} {}, {}", reg(16), rm(16)) } else { format!("{n} {}, {}", rm(16), reg(16)) }
            }
            MovdTo => format!("mov{} {}, {}", if sz == 8 { "q" } else { "d" }, rm(sz), reg(16)),
            MovdFrom => format!("mov{} {}, {}", if sz == 8 { "q" } else { "d" }, reg(16), rm(sz)),
            MovqLoad => format!("movq {}, {}", rm(16), reg(16)),
            MovqStore => format!("movq {}, {}", reg(16), rm(16)),
            Pmovmskb => format!("pmovmskb {}, {}", reg_name(self.rm, 16), reg(4)),
            Pshufd => format!("pshufd ${}, {}, {}", self.imm, rm(16), reg(16)),
            Psrldq | Pslldq => format!("{low} ${}, {}", self.imm, rm(16)),
            _ if sz == 16 => format!("{low} {}, {}", rm(16), reg(16)),
            Rol | Ror | Rcl | Rcr | Shl | Shr | Sar =>
                if self.form == Form::RmReg { format!("{low}{} %cl, {}", letter(sz), rm(sz)) }
                else { format!("{low}{} ${}, {}", letter(sz), self.imm & 255, rm(sz)) },
            Bt | Bts | Btr | Btc | Add | Or | Adc | Sbb | And | Sub | Xor | Cmp | Test | Mov | Movabs | Lea | Push | Pop
            | Xchg | Imul2 | Inc | Dec | Not | Neg | Mul | Imul1 | Div | Idiv | Bsf | Bsr | Tzcnt | Lzcnt | Popcnt | Bswap => {
                let n = match self.op { Imul2 | Imul1 => "imul", _ => &low };
                let l = letter(sz);
                let n = if self.op == Movabs { "movabsq".into() } else { format!("{n}{l}") };
                // an immediate of a register or a byte is shown as it is written; an address by its name
                let imm = || match self.op {
                    Mov | Cmp | Push if self.imm > 0x400000 => name(self.imm as u64).filter(|_| self.form != Form::RmReg)
                        .map_or_else(|| format!("${}", self.imm), |s| format!("${s}")),
                    _ => format!("${}", self.imm),
                };
                match self.form {
                    Form::RmReg => format!("{n} {}, {}", reg(sz), rm(sz)),
                    Form::RegRm => format!("{n} {}, {}", rm(sz), reg(sz)),
                    Form::RmImm => format!("{n} {}, {}", imm(), rm(sz)),
                    Form::RegImm => format!("{n} {}, {}", imm(), reg_name(self.rm, sz)),
                    Form::AccImm => format!("{n} {}, {}", imm(), reg_name(0, sz)),
                    Form::Imm => format!("{n} {}", imm()),
                    _ => format!("{n} {}", rm(sz)),
                }
            }
            _ => low,
        }
    }

    /// The general registers it reads and writes, a bit for each.
    pub fn registers(&self) -> (u32, u32) {
        let (mut r, mut w) = (0u32, 0u32);
        let bit = |k: u8| if k >= HIGH { 1 << (k - HIGH - 4) } else if k < 16 { 1 << k } else { 0 };
        if self.mem { r |= bit(self.base) | bit(self.index); }
        let general = self.size <= 8;
        let rm = if self.mem { 0 } else { bit(self.rm) };
        let reg = bit(self.reg);
        match self.op {
            Bad | Nop | Int3 | Ud2 | Cld | Std | Jmp | Jcc => {}
            Cmp | Test | Bt => { r |= rm; if self.form == Form::RmReg || self.form == Form::RegRm { r |= reg } if self.form == Form::AccImm { r |= 1 } }
            Mov | Movabs | Lea | Movzx | Movsx | Bsf | Bsr | Tzcnt | Lzcnt | Popcnt | Imul3 => match self.form {
                Form::RmReg => { r |= reg; w |= rm }
                Form::RegRm => { r |= rm; w |= reg }
                _ => w |= rm,
            },
            Setcc => w |= rm,
            Push => { r |= rm | 16; w |= 16 }
            Pop => { r |= 16; w |= rm | 16 }
            Call | Ret => { r |= 16; w |= 16 }
            CallInd => { r |= rm | 16; w |= 16 }
            JmpInd => r |= rm,
            Leave => { r |= 32; w |= 48 }
            Jrcxz => r |= 2,
            Mul | Imul1 => { r |= rm | 1; w |= 5 }
            Div | Idiv => { r |= rm | 5; w |= 5 }
            Cbw => { r |= 1; w |= 1 }
            Cwd => { r |= 1; w |= 4 }
            Movs | Cmps => { r |= 0xc0; w |= 0xc0; if self.rep != 0 { r |= 2; w |= 2 } }
            Stos | Scas => { r |= 0x81; w |= 0x80; if self.rep != 0 { r |= 2; w |= 2 } }
            Lods => { r |= 0x40; w |= 0x41 }
            Syscall => { r |= 1 | 0xc4 | 0x700; w |= 1 | 2 | 0x800 }
            Xchg => { r |= rm | reg; w |= rm | reg }
            MovdTo => r |= rm,
            MovdFrom => w |= rm,
            Pmovmskb => w |= reg,
            _ if !general => {}
            _ => match self.form {
                Form::RmReg => { r |= rm | reg; w |= rm }
                Form::RegRm => { r |= rm | reg; w |= reg }
                Form::AccImm => { r |= 1; w |= 1 }
                _ => { r |= rm; w |= rm }
            },
        }
        if matches!(self.op, Rol | Ror | Rcl | Rcr | Shl | Shr | Sar) && self.form == Form::RmReg || self.from == 1 && matches!(self.op, Shld | Shrd) { r |= 2 }
        (r, w)
    }
}
