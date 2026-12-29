#!/usr/bin/env bash
# The site's COBOL has to be everyone's COBOL: GnuCOBOL compiles all of it, the examples print the same with it as with
# cobasm, and the assembler it builds writes the same bytes as the one cobasm builds. Needs cobc, as, ld and node.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
bad=0; say() { echo "$1"; case $1 in FAIL*) bad=1 ;; esac; }
node site/books.mjs "$tmp/books"
for f in site/cob/*.cob; do
  if cobc -fsyntax-only -std=default -I site/cob -I "$tmp/books" -I site/vendor/cob3d/cobol "$f" 2>"$tmp/said"; then say "ok   $f compiles"; else say "FAIL $f"; head -5 "$tmp/said"; fi
done
for f in site/examples/*.cbl; do
  n=$(basename "$f" .cbl)
  cobc -x -o "$tmp/$n-g" "$f"; python3 cobasm.py "$f" -o "$tmp/$n-c"
  # guess asks the clock for its number: any game will do, so only that it is one is checked
  if [ "$n" = guess ]; then seq 1 100 | "$tmp/$n-g" | grep -q "took\|right\|Yes\|tries" && say "ok   $n plays" || say "FAIL $n"; continue; fi
  "$tmp/$n-g" </dev/null >"$tmp/g"; "$tmp/$n-c" </dev/null >"$tmp/c"
  cmp -s "$tmp/g" "$tmp/c" && say "ok   $n prints the same" || say "FAIL $n prints something else"
done
python3 cobasm.py assembler/COBAS.cbl -o "$tmp/cobas-c"; cobc -x -o "$tmp/cobas-g" assembler/COBAS.cbl
python3 cobasm.py site/examples/life.cbl -S -o "$tmp/life.s"
"$tmp/cobas-c" <"$tmp/life.s" >"$tmp/c"; "$tmp/cobas-g" <"$tmp/life.s" >"$tmp/g"
cmp -s "$tmp/g" "$tmp/c" && say "ok   COBAS writes the same bytes" || say "FAIL COBAS writes other bytes"
exit $bad
