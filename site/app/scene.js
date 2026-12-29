// What cob3d draws: every byte of a program as a block, a row of a crowd. LAYOUT says where each stands, SETTLE puts it
// there and RISE says how far it stands out (COBOL, on the CPU); BYTE and BOARD draw them (COBOL, on the GPU). Here the facts
// are carried from one to the other.
import { compile } from '../vendor/cob3d/vendor/cobgl/src/cobgl.js';
import { createGlows, GLOW, turns } from '../vendor/cob3d/src/fx.js';
import { createCrowd } from '../vendor/cob3d/src/crowd.js';
import { createLetters, createPrint } from '../vendor/cob3d/src/print.js';
import { REGISTERS } from './machine.js';

export const ROOM = 28 * 1024, CODE_ROOM = 24576, DATA_ROOM = 3200, STACK_WORDS = 20, REGS = 128;
const DISTRICTS = 120;
const run = (source, books, file) => new Function(compile(source, { target: 'js', books, file }).code)();
export const HOT = { code: [1, 0.62, 0.2], write: [1, 0.3, 0.18], read: [0.25, 1, 0.72] };

/** A block: its front is paint 1 and looks along z, its four sides are paint 2, and its back is never seen. RISE stretches
 *  it along z. */
const H = 0.46, quad = (a, b, c, d, paint) => [[a, b, c, paint, 1], [a, c, d, paint, 1]];
export const BLOCK = [
  ...quad([-H, -H, 1], [H, -H, 1], [H, H, 1], [-H, H, 1], 1),
  ...quad([H, -H, 1], [H, -H, 0], [H, H, 0], [H, H, 1], 2), ...quad([-H, -H, 0], [-H, -H, 1], [-H, H, 1], [-H, H, 0], 2),
  ...quad([-H, H, 1], [H, H, 1], [H, H, 0], [-H, H, 0], 2), ...quad([-H, -H, 0], [H, -H, 0], [H, -H, 1], [-H, -H, 1], 2),
];

