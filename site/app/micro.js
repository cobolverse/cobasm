// The microscope: one byte, or one instruction, taken to pieces. What the bits mean is worked out from the machine's own
// reading of them (describe), so what it says is what will run.
import { REGISTERS } from './machine.js';
import { valueOf } from './program.js';

const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
export const PARTS = ['prefix', 'REX', 'opcode', 'ModRM', 'SIB', 'offset', 'number'];
const hex = (v, n = 2) => v.toString(16).toUpperCase().padStart(n, '0'), bin = (v, n) => v.toString(2).padStart(n, '0');
const CONDITIONS = { e: 'it was equal', z: 'it was zero', ne: 'it was not equal', nz: 'it was not zero', l: 'it was less', le: 'it was less or equal', g: 'it was greater', ge: 'it was greater or equal', b: 'it was below', c: 'there was a carry', ae: 'it was not below', nc: 'there was no carry', be: 'it was not above', a: 'it was above', s: 'it was negative', ns: 'it was not negative', o: 'it overflowed', no: 'it did not overflow', p: 'the parity was even', np: 'the parity was odd' };

function place(o) {
  if (!o) return 'it';
  if (o[0] === '$') return o.slice(1);
  if (/^%/.test(o)) return o.slice(1);
  const m = /^\*?([^()]*)\(([^)]*)\)$/.exec(o);
  if (!m) return o.replace(/^\*/, '');
  const [, off, inside] = m, [base, index, scale] = inside.split(',').map(s => s?.trim().replace('%', ''));
  if (base === 'rip') return `memory at ${off}`;
  let s = base || '';
  if (index) s += `${s ? ' + ' : ''}${index}${scale && scale !== '1' ? ` × ${scale}` : ''}`;
  if (off) s += off[0] === '-' && /^-\d+$/.test(off) ? ` − ${off.slice(1)}` : `${s ? ' + ' : ''}${off}`;
  return `memory at ${s}`;
}
/** An instruction in words. */
export function explain(words) {
  const m = /^(?:(rep\w*)\s+)?(\S+)\s*(.*)$/.exec(words); if (!m) return '';
  const [, rep, op, rest] = m, args = rest.split(/,(?![^(]*\))/).map(s => s.trim()).filter(Boolean), [a, b, c] = args.map(place), to = b ?? a;
  const is = r => r.test(op), when = k => CONDITIONS[k] ?? 'the flags say so';
  if (is(/^movs[bwlq]$/) && !args.length || is(/^movs/) && rep) return `${rep ? 'Copy rcx pieces' : 'Copy one piece'} from where rsi points to where rdi points.`;
  if (is(/^stos/)) return `Fill memory from rdi on with rax, ${rep ? 'rcx times' : 'once'}.`;
  if (is(/^cmps/)) return 'Compare memory at rsi with memory at rdi, piece by piece.';
  if (is(/^scas/)) return 'Look through memory from rdi for what is in rax.';
  if (is(/^movz/)) return `Copy ${a} into ${b}, and fill the rest with zeros.`;
  if (is(/^movs[bwl][wlq]/) || is(/^movslq/)) return `Copy ${a} into ${b}, keeping its sign.`;
  if (is(/^mov/)) return `Copy ${a} into ${b}.`;
  if (is(/^lea/)) return `Work out the address of ${a?.replace('memory at ', '')} and put it in ${b}. Nothing is read.`;
  if (is(/^add/)) return `Add ${a} to ${b}.`;
  if (is(/^adc/)) return `Add ${a} to ${b}, with the carry.`;
  if (is(/^sub/)) return a === b ? `Make ${b} zero.` : `Take ${a} away from ${b}.`;
  if (is(/^sbb/)) return `Take ${a} away from ${b}, with the borrow.`;
  if (is(/^cmp/)) return `Compare ${b} with ${a}. Only the flags change.`;
  if (is(/^test/)) return a === b ? `Is ${a} zero, or negative? Only the flags change.` : `Do ${a} and ${b} have a bit in common? Only the flags change.`;
  if (is(/^xor/)) return a === b ? `Make ${b} zero.` : `Flip the bits of ${b} that are 1 in ${a}.`;
  if (is(/^and/)) return `Keep only the bits of ${b} that are 1 in ${a} too.`;
  if (is(/^or/)) return `Set the bits of ${b} that are 1 in ${a}.`;
  if (is(/^not/)) return `Flip every bit of ${a}.`;
  if (is(/^neg/)) return `Change the sign of ${a}.`;
  if (is(/^inc/)) return `Add 1 to ${a}.`;
  if (is(/^dec/)) return `Take 1 away from ${a}.`;
  if (is(/^imul/)) return args.length === 3 ? `Multiply ${b} by ${a} and put it in ${c}.` : args.length === 2 ? `Multiply ${b} by ${a}.` : `Multiply rax by ${a}, with rdx for what doesn't fit.`;
  if (is(/^mul/)) return `Multiply rax by ${a}, with rdx for what doesn't fit.`;
  if (is(/^i?div/)) return `Divide rdx and rax, as one long number, by ${a}. The answer goes to rax, and what is left over to rdx.`;
  if (is(/^(sh|sa)l/)) return `Shift ${to} left by ${b ? a : 1}: times ${/^\d+$/.test(a) && b ? 2n ** BigInt(a) : 'a power of two'}.`;
  if (is(/^(shr|sar)/)) return `Shift ${to} right by ${b ? a : 1}: divided by ${/^\d+$/.test(a) && b ? 2n ** BigInt(a) : 'a power of two'}.`;
  if (is(/^ro[lr]/)) return `Turn the bits of ${to} round by ${b ? a : 1}.`;
  if (is(/^push/)) return `Put ${a} on top of the stack.`;
  if (is(/^pop/) && !is(/^popcnt/)) return `Take the top of the stack into ${a}.`;
  if (is(/^popcnt/)) return `Count the 1 bits of ${a} into ${b}.`;
  if (is(/^call/)) return `Go to ${a}, and leave the way back on the stack.`;
  if (is(/^ret/)) return 'Go back to where the stack says the call came from.';
  if (is(/^jmp/)) return `Go to ${a}.`;
  if (is(/^j/)) return `Go to ${a} if ${when(op.slice(1))}.`;
  if (is(/^set/)) return `Make ${a} 1 if ${when(op.slice(3))}, and 0 if not.`;
  if (is(/^cmov/)) return `Copy ${a} into ${b} if ${when(op.slice(4).replace(/[qlw]$/, m2 => (CONDITIONS[op.slice(4)] ? m2 : '')))}.`;
  if (is(/^bswap/)) return `Turn the bytes of ${a} end to end: this is how a big-endian COMP is read.`;
  if (is(/^xchg/)) return `Swap ${a} and ${b}.`;
  if (is(/^syscall/)) return 'Ask Linux for something: rax says what.';
  if (is(/^(cqto|cltd|cqo|cdq)/)) return 'Fill rdx with the sign of rax, to get ready to divide.';
  if (is(/^(cltq|cdqe|cwtl)/)) return 'Make rax longer, keeping its sign.';
  if (is(/^(bsf|tzcnt)/)) return `Find the lowest 1 bit of ${a}, and put its number in ${b}.`;
  if (is(/^(bsr|lzcnt)/)) return `Find the highest 1 bit of ${a}, and put its number in ${b}.`;
  if (is(/^pcmpeq/)) return `Compare ${a} and ${b}, sixteen bytes at once.`;
  if (is(/^pmovmskb/)) return `Gather the top bit of each byte of ${a} into ${b}.`;
  if (is(/^p(xor|or|and|add|sub|min|max|shuf|unpck|sadbw|s[rl]l)/)) return `Work on sixteen bytes at once: ${a} with ${b ?? 'itself'}.`;
  if (is(/^nop/)) return 'Do nothing.';
  if (is(/^cld/)) return 'Copies go upwards from here on.';
  if (is(/^(\(bad\)|\.byte|ud2)/)) return 'This is not an instruction. The processor would stop here.';
  return '';
}

