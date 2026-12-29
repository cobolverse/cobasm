// cobasm itself, in Python, off the page's thread: Pyodide runs it on whatever was typed.
const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v0.27.7/full/';
let python = null;

async function start() {
  postMessage({ doing: 'Fetching Python for the compiler, once…' });
  const { loadPyodide } = await import(PYODIDE + 'pyodide.mjs');
  const py = await loadPyodide({ indexURL: PYODIDE });
  for (const name of ['cobasm.py', 'page.py']) {
    const r = await fetch(new URL('../' + name, import.meta.url));
    if (!r.ok) throw new Error(`${name}: ${r.status}`);
    py.FS.writeFile(`/home/pyodide/${name}`, await r.text());
  }
  return py.runPython('import page; page.compile_for_page');
}
onmessage = async ({ data: { id, text } }) => {
  try {
    python ??= start();
    const compile = await python;
    postMessage({ doing: 'cobasm is compiling…' });
    postMessage({ id, answer: compile(text) });
  } catch (e) { python = null; postMessage({ id, failed: `The compiler could not start: ${e.message ?? e}` }); }
};