export function createScene(engine, sources, cobol, font) {
  const books = { ...sources.books, ...cobol.books };
  const layout = run(cobol.programs.LAYOUT, books, 'LAYOUT.cob'), stands = layout.L;
  const blocks = createCrowd({ 1: BLOCK }, { name: 'BLOCKS', room: ROOM, shape: 1, forms: true }), facts = blocks.paints;
  const settle = blocks.program(cobol.programs.SETTLE, { file: 'SETTLE.cob', books: cobol.books });
  const rise = blocks.program(cobol.programs.RISE, { file: 'RISE.cob', books: cobol.books, writes: ['forms'] });
  const letters = createLetters(font), print = createPrint(letters, { room: 256 }), glows = createGlows({ room: 512 });
  const codeRan = new Float32Array(CODE_ROOM);
  let program = null, pc = null, slots = null, total = 0, arrived = 0, pulses = [], ran = null, regs = new BigUint64Array(17), busy = 0, marks = new Map(), glass = -1, shown = '';

  /** The parts of data that are drawn: each record of WORKING-STORAGE, then the constants and what is waiting to be printed. */
  function districts() {
    const out = []; let left = DATA_ROOM;
    const add = (name, at, size, record, wide = 0, most = 1120) => {
      if (out.length >= DISTRICTS || left < 8 || size < 1) return;
      const cells = Math.min(size, most, left), every = Math.ceil(size / cells), n = Math.ceil(size / every);
      out.push({ name, at, size, every, cells: n, record, wide: every === 1 ? wide : 0 }); left -= n;
    };
    for (const r of program.records) {
      if (r.again || r.sym !== 'WS') continue;
      // A row of a table of tables is a row on the floor.
      let t = r, wide = 0;
      while (t) { if (t.times && t.size > 1 && t.size <= 64 && t.size * t.times >= r.size * 0.7) { wide = t.size; break; } t = t.under?.length === 1 ? t.under[0] : null; }
      if (!wide && r.size > 16 && r.size <= 64) wide = r.size;
      add(r.name, r.addr, r.size, r, wide);
    }
    const [, text] = [program.from, program.to], lits = program.made.names.filter(([at, n]) => at >= text && /^LIT\d+$/.test(n));
    if (lits.length) { const from = lits[0][0], next = program.made.names.find(([at, n]) => at > lits.at(-1)[0]); add('constants', from, Math.min(240, (next?.[0] ?? lits.at(-1)[0] + 16) - from), null); }
    const wait = program.names.get('DBUF'); if (wait) add('waiting to be displayed', wait, 96, null, 48);
    return out;
  }

  /** Which kind of thing a byte of data is, which is its ink. */
  function inkOf(d, at) {
    if (!d.record) return d.name === 'constants' ? 10 : 10;
    const hit = program.item(at), k = hit?.it.kind;
    return k === 'text' || k === 'edited' || k === 'group' || k === 'digits' && !hit.it.own ? 10 : k === 'packed' ? 11 : 12;
  }

  /** Put a program on the board. `wall` is the first instruction on the wall, for one too big for it. */
  function lay({ wall = 0, arrive = true } = {}) {
    const { L, RUN } = layout, D = districts(), { code } = program;
    let bytes = 0, last = wall;
    while (last < code.length && bytes + code[last].long <= CODE_ROOM) bytes += code[last++].long;
    L.INS_COUNT = last - wall; L.STACK_WORDS = STACK_WORDS; L.DISTRICT_COUNT = D.length;
    for (let i = wall; i < last; i++) L.INS_LONG[i - wall] = code[i].long;
    D.forEach((d, i) => { L.D_CELLS[i] = d.cells; L.D_ASKED[i] = d.wide; });
    RUN();
    total = L.TOTAL;
    // What is a row's own: its size, for the letters on it, and the kind of byte it is, for its ink.
    const inks = blocks.mores, ink = (n, kind) => { inks[n * 4 + 3] = kind; };
    facts.fill(0); codeRan.fill(0); blocks.count = total; shown = '';
    for (let i = 0; i < total; i++) { inks[i * 4 + 1] = L.P_SIZE[i]; blocks.forms[i * 4 + 3] = 0; }
    for (let i = 0; i < REGS; i++) ink(i, 8);
    for (let i = 0; i < STACK_WORDS * 8; i++) ink(REGS + i, 9);
    D.forEach((d, i) => {
      Object.assign(d, { first: L.D_FIRST[i], x: L.D_X[i], z: L.D_Z[i], w: L.D_WIDE[i], h: L.D_DEEP[i] });
      for (let c = 0; c < d.cells; c++) ink(d.first + c, inkOf(d, d.at + c * d.every));
    });
    // The parts of each instruction in their own inks: prefixes, REX, opcode, ModRM, SIB, displacement, immediate.
    const PART = [1, 1, 2, 3, 4, 5, 6]; let n = L.CODE_FIRST;
    for (let i = wall; i < last; i++) {
      const p = pc.describe(code[i].at).parts; let k = 0;
      p.forEach((many, part) => { for (let j = 0; j < many && k < code[i].long; j++, k++) ink(n + k, PART[part]); });
      code[i].slot = n; n += code[i].long;
    }
    slots = { D, code: L.CODE_FIRST, wall, last, codeAt: code[wall]?.at ?? 0, codeLong: bytes, codeSize: L.CODE_SIZE, dataSize: L.DATA_SIZE, top: L.WALL_TOP };
    for (const p of [settle, rise]) for (const k of Object.keys(p.L)) if (/^P_/.test(k)) p.L[k].set(L[k].subarray(0, total));
    blocks.touch('mores', 'forms');
    if (arrive) arrived = 0;
    settle({ ARRIVED: arrived });
    pulses = [];
    label();
  }
  /** What the parts of the machine are, printed on the board and over the wall. */
  function label() {
    const flat = turns.facing([0, 1, 0]), ink = [0.75, 0.42, 0.13], back = Math.min(...slots.D.map(d => d.z)), at = spot(REGS + (STACK_WORDS - 1) * 8 + 3);
    print.clear();
    print.write('REGISTERS', [0, 8.7, -10], { size: 0.8, ink, glow: 0.3, align: 'middle' });
    if (Number.isFinite(back)) print.write('WORKING-STORAGE', [0, -0.03, back - 2.6], { size: 1.3, ink, glow: 0.3, align: 'middle', turn: flat });
    print.write('STACK', [at[0], -0.03, at[2] + 1.6], { size: 0.9, ink, glow: 0.3, align: 'middle', turn: flat });
    print.write('MACHINE CODE', [0, slots.top + 0.9, -30], { size: 1.5, ink, glow: 0.3, align: 'middle' });
  }
  let after = [];
  function build() { engine.build([{ name: 'BOARD', pixel: cobol.programs.BOARD, file: 'BOARD.cob' }, ...blocks.passes(sources, { pixel: cobol.programs.BYTE, file: 'BYTE.cob', books: letters.books(), values: letters.held() }), ...print.passes(sources), glows.pass(sources), ...after]); }

  /** The slot of an address, or -1. */
  function slotOf(at) {
    if (!slots) return -1;
    if (at >= program.from && at < program.to) { const i = program.index(at); return i >= slots.wall && i < slots.last ? program.code[i].slot + at - program.code[i].at : -1; }
    for (const d of slots.D) if (at >= d.at && at < d.at + d.size) return d.first + Math.floor((at - d.at) / d.every);
    const w = Math.floor((slots.stackTop - at - 1) / 8);
    return w >= 0 && w < STACK_WORDS ? REGS + w * 8 + (at - slots.stackTop) % 8 + ((at - slots.stackTop) % 8 ? 8 : 0) : -1;
  }
  /** What a slot is: { kind: 'register' | 'stack' | 'data' | 'code', ... }. */
  function whatIs(slot) {
    if (slot < 0 || slot >= total) return null;
    if (slot < REGS) return { kind: 'register', reg: slot >> 3, byte: slot & 7, slot };
    if (slot < REGS + STACK_WORDS * 8) { const w = (slot - REGS) >> 3; return { kind: 'stack', at: slots.stackTop - (w + 1) * 8 + ((slot - REGS) & 7), slot }; }
    if (slot < slots.code) { const d = slots.D.find(d => slot >= d.first && slot < d.first + d.cells); return { kind: 'data', at: d.at + (slot - d.first) * d.every, district: d, slot }; }
    let a = slots.wall, b = slots.last; while (a < b) { const m = (a + b) >> 1; if (program.code[m].slot <= slot) a = m + 1; else b = m; }
    const ins = program.code[a - 1];
    return { kind: 'code', at: ins.at + slot - ins.slot, ins, slot };
  }
  const spot = (slot, out = 0) => { const s = stands.P_SIZE[slot] * out; return stands.P_LIES[slot] > 0.5 ? [stands.P_X[slot], stands.P_Y[slot] + s, stands.P_Z[slot]] : [stands.P_X[slot] + stands.P_SIN[slot] * s, stands.P_Y[slot], stands.P_Z[slot] + stands.P_COS[slot] * s]; };
  const regSpot = r => { const a = spot(r * 8 + 3, 0.8), b = spot(r * 8 + 4, 0.8); return a.map((v, i) => (v + b[i]) / 2); };

  /** Read the machine: the bytes as they are, and what has happened to them since the last frame. `now` lights the next instruction. */
  function look(dt, { fade = 4, now = true, most = 1 } = {}) {
    const cool = Math.exp(-dt * fade), r = pc.registers();
    let hot = 0;
    for (let k = 0; k < 16; k++) {
      const v = r[k], changed = v !== regs[k], was = regs[k]; regs[k] = v;
      for (let b = 0; b < 8; b++) {
        const i = (k * 8 + b) * 4, s = BigInt(b * 8), x = Number(v >> s & 255n);
        facts[i] = x / 255; facts[i + 2] *= cool;
        facts[i + 1] = changed && (x !== Number(was >> s & 255n) || b === 0) ? 1 : facts[i + 1] * cool;
      }
    }
    const rip = Number(r[16]);
    const fromMemory = (first, count, k, at, every = 1) => {
      const m = mem[k], o = at - m.low;
      for (let c = 0; c < count; c++) {
        const i = (first + c) * 4, p = o + c * every;
        if (p < 0 || p >= m.bytes.length) { facts[i] = facts[i + 1] = facts[i + 2] = 0; continue; }
        let w = 0, d = 0;
        for (let e = 0; e < every && p + e < m.wrote.length; e++) { w = Math.max(w, m.wrote[p + e]); d = Math.max(d, m.read[p + e]); }
        facts[i] = m.bytes[p] / 255;
        facts[i + 1] = Math.max(facts[i + 1] * cool, Math.min(most, w / 255)); facts[i + 2] = Math.max(facts[i + 2] * cool, Math.min(most, d / 255));
        hot += w + d;
      }
    };
    const mem = [pc.memory(0), pc.memory(1)];
    for (let w = 0; w < STACK_WORDS; w++) fromMemory(REGS + w * 8, 8, 1, slots.stackTop - (w + 1) * 8);
    for (const d of slots.D) fromMemory(d.first, d.cells, 0, d.at, d.every);
    // The code: its bytes, and gold where it ran.
    const code = program.code, counts = pc.counts(), base = slots.codeAt - mem[0].low;
    let top = 2;
    for (let i = slots.wall; i < slots.last; i++) { const k = code[i].at - program.from; top = Math.max(top, Math.abs(counts[k] - ran[k])); }
    for (let i = slots.wall; i < slots.last; i++) {
      const ins = code[i], k = ins.at - program.from, diff = Math.abs(counts[k] - ran[k]), n = i - slots.wall;
      ran[k] = counts[k];
      let h = codeRan[n] * cool;
      if (diff) h = Math.max(h, top < 4 ? 0.8 : 0.3 + 0.6 * Math.log1p(diff) / Math.log1p(top));
      if (now && ins.at === rip) h = 1;
      codeRan[n] = h;
      for (let b = 0; b < ins.long; b++) { const s = (ins.slot + b) * 4; facts[s] = mem[0].bytes[base + ins.at - slots.codeAt + b] / 255; facts[s + 1] = h; }
    }
    pc.cool();
    for (let i = 0; i < total; i++) facts[i * 4 + 3] = 0;
    for (const [slot, m] of marks) if (slot < total) facts[slot * 4 + 3] = m;
    blocks.touch('paints');
    if (arrived < 2) settle({ ARRIVED: arrived });
    rise({ 'CODE-FIRST': slots.code, GLASS: glass > 0 ? 1 : 0, 'SECONDS-STEP': dt });
    busy += (Math.min(1, hot / 4000) - busy) * Math.min(1, dt * 5);
  }

  /** A spark from one place to another. */
  function pulse(from, to, ink, long = 0.42, late = 0) { if (pulses.length < 60) pulses.push({ from, to, ink, long, age: -late }); }
  /** What one step did, as sparks: from the wall to the registers, and between them and memory. */
  function sparks(ins, seen, at) {
    const from = slotOf(at); if (from < 0) return;
    const list = m => REGISTERS.map((_, i) => i).filter(i => m >> i & 1), reads = list(ins.reads), writes = list(ins.writes), src = spot(from, 1);
    for (const r of writes.slice(0, 3)) pulse(src, regSpot(r), HOT.code, 0.38);
    for (const a of seen.slice(0, 4)) {
      const cell = slotOf(a.at); if (cell < 0) continue;
      const place = spot(cell, 1.2);
      if (a.write) pulse(regSpot(reads.find(r => r !== 4 && r !== 5) ?? reads[0] ?? 4), place, HOT.write, 0.4, 0.1);
      else pulse(place, regSpot(writes.find(r => r !== 4) ?? writes[0] ?? 4), HOT.read, 0.4, 0.05);
    }
  }
  function drawSparks(dt) {
    glows.clear();
    pulses = pulses.filter(p => (p.age += dt) < p.long * 1.3);
    for (const p of pulses) {
      if (p.age < 0) continue;
      const at = t => { const u = Math.max(0, Math.min(1, t)), e = u * u * (3 - 2 * u); return p.from.map((v, i) => v + (p.to[i] - v) * e + (i === 1 ? Math.sin(e * Math.PI) * 2.2 : 0)); };
      const t = p.age / p.long, dim = Math.min(1, (1.3 - t) * 3);
      if (t < 1) glows.add(GLOW.SPARK, at(t), 0.55, p.ink, 2.6);
      for (let k = 1; k < 9; k++) glows.add(GLOW.SPARK, at(t - k * 0.035), 0.34 * (1 - k / 10), p.ink, 1.1 * (1 - k / 10) * dim);
      if (t > 0.9) glows.add(GLOW.RING, p.to, 1.5, p.ink, 1.0 * dim, { life: Math.min(1, (t - 0.9) * 2.5) });
    }
  }

  return {
    get total() { return total; }, get slots() { return slots; }, get program() { return program; }, slotOf, whatIs, spot, regSpot, sparks, look, build, letters,
    get arrived() { return arrived; }, set arrived(v) { arrived = v; },
    set after(list) { after = list; build(); },
    /** Show a program on its machine, from its beginning. */
    show(prog, machine, options) {
      program = prog; pc = machine;
      ran = new Uint32Array(prog.to - prog.from); regs = new BigUint64Array(17); pulses = []; marks = new Map();
      lay({ wall: 0, ...options });
      slots.stackTop = (Number(pc.registers()[4]) + 16) - (Number(pc.registers()[4]) % 8);
    },
    /** If the next instruction isn't on the wall, turn it to where it is. */
    follow(at) {
      const i = program.index(at);
      if (i < 0 || i >= slots.wall && i < slots.last) return false;
      const top = slots.stackTop; lay({ wall: Math.max(0, i - 2000), arrive: false }); slots.stackTop = top; marks = new Map();
      return true;
    },
    /** Keep the stack pointer in the part of the stack that is drawn. */
    followStack() { const sp = Number(pc.registers()[4]), low = slots.stackTop - STACK_WORDS * 8; if (sp < low + 16 || sp > slots.stackTop) slots.stackTop = sp + 8 * 8; },
    /** Slots to outline: [[slot, 1 or 2], ...]. */
    mark(list) { marks = new Map(list); },
    /** Let only what COBOL line `line` became be seen, and the rest of the code be glass; or, with 0, all of it. */
    see(line) {
      const key = `${line} ${slots.wall}`; if (key === shown) return;
      shown = key; glass = line; const S = rise.L.SHOWN; S.fill(0);
      if (line) for (let i = slots.wall; i < slots.last; i++) { const c = program.code[i]; if (program.cobol(c.at) === line) S.fill(1, c.slot, c.slot + c.long); }
    },
    get glass() { return glass > 0 ? glass : 0; }, blocks, print,
    /** The slot under a place on the canvas, or -1. What is glass isn't there. */
    pick(x, y) { return total ? engine.pick(blocks, x, y, { slack: 3, through: true })?.row ?? -1 : -1; },
    /** This frame's values for the GPU. */
    frame(dt) {
      arrived += dt; drawSparks(dt);
      return { BUSY: busy, ...glows.values() };
    },
  };
}
