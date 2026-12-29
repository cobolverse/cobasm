// From COBOL to a program the page can draw: cobasm writes the assembly, COBAS (assembler/COBAS.cbl, itself COBOL that
// cobasm compiled) makes a Linux binary of it on a machine of its own, and here is what goes where.
import { createMachine } from './machine.js';

const dec = new TextDecoder(), CHUNK = 20e6;
const rest = () => new Promise(r => setTimeout(r));

export function createTools({ wasm, cobas, worker = () => new Worker(new URL('./worker.js', import.meta.url), { type: 'module' }) }) {
  let at = null, python = null, last = 0; const waiting = new Map();
  const bench = async () => (at ??= await createMachine(wasm));

  /** COBOL to { asm, items }, or { error, line }. */
  function compile(text, say = () => {}) {
    if (!python) {
      python = worker();
      python.onmessage = ({ data }) => {
        if (data.doing) { for (const w of waiting.values()) w.say(data.doing); return; }
        const w = waiting.get(data.id); waiting.delete(data.id);
        if (w) w.done(data.failed ? { error: data.failed, line: 0 } : JSON.parse(data.answer));
      };
      python.onerror = e => { for (const w of waiting.values()) w.done({ error: `The compiler could not start: ${e.message ?? 'its worker did not load'}`, line: 0 }); waiting.clear(); python = null; };
    }
    return new Promise(done => { const id = ++last; waiting.set(id, { done, say }); python.postMessage({ id, text }); });
  }

  /** Assembly to { elf, lines, names, steps }, or { error, line }. */
  async function assemble(asm, { quick = false } = {}) {
    const pc = await bench();
    pc.load(cobas, { args: ['cobas', '-l'], input: asm });
    while (pc.state === 'ready') { pc.run(CHUNK); if (!quick) await rest(); }
    const said = dec.decode(pc.terminal());
    if (pc.state !== 'ended' || pc.code) {
      const m = said.match(/cobas: line (\d+): (.*)/s);
      return { error: m ? m[2].trim() : `The assembler stopped: ${pc.why || said}`, line: m ? +m[1] : 0 };
    }
    return { elf: pc.output(), ...readListing(dec.decode(pc.made('cobas.lst') ?? new Uint8Array())), steps: pc.steps };
  }
  return { compile, assemble };
}

/** COBAS's listing: `L line address length` for each line with bytes, and `N address name`. */
export function readListing(text) {
  const lines = [], names = [];
  for (const l of text.split('\n')) {
    if (l[0] === 'L') lines.push({ line: +l.slice(1, 11), at: +l.slice(11, 21), long: +l.slice(21, 31) });
    else if (l[0] === 'N') names.push([+l.slice(1, 11), l.slice(12).trimEnd()]);
  }
  names.sort((a, b) => a[0] - b[0]);
  return { lines, names };
}

