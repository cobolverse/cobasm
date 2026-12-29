// An editor for a page: a textarea that writes, and under it only the lines that can be seen, in colour, with a gutter for
// stops and for how often each line has run. A program of 60,000 lines scrolls like one of 60.
const COBOL_WORDS = new Set(`ACCEPT ADD ADVANCING AFTER ALL ALPHABETIC ALSO AND ARE AT BEFORE BINARY BINARY-CHAR BINARY-LONG BINARY-SHORT BINARY-DOUBLE BLANK BY CALL CLOSE COMP COMP-3 COMP-4 COMP-5 COMPUTE CONTINUE COPY DATA DELETE DELIMITED DEPENDING DISPLAY DIVIDE DIVISION DOWN ELSE END END-ACCEPT END-ADD END-CALL END-COMPUTE END-DIVIDE END-EVALUATE END-IF END-MULTIPLY END-PERFORM END-READ END-SEARCH END-STRING END-SUBTRACT END-UNSTRING END-WRITE ENVIRONMENT EQUAL ERROR EVALUATE EXIT FALSE FD FILE FILE-CONTROL FROM FUNCTION GIVING GO GOBACK GREATER HIGH-VALUE HIGH-VALUES IDENTIFICATION IF IN INDEXED INITIALIZE INPUT INPUT-OUTPUT INSPECT INTO IS LEADING LESS LINKAGE LOW-VALUE LOW-VALUES MOVE MULTIPLY NO NOT NUMERIC OCCURS OF ON OPEN OR ORGANIZATION OTHER OUTPUT PACKED-DECIMAL PERFORM PIC PICTURE PROCEDURE PROGRAM-ID READ REDEFINES REMAINDER REPLACING RETURNING REWRITE ROUNDED RUN SEARCH SECTION SELECT SEPARATE SEQUENTIAL SET SIGN SIZE SORT SPACE SPACES START STOP STRING SUBTRACT TALLYING THAN THEN THRU THROUGH TIMES TO TRAILING TRUE UNSIGNED UNSTRING UNTIL UP USAGE USING VALUE VALUES VARYING WHEN WITH WORKING-STORAGE WRITE ZERO ZEROS ZEROES`.split(' '));
const esc = s => s.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c]);
const ink = (kind, s) => `<i class="${kind}">${esc(s)}</i>`;

const TINT = {
  cobol(line) {
    if (/^.{6}[*\/]/.test(line) || /^\s*\*>/.test(line)) return ink('c', line);
    return line.replace(/(\*>.*$)|("[^"]*"?|'[^']*'?)|([A-Za-z][A-Za-z0-9-]*)|([+-]?\d[\d.,]*)|([^A-Za-z0-9"'*]+|\*)/g, (all, c, s, w, n, o) =>
      c ? ink('c', c) : s ? ink('s', s) : n ? ink('n', n) : w ? (COBOL_WORDS.has(w.toUpperCase()) ? ink('k', w) : esc(w)) : esc(o));
  },
  asm(line) {
    const cut = line.search(/(^|\s)#/), code = cut < 0 ? line : line.slice(0, cut), note = cut < 0 ? '' : ink('c', line.slice(cut));
    const label = /^\s*[\w.$]+:/.exec(code)?.[0] ?? '', rest = code.slice(label.length);
    return ink('l', label) + rest.replace(/^(\s*)(\.?[a-z][\w.]*)/, (_, s, w) => s + '\u0001' + w + '\u0002').split(/(\u0001.*?\u0002|"(?:[^"\\]|\\.)*"|%\w+|\$?-?\b(?:0x[\da-f]+|\d+)\b)/).map(t =>
      t[0] === '\u0001' ? ink(t[1] === '.' ? 'd' : 'k', t.slice(1, -1)) : t[0] === '"' ? ink('s', t) : t[0] === '%' ? ink('r', t) : /^\$?-?(0x|\d)/.test(t) ? ink('n', t) : esc(t)).join('') + note;
  },
};

