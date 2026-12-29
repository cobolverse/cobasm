// The x86-64 machine (../machine, Rust, as WebAssembly), as JavaScript sees it. Each createMachine() is a computer of its own.
//
//   const pc = await createMachine(fetch('machine.wasm'));
//   pc.load(elf, { args: ['prog'], files: { 'DATA.txt': bytes } });
//   pc.run(1e6); pc.terminal(); pc.seek(1000); pc.step();
const enc = new TextEncoder(), dec = new TextDecoder();
export const STATES = ['ready', 'waiting', 'ended', 'broken'], STATEMENT = 1, BREAKPOINT = 2;
export const REGISTERS = ['rax', 'rcx', 'rdx', 'rbx', 'rsp', 'rbp', 'rsi', 'rdi', 'r8', 'r9', 'r10', 'r11', 'r12', 'r13', 'r14', 'r15'];
let module = null;

/** `wasm` is a Response, a promise of one, or bytes. It is compiled once, however many machines there are. */
export async function createMachine(wasm) {
  module ??= (async () => { const w = await wasm; return WebAssembly.compile(w instanceof Uint8Array || w instanceof ArrayBuffer ? w : await w.arrayBuffer()); })();
  const { exports: x } = await WebAssembly.instantiate(await module, {});
  // Memory can move whenever the machine asks for more, so a view of it lasts until the next call.
  const bytes = (at, n) => new Uint8Array(x.memory.buffer, at, n);
  const put = data => { const b = typeof data === 'string' ? enc.encode(data) : data; bytes(x.room(b.length), b.length).set(b); return b.length; };
  const text = () => dec.decode(bytes(x.text(), x.text_len()));
  function parse(t) {
    if (!t) return null;
    const [words, rest] = t.split('\n'), f = rest.split(' ');
    return { words, long: +f[0], parts: f.slice(1, 8).map(Number), reads: +f[8], writes: +f[9], op: f[10], at: +f[11] };
  }
  const pc = {
    /** Put a program in. Its `files` are in the directory it runs in, and its clock starts at `clock`, in seconds since 1970. Throws if it is not a program for this machine. */
    load(elf, { args = ['prog'], files = {}, input = null, clock = Date.now() / 1000 } = {}) {
      x.clear();
      for (const a of args) { put(a); x.add_arg(); }
      for (const [name, data] of Object.entries(files)) {
        const n = enc.encode(name), d = typeof data === 'string' ? enc.encode(data) : data, all = new Uint8Array(n.length + d.length);
        all.set(n); all.set(d, n.length); put(all); x.add_file(n.length);
      }
      put(elf);
      if (!x.load(clock)) throw new Error(text());
      if (input !== null) pc.input(input, true);
    },
    /** Names for addresses, lowest first: [[address, name], ...]. describe() uses them. */
    symbols(list) { for (const [at, name] of list) { put(name); x.symbol(at); } },
    mark(at, bits, on = true) { x.mark(at, bits, on); },
    /** Type something. With `close`, there is no more after it. */
    input(words, close = false) { put(words); x.input(close); },
    /** Run at most `most` steps, or to a mark of `stop`. Says how many it ran. */
    run: (most, stop = 0) => x.run(most, stop),
    /** One step, and what it touched: [{ at, long, write }]. */
    step() {
      const n = x.step(), v = new DataView(x.memory.buffer, n ? x.seen() : 0, n * 16);
      return Array.from({ length: n }, (_, i) => ({ at: Number(v.getBigUint64(i * 16, true)), long: v.getUint32(i * 16 + 8, true), write: v.getUint32(i * 16 + 12, true) === 1 }));
    },
    seek(step) { x.seek(step); },
    lastMark: (before, stop) => x.last_mark(before, stop),
    whoWrote: (at, before) => x.who_wrote(at, before),
    patch(at, data) { put(data); return x.patch(at); },
    file: () => bytes(x.file(), x.file_len()).slice(),
    get steps() { return x.steps(); },
    /** The furthest step there has been: a seek can go anywhere up to it. */
    get known() { return x.known(); },
    get state() { return STATES[x.state()]; },
    get why() { x.state(); return text(); },
    get code() { return x.exit_code(); },
    /** The sixteen registers, then %rip, the flags, and two for each %xmm: a view, until the next call. */
    registers: () => new BigUint64Array(x.memory.buffer, x.registers(), 50),
    /** All it has written so far, as its own copy: a program's output may be bytes, not text. */
    output: () => bytes(x.terminal(), x.terminal_len()).slice(),
    /** A file as the program left it, or null. */
    made(name) { put(name); const n = x.made(); return n < 0 ? null : bytes(x.room_at(), n).slice(); },
    terminal: () => bytes(x.terminal(), x.terminal_len()),
    /** Part `k` of memory (0 the program, 1 the stack, 2 the heap): { low, bytes, wrote, read }, views until the next call. */
    memory(k) { const n = x.memory_len(k); return { low: x.memory_low(k), bytes: bytes(x.memory_(k, 0), n), wrote: bytes(x.memory_(k, 1), n), read: bytes(x.memory_(k, 2), n) }; },
    /** Forget which bytes were just written and read. */
    cool() { x.cool(); },
    counts() { const n = x.code_to() - x.code_from(); return new Uint32Array(x.memory.buffer, x.counts(), n); },
    get code_from() { return x.code_from(); }, get code_to() { return x.code_to(); },
    /** The instruction at an address, or in some bytes: { words, long, parts, reads, writes, op, at }. */
    describe(what) { if (typeof what === 'number') x.describe(what); else { put(what); x.describe(-1); } return parse(text()); },
  };
  return pc;
}