/** Everything the page asks about a program. `items` are cobasm's, `made` is what assemble() gave. */
export function createProgram({ asm, items = [], made, code }) {
  const [from, to] = code, text = asm.split('\n'), cobolOf = new Int32Array(text.length + 2);
  let now = 0;
  text.forEach((l, i) => { const m = /^\s*\.loc \d+ (\d+)/.exec(l); if (m) now = +m[1]; cobolOf[i + 1] = now; });
  const code_ = made.lines.filter(l => l.at >= from && l.at < to), names = new Map(made.names.map(([at, n]) => [n, at]));
  const statements = new Map();                              // address of a statement's first instruction: its line
  let before = 0;
  for (const l of code_) { const c = cobolOf[l.line]; if (c && c !== before) statements.set(l.at, c); before = c; }
  const find = at => { let a = 0, b = code_.length; while (a < b) { const m = (a + b) >> 1; if (code_[m].at <= at) a = m + 1; else b = m; } const l = code_[a - 1]; return l && at < l.at + l.long ? a - 1 : -1; };
  const flat = [];
  const base = it => names.get(it.sym) ?? names.get('WS');
  (function walk(list, up) { for (const it of list) { const me = { ...it, up, addr: base(it) + it.at }; flat.push(me); if (it.under) walk(it.under, me); } })(items, null);
  return {
    asm, text, items, names, code: code_, from, to, statements, made,
    records: flat.filter(i => !i.up && i.size > 0 && Number.isFinite(i.addr)),
    /** The assembly line, and the COBOL line, that put the instruction at an address there; 0 if none did. */
    line: at => code_[find(at)]?.line ?? 0,
    cobol: at => cobolOf[code_[find(at)]?.line ?? 0] ?? 0,
    index: find,
    /** The instruction at an address, as the assembly has it; when bits were flipped, as the machine reads it. */
    words(pc, at) { const l = this.patched ? null : code_[find(at)]; return l ? text[l.line - 1].replace(/\s#.*/, '').replace(/^\s*[\w.$]+:/, '').trim().replace(/\s+/g, ' ') : pc.describe(at)?.words ?? ''; },
    /** Which COBOL statement is running: the one at %rip, or in a routine of cobasm's own, the one that called it. */
    running(pc) {
      const r = pc.registers(), here = Number(r[16]), sp = Number(r[4]);
      const c = this.cobol(here);
      if (c) return c;
      const { low, bytes } = pc.memory(1), v = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
      for (let a = sp - low, n = 0; a >= 0 && a + 8 <= bytes.length && n < 64; a += 8, n++) {
        const back = Number(v.getBigUint64(a, true));
        if (back > from && back < to) { const l = this.cobol(back - 1); if (l) return l; }
      }
      return 0;
    },
    /** The item a byte of memory belongs to: the smallest one with a name, and which one of a table's. */
    item(addr) {
      let best = null;
      const inside = (it, start) => {
        const n = it.times || 1;
        if (addr < start || addr >= start + it.size * n) return;
        const k = Math.floor((addr - start) / it.size), here = start + k * it.size, was = best;
        const mine = { it, at: here, subs: [...(was && was.it === it.up ? was.subs : []), ...(it.times ? [k + 1] : [])] };
        if (it.name !== 'FILLER' || !best) best = mine;
        for (const u of it.under ?? []) { const held = best; best = mine; inside({ ...u, up: it }, here + u.at - it.at); if (best === mine) best = held; else return; }
      };
      for (const r of this.records) { if (r.again) continue; inside(r, r.addr); if (best) return best; }
      return null;
    },
    nameNear(addr) { let hit = null; for (const [at, n] of made.names) { if (at > addr) break; hit = [at, n]; } return hit; },
  };
}

/** What an item's bytes say, as COBOL would read them. */
export function valueOf(it, bytes) {
  const point = v => { const neg = v < 0n, s = (neg ? -v : v).toString().padStart(it.scale + 1, '0'); return (neg ? '-' : '') + (it.scale > 0 ? `${s.slice(0, -it.scale)}.${s.slice(-it.scale)}` : s); };
  if (it.kind === 'binary') {
    let v = 0n;
    for (let i = bytes.length; i--;) v = v << 8n | BigInt(bytes[it.little ? i : bytes.length - 1 - i]);
    if (it.signed && v >> BigInt(bytes.length * 8 - 1)) v -= 1n << BigInt(bytes.length * 8);
    return point(v);
  }
  if (it.kind === 'packed') {
    let s = ''; for (const b of bytes) s += (b >> 4).toString(16) + (b & 15).toString(16);
    if (!/^\d*[a-f]$/.test(s)) return null;
    return point(BigInt(s.slice(0, -1) || 0) * (/[bd]$/.test(s) ? -1n : 1n));
  }
  let s = '';
  if (it.kind === 'digits') {
    // The last digit of a signed number has 40 (hex) added to it when the number is negative.
    const b = [...bytes]; let neg = false;
    if (b.at(-1) >= 0x70 && b.at(-1) <= 0x79) { neg = true; b[b.length - 1] -= 0x40; }
    if (!b.every(c => c >= 48 && c <= 57)) return null;
    return point(BigInt(String.fromCharCode(...b)) * (neg ? -1n : 1n));
  }
  for (const b of bytes) s += b >= 32 && b < 127 ? String.fromCharCode(b) : '·';
  return `"${s}"`;
}
