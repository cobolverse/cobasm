//! The processor: sixteen registers, sixteen more of sixteen bytes, five flags, and a step.
use crate::decode::{Form, Ins, Op, Op::*, HIGH, NOREG};
use crate::mem::Mem;

#[derive(Clone)]
pub struct Cpu {
    pub r: [u64; 17], // the last is always zero: "no register"
    pub x: [u128; 16],
    pub rip: u64,
    pub cf: bool,
    pub of: bool,
    pub df: bool,
    pub res: i64, // the last result: the zero, sign and parity flags are read off it
}

pub enum Next { On, System, Stop(&'static str) }

impl Default for Cpu {
    fn default() -> Self { Cpu { r: [0; 17], x: [0; 16], rip: 0, cf: false, of: false, df: false, res: 1 } }
}

#[inline(always)]
fn mask(size: u8) -> u64 { if size >= 8 { !0 } else { (1u64 << (size * 8)) - 1 } }
#[inline(always)]
fn sext(v: u64, size: u8) -> i64 { let s = 64 - 8 * size as u32; ((v << s) as i64) >> s }

impl Cpu {
    pub fn flags(&self) -> u32 {
        self.cf as u32 | (((self.res as u8).count_ones() + 1) & 1) << 2 | ((self.res == 0) as u32) << 6 | ((self.res < 0) as u32) << 7
            | (self.df as u32) << 10 | (self.of as u32) << 11 | 2
    }
    #[inline(always)]
    pub fn cond(&self, c: u8) -> bool {
        let v = match c >> 1 {
            0 => self.of,
            1 => self.cf,
            2 => self.res == 0,
            3 => self.cf || self.res == 0,
            4 => self.res < 0,
            5 => (self.res as u8).count_ones() & 1 == 0,
            6 => (self.res < 0) != self.of,
            _ => self.res == 0 || (self.res < 0) != self.of,
        };
        v != (c & 1 == 1)
    }
    #[inline(always)]
    pub fn ea(&self, i: &Ins) -> u64 {
        (i.disp as u64).wrapping_add(self.r[i.base as usize]).wrapping_add(self.r[i.index as usize] << i.scale)
    }
    #[inline(always)]
    fn reg(&self, k: u8, size: u8) -> u64 {
        if k >= HIGH { return self.r[(k - HIGH - 4) as usize] >> 8 & 255; }
        self.r[k as usize] & mask(size)
    }
    #[inline(always)]
    fn set(&mut self, k: u8, size: u8, v: u64) {
        match size {
            8 => self.r[k as usize] = v,
            4 => self.r[k as usize] = v as u32 as u64,
            2 => { let r = &mut self.r[k as usize]; *r = *r & !0xffff | v & 0xffff }
            _ if k >= HIGH => { let r = &mut self.r[(k - HIGH - 4) as usize]; *r = *r & !0xff00 | (v & 255) << 8 }
            _ => { let r = &mut self.r[k as usize]; *r = *r & !0xff | v & 255 }
        }
    }
    #[inline(always)]
    fn load<const T: bool>(&self, m: &mut Mem, addr: u64, size: u8) -> u64 {
        match size {
            8 => u64::from_le_bytes(m.get::<8, T>(addr)),
            4 => u32::from_le_bytes(m.get::<4, T>(addr)) as u64,
            2 => u16::from_le_bytes(m.get::<2, T>(addr)) as u64,
            _ => m.get::<1, T>(addr)[0] as u64,
        }
    }
    #[inline(always)]
    fn store<const T: bool>(&self, m: &mut Mem, addr: u64, size: u8, v: u64) {
        match size {
            8 => m.put::<8, T>(addr, v.to_le_bytes()),
            4 => m.put::<4, T>(addr, (v as u32).to_le_bytes()),
            2 => m.put::<2, T>(addr, (v as u16).to_le_bytes()),
            _ => m.put::<1, T>(addr, [v as u8]),
        }
    }
    #[inline(always)]
    fn rm<const T: bool>(&self, m: &mut Mem, i: &Ins, size: u8) -> u64 {
        if i.mem { self.load::<T>(m, self.ea(i), size) } else { self.reg(i.rm, size) }
    }
    #[inline(always)]
    fn set_rm<const T: bool>(&mut self, m: &mut Mem, i: &Ins, v: u64) {
        if i.mem { self.store::<T>(m, self.ea(i), i.size, v) } else { self.set(i.rm, i.size, v) }
    }
    fn xrm<const T: bool>(&self, m: &mut Mem, i: &Ins) -> u128 {
        if i.mem { u128::from_le_bytes(m.get::<16, T>(self.ea(i))) } else { self.x[(i.rm & 15) as usize] }
    }
    #[inline(always)]
    fn push<const T: bool>(&mut self, m: &mut Mem, v: u64) {
        self.r[4] = self.r[4].wrapping_sub(8);
        self.store::<T>(m, self.r[4], 8, v);
    }
    #[inline(always)]
    fn pop<const T: bool>(&mut self, m: &mut Mem) -> u64 {
        let v = self.load::<T>(m, self.r[4], 8);
        self.r[4] = self.r[4].wrapping_add(8);
        v
    }
    /// The two-operand arithmetic, with its flags.
    #[inline(always)]
    fn alu(&mut self, op: Op, a: u64, b: u64, size: u8) -> u64 {
        let ms = mask(size);
        let (a, b) = (a & ms, b & ms);
        let top = 64 - 8 * size as u32;
        let carry = |x: u64, y: u64, c: u64| if size == 8 { let t = x as u128 + y as u128 + c as u128; (t as u64, t >> 64 != 0) } else { let t = x + y + c; (t & ms, t > ms) };
        let v = match op {
            Add | Adc => {
                let (v, c) = carry(a, b, (op == Adc && self.cf) as u64);
                self.of = ((a ^ v) & (b ^ v)) << top >> 63 != 0;
                self.cf = c;
                v
            }
            Sub | Cmp | Sbb => {
                let c = (op == Sbb && self.cf) as u64;
                let v = a.wrapping_sub(b).wrapping_sub(c) & ms;
                self.of = ((a ^ b) & (a ^ v)) << top >> 63 != 0;
                self.cf = (a as u128) < b as u128 + c as u128;
                v
            }
            _ => {
                self.of = false;
                self.cf = false;
                match op { And | Test => a & b, Or => a | b, _ => a ^ b }
            }
        };
        self.res = sext(v, size);
        v
    }

    /// One instruction. T: remember what memory it touched.
    #[inline(always)]
    pub fn step<const T: bool>(&mut self, m: &mut Mem, i: &Ins) -> Next {
        self.rip = self.rip.wrapping_add(i.len as u64);
        let sz = i.size;
        match i.op {
            Mov => match i.form {
                Form::RegRm => { let v = self.rm::<T>(m, i, sz); self.set(i.reg, sz, v) }
                Form::RmReg => { let v = self.reg(i.reg, sz); self.set_rm::<T>(m, i, v) }
                Form::RmImm => self.set_rm::<T>(m, i, i.imm as u64),
                _ => self.set(i.rm, sz, i.imm as u64),
            },
            Movabs => self.r[i.rm as usize] = i.imm as u64,
            Lea => { let v = self.ea(i); self.set(i.reg, sz, v) }
            Add | Or | Adc | Sbb | And | Sub | Xor => match i.form {
                Form::RmReg => { let a = self.rm::<T>(m, i, sz); let v = self.alu(i.op, a, self.reg(i.reg, sz), sz); self.set_rm::<T>(m, i, v) }
                Form::RegRm => { let b = self.rm::<T>(m, i, sz); let v = self.alu(i.op, self.reg(i.reg, sz), b, sz); self.set(i.reg, sz, v) }
                Form::RmImm => { let a = self.rm::<T>(m, i, sz); let v = self.alu(i.op, a, i.imm as u64, sz); self.set_rm::<T>(m, i, v) }
                _ => { let v = self.alu(i.op, self.reg(0, sz), i.imm as u64, sz); self.set(0, sz, v) }
            },
            Cmp | Test => {
                let (a, b) = match i.form {
                    Form::RmReg => (self.rm::<T>(m, i, sz), self.reg(i.reg, sz)),
                    Form::RegRm => { let b = self.rm::<T>(m, i, sz); (self.reg(i.reg, sz), b) }
                    Form::RmImm => (self.rm::<T>(m, i, sz), i.imm as u64),
                    _ => (self.reg(0, sz), i.imm as u64),
                };
                self.alu(i.op, a, b, sz);
            }
            Jcc => if self.cond(i.cond) { self.rip = i.imm as u64 },
            Jmp => self.rip = i.imm as u64,
            Call => { let back = self.rip; self.push::<T>(m, back); self.rip = i.imm as u64 }
            Ret => { self.rip = self.pop::<T>(m); self.r[4] = self.r[4].wrapping_add((i.imm & 0xffff) as u64) }
            JmpInd => self.rip = self.rm::<T>(m, i, 8),
            CallInd => { let to = self.rm::<T>(m, i, 8); let back = self.rip; self.push::<T>(m, back); self.rip = to }
            Jrcxz => if self.r[1] == 0 { self.rip = i.imm as u64 },
            Push => { let v = if i.form == Form::Imm { i.imm as u64 } else { self.rm::<T>(m, i, 8) }; self.push::<T>(m, v) }
            Pop => { let v = self.pop::<T>(m); self.set_rm::<T>(m, i, v) }
            Leave => { self.r[4] = self.r[5]; self.r[5] = self.pop::<T>(m) }
            Movzx => { let v = self.rm::<T>(m, i, i.from); self.set(i.reg, sz, v) }
            Movsx => { let v = self.rm::<T>(m, i, i.from); self.set(i.reg, sz, sext(v, i.from) as u64) }
            Inc | Dec => {
                let (a, c) = (self.rm::<T>(m, i, sz), self.cf);
                let v = self.alu(if i.op == Inc { Add } else { Sub }, a, 1, sz);
                self.cf = c;
                self.set_rm::<T>(m, i, v)
            }
            Neg => { let a = self.rm::<T>(m, i, sz); let v = self.alu(Sub, 0, a, sz); self.set_rm::<T>(m, i, v) }
            Not => { let a = self.rm::<T>(m, i, sz); self.set_rm::<T>(m, i, !a) }
            Setcc => { let v = self.cond(i.cond) as u64; self.set_rm::<T>(m, i, v) }
            Cmov => { let v = self.rm::<T>(m, i, sz); let v = if self.cond(i.cond) { v } else { self.reg(i.reg, sz) }; self.set(i.reg, sz, v) }
            Cbw => { let v = sext(self.r[0], sz / 2) as u64; self.set(0, sz, v) }
            Cwd => { let v = (sext(self.r[0], sz) >> 63) as u64; self.set(2, sz, v) }
            Xchg => { let (a, b) = (self.rm::<T>(m, i, sz), self.reg(i.reg, sz)); self.set_rm::<T>(m, i, b); self.set(i.reg, sz, a) }
            Imul2 | Imul3 => {
                let b = sext(self.rm::<T>(m, i, sz), sz) as i128;
                let a = if i.op == Imul2 { sext(self.reg(i.reg, sz), sz) as i128 } else { i.imm as i128 };
                let v = a * b;
                self.cf = v != sext(v as u64, sz) as i128;
                self.of = self.cf;
                self.res = sext(v as u64, sz);
                self.set(i.reg, sz, v as u64)
            }
            Mul | Imul1 => {
                let (a, b) = (self.reg(0, sz), self.rm::<T>(m, i, sz));
                let bits = 8 * sz as u32;
                let v = if i.op == Mul { a as u128 * b as u128 } else { (sext(a, sz) as i128 * sext(b, sz) as i128) as u128 };
                let (low, high) = (v as u64 & mask(sz), (v >> bits) as u64 & mask(sz));
                self.cf = if i.op == Mul { high != 0 } else { v as i128 != sext(low, sz) as i128 };
                self.of = self.cf;
                self.res = sext(low, sz);
                if sz == 1 { self.set(0, 2, low | high << 8) } else { self.set(0, sz, low); self.set(2, sz, high) }
            }
            Div | Idiv => {
                let b = self.rm::<T>(m, i, sz);
                let bits = 8 * sz as u32;
                let a = if sz == 1 { (self.r[0] & 0xffff) as u128 } else { (self.reg(2, sz) as u128) << bits | self.reg(0, sz) as u128 };
                if b == 0 { return Next::Stop("divided by zero"); }
                let (q, r) = if i.op == Div {
                    let (q, r) = if a >> 64 == 0 { ((a as u64 / b) as u128, (a as u64 % b) as u128) } else { (a / b as u128, a % b as u128) };
                    if q > mask(sz) as u128 { return Next::Stop("the quotient does not fit"); }
                    (q as u64, r as u64)
                } else {
                    let s = 128 - 2 * bits;
                    let (a, b) = ((a << s) as i128 >> s, sext(b, sz) as i128);
                    let (q, r) = (a.wrapping_div(b), a.wrapping_rem(b));
                    if q != sext(q as u64, sz) as i128 { return Next::Stop("the quotient does not fit"); }
                    (q as u64, r as u64)
                };
                if sz == 1 { self.set(0, 2, q & 255 | (r & 255) << 8) } else { self.set(0, sz, q); self.set(2, sz, r) }
            }
            Rol | Ror | Rcl | Rcr | Shl | Shr | Sar => {
                let n = if i.form == Form::RmReg { self.r[1] } else { i.imm as u64 } as u32 & if sz == 8 { 63 } else { 31 };
                let a = self.rm::<T>(m, i, sz);
                if n == 0 { if !i.mem && sz == 4 { self.set(i.rm, 4, a) } return Next::On; }
                let bits = 8 * sz as u32;
                let top = |v: u64| v >> (bits - 1) & 1 != 0;
                let v = match i.op {
                    Shl => {
                        let v = if n < 64 { a << n } else { 0 };
                        self.cf = n <= bits && a >> (bits - n) & 1 != 0;
                        self.of = top(v) != self.cf;
                        self.res = sext(v, sz);
                        v
                    }
                    Shr => { let v = a >> n; self.cf = a >> (n - 1) & 1 != 0; self.of = top(a); self.res = sext(v, sz); v }
                    Sar => { let s = sext(a, sz); let v = (s >> n) as u64; self.cf = s >> (n - 1) & 1 != 0; self.of = false; self.res = sext(v, sz); v }
                    Rol | Ror => {
                        let k = n % bits;
                        let k = if i.op == Ror { (bits - k) % bits } else { k };
                        let v = if k == 0 { a } else { (a << k | a >> (bits - k)) & mask(sz) };
                        if i.op == Rol { self.cf = v & 1 != 0; self.of = top(v) != self.cf } else { self.cf = top(v); self.of = top(v) != (v >> (bits - 2) & 1 != 0) }
                        v
                    }
                    _ => {
                        let mut v = a;
                        for _ in 0..n {
                            if i.op == Rcl { let c = top(v); v = (v << 1 | self.cf as u64) & mask(sz); self.cf = c } else { let c = v & 1 != 0; v = v >> 1 | (self.cf as u64) << (bits - 1); self.cf = c }
                        }
                        self.of = if i.op == Rcl { top(v) != self.cf } else { top(v) != (v >> (bits - 2) & 1 != 0) };
                        v
                    }
                };
                self.set_rm::<T>(m, i, v)
            }
            Shld | Shrd => {
                let n = if i.from == 1 { self.r[1] } else { i.imm as u64 } as u32 & if sz == 8 { 63 } else { 31 };
                let a = self.rm::<T>(m, i, sz);
                if n == 0 { if !i.mem && sz == 4 { self.set(i.rm, 4, a) } return Next::On; }
                let bits = 8 * sz as u32;
                if n > bits { return Next::Stop("a double shift past its operand"); }
                let b = self.reg(i.reg, sz);
                let v = if i.op == Shld { self.cf = a >> (bits - n) & 1 != 0; if n == bits { b } else { a << n | b >> (bits - n) } }
                    else { self.cf = a >> (n - 1) & 1 != 0; if n == bits { b } else { a >> n | b << (bits - n) } } & mask(sz);
                self.of = (v ^ a) >> (bits - 1) & 1 != 0;
                self.res = sext(v, sz);
                self.set_rm::<T>(m, i, v)
            }
            Bsf | Tzcnt => {
                let a = self.rm::<T>(m, i, sz);
                if a == 0 && i.op == Bsf { self.res = 0; if sz == 4 { let v = self.r[i.reg as usize]; self.r[i.reg as usize] = v } }
                else {
                    let n = (a.trailing_zeros()).min(8 * sz as u32) as u64;
                    self.set(i.reg, sz, n);
                    if i.op == Tzcnt { self.cf = a == 0; self.res = n as i64 } else { self.res = 1 }
                }
            }
            Bsr | Lzcnt => {
                let a = self.rm::<T>(m, i, sz);
                if a == 0 && i.op == Bsr { self.res = 0 }
                else if i.op == Bsr { self.set(i.reg, sz, 63 - a.leading_zeros() as u64); self.res = 1 }
                else { let n = a.leading_zeros() as u64 - (64 - 8 * sz as u64); self.set(i.reg, sz, n); self.cf = a == 0; self.res = n as i64 }
            }
            Popcnt => { let n = self.rm::<T>(m, i, sz).count_ones() as u64; self.set(i.reg, sz, n); self.cf = false; self.of = false; self.res = n as i64 }
            Bswap => { let v = self.r[i.rm as usize]; let v = if sz == 8 { v.swap_bytes() } else { (v as u32).swap_bytes() as u64 }; self.set(i.rm, sz, v) }
            Bt | Bts | Btr | Btc => {
                let a = self.rm::<T>(m, i, sz);
                let k = if i.form == Form::RmReg { self.r[(i.reg & 15) as usize] } else { i.imm as u64 } & (8 * sz as u64 - 1);
                self.cf = a >> k & 1 != 0;
                let v = match i.op { Bt => return Next::On, Bts => a | 1 << k, Btr => a & !(1 << k), _ => a ^ 1 << k };
                self.set_rm::<T>(m, i, v)
            }
            Movs | Stos | Lods | Scas | Cmps => return self.string::<T>(m, i),
            Cld => self.df = false,
            Std => self.df = true,
            Nop => {}
            Syscall => { self.r[1] = self.rip; self.r[11] = self.flags() as u64 | 0x200; return Next::System }
            MovX => {
                if i.aligned && i.mem && self.ea(i) & 15 != 0 { return Next::Stop("an address that is not a multiple of 16"); }
                if i.form == Form::RegRm { self.x[i.reg as usize] = self.xrm::<T>(m, i) }
                else if i.mem { let v = self.x[i.reg as usize]; m.put::<16, T>(self.ea(i), v.to_le_bytes()) }
                else { self.x[i.rm as usize] = self.x[i.reg as usize] }
            }
            MovdTo => self.x[i.reg as usize] = self.rm::<T>(m, i, sz) as u128,
            MovdFrom => { let v = self.x[i.reg as usize] as u64; self.set_rm::<T>(m, i, v) }
            MovqLoad => self.x[i.reg as usize] = if i.mem { self.load::<T>(m, self.ea(i), 8) } else { self.x[i.rm as usize] as u64 } as u128,
            MovqStore => { let v = self.x[i.reg as usize] as u64; if i.mem { self.store::<T>(m, self.ea(i), 8, v) } else { self.x[i.rm as usize] = v as u128 } }
            Pmovmskb => {
                let v = self.x[i.rm as usize].to_le_bytes();
                self.r[i.reg as usize] = v.iter().enumerate().fold(0, |s, (k, b)| s | (*b as u64 >> 7) << k)
            }
            Pshufd => { let v = self.xrm::<T>(m, i); self.x[i.reg as usize] = (0..4).fold(0, |s, k| s | (v >> (32 * (i.imm >> (2 * k) & 3)) & 0xffff_ffff) << (32 * k)) }
            Psrldq => { let n = i.imm as u32; let x = &mut self.x[i.rm as usize]; *x = if n > 15 { 0 } else { *x >> (8 * n) } }
            Pslldq => { let n = i.imm as u32; let x = &mut self.x[i.rm as usize]; *x = if n > 15 { 0 } else { *x << (8 * n) } }
            Por | Pand | Pandn | Pxor => {
                let (a, b) = (self.x[i.reg as usize], self.xrm::<T>(m, i));
                self.x[i.reg as usize] = match i.op { Por => a | b, Pand => a & b, Pandn => !a & b, _ => a ^ b }
            }
            Pcmpeqb | Pcmpeqw | Pcmpeqd | Pminub | Pmaxub | Psubb | Paddb | Psadbw | Punpcklbw => {
                let (a, b) = (self.x[i.reg as usize].to_le_bytes(), self.xrm::<T>(m, i).to_le_bytes());
                let mut v = [0u8; 16];
                match i.op {
                    Pcmpeqb | Pcmpeqw | Pcmpeqd => { let w = match i.op { Pcmpeqb => 1, Pcmpeqw => 2, _ => 4 }; for k in (0..16).step_by(w) { if a[k..k + w] == b[k..k + w] { v[k..k + w].fill(255) } } }
                    Psadbw => for h in [0, 8] { let s: u16 = (h..h + 8).map(|k| a[k].abs_diff(b[k]) as u16).sum(); v[h..h + 2].copy_from_slice(&s.to_le_bytes()) },
                    Punpcklbw => for k in 0..8 { v[2 * k] = a[k]; v[2 * k + 1] = b[k] },
                    _ => for k in 0..16 { v[k] = match i.op { Pminub => a[k].min(b[k]), Pmaxub => a[k].max(b[k]), Psubb => a[k].wrapping_sub(b[k]), _ => a[k].wrapping_add(b[k]) } },
                }
                self.x[i.reg as usize] = u128::from_le_bytes(v)
            }
            Bad => { self.rip = self.rip.wrapping_sub(i.len as u64); return Next::Stop("not an instruction this machine knows") }
            Int3 => return Next::Stop("a breakpoint"),
            Ud2 => return Next::Stop("an instruction that means: stop here"),
            MovXq => {}
        }
        Next::On
    }

    #[cold]
    fn string<const T: bool>(&mut self, m: &mut Mem, i: &Ins) -> Next {
        let sz = i.size as u64;
        let d = if self.df { sz.wrapping_neg() } else { sz };
        if i.rep != 0 && self.r[1] == 0 { return Next::On; }
        // the usual ones, forwards: all at once
        if i.rep == 0xf3 && !self.df && matches!(i.op, Movs | Stos) && self.r[1].wrapping_mul(sz) < 1 << 30
            && (sz == 1 || i.op == Stos || self.r[7].wrapping_sub(self.r[6]) >= self.r[1] * sz) {
            let n = self.r[1] * sz;
            let (si, di) = (self.r[6], self.r[7]);
            if T {
                if i.op == Movs { m.seen.push(crate::mem::Access { addr: si, len: n as u32, write: 0 }) }
                m.seen.push(crate::mem::Access { addr: di, len: n as u32, write: 1 });
            }
            if i.op == Movs { if !m.copy(di, si, n as usize) { return Next::On; } self.r[6] += n }
            else {
                let v = self.r[0].to_le_bytes();
                let Some(to) = m.slice_mut(di, n as usize) else { m.fault = Some(di); return Next::On };
                for c in to.chunks_mut(sz as usize) { c.copy_from_slice(&v[..sz as usize]) }
            }
            self.r[7] += n;
            self.r[1] = 0;
            return Next::On;
        }
        let mut left = if i.rep == 0 { 1 } else { self.r[1] };
        while left > 0 && m.fault.is_none() {
            let (si, di) = (self.r[6], self.r[7]);
            match i.op {
                Movs => { let v = self.load::<T>(m, si, i.size); self.store::<T>(m, di, i.size, v) }
                Stos => self.store::<T>(m, di, i.size, self.r[0]),
                Lods => { let v = self.load::<T>(m, si, i.size); self.set(0, i.size, v) }
                Scas => { let v = self.load::<T>(m, di, i.size); let a = self.reg(0, i.size); self.alu(Cmp, a, v, i.size); }
                _ => { let (a, b) = (self.load::<T>(m, si, i.size), self.load::<T>(m, di, i.size)); self.alu(Cmp, a, b, i.size); }
            }
            if matches!(i.op, Movs | Lods | Cmps) { self.r[6] = si.wrapping_add(d) }
            if i.op != Lods { self.r[7] = di.wrapping_add(d) }
            left -= 1;
            if i.rep != 0 { self.r[1] = left }
            if matches!(i.op, Scas | Cmps) && i.rep != 0 && (self.res == 0) != (i.rep == 0xf3) { break }
        }
        Next::On
    }
}
const _: () = assert!(NOREG == 16);
