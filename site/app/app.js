// The page: what was written on the left, the machine it runs on on the right, and time underneath.
import { createEngine, loadSources, createInput, createLoop, createOverlay, createFont, createControls } from '../vendor/cob3d/src/cob3d.js';
import { createMachine, STATEMENT, BREAKPOINT, REGISTERS } from './machine.js';
import { createTools, createProgram, valueOf } from './program.js';
import { createScene } from './scene.js';
import { createEditor } from './editor.js';
import { createMicroscope, explain } from './micro.js';

const el = id => document.getElementById(id), q = new URLSearchParams(location.search), dec = new TextDecoder();
const get = async (name, as = 'text') => { const r = await fetch(new URL('../' + name, import.meta.url)); if (!r.ok) throw new Error(`${name}: ${r.status}`); return r[as](); };
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches, BUDGET = 8;
const COBOL = ['LAYOUT', 'SETTLE', 'RISE', 'BYTE', 'BOARD'], BOOKS = ['PLACES'];
// What each view looks at, from how far at least, and how much of the board has to fit across.
const VIEWS = { all: { lookAt: [2, 6.4, -5], distance: 49, wide: 47, pitch: 20, yaw: 0 }, code: { lookAt: [0, 14, -22], distance: 34, wide: 36, pitch: 4, yaw: 0 }, registers: { lookAt: [0, 4.6, -10], distance: 24, wide: 40, pitch: 8, yaw: 0 }, data: { lookAt: [0, 0, 1], distance: 27, wide: 40, pitch: 42, yaw: 0 }, stack: { lookAt: [27, 7, -6], distance: 22, wide: 9, pitch: 8, yaw: -35 } };
const say = (text, bad = false) => { el('said').textContent = text; el('said').classList.toggle('bad', bad); };
const many = n => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} billion` : n >= 1e6 ? `${(n / 1e6).toFixed(n < 1e7 ? 1 : 0)} million` : Math.round(n).toLocaleString('en'));

async function pack(text) {
  const z = new Response(new Blob([text]).stream().pipeThrough(new CompressionStream('deflate-raw')));
  return btoa(String.fromCharCode(...new Uint8Array(await z.arrayBuffer()))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
async function unpack(s) {
  const b = Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
  return new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream('deflate-raw'))).text();
}

async function start() {
  if (!document.createElement('canvas').getContext('webgl2')) throw new Error('This browser has no WebGL 2, so there is no GPU here for the COBOL to run on.');
  const cob = async (names, end) => Object.fromEntries(await Promise.all(names.map(async n => [n, await get(`cob/${n}.${end}`)])));
  const [sources, programs, books, wasm, cobas, list] = await Promise.all([loadSources(), cob(COBOL, 'cob'), cob(BOOKS, 'cpy'), get('machine.wasm', 'arrayBuffer'), get('cobas', 'arrayBuffer'), get('examples/list.json', 'json'),
    document.fonts.load('700 40px "Martian Mono"', 'A'), document.fonts.load('500 16px "Martian Mono"', 'A')]);
  const canvas = el('view'), engine = await createEngine(canvas, { sources, ground: false, sky: false, film: true });
  const mono = w => createFont({ family: '"Martian Mono", monospace', weight: w }), blocks = createFont({ family: '"Martian Mono", monospace', weight: 700, em: 40, letters: String.fromCharCode(...Array(94).keys().map(i => i + 33)) });
  const scene = createScene(engine, sources, { programs, books }, blocks);
  const ink = createOverlay({ room: 2048, fonts: { BODY: mono(500), BOLD: mono(700) } });
  engine.stage.hold(ink.held()); scene.after = [ink.pass()];
  const input = createInput(canvas), controls = createControls(engine, { near: 4, far: 120 }), L = engine.L;
  const tools = createTools({ wasm: new Uint8Array(wasm), cobas: new Uint8Array(cobas) }), pc = await createMachine(new Uint8Array(wasm));

  const at = { program: null, playing: 0, speed: 1500, owed: 0, hot: -1, chosen: null, stops: new Set(), given: '', closed: false, example: null, building: 0, tab: 'cobol', shown: '', follow: true, asmFrom: '', view: 'all', stepped: null, still: false, glass: false };
  const cobol = createEditor(el('cobol'), { kind: 'cobol', label: 'The COBOL', onChange: dirty, onStop: n => toggle('cobol', n) });
  const asm = createEditor(el('asm'), { kind: 'asm', label: 'The assembly', onChange: dirty, onStop: n => toggle('asm', n) });
  const micro = createMicroscope(el('micro'), {
    close: () => choose(null),
    who(addr) { const n = pc.whoWrote(addr, pc.steps); if (n === null || n < 0) { say('Nothing has written it: it is as the program file has it.'); return; } play(0); go(n); say(`Step ${n.toLocaleString('en')}. The next instruction writes it.`); reveal(); },
    patch(addr, bytes) { pc.patch(addr, bytes); at.program.patched = true; again('The new bytes are in the program. It begins again.'); },
    async line(n, text) {
      const lines = asm.text.split('\n'); lines[n - 1] = '        ' + text.trim();
      const r = await build({ asm: lines.join('\n') }, { keepCobol: true, quiet: true }); if (r) return r;
      const ins = at.program.code.find(c => c.line === n); if (ins?.slot) choose(scene.whatIs(ins.slot));
      return null;
    },
  });

  /* ---- making a program ---- */
  function dirty() { el('build').classList.add('due'); if (at.tab === 'asm') { clearTimeout(at.later); at.later = setTimeout(() => build({ asm: asm.text }, { keepCobol: true, live: true }), 600); } }
  /** From COBOL or from assembly to a program on the board. Says what is wrong, or nothing. */
  async function build({ cobol: text, asm: assembly, items }, { keepCobol = false, quiet = false, live = false, input: given = null, autoplay = !calm } = {}) {
    const mine = ++at.building, t0 = performance.now(); clearTimeout(at.later);
    let made, step = '';
    el('build').disabled = true;
    try {
      if (assembly === undefined) {
        say('cobasm is compiling…');
        const r = await tools.compile(text, s => { if (mine === at.building) say(s); });
        if (mine !== at.building) return null;
        if (r.error) { show('cobol'); cobol.bad = r.line; say(r.line ? `Line ${r.line}: ${r.error}` : r.error, true); return r.error; }
        assembly = r.asm; items = r.items;
      }
      if (!live) say('The COBOL assembler is assembling…');
      made = await tools.assemble(assembly);
      if (mine !== at.building) return null;
      if (made.error) { if (!quiet) { asm.bad = made.line; show('asm'); say(`Line ${made.line}: ${made.error}`, true); } return made.error; }
    } finally { if (mine === at.building) el('build').disabled = false; }
    pc.load(made.elf, given === null ? {} : { input: given }); pc.symbols(made.names);
    const known = items ?? (keepCobol ? at.program?.items : null) ?? [];
    at.program = createProgram({ asm: assembly, items: known, made, code: [pc.code_from, pc.code_to] });
    at.program.short = at.program.code.length < 6000;
    for (const a of at.program.statements.keys()) pc.mark(a, STATEMENT);
    if (!keepCobol) at.asmFrom = assembly;
    if (asm.text !== assembly) asm.text = assembly;
    asm.places = new Set(at.program.code.map(c => c.line)); cobol.places = new Set(at.program.statements.values());
    at.given = given; at.stops = new Set(); at.owed = 0; stopsShown();
    scene.show(at.program, pc, { arrive: !live }); choose(null); at.shown = null;
    el('build').classList.remove('due');
    if (!quiet || !live) say(`${made.elf.length.toLocaleString('en')} bytes of Linux program. The assembler, itself COBOL, took ${many(made.steps)} instructions and ${Math.round(performance.now() - t0)} ms.`);
    at.wait = live ? 0 : 1.5; play(autoplay && !quiet ? 1 : 0);
    return null;
  }
  async function open(name) {
    const e = list.find(e => e.name === name) ?? list[0];
    const mine = at.opening = {}; at.example = e.name; el('example').value = e.name;
    const it = await get(`examples/${e.name}.json`, 'json');
    if (mine !== at.opening) return;                                 // another was chosen while this one was on its way
    cobol.text = it.cobol; at.speed = e.speed; pace(); el('about').textContent = e.about;
    await build(it, { input: it.input ?? null });
    if (at.tab === 'asm' && !e.input) show(at.tab);
  }
  /** The same program from its beginning. */
  function again(why) {
    pc.seek(0); const stops = at.stops; scene.show(at.program, pc, { arrive: false });
    for (const a of at.program.statements.keys()) pc.mark(a, STATEMENT); for (const a of stops) pc.mark(a, BREAKPOINT);
    choose(null); at.shown = null; play(0); if (why) say(why);
  }

  /* ---- time ---- */
  function play(way) {
    if (way > 0 && pc.state === 'ended') { pc.seek(0); calmDown(); }
    if (way < 0 && !pc.steps) way = 0;
    at.playing = way; at.owed = 0;
    el('play').classList.toggle('on', way > 0); el('play').setAttribute('aria-label', way > 0 ? 'Pause' : 'Play'); el('back').classList.toggle('on', way < 0); el('back').setAttribute('aria-label', way < 0 ? 'Pause' : 'Play backwards');
  }
  const calmDown = () => pc.cool();
  /** Go to a step, before or after now, and leave warm only what the last few steps touched. */
  function go(n, few = 1) {
    n = Math.max(0, Math.min(Math.round(n), Number.MAX_SAFE_INTEGER));
    const from = Math.max(0, n - few); pc.seek(from); pc.cool(); if (n > from) pc.run(n - from);
  }
  function one() {
    const here = Number(pc.registers()[16]), i = at.program.index(here), ins = pc.describe(here), before = pc.steps, seen = pc.step();
    if (pc.steps > before && ins) scene.sparks(ins, seen, here);
    return pc.steps > before;
  }
  const act = {
    restart() { play(0); go(0); say('At the first instruction.'); },
    back() { play(at.playing < 0 ? 0 : -1); },
    'back-line'() { play(0); const n = pc.lastMark(pc.steps, STATEMENT); go(n === null || n < 0 ? 0 : n); reveal(); },
    'back-one'() { play(0); if (pc.steps) go(pc.steps - 1); reveal(); },
    play() { play(at.playing > 0 ? 0 : 1); },
    one() { play(0); if (!one()) stopped(); reveal(); },
    line() { play(0); if (!pc.run(5e7, STATEMENT)) stopped(); reveal(); },
    end() { play(0); at.rush = true; },
  };
  function stopped() {
    if (pc.state === 'waiting') { say('It is waiting for you to type something.'); el('type').hidden = false; if (matchMedia('(pointer: fine)').matches && !el('typed').matches(':focus')) el('typed').focus({ preventScroll: true }); }
    else if (pc.state === 'ended') say(`It ended after ${many(pc.steps)} instructions${pc.code ? `, with exit code ${pc.code}` : ''}. Every one of them can be gone back to.`);
    else if (pc.state === 'broken') say(`The processor stopped: ${pc.why}`, true);
  }
  /** As many steps as this frame has time for. */
  function onward(dt) {
    if (at.rush) { const t = performance.now(); while (pc.state === 'ready' && performance.now() - t < 12) if (pc.run(2e5, BREAKPOINT) < 2e5) break; if (pc.state !== 'ready' || onStop()) { at.rush = false; stopped(); } return; }
    if (!at.playing || (at.wait -= dt) > 0) return;
    if (at.playing > 0) {
      at.owed = Math.min(at.owed + dt * at.speed, at.speed);
      if (at.speed <= 24) { while (at.owed >= 1) { at.owed--; if (!one()) { play(0); stopped(); return; } if (onStop()) { play(0); say('Stopped here.'); return; } } return; }
      const t = performance.now(); let left = Math.floor(at.owed); at.owed -= left;
      while (left > 0 && performance.now() - t < BUDGET) {
        const n = Math.min(left, 2e5), did = pc.run(n, BREAKPOINT); left -= did;
        if (did < n) { play(0); if (pc.state === 'ready') say('Stopped here.'); else stopped(); return; }
      }
    } else {
      at.owed += dt * at.speed; const n = Math.floor(at.owed); if (!n) return; at.owed -= n;
      go(pc.steps - n, Math.min(n, 3000)); if (!pc.steps) { play(0); say('Back at the first instruction.'); }
    }
  }
  const onStop = () => at.stops.has(Number(pc.registers()[16]));

  /* ---- stops ---- */
  function toggle(kind, n) {
    if (!at.program) return;
    const where = kind === 'asm' ? [at.program.code.find(c => c.line >= n)?.at].filter(Boolean) : (() => { const later = [...at.program.statements].filter(([, l]) => l >= n), first = Math.min(...later.map(([, l]) => l)); return later.filter(([, l]) => l === first).map(([a]) => a); })();
    const on = where.some(a => at.stops.has(a));
    for (const a of where) { if (on) at.stops.delete(a); else at.stops.add(a); pc.mark(a, BREAKPOINT, !on); }
    stopsShown();
  }
  function stopsShown() { const p = at.program, all = [...at.stops]; asm.stops = new Set(all.map(p.line)); cobol.stops = new Set(all.filter(a => p.statements.has(a)).map(a => p.statements.get(a))); }

  /* ---- the page round the board ---- */
  function show(tab) {
    at.tab = tab;
    for (const t of ['cobol', 'asm', 'out']) { el('tab-' + t).setAttribute('aria-selected', t === tab); el(t === 'out' ? 'terminal' : t).classList.toggle('open', t === tab); }
    if (tab !== 'out') at.write = tab;
    document.body.dataset.tab = tab; cobol.measure(); asm.measure();
  }
  function choose(what) {
    at.chosen = what; micro.look(what, pc, at.program); marked();
    if (what?.kind === 'code') { asm.show(at.program.line(what.at)); asm.lit = new Set([at.program.line(what.at)]); const c = at.program.cobol(what.at); cobol.lit = new Set([c]); if (c) cobol.show(c); } else { asm.lit = new Set(); cobol.lit = new Set(); }
    if (what?.kind === 'data') { const hit = at.program.item(what.at); if (hit?.it.line) { cobol.lit = new Set([hit.it.line]); cobol.show(hit.it.line); } }
  }
  function marked() {
    const all = [], c = at.chosen;
    const add = (what, m) => {
      if (what.kind === 'code') for (let i = 0; i < what.ins.long; i++) all.push([what.ins.slot + i, m]);
      else if (what.kind === 'register') for (let i = 0; i < 8; i++) all.push([what.reg * 8 + i, m]);
      else if (what.kind === 'data') { const hit = at.program.item(what.at); if (hit && hit.it.size <= 256) for (let i = 0; i < hit.it.size; i++) { const s = scene.slotOf(hit.at + i); if (s >= 0) all.push([s, m]); } else all.push([what.slot, m]); }
      else all.push([what.slot, m]);
    };
    const h = at.hot >= 0 ? scene.whatIs(at.hot) : null;
    if (h) add(h, 2); if (c) add(c, 1);
    scene.mark(all);
  }
  const reveal = () => { at.shown = null; };
  const PACE = v => (v >= 100 ? 1e12 : 0.5 * 10 ** (v / 100 * 9)), unpace = s => Math.min(100, Math.log10(s / 0.5) / 9 * 100);
  function pace() { el('speed').value = unpace(at.speed); paceSaid(); }
  function paceSaid() { const s = at.speed; el('pace').textContent = s >= 1e11 ? 'As fast as it goes' : s < 1.5 ? 'A step every second or two' : `${many(+s.toPrecision(2))} steps a second`; el('speed').setAttribute('aria-valuetext', el('pace').textContent); }
  function look(name, now = false) {
    at.view = name; const [w, h] = engine.size, v = VIEWS[name], across = w / h * 0.728;             // of a view of 40 degrees, one unit away
    controls.become('orbit', { lookAt: h < 420 && name === 'all' ? [0, 5.6, -5] : v.lookAt, distance: Math.min(110, Math.max(v.distance, v.wide / across)) }); engine.camera({ yaw: v.yaw, pitch: v.pitch, now });
    for (const b of el('views').querySelectorAll('[data-view]')) b.setAttribute('aria-pressed', b.dataset.view === name);
  }

  /** The words beside the board: written only when they change. */
  function tell(dt) {
    const p = at.program, rip = Number(pc.registers()[16]), steps = pc.steps, state = pc.state;
    el('steps').textContent = steps.toLocaleString('en');
    const known = Math.max(pc.known, steps); if (document.activeElement !== el('time') || !at.dragging) { el('time').max = known; el('time').value = steps; }
    el('time').style.setProperty('--done', known ? steps / known : 0);
    if ((at.sinceTold = (at.sinceTold ?? 1) + dt) < (at.playing && at.speed > 24 ? 0.12 : 0) && at.shown !== null) return;
    at.sinceTold = 0;
    const key = `${rip} ${steps} ${state}`; if (key === at.shown) return; at.shown = key;
    const line = p.line(rip), statement = p.running(pc), ins = state === 'ready' || state === 'waiting' ? pc.describe(rip) : null, c = cobol.text.split('\n')[statement - 1];
    el('now-cobol').textContent = p.items.length && c ? c.slice(0, 72).replace(/^.{6}/, '').trim() : p.nameNear(rip)?.[1] ?? '';
    el('now-asm').textContent = state === 'ended' ? 'It has ended.' : p.words(pc, rip); el('now-why').textContent = at.playing && at.speed > 24 ? '' : ins ? explain(p.words(pc, rip)) : '';
    asm.now = line; cobol.now = p.items.length ? statement : 0;
    const out = pc.terminal(), text = dec.decode(out.length > 20000 ? out.slice(-20000) : out).replace(/[^\n\x20-\x7e\u00a0-\uffff]|\ufffd/g, '·');
    if (el('output').textContent !== text) { el('output').textContent = text; el('screen').scrollTop = 1e9; }
    el('tab-out').classList.toggle('new', state === 'waiting');
    el('type').hidden = state !== 'waiting';
    if (at.tab !== 'out') heats(p);
    micro.draw(pc, p);
  }
  function heats(p) {
    const counts = pc.counts(), byLine = new Map(), asmHeat = new Map(); let top = 1;
    for (const c of p.code) { const n = counts[c.at - p.from]; if (n) { top = Math.max(top, n); if (at.tab === 'asm') asmHeat.set(c.line, n); } }
    const share = n => Math.log1p(n) / Math.log1p(top);
    if (at.tab === 'asm') { for (const [l, n] of asmHeat) asmHeat.set(l, share(n)); asm.heat = asmHeat; }
    else { for (const [a, l] of p.statements) { const n = counts[a - p.from]; if (n) byLine.set(l, Math.max(byLine.get(l) ?? 0, share(n))); } cobol.heat = byLine; }
  }

  /* ---- what is written on the board ---- */
  const INK = '#eef5ea', DIM = '#9fc0ac', GOLD = '#f0b45a', DARK = '#04100bd8';
  function paint(w, h, now) {
    ink.clear(w, h);
    const p = at.program, regs = pc.registers(), taken = [], unit = z => { const a = engine.pin([0, 0, z]), b = engine.pin([1, 0, z]); return Math.hypot(a.x - b.x, a.y - b.y); };
    const free = (x, y, a, b) => { if (x < 2 || y < 2 || x + a > w - 2 || y + b > h - 2 || taken.some(t => x < t[2] && x + a > t[0] && y < t[3] && y + b > t[1])) return false; taken.push([x, y, x + a, y + b]); return true; };
    const small = w < 620;
    // The registers: name, and the number they hold, over their eight bytes.
    const size = Math.max(9, Math.min(15, unit(-10) * 0.62));
    if (unit(-10) > 9) for (let k = 0; k < 16; k++) {
      const s = scene.spot(k * 8 + 7), e = scene.spot(k * 8), a = engine.pin([s[0] - 0.46, s[1] + 0.52, s[2]]), b = engine.pin([e[0] + 0.46, e[1] + 0.52, e[2]]);
      if (!a.ahead || !b.ahead || a.x > b.x) continue;
      ink.text(REGISTERS[k], a.x, a.y - 2, GOLD, { size, font: 'BOLD' });
      const v = BigInt.asIntN(64, regs[k]).toString(), room = b.x - a.x - ink.measure(REGISTERS[k], { size, font: 'BOLD' }) - 8;
      if (ink.measure(v, { size }) < room) ink.text(v, b.x, b.y - 2, INK, { size, align: 'right' });
    }
    // Each part of the data has its name at its nearest edge.
    for (const d of [...scene.slots.D].sort((a, b) => b.cells - a.cells)) {
      const a = engine.pin([d.x, 0, d.z + d.h + 0.12]), b = engine.pin([d.x + d.w, 0, d.z + d.h + 0.12]); if (!a.ahead) continue;
      const s = Math.max(9, Math.min(13, 11)), wide = ink.measure(d.name, { size: s }), x = a.x; if (b.x - a.x < 14 && d.cells < 4) { /* still worth a name */ }
      if (free(x, a.y + 1, wide + 6, s + 4)) ink.text(d.name, x, a.y + s + 1, d.record ? INK : DIM, { size: s });
    }
    const top = engine.pin([27, 0.5 + 19.8 * 0.72, -6]); if (top.inside) ink.text('stack', top.x, top.y - 6, GOLD, { size, font: 'BOLD', align: 'center' });
    // rsp: where the top of the stack is.
    const sp = scene.slotOf(Number(regs[4])); if (sp >= 0) { const s = scene.spot(sp + 7), a = engine.pin([s[0] - 0.36, s[1], s[2] - 0.26]); if (a.inside) ink.line(a.x - 14, a.y, a.x - 3, a.y, GOLD, 2).line(a.x - 8, a.y - 4, a.x - 3, a.y, GOLD, 2).line(a.x - 8, a.y + 4, a.x - 3, a.y, GOLD, 2); }
    // What the pointer is on.
    const what = at.hot >= 0 ? scene.whatIs(at.hot) : null;
    if (what && now.inside && !small) {
      let a = '', b = '';
      if (what.kind === 'code') { a = p.words(pc, what.ins.at); b = `COBOL line ${p.cobol(what.at) || '(cobasm’s own)'}`; if (!p.cobol(what.at)) b = `part of ${p.nameNear(what.at)?.[1] ?? 'the program'}`; }
      else if (what.kind === 'register') { a = REGISTERS[what.reg]; b = BigInt.asIntN(64, regs[what.reg]).toString(); }
      else if (what.kind === 'data') { const hit = p.item(what.at), m = pc.memory(0); if (hit) { const raw = m.bytes.slice(hit.at - m.low, hit.at - m.low + hit.it.size); a = hit.it.name + (hit.subs.length ? `(${hit.subs.join(', ')})` : ''); b = String(valueOf(hit.it, raw) ?? 'not a number').slice(0, 40); } else { a = what.district.name; b = `byte ${what.at - what.district.at + 1}`; } }
      else { a = 'stack'; b = what.at.toString(16).toUpperCase(); }
      const s = 13, wide = Math.max(ink.measure(a, { size: s, font: 'BOLD' }), ink.measure(b, { size: s })) + 20, x = Math.min(now.x + 16, w - wide - 6), y = Math.min(now.y + 16, h - 50);
      ink.box(x, y, wide, 44, DARK, { round: 5 }).box(x, y, wide, 44, '#f0b45a88', { round: 5, line: 1 }).text(a, x + 10, y + 18, INK, { size: s, font: 'BOLD' }).text(b, x + 10, y + 35, DIM, { size: s });
    }
  }

  function draw({ seconds, step }) {
    const now = input.poll(), [w, h] = engine.size; if (!at.program) return;
    onward(step);
    if (at.playing || at.rush) { if (scene.follow(Number(pc.registers()[16]))) at.hot = -1; } scene.followStack();
    const fast = at.speed > 24 && (at.playing || at.rush);
    const seen = at.chosen?.kind === 'code' ? at.chosen.at : fast ? null : Number(pc.registers()[16]);
    if (!at.glass) scene.see(0); else if (seen !== null) scene.see(at.program.cobol(seen) || scene.glass);
    scene.look(step, { fade: fast ? 5 : 2.2, most: fast && at.speed > 1e5 || at.rush ? 0.45 : 1, now: pc.state !== 'ended' });
    controls.step(now, step);
    engine.begin(seconds);
    const hot = now.inside && !now.dragging || now.clicked ? scene.pick(now.x, now.y) : -1;
    if (hot !== at.hot) { at.hot = hot; marked(); canvas.style.cursor = hot >= 0 ? 'pointer' : ''; }
    if (now.clicked) choose(scene.whatIs(hot));
    paint(w, h, now); tell(step);
    engine.end({ ...scene.frame(step), ...ink.values() });
  }

  /* ---- listening to the page ---- */
  for (const e of list) el('example').append(new Option(e.title, e.name));
  el('example').addEventListener('change', e => { history.replaceState(null, '', location.pathname); open(e.target.value).catch(wrong); });
  el('build').addEventListener('click', () => { at.example = null; build(at.write === 'asm' ? { asm: asm.text } : { cobol: cobol.text }, { keepCobol: at.write === 'asm' }).catch(wrong); });
  for (const t of ['cobol', 'asm', 'out']) el('tab-' + t).addEventListener('click', () => { show(t); at.shown = null; });
  el('glass').addEventListener('click', () => { at.glass = !at.glass; el('glass').setAttribute('aria-pressed', at.glass); say(at.glass ? 'The code is glass, but for what this COBOL line became.' : 'All the code can be seen.'); });
  for (const b of document.querySelectorAll('[data-act]')) b.addEventListener('click', () => { if (at.program) act[b.dataset.act](); });
  el('views').addEventListener('click', e => { const v = e.target.closest('button')?.dataset.view; if (v) look(v); });
  el('speed').addEventListener('input', e => { at.speed = PACE(+e.target.value); paceSaid(); });
  el('time').addEventListener('pointerdown', () => { at.dragging = true; play(0); }); addEventListener('pointerup', () => { at.dragging = false; });
  el('time').addEventListener('input', e => { if (!at.program) return; play(0); go(+e.target.value, 400); });
  el('type').addEventListener('submit', e => { e.preventDefault(); pc.input(el('typed').value + '\n'); el('typed').value = ''; at.shown = null; say('It has what you typed.'); play(1); at.wait = 0; });
  el('no-more').addEventListener('click', () => { pc.input('', true); play(1); at.wait = 0; });
  el('download').addEventListener('click', () => { const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([pc.file()], { type: 'application/octet-stream' })), download: (at.example ?? 'program') }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1e4); say('A Linux program. Say chmod +x to it, and run it.'); });
  el('share').addEventListener('click', async () => { const mine = at.write === 'asm' ? 'asm' : 'cobol', url = `${location.origin}${location.pathname}#${mine}=${await pack(mine === 'asm' ? asm.text : cobol.text)}`; history.replaceState(null, '', url); try { await navigator.clipboard.writeText(url); say('A link to this program is on the clipboard.'); } catch { say('A link to this program is in the address bar.'); } });
  addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); el('build').click(); return; }
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) && e.target.type !== 'range' || e.ctrlKey || e.metaKey || e.altKey || !at.program) return;
    const key = { ' ': 'play', '.': 'one', ',': 'back-one', '>': 'line', '<': 'back-line', Home: 'restart', End: 'end' }[e.key];
    if (key && !(e.key === ' ' && e.target.tagName === 'BUTTON') && !(e.target.type === 'range' && /Home|End/.test(e.key))) { e.preventDefault(); act[key](); } else if (e.key === 'Escape') choose(null);
  });
  let was = 0; new ResizeObserver(() => { const [w, h] = engine.size, r = w / h; if (Math.abs(r - was) > 0.15) { was = r; look(at.view); } }).observe(canvas);
  const wrong = e => { console.error(e); say(e.message, true); };

  show(innerWidth < 900 ? 'cobol' : 'cobol'); engine.camera({ fov: 40, near: 0.5, far: 220, drift: 0, ease: 4, now: true }); look('all', true);
  const m = /^#(cobol|asm)=(.+)$/.exec(location.hash);
  if (m) {
    const text = await unpack(m[2]); at.speed = 1500; pace(); el('example').selectedIndex = -1;
    if (m[1] === 'asm') { cobol.text = ''; show('asm'); asm.text = text; await build({ asm: text }); } else { cobol.text = text; await build({ cobol: text }); }
    if (!at.program) await build({ asm: '.text\n.globl _start\n_start: movl $60, %eax\n xorl %edi, %edi\n syscall\n' }, { quiet: true, keepCobol: true });
  } else await open(q.get('example') ?? 'sort');
  if (calm) say('Press play, or step through it.');
  document.body.classList.add('ready');
  window.board = { at, pc, scene, engine, act, build, open, go, choose, look, play, show, asm, cobol, tools, draw, micro, ink };
  if (q.has('still')) { at.still = true; return; }
  window.board.loop = createLoop(draw); window.board.loop.start();
}
start().catch(e => { console.error(e); say(e.message, true); window.boardError = e.message; });
