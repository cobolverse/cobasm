#!/bin/sh
# Lay the site out in $1: the machine as WebAssembly, the assembler as cobasm compiles it, the examples as cobasm compiles
# them, and the page. Needs Rust with wasm32-unknown-unknown, Python 3 and cc.
set -eu
cd "$(dirname "$0")/.."
out=${1:-_site}
rm -rf "$out"; mkdir -p "$out/examples" "$out/vendor"
(cd machine && cargo build --quiet --release --lib --target wasm32-unknown-unknown)
cp machine/target/wasm32-unknown-unknown/release/machine.wasm "$out"/
python3 cobasm.py assembler/COBAS.cbl -o "$out/cobas"
cp cobasm.py site/page.py "$out"/
python3 site/examples.py "$out/examples"
python3 site/speed.py README.md site/how.html > "$out/how.html"
cp -r site/index.html site/style.css site/fonts site/app site/cob "$out"/
cp -r site/vendor/cob3d "$out/vendor/"
if [ -f site/card.jpg ]; then cp site/card.jpg "$out"/; fi
touch "$out/.nojekyll"
echo "built $out: $(du -sh "$out" | cut -f1)"
