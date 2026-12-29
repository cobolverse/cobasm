#!/usr/bin/env bash
# Write tests/progs/*.out with GnuCOBOL 3.2 (Ubuntu 26.04's gnucobol3), in Docker.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
docker build -q -t cobasm-gnucobol - <<'DOCKER' >/dev/null
FROM ubuntu:26.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends gnucobol3 gcc libc6-dev && rm -rf /var/lib/apt/lists/*
DOCKER
docker run --rm -u "$(id -u):$(id -g)" -v "$here/progs:/w" cobasm-gnucobol sh -c '
  cd /tmp
  for f in /w/*.cbl; do
    n=$(basename "$f" .cbl)
    cobc -x -O2 -fstatic-call -I /w -o "/tmp/$n" "$f" $(ls /w/$n.d/* 2>/dev/null) 2>&1 | grep -v -e FORTIFY -e command-line || true
    COBASM_TEST="it works" "/tmp/$n" one "two x" > "/w/$n.out"
  done'
echo "wrote $(ls "$here"/progs/*.out | wc -l) expected outputs"