/** Which part of the instruction byte `n` is. */
export function partOf(parts, n) { let k = 0; for (let p = 0; p < parts.length; p++) { if (n < k + parts[p]) return p; k += parts[p]; } return -1; }

/** The fields inside a REX, ModRM or SIB byte: [[bits, name, meaning], ...]. */
function fields(part, v, rex) {
  const R = rex >> 2 & 1, X = rex >> 1 & 1, B = rex & 1;
  if (part === 1) return [['0100', '', ''], [bin(v >> 3 & 1, 1), 'W', v & 8 ? 'eight bytes at a time' : 'not eight bytes'], [bin(v >> 2 & 1, 1), 'R', v & 4 ? 'reg is one of r8 to r15' : ''], [bin(v >> 1 & 1, 1), 'X', v & 2 ? 'index is one of r8 to r15' : ''], [bin(v & 1, 1), 'B', v & 1 ? 'rm or base is one of r8 to r15' : '']];
  if (part === 3) { const mod = v >> 6, reg = v >> 3 & 7, rm = v & 7; return [[bin(mod, 2), 'mod', mod === 3 ? 'a register' : mod === 0 ? (rm === 5 ? 'memory, from rip' : 'memory') : mod === 1 ? 'memory, and a short offset' : 'memory, and a long offset'], [bin(reg, 3), 'reg', `${REGISTERS[reg + R * 8]}, or part of the opcode`], [bin(rm, 3), 'rm', mod !== 3 && rm === 4 ? 'a SIB byte follows' : mod === 0 && rm === 5 ? 'an address' : REGISTERS[rm + B * 8]]]; }
  if (part === 4) { const i = (v >> 3 & 7) + X * 8; return [[bin(v >> 6, 2), 'scale', `times ${1 << (v >> 6)}`], [bin(v >> 3 & 7, 3), 'index', i === 4 ? 'none' : REGISTERS[i]], [bin(v & 7, 3), 'base', REGISTERS[(v & 7) + B * 8]]]; }
  return null;
}

