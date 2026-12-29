#!/usr/bin/env bash
# cobasm on what the other cobolverse repositories have: programs that are used, with the
# answers their own tests expect. Needs no COBOL compiler, only a C compiler for ourobol's C.
#   tests/cobolverse.sh          fetches them, at the commits below
#   tests/cobolverse.sh DIR      uses the checkouts in DIR
set -uo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
status=0

pins="
ourobol            ecb68f67c8be356e94ec7c07ad0232dfdab0d074
late-operator      8a642ff0beaa32b36af0fd14e25e440c7c3b1717
cobsql             6dbbb7ac57c850852540dcedeb448b4af0cf3e34
cobolt             122121b89cd29f5712f13284f89627a7c9f2199f
cob_template       811428a28f60145931732470867fa243cb59d730
cobol-conformance  71e40fa7b2b1b072c831de7894a61659faf59869
"
if [ $# -gt 0 ]; then
  src=$(cd "$1" && pwd)
else
  src=$tmp/src
  while read -r repo commit; do
    [ -n "$repo" ] || continue
    git init -q "$src/$repo"
    git -C "$src/$repo" fetch -q --depth 1 "https://github.com/cobolverse/$repo" "$commit" &&
      git -C "$src/$repo" checkout -q FETCH_HEAD || exit 2
  done <<< "$pins"
fi

compile() { python3 "$root/cobasm.py" "$@"; }
say() { # name, problems
  if [ "$2" = 0 ]; then echo "ok    $1"; else echo "WRONG $1"; status=1; fi
}

# The tests/golden of cob_template and what was made from it: NAME.in, .args, .out, .err, .rc
golden() { # repository, program
  local bad=0 n=0 out base args input
  cd "$src/$1/tests/golden" || return
  for out in *.out; do
    base=${out%.out} args=() input=/dev/null
    [ -f "$base.args" ] && read -r -a args < "$base.args"
    [ -f "$base.in" ] && input=$base.in
    timeout 60 "$2" ${args[@]+"${args[@]}"} < "$input" > "$tmp/out" 2> "$tmp/err"
    rc=$?
    n=$((n + 1))
    if ! cmp -s "$tmp/out" "$out" || [ -f "$base.rc" ] && [ "$rc" != "$(cat "$base.rc")" ] ||
        [ -f "$base.err" ] && ! cmp -s "$tmp/err" "$base.err"; then
      echo "  $1: $base"
      bad=1
    fi
  done
  say "$1: $n recorded runs" $bad
}
for repo in cob_template cobolt cobsql; do
  compile -I "$src/$repo/src/copy" "$src/$repo"/src/app/*.cbl "$src/$repo"/src/lib/*.cbl \
    -o "$tmp/$repo" && golden $repo "$tmp/$repo" || status=1
done

# The Late Operator, a game: every recorded game, screen by screen
cd "$src/late-operator" || exit 2
bad=1
if compile -I src/copy src/app/LATEOP.cbl src/lib/*.cbl -o "$tmp/late-operator"; then
  bad=0
  LC_ALL=C awk '{ printf "%-80s", $0 }' story/case.txt > "$tmp/CASE.dat"
  for keys in tests/golden/*.keys; do
    timeout 60 python3 -B scripts/play.py --keys "$keys" --program "$tmp/late-operator" \
      --story "$tmp/CASE.dat" | cmp -s - "${keys%.keys}.out" || { echo "  ${keys##*/}"; bad=1; }
  done
fi
say "late-operator: $(ls tests/golden/*.keys | wc -l) recorded games" $bad

# ourobol, a COBOL compiler in COBOL that writes C. cobasm builds it and it translates itself;
# a C compiler builds that, and what comes out has to write the same C.
cd "$src/ourobol" || exit 2
bad=1
if compile src/ourobol.cob -o "$tmp/stage0" &&
    sh bin/ourobol-c "$tmp/stage0" src/ourobol.cob "$tmp/stage1.c" &&
    ${CC:-cc} -O1 -w -I rt -o "$tmp/stage1" "$tmp/stage1.c" &&
    sh bin/ourobol-c "$tmp/stage1" src/ourobol.cob "$tmp/stage2.c"; then
  cmp "$tmp/stage1.c" "$tmp/stage2.c" && bad=0
fi
say "ourobol: translates itself to the same C" $bad

# Every feature of cobol-conformance: right, or refused
CONFORM_PROBE=PROBE-OK python3 -B "$root/tests/fuzz.py" --check "$src/cobol-conformance/features" \
  --input $'HELLO\n42\n' --refused 32 --show 3 \
  | tail -4 | cut -c1-150
[ "${PIPESTATUS[0]}" = 0 ]
say "cobol-conformance" $?
exit $status
