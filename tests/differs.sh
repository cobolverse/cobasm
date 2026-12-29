#!/usr/bin/env bash
# Does this program (prog.cbl here, or the argument) print something else with cobasm than with
# GnuCOBOL? A test for cobolverse/cobreduce, which makes such a program small:
#   cobreduce.py tests/differs.sh prog.cbl -o small.cbl
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp "${1:-$(ls ./*.cbl | head -1)}" "$tmp/prog.cbl"
python3 "$here/fuzz.py" --check "$tmp" --refused 1 | grep -q " 1 wrong"
