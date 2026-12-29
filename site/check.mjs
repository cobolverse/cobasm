// Visit the built site as someone would, on a desk and on a phone:
//
//     node site/check.mjs _site          SHOTS=dir for pictures, OFFLINE=1 where the compiler can't be fetched,
//                                        PYODIDE=dir with Pyodide's npm package instead of its CDN,
//                                        ONLY=desk,phone for some of the visits,
//                                        ANGLE=d3d11 and MUST_BE=text for a certain graphics driver
import { createServer } from 'node:http';
import { readFile, mkdir } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { extname, join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';

const root = process.argv[2] ?? '_site', shots = process.env.SHOTS, offline = !!process.env.OFFLINE;
const need = createRequire(join(process.cwd(), 'x.js'));
const { chromium } = ['playwright-core', 'playwright', '/opt/node22/lib/node_modules/playwright'].reduce((got, n) => { if (got) return got; try { return need(n); } catch { return null; } }, null) ?? {};
if (!chromium) { console.error('npm install --no-save playwright-core'); process.exit(1); }
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.wasm': 'application/wasm', '.woff2': 'font/woff2' };
const server = createServer(async (q, r) => {
  try { const f = join(root, decodeURIComponent(q.url.split(/[?#]/)[0]).replace(/\/$/, '/index.html')); r.writeHead(200, { 'content-type': TYPES[extname(f)] ?? 'application/octet-stream' }).end(await readFile(f)); } catch { r.writeHead(404).end(); }
}).listen(0, '127.0.0.1');
await new Promise(r => server.once('listening', r));
const home = `http://127.0.0.1:${server.address().port}/`;
if (shots) await mkdir(shots, { recursive: true });

const angle = process.env.ANGLE ?? 'swiftshader', own = [process.env.CHROME, '/usr/bin/google-chrome', 'C:/Program Files/Google/Chrome/Application/chrome.exe'].find(p => p && existsSync(p));
const browser = await chromium.launch({ ...(own ? { executablePath: own } : {}), args: [`--use-angle=${angle}`, '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
// A driver in software on a busy machine takes seconds for what a graphics card does in none.
const PATIENCE = 120_000;
let failed = 0;
const check = (what, ok, more = '') => { if (!ok) failed++; console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}${ok || more === '' ? '' : `: ${typeof more === 'string' ? more : JSON.stringify(more)}`}`); };

async function visit(name, path, options, steps) {
  if (process.env.ONLY && !process.env.ONLY.split(',').includes(name)) return;
  const context = await browser.newContext(options), page = await context.newPage(), wrong = [];
  page.setDefaultTimeout(PATIENCE);
  page.on('pageerror', e => wrong.push(e.message)); page.on('console', m => { if (m.type() === 'error') wrong.push(m.text()); });
  if (process.env.PYODIDE) await context.route('https://cdn.jsdelivr.net/pyodide/**', async r => r.fulfill({ body: await readFile(join(process.env.PYODIDE, r.request().url().split('/').pop())), headers: { 'access-control-allow-origin': '*', 'content-type': TYPES[extname(r.request().url())] ?? 'application/octet-stream' } }));
  await page.goto(home + path);
  const until = (f, arg) => page.waitForFunction(f, arg, { timeout: PATIENCE });
  // A picture can't be taken while the board is drawn over and over on a slow driver, so it rests meanwhile.
  const picture = async n => { if (!shots) return; await page.evaluate(() => window.board?.loop.stop()); await page.screenshot({ path: join(shots, `${name}-${n}.png`), timeout: 120_000 }); await page.evaluate(() => window.board?.loop.start()); };
  const fits = async () => check(`${name}: nothing is wider than the screen`, await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]));
  try { await steps({ page, until, picture, fits }); } catch (e) { check(`${name}: went to the end`, false, e.message.split('\n')[0]); await picture('broken').catch(() => {}); }
  check(`${name}: no errors`, !wrong.length, wrong.slice(0, 3));
  await context.close();
}
const ready = until => until(() => window.boardError || (document.body.classList.contains('ready') && window.board.scene.arrived > 0.5));
const at = f => `(() => { const { pc, at, scene, engine } = window.board; return ${f}; })()`;
// Where on the screen a thing on the board is.
const spot = what => at(`(() => { const s = ${what}, p = engine.pin(scene.spot(s, 0.35)), r = document.getElementById('view').getBoundingClientRect(); return [r.x + p.x, r.y + p.y]; })()`);
const still = async page => { await page.evaluate(at('window.board.play(0)')); };

// Two examples chosen one after the other, and the first comes in last: the board has the one that was chosen last.
await visit('hurry', '', { viewport: { width: 1280, height: 800 } }, async ({ page, until }) => {
  await ready(until); let late; const came = new Promise(r => { late = r; });
  await page.route('**/examples/life.json', async r => { await new Promise(f => setTimeout(f, 1500)); await r.continue(); late(); });
  await page.selectOption('#example', 'life'); await page.selectOption('#example', 'hello');
  const text = () => page.evaluate(at('window.board.cobol.text')), hello = JSON.parse(await readFile(join(root, 'examples/hello.json'), 'utf8')).cobol;
  await came; await page.waitForTimeout(1500);
  check('hurry: the example chosen last is the one on the board', await text() === hello && await page.inputValue('#example') === 'hello', await page.inputValue('#example'));
});

await visit('desk', '', { viewport: { width: 1280, height: 800 } }, async ({ page, until, picture, fits }) => {
  await ready(until); check('desk: it starts', !(await page.evaluate('window.boardError')), await page.evaluate('window.boardError'));
  if (process.env.MUST_BE) { const d = await page.evaluate(() => { const g = document.createElement('canvas').getContext('webgl2'), x = g.getExtension('WEBGL_debug_renderer_info'); return g.getParameter(x ? x.UNMASKED_RENDERER_WEBGL : g.RENDERER); }); check(`desk: drawn by ${process.env.MUST_BE}`, d.includes(process.env.MUST_BE), d); }
  await fits();
  await until(() => window.board.pc.steps > 300); await picture('sort');
  // The board shows something: many colours, and not the same ones a moment later.
  const seen = () => page.evaluate(() => { const v = document.getElementById('view'); window.board.loop.stop(); window.board.draw({ seconds: performance.now() / 1000, step: 0.02 }); const c = new OffscreenCanvas(160, 100), x = c.getContext('2d'); x.drawImage(v, 0, 0, 160, 100); window.board.loop.start(); return [...x.getImageData(0, 0, 160, 100).data]; });
  const first = await seen(); await page.waitForTimeout(700); const second = await seen();
  check('desk: the board is drawn', new Set(first.map((v, i) => (i % 4 ? 0 : v >> 3))).size > 8, new Set(first).size);
  check('desk: and it moves', first.reduce((n, v, i) => n + (Math.abs(v - second[i]) > 12 ? 1 : 0), 0) > 100);

  await page.click('[data-act=end]'); await until(() => window.board.pc.state === 'ended' && /moves/.test(document.getElementById('output').textContent));
  check('desk: the sort prints what it should', await page.textContent('#output') === 'Sorted, with 000939 moves.\nLowest  005\nHighest 245\n', await page.textContent('#output'));
  const all = await page.evaluate(at('pc.steps'));
  await page.click('[data-act=back-one]'); check('desk: one instruction back', await page.evaluate(at('pc.steps')) === all - 1);
  await page.click('[data-act=back-line]'); check('desk: one statement back', await page.evaluate(at('pc.steps')) < all - 1);
  await page.evaluate(at('window.board.go(5000)')); await page.click('[data-act=one]'); check('desk: one instruction on', await page.evaluate(at('pc.steps')) === 5001);
  await page.click('[data-act=line]'); check('desk: one statement on', await page.evaluate(at('at.program.statements.has(Number(pc.registers()[16]))')));
  await page.click('#back'); await until(() => window.board.pc.steps < 4000); await still(page); check('desk: it runs backwards', true);

  // A tower on the floor is found by its side, near its top, as well as by its front.
  await page.evaluate(at(`(() => { const d = scene.slots.D[0]; window.board.look('data', true); window.top_ = [...Array(d.cells).keys()].map(i => d.first + i).reduce((a, b) => (scene.blocks.paints[b * 4] > scene.blocks.paints[a * 4] ? b : a)); })()`)); await page.waitForTimeout(400);
  const tower = await page.evaluate(at(`(() => { const n = window.top_, p = scene.spot(n), s = scene.blocks.places[n * 4 + 3], tall = scene.blocks.forms[n * 4 + 2] * s, q = engine.pin([p[0], p[1] + tall * 0.97, p[2] + s * 0.46]); return [n, scene.pick(q.x, q.y)]; })()`));
  check('desk: a tower is under the pointer by its side', tower[0] === tower[1], tower);

  // One COBOL line's bytes, and the rest of the code glass.
  await page.click('#glass'); await page.waitForTimeout(1200);
  const glass = await page.evaluate(at(`(() => { const line = scene.glass, all = at.program.code.map(c => [at.program.cobol(c.at) === line, scene.blocks.forms[c.slot * 4 + 3]]); return { line, of: all.filter(a => a[0]).length, seen: all.filter(a => a[0]).every(a => a[1] < 0.5), clear: all.filter(a => !a[0]).every(a => a[1] > 0.5) }; })()`));
  check('desk: the rest of the code is glass', glass.line > 0 && glass.of > 0 && glass.seen && glass.clear, glass); await picture('glass');
  await page.click('#glass'); await page.waitForTimeout(1200); check('desk: and is there again', await page.evaluate(at('at.program.code.every(c => scene.blocks.forms[c.slot * 4 + 3] === 0)')));

  // The microscope, with a click on the board itself.
  await page.evaluate(at(`window.board.look('code', true)`)); await page.waitForTimeout(300);
  const byte = 'at.program.code.find(c => c.slot && /^\\s*addq/.test(at.program.text[c.line - 1])).slot';
  await page.evaluate(at(`(() => { const p = scene.spot(${byte}); engine.camera({ lookAt: p, distance: 14, now: true }); })()`)); await page.waitForTimeout(500);
  await page.mouse.click(...await page.evaluate(spot(byte))); await page.waitForSelector('#micro:not([hidden])');
  const words = await page.textContent('#micro h2'); check('desk: a click on a byte takes its instruction apart', /^addq/.test(words), words);
  await picture('microscope');
  const bit = page.locator('#micro .bit').nth(4); const was = await bit.textContent(); await bit.click();
  check('desk: a bit flips', await page.locator('#micro .bit').nth(4).textContent() !== was);
  check('desk: and it is another instruction', await page.textContent('#micro h2') !== words, words);
  await page.click('#micro [data-do=undo]'); check('desk: and flips back', await page.textContent('#micro h2') === words);
  // Which bit of the opcode, or of its extension, makes an add a sub? Bits 5 and 3 (add is 0, sub is 5).
  const patched = await page.evaluate(at(`(() => { const c = at.chosen.ins, m = pc.memory(0), b = [...m.bytes.slice(c.at - m.low, c.at - m.low + c.long)], k = pc.describe(c.at).parts.slice(0, 2).reduce((x, y) => x + y); const e = b[k] === 0x81 || b[k] === 0x83 ? k + 1 : k; return [e, c.at]; })()`));
  for (const k of [5, 3]) await page.click(`#micro [data-byte="${patched[0]}"][data-bit="${k}"]`);
  check('desk: an add becomes a sub', /^subq/.test(await page.textContent('#micro h2')), await page.textContent('#micro h2'));
  await page.click('#micro [data-do=patch]'); check('desk: it is in the program, which begins again', /^subq/.test(await page.evaluate(at(`pc.describe(${patched[1]}).words`))) && await page.evaluate(at('pc.steps')) === 0);

  await page.selectOption('#example', 'sort'); await until(() => window.board.at.playing === 1 && !window.board.at.program.patched); await still(page);
  await page.evaluate(at('(window.board.go(9000), window.board.choose(scene.whatIs(scene.slotOf(at.program.records[0].addr + 9))))'));
  check('desk: a byte of data has its name', await page.textContent('#micro h2') === 'TOWER(10)', await page.textContent('#micro h2'));
  await page.click('#micro [data-do=who]'); await page.click('[data-act=one]');
  check('desk: who wrote it', /TOWER/.test(await page.evaluate(at('window.board.cobol.text.split("\\n")[at.program.cobol(Number(pc.registers()[16])) - 1]'))) || await page.evaluate(at('pc.steps')) < 9000);
  await page.keyboard.press('Escape'); check('desk: Escape closes it', await page.locator('#micro').isHidden());

  // Another instruction, in the assembly.
  await page.click('#tab-asm'); const changed = await page.evaluate(() => { const b = window.board, a = b.asm.area; a.value = a.value.replace('$137,', '$139,'); a.dispatchEvent(new Event('input')); return a.value.includes('$139,'); });
  await until(() => window.board.at.program.asm.includes('$139,')); check('desk: changed assembly is assembled as it is typed', changed);
  await page.evaluate(() => { const a = window.board.asm.area; a.value = a.value.replace('imulq $139', 'imulx $139'); a.dispatchEvent(new Event('input')); });
  await until(() => document.getElementById('said').classList.contains('bad')); check('desk: a wrong instruction gets its line', /^Line \d+: /.test(await page.textContent('#said')), await page.textContent('#said'));

  await page.goto(home + '?example=hello'); await ready(until); await still(page); await page.evaluate(at('window.board.go(0)'));
  await page.locator('#cobol .gutter .row').filter({ hasText: /^\s*1\d$/ }).nth(2).click(); const stop = await page.evaluate(at('at.stops.size')); check('desk: a stop at a COBOL line', stop > 0);
  await page.evaluate(at('(at.speed = 5000)')); await page.click('#play'); await until(() => window.board.at.playing === 0); check('desk: and it stops there', await page.evaluate(at('at.stops.has(Number(pc.registers()[16]))')), await page.textContent('#said'));

  await page.goto(home + '?example=guess'); await ready(until); await until(() => window.board.pc.state === 'waiting');
  await page.fill('#typed', '50'); await page.keyboard.press('Enter'); await until(() => /(higher|lower|more|less|high|low|right|yes)/i.test(document.getElementById('output').textContent.split('\n').slice(1).join())); check('desk: it takes what is typed', true);

  await page.click('#share'); await until(() => location.hash); const link = page.url(); check('desk: a link to the program', /#cobol=/.test(link), link);
  if (!offline) {
    await page.goto('about:blank'); await page.goto(link); await ready(until);
    check('desk: the link has the program, compiled here by cobasm', /PROGRAM-ID. GUESS/.test(await page.evaluate('window.board.cobol.text')) && (await page.evaluate(at('at.program.items.length'))) > 0, await page.textContent('#said'));
    await page.evaluate(() => { const a = window.board.cobol.area; a.value = a.value.replace('DISPLAY', 'DISPLAI'); a.dispatchEvent(new Event('input')); }); await page.click('#build');
    await until(() => document.getElementById('said').classList.contains('bad')); check('desk: wrong COBOL gets its line', /^Line \d+: /.test(await page.textContent('#said')), await page.textContent('#said'));
  }
});

for (const name of ['life', 'mandelbrot', 'assembler']) await visit(name, `?example=${name}`, { viewport: { width: 1440, height: 900 } }, async ({ page, until, picture }) => {
  await ready(until); await until(() => window.board.pc.steps > 200_000 || window.board.pc.state === 'ended'); await picture('board');
  await page.click('[data-act=end]'); await until(() => window.board.pc.state === 'ended');
  if (name === 'assembler') {
    // What it wrote on the board must be what it wrote when the page used it.
    const same = await page.evaluate(async () => { const { pc, tools } = window.board, hello = await (await fetch('examples/hello.json')).json(), made = await tools.assemble(hello.asm), out = pc.output(); return out.length === made.elf.length && out.every((b, i) => b === made.elf[i]) ? 'same' : `${out.length} and ${made.elf.length}`; });
    check('assembler: it assembles Hello on the board', same === 'same', same);
  } else check(`${name}: it runs to its end`, await page.evaluate(at('pc.code')) === 0);
});

await visit('phone', '', { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true }, async ({ page, until, picture, fits }) => {
  await ready(until); await fits(); await until(() => window.board.pc.steps > 300); await picture('sort'); await still(page);
  const reg = '3 * 8 + 3'; await page.evaluate(at(`window.board.look('registers', true)`)); await page.waitForTimeout(400);
  await page.touchscreen.tap(...await page.evaluate(spot(reg))); await page.waitForSelector('#micro:not([hidden])'); check('phone: a tap on a register', await page.textContent('#micro h2') === 'rbx', await page.textContent('#micro h2'));
  await page.tap('#micro [data-do=close]'); await page.tap('#tab-out'); await page.tap('[data-act=end]'); await until(() => /Highest/.test(document.getElementById('output').textContent)); check('phone: the terminal', await page.locator('#terminal').isVisible()); await picture('terminal');
  const small = await page.evaluate(() => [...document.querySelectorAll('button')].filter(b => b.offsetWidth && (b.offsetHeight < 24 || b.offsetWidth < 24)).map(b => b.textContent || b.id)); check('phone: every button is big enough for a finger', !small.length, small);
});
for (const [name, width] of [['how', 1280], ['how-phone', 390]]) await visit(name, 'how.html', { viewport: { width, height: 844 } }, async ({ page, fits, picture }) => { await fits(); check(`${name}: the speed table`, await page.locator('.speed tbody tr').count() >= 9); await picture('page'); });

await browser.close(); server.close();
console.log(failed ? `${failed} failed` : 'all good'); process.exit(failed ? 1 : 0);