/** An editor in `host`. `kind` is 'cobol' or 'asm'; `onChange` is told when someone types and `onStop(line)` when they click the gutter. */
export function createEditor(host, { kind, label, onChange = () => {}, onStop = () => {} }) {
  host.classList.add('editor');
  host.innerHTML = `<div class="gutter" aria-hidden="true"><div class="rows"></div></div><div class="paper"><div class="rows" aria-hidden="true"></div><textarea spellcheck="false" autocapitalize="off" autocomplete="off" autocorrect="off" wrap="off"></textarea></div>`;
  const area = host.querySelector('textarea'), gutter = host.querySelector('.gutter'), side = gutter.firstChild, rows = host.querySelector('.paper .rows');
  area.setAttribute('aria-label', label);
  let lines = [''], now = 0, bad = 0, stops = new Set(), heat = new Map(), lit = new Set(), tall = 20, frame = 0, held = 0, places = null;

  function paint() {
    frame = 0;
    const top = area.scrollTop, first = Math.max(0, Math.floor(top / tall) - 4), last = Math.min(lines.length, Math.ceil((top + area.clientHeight) / tall) + 4);
    let a = '', b = '';
    for (let i = first; i < last; i++) {
      const n = i + 1, is = `${n === now ? ' now' : ''}${n === bad ? ' bad' : ''}${lit.has(n) ? ' lit' : ''}`, h = heat.get(n) ?? 0;
      a += `<div class="row${is}" style="top:${i * tall}px">${TINT[kind](lines[i]) || ' '}</div>`;
      b += `<div class="row${is}${stops.has(n) ? ' stop' : ''}${places && !places.has(n) ? ' none' : ''}" data-line="${n}" style="top:${i * tall}px"><b style="transform:scaleX(${h.toFixed(3)})"></b>${n}</div>`;
    }
    rows.innerHTML = a; side.innerHTML = b;
    rows.style.transform = `translate(${-area.scrollLeft}px,${-top}px)`; side.style.transform = `translateY(${-top}px)`;
  }
  const soon = () => { frame ||= requestAnimationFrame(paint); };
  const measure = () => { tall = parseFloat(getComputedStyle(area).lineHeight) || 20; soon(); };
  area.addEventListener('scroll', soon, { passive: true });
  area.addEventListener('wheel', () => { held = performance.now(); }, { passive: true });
  area.addEventListener('pointerdown', () => { held = performance.now(); });
  area.addEventListener('input', () => { lines = area.value.split('\n'); bad = 0; now = 0; lit = new Set(); heat = new Map(); held = performance.now(); soon(); onChange(); });
  area.addEventListener('keydown', e => {
    if (e.key !== 'Tab' || e.shiftKey || e.ctrlKey || e.altKey || !area.dataset.typed) { area.dataset.typed = e.key === 'Escape' ? '' : '1'; return; }
    e.preventDefault(); document.execCommand('insertText', false, '    ');
  });
  side.addEventListener('click', e => { const n = Number(e.target.closest('.row')?.dataset.line); if (n) onStop(n); });
  new ResizeObserver(measure).observe(host);
  measure();

  return {
    get text() { return area.value; },
    set text(t) { if (t === area.value) return; area.value = t; lines = t.split('\n'); now = bad = 0; heat = new Map(); lit = new Set(); area.scrollTop = area.scrollLeft = 0; soon(); },
    /** The line that is running. It is scrolled to, unless someone has just scrolled somewhere else. */
    set now(n) {
      if (n === now) return; now = n; soon();
      if (!n || !area.clientHeight || performance.now() - held < 2500 || document.activeElement === area) return;
      const y = (n - 1) * tall, h = area.clientHeight;
      if (y < area.scrollTop + tall * 2 || y > area.scrollTop + h - tall * 4) area.scrollTop = Math.max(0, y - h * 0.4);
    },
    show(n) { held = 0; area.scrollTop = Math.max(0, (n - 1) * tall - area.clientHeight * 0.4); soon(); },
    set bad(n) { bad = n; if (n) this.show(n); soon(); },
    /** Lines with a stop, the lines that can have one, how hot each has run (0 to 1), and lines to point out. */
    set stops(s) { stops = s; soon(); }, set places(s) { places = s; soon(); }, set heat(m) { heat = m; soon(); }, set lit(s) { lit = s; soon(); },
    measure, focus: () => area.focus(), area,
  };
}
