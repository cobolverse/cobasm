#!/usr/bin/env bash
# Put one of these patches into a checkout, with the commit of cobasm to use:
#   integrations/apply.sh cobol-bench ../cobol-bench [COMMIT]
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
commit=${3:-$(git -C "$here" rev-parse origin/main)}
sed "s/@COBASM@/$commit/" "$here/$1.patch" | git -C "$2" apply --3way -
git -C "$2" status --short
