// What cob3d draws: every byte of a program as a block. LAYOUT says where each stands and AIM which one the pointer is on
// (COBOL, on the CPU); BYTES, BYTE and BOARD draw them (COBOL, on the GPU). Here the facts are carried from one to the other.
import { compile } from '../vendor/cob3d/vendor/cobgl/src/cobgl.js';
import { createGlows, GLOW } from '../vendor/cob3d/src/fx.js';
import { REGISTERS } from './machine.js';

export const ROOM = 28 * 1024, CODE_ROOM = 24576, DATA_ROOM = 3200, STACK_WORDS = 20, REGS = 128;
const DISTRICTS = 120;
const LETTER_W = 32, LETTER_H = 40;
const run = (source, books, file) => new Function(compile(source, { target: 'js', books, file }).code)();
export const HOT = { code: [1, 0.62, 0.2], write: [1, 0.3, 0.18], read: [0.25, 1, 0.72] };

/** The letters of BYTE: 128 on a sheet, 16 to a row, each dot how near it is to the edge of the ink. `font` is createFont()'s. */
export function letterSheet(font) {
  const W = 16 * LETTER_W, H = 8 * LETTER_H, out = new Float32Array(W * H), up = Math.round((LETTER_H - font.em) / 2 + font.em * 0.82);
  for (let c = 33; c < 127; c++) {
    const g = font.glyphs.get(String.fromCharCode(c)); if (!g) continue;
    const ox = (c % 16) * LETTER_W, oy = Math.floor(c / 16) * LETTER_H, left = Math.round((LETTER_W - g.advance) / 2 + g.left), top = up - g.top;
    for (let y = 0; y < g.h; y++) for (let x = 0; x < g.w; x++) {
      const tx = left + x, ty = top + y;
      if (tx >= 0 && tx < LETTER_W && ty >= 0 && ty < LETTER_H) out[(oy + ty) * W + ox + tx] = g.near[y * g.w + x];
    }
  }
  return out;
}

export function createScene(engine, sources, cobol, font) {
  const books = { ...sources.books, ...cobol.books };
  const layout = run(cobol.programs.LAYOUT, books, 'LAYOUT.cob'), aim = run(cobol.programs.AIM, books, 'AIM.cob');
  const places = new Float32Array(ROOM * 4), turns = new Float32Array(ROOM * 4), facts = new Float32Array(ROOM * 4);
  const glows = createGlows({ room: 512 }), letters = letterSheet(font);
  const codeRan = new Float32Array(CODE_ROOM);
  let program = null, pc = null, slots = null, total = 0, arrived = 0, pulses = [], ran = null, regs = new BigUint64Array(17), busy = 0, marks = new Map(), built = 0;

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
    places.fill(0); turns.fill(0); facts.fill(0); codeRan.fill(0);
    for (let i = 0; i < total; i++) {
      places[i * 4] = L.P_X[i]; places[i * 4 + 1] = L.P_Y[i]; places[i * 4 + 2] = L.P_Z[i]; places[i * 4 + 3] = L.P_SIZE[i];
      turns[i * 4] = L.P_SIN[i]; turns[i * 4 + 1] = L.P_COS[i]; turns[i * 4 + 2] = L.P_LIES[i];
    }
    for (let i = 0; i < REGS; i++) turns[i * 4 + 3] = 8;
    for (let i = 0; i < STACK_WORDS * 8; i++) turns[(REGS + i) * 4 + 3] = 9;
    D.forEach((d, i) => {
      Object.assign(d, { first: L.D_FIRST[i], x: L.D_X[i], z: L.D_Z[i], w: L.D_WIDE[i], h: L.D_DEEP[i] });
      for (let c = 0; c < d.cells; c++) turns[(d.first + c) * 4 + 3] = inkOf(d, d.at + c * d.every);
    });
    // The parts of each instruction in their own inks: prefixes, REX, opcode, ModRM, SIB, displacement, immediate.
    const PART = [1, 1, 2, 3, 4, 5, 6]; let n = L.CODE_FIRST;
    for (let i = wall; i < last; i++) {
      const p = pc.describe(code[i].at).parts; let k = 0;
      p.forEach((many, part) => { for (let j = 0; j < many && k < code[i].long; j++, k++) turns[(n + k) * 4 + 3] = PART[part]; });
      code[i].slot = n; n += code[i].long;
    }
    slots = { D, code: L.CODE_FIRST, wall, last, codeAt: code[wall]?.at ?? 0, codeLong: bytes, codeSize: L.CODE_SIZE, dataSize: L.DATA_SIZE, top: L.WALL_TOP };
    for (const k of Object.keys(aim.L)) if (/^P_/.test(k)) aim.L[k].set(L[k].subarray(0, total));
    engine.stage.hold({ 'BYTE-PLACES': places, 'BYTE-TURNS': turns });
    held();
    if (arrive) arrived = 0;
    pulses = [];
    // The GPU is asked for no more blocks than there are.
    const want = Math.ceil(total / 1024) * 1024;
    if (want !== built) { built = want; build(); }
  }
  // stage.hold keeps a table by its array, so new contents need new arrays.
  function held() { engine.stage.hold({ 'BYTE-PLACES': places.slice(), 'BYTE-TURNS': turns.slice(), LETTERS: letters }); }
  let after = [];
  function build() {
    engine.build([
      { name: 'BOARD', pixel: cobol.programs.BOARD, file: 'BOARD.cob' },
      { name: 'BYTES', vertex: cobol.programs.BYTES, vertexFile: 'BYTES.cob', pixel: cobol.programs.BYTE, file: 'BYTE.cob', books: cobol.books, count: 18, instances: built || 1024, depth: true, cull: 'none' },
      glows.pass(sources), ...after,
    ]);
  }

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
  const spot = (slot, out = 0) => { const i = slot * 4, s = places[i + 3] * out; return turns[i + 2] > 0.5 ? [places[i], places[i + 1] + s, places[i + 2]] : [places[i] + turns[i] * s, places[i + 1], places[i + 2] + turns[i + 1] * s]; };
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
    set after(list) { after = list; },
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
    /** The slot under a place on the canvas, or -1. */
    pick(x, y) {
      const L = aim.L, E = engine.L, [w, h] = engine.size;
      if (!total) return -1;
      L.POINT_X = x / w * 2 - 1; L.POINT_Y = 1 - y / h * 2; L.HOW_MANY = total;
      L.EYE_X = E.EYE_X; L.EYE_Y = E.EYE_Y; L.EYE_Z = E.EYE_Z;
      // The camera's three ways are the rows of the matrix that begin() made for this frame.
      for (const [name, row] of [['SIDE', E.VIEW_X], ['OVER', E.VIEW_Y], ['AHEAD', E.VIEW_W]]) {
        const long = Math.hypot(row[0], row[1], row[2]); ['X', 'Y', 'Z'].forEach((a, i) => { L[`${name}_${a}`] = row[i] / long; });
      }
      L.VIEW_SPREAD = 2 * Math.tan(E.CAMERA_FOV * Math.PI / 360); L.VIEW_ASPECT = w / h;
      aim.RUN();
      return L.HIT_NO - 1;
    },
    /** This frame's values for the GPU. */
    frame(dt) {
      arrived += dt; drawSparks(dt);
      return { 'BYTE-FACTS': facts, ARRIVED: arrived, 'BYTE-TOTAL': Math.max(1, total), BUSY: busy, ...glows.values() };
    },
  };
}
