#!/usr/bin/env bash
# Run every program in a folder with GnuCOBOL 3.2 and with cobasm, and compare what they print.
#   tests/against-gnucobol.sh DIR [--refused N] [--show N]
# In Docker, unless this machine has GnuCOBOL 3.2 itself.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
dir=$(cd "$1" && pwd)
shift
if command -v cobc >/dev/null && cobc --version | grep -q "3\.2"; then
  exec python3 "$here/tests/fuzz.py" --check "$dir" "$@"
fi
docker build -q -t cobasm-against - <<'DOCKER' >/dev/null
FROM ubuntu:26.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends gnucobol3 gcc libc6-dev binutils python3 && rm -rf /var/lib/apt/lists/*
DOCKER
exec docker run --rm --network none -v "$here:/cobasm:ro" -v "$dir:/programs:ro" cobasm-against \
  python3 -B /cobasm/tests/fuzz.py --check /programs "$@"