/** The card in `host`. `act` is what the page does for it: { patch(at, bytes), who(at), seek(step), line(n, text), preview(line, text), close() }. */
export function createMicroscope(host, act) {
  let on = null, bytes = [], was = [], drawn = '';
  const same = () => bytes.every((b, i) => b === was[i]) && bytes.length === was.length;

  function code(pc, program) {
    const said = pc.describe(new Uint8Array(bytes)) ?? { words: '(bad)', long: 1, parts: [0, 0, 1, 0, 0, 0, 0] };
    const words = same() ? program.words(pc, on.ins.at) : said.words;
    let rex = 0; bytes.forEach((b, i) => { if (partOf(said.parts, i) === 1) rex = b; });
    const tiles = bytes.map((b, i) => {
      const p = i < said.long ? partOf(said.parts, i) : -1;
      const bits = [7, 6, 5, 4, 3, 2, 1, 0].map(k => `<button class="bit${b >> k & 1 ? ' one' : ''}${(b ^ was[i]) >> k & 1 ? ' new' : ''}" data-byte="${i}" data-bit="${k}" aria-label="Bit ${k} of byte ${i + 1}, ${b >> k & 1}">${b >> k & 1}</button>`).join('');
      return `<div class="tile p${p}${i === on.byte ? ' this' : ''}"><strong>${hex(b)}</strong><span>${p < 0 ? 'left over' : PARTS[p]}</span><div class="bits">${bits}</div></div>`;
    }).join('');
    const at = on.byte < said.long ? on.byte : 0, part = partOf(said.parts, at);
    let look = bytes.findIndex((_, i) => partOf(said.parts, i) === 3); if (fields(part, bytes[at], rex)) look = at;
    const inside = look >= 0 ? fields(partOf(said.parts, look), bytes[look], rex) : null;
    const line = program.line(on.ins.at), src = program.text[line - 1]?.trim() ?? '', cobol = program.cobol(on.ins.at);
    const ran = pc.counts()[on.ins.at - program.from];
    return `<header><h2>${esc(words)}</h2><button data-do="close" class="x" aria-label="Close">×</button></header>
      <p>${esc(explain(words))}</p>
      <div class="tiles">${tiles}</div>
      ${inside ? `<table><caption>${PARTS[partOf(said.parts, look)]} ${hex(bytes[look])}</caption>${inside.filter(f => f[1]).map(([b, n, m]) => `<tr><td><code>${b}</code></td><td>${n}</td><td>${esc(m)}</td></tr>`).join('')}</table>` : ''}
      ${same() ? `<p class="note">Flip a bit to see what it would become.${cobol ? ` It is part of COBOL line ${cobol}.` : ''} It has run ${ran.toLocaleString('en')} ${ran === 1 ? 'time' : 'times'}.</p>`
      : `<p class="row"><button data-do="patch" class="main">Put it in the program</button><button data-do="undo">Undo</button></p>`}
      <form data-line="${line}"><label for="ins">Or write another instruction here</label><div class="row"><input id="ins" value="${esc(src)}" spellcheck="false" autocapitalize="off" autocomplete="off"><button>Assemble</button></div><output></output></form>`;
  }
  function data(pc, program, mem) {
    const hit = program.item(on.at), o = on.at - mem.low, b = mem.bytes[o] ?? 0;
    let title, rows = [];
    if (hit) {
      const { it, at, subs } = hit, raw = mem.bytes.slice(at - mem.low, at - mem.low + it.size), v = valueOf(it, raw);
      const kinds = { group: 'a group', text: 'text', edited: 'an edited number', digits: 'digits, one to a byte', packed: 'packed decimal, two digits to a byte', binary: it.little ? 'binary, lowest byte first' : 'binary, highest byte first' };
      title = it.name + (subs.length ? `(${subs.join(', ')})` : '');
      rows = [['Value', v === null ? 'not a number yet' : v.length > 60 ? v.slice(0, 57) + '…' : v], ['Kept as', `${kinds[it.kind]}, ${it.size} ${it.size === 1 ? 'byte' : 'bytes'}`], ['Bytes', [...raw.slice(0, 16)].map(x => hex(x)).join(' ') + (raw.length > 16 ? ' …' : '')]];
      if (it.line) rows.push(['Declared', `line ${it.line}`]);
    } else { const n = program.nameNear(on.at); title = n ? n[1] + (on.at > n[0] ? ` + ${on.at - n[0]}` : '') : 'A byte'; }
    rows.push(['This byte', `${hex(b)} is ${b}${b > 32 && b < 127 ? `, or ${String.fromCharCode(b)}` : ''}`], ['Address', hex(on.at, 6)]);
    return `<header><h2>${esc(title)}</h2><button data-do="close" class="x" aria-label="Close">×</button></header>
      <table>${rows.map(([a, c]) => `<tr><th>${a}</th><td>${esc(c)}</td></tr>`).join('')}</table>
      <p class="row"><button data-do="who" class="main">Who wrote this?</button></p><p class="note">Goes back in time to the instruction that put it there.</p>`;
  }
  function register(pc) {
    const v = pc.registers()[on.reg], neg = BigInt.asIntN(64, v), name = REGISTERS[on.reg];
    const uses = { rsp: 'It points at the top of the stack.', rcx: 'Repeated copies count down in it.', rsi: 'Copies read from where it points.', rdi: 'Copies write to where it points.', rax: 'Answers come back in it, and it tells Linux what is wanted.', rdx: 'Division leaves its remainder in it.' };
    const text = [...Array(8)].map((_, i) => Number(v >> BigInt(i * 8) & 255n));
    return `<header><h2>${name}</h2><button data-do="close" class="x" aria-label="Close">×</button></header><p>One of the sixteen registers: eight bytes inside the processor. ${uses[name] ?? ''}</p>
      <table><tr><th>Number</th><td>${neg.toLocaleString('en')}</td></tr><tr><th>Hex</th><td>${v.toString(16).toUpperCase().padStart(16, '0').replace(/(..)(?!$)/g, '$1 ')}</td></tr><tr><th>As text</th><td>${esc(text.map(b => (b > 31 && b < 127 ? String.fromCharCode(b) : '·')).join(''))}</td></tr></table>`;
  }

  let pcNow = null, programNow = null;
  function draw(pc = pcNow, program = programNow) {
    pcNow = pc; programNow = program;
    if (!on || !pc) { if (!host.hidden) host.hidden = true; drawn = ''; return; }
    if (host.contains(document.activeElement) && document.activeElement.id === 'ins') return;
    const html = on.kind === 'code' ? code(pc, program) : on.kind === 'register' ? register(pc) : data(pc, program, pc.memory(on.kind === 'stack' ? 1 : 0));
    if (html !== drawn) {
      const f = document.activeElement, back = host.contains(f) && f.dataset.bit ? `[data-byte="${f.dataset.byte}"][data-bit="${f.dataset.bit}"]` : null;
      host.innerHTML = drawn = html; if (back) host.querySelector(back)?.focus();
    }
    host.hidden = false;
  }
  host.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.bit) { bytes[+b.dataset.byte] ^= 1 << +b.dataset.bit; on.byte = +b.dataset.byte; draw(); }
    else if (b.dataset.do === 'close') act.close();
    else if (b.dataset.do === 'undo') { bytes = [...was]; draw(); }
    else if (b.dataset.do === 'patch') act.patch(on.ins.at, bytes);
    else if (b.dataset.do === 'who') act.who(on.at);
  });
  host.addEventListener('submit', async e => {
    e.preventDefault(); const f = e.target, out = f.querySelector('output');
    out.textContent = 'Assembling the whole program…';
    const wrong = await act.line(+f.dataset.line, f.querySelector('input').value);
    if (wrong) out.textContent = wrong;
  });
  return {
    get on() { return on; },
    /** Look at something scene.whatIs() found, or at nothing. */
    look(what, pc = pcNow, program = programNow) {
      on = what && { ...what, byte: what.kind === 'code' ? what.at - what.ins.at : 0 };
      if (on?.kind === 'code') { const m = pc.memory(0); was = [...m.bytes.slice(on.ins.at - m.low, on.ins.at - m.low + on.ins.long)]; bytes = [...was]; }
      if (document.activeElement?.id === 'ins') document.activeElement.blur();
      drawn = ''; draw(pc, program);
    },
    draw,
  };
}
