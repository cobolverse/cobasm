# cobasm

A COBOL compiler that writes x86-64 assembly. The result is a static Linux binary
with **no C library and no runtime**: GNU `as` and `ld` are the only other tools.

```
python3 cobasm.py prog.cbl -o prog        # compile, assemble, link
python3 cobasm.py prog.cbl -S -o prog.s   # stop at the assembly
```

One file, Python 3 standard library only. Built for one job first: the
[HTTP Arena](https://http-arena.com) December Hackathon pot (`examples/pot.cbl`), where it
turns 1,026 lines of COBOL into a 33 KB binary that runs from an empty (`scratch`) image.
Private while the hackathon runs.

## How it works

- **CALLs become system calls.** A `CALL "recv"` is `recvfrom` (syscall 45), `CALL "fork"`
  is syscall 57, and so on for the C functions in the table in `cobasm.py`. The C library's
  conventions are kept, so the program needs no change: errors come back as -1, and
  `sched_getaffinity` zeroes the rest of the mask and returns 0 as glibc does. Any other
  `CALL` is a compile error.
- **Storage is one block at a fixed address.** Every item in WORKING-STORAGE is a
  displacement from one symbol, so `WB(Q:1)` is a single `cmpb $32, WS+off(%rbx)`. The
  initial values are written at start-up (long runs and table rows as `rep stosb` loops).
- **Items nothing ever writes are constants.** An item with a VALUE that no statement can
  change (no MOVE, ADD, CALL BY REFERENCE, REDEFINES, ...) is folded into the code: a
  `MOVE HEAD-200 TO OB(OPOS:K-HEAD-200-LEN)` becomes six immediate stores.
- **Counters live in registers.** A paragraph that CALLs nothing, and an inline
  `PERFORM UNTIL`/`VARYING` that calls nothing, keeps its binary 01-level items in
  callee-saved registers and writes them back when it ends (`EXIT PARAGRAPH` included).
- **Byte scans run 16 bytes at a time.** A loop of the form
  `PERFORM UNTIL [V > LIMIT OR] X(V:1) = c1 [OR X(V:1) = c2 ...] ADD 1 TO V END-PERFORM`,
  with up to four constant bytes, becomes an SSE2 search (`pcmpeqb`/`pmovmskb`) that stops
  at the same V the loop would.
- **`--epoll-spin N` polls before it sleeps.** With it, `CALL "epoll_wait"` with a timeout
  first polls up to N times with a zero timeout, and blocks only when all of them come back
  empty. It returns what a single blocking call would; a server that empties its queue
  quickly then skips most of the sleeps and wake-ups. Off by default; the HTTP Arena entry
  uses 256.
- **Strings compare and move in 8-byte pieces** against immediates when the lengths are
  known; otherwise a small assembly routine handles any length with COBOL's space padding.
- **Paragraphs are subroutines.** `PERFORM P` is `call P`, `EXIT PARAGRAPH` jumps to its
  `ret`, and falling from one paragraph into the next is a chain of calls.

## The COBOL it takes

Fixed or free format; `IDENTIFICATION`, `DATA` (WORKING-STORAGE) and `PROCEDURE` divisions.

- **Data:** levels 01–49, 77 and 88 (values, lists and THRU); `PIC X`/`A`; `BINARY-CHAR`,
  `-SHORT`, `-LONG`, `-DOUBLE` (`SIGNED`/`UNSIGNED`); `PIC S9(n) COMP-5`; `OCCURS` (nested),
  `REDEFINES`, `FILLER`; `VALUE` with literals, hex literals, `&`, `ALL` and figurative
  constants.
- **Statements:** `MOVE`, `ADD`, `SUBTRACT`, `MULTIPLY`, `DIVIDE` (with `GIVING`,
  `REMAINDER`), `COMPUTE`, `IF`, `EVALUATE` (`TRUE`, a subject, `THRU`, `ANY`, `NOT`,
  `OTHER`, shared `WHEN`s), `PERFORM` (a paragraph or section, inline, `UNTIL`, `VARYING`,
  `TIMES`, `WITH TEST AFTER`), `EXIT PARAGRAPH`, `EXIT PERFORM [CYCLE]`, `CONTINUE`,
  `SET` (condition `TO TRUE`, `TO`, `UP BY`, `DOWN BY`), `INSPECT ... CONVERTING`,
  `INITIALIZE` (elementary items), `DISPLAY`, `CALL` (`BY VALUE`, `BY REFERENCE`,
  `BY CONTENT` for literals, `RETURNING`), `STOP RUN`, `GOBACK`.
- **Expressions and conditions:** `+ - * /` and parentheses, subscripts and reference
  modification with any expression, `AND`/`OR`/`NOT`, every relational operator in symbols
  or words, condition names.

Not taken, each a compile error with its line: `USAGE DISPLAY` numbers (`PIC 9`), `COMP`,
`COMP-3`, decimals, `GO TO`, `PERFORM THRU`, `STRING`, `UNSTRING`, files, `ON SIZE ERROR`,
abbreviated conditions, division inside a larger `COMPUTE`, intrinsic functions.

Numbers follow GnuCOBOL's behaviour for binary items: they wrap on overflow, an unsigned
item keeps the absolute value of a MOVE or COMPUTE, and `DISPLAY` prints them the way
GnuCOBOL does (`+0000000042`).

## Tests

```
python3 tests/run.py -v     # 15 tests, needs as and ld
tests/gnucobol.sh           # rewrite the expected outputs with GnuCOBOL 3.2 (Docker)
```

`tests/progs/*.cbl` cover moves, arithmetic and overflow, comparisons, control flow,
tables, byte scans and system calls; each one's output must equal what GnuCOBOL 3.2 prints for the
same source (`tests/progs/*.out`). `tests/errors/*.cbl` check that what is not supported
fails with a clear message. CI also checks that the expected outputs still match a fresh
GnuCOBOL run, and that the pot compiles and answers.

The pot itself is tested in the entry repository, `cobolverse/http-arena-cobasm`: the
hackathon's validator (437 of 437 checks) and 22,060 answers identical byte for byte to the
GnuCOBOL build, over six random seeds and pipelined requests.

## Speed

The same `pot.cbl` built four ways, on one 4-CPU cloud VM with wrk (Dec 20, 2026), two
8-second runs each, requests per second. cobasm "before" is the first version (`b15583a`);
"after" adds the scans, paragraph registers and `--epoll-spin 256`. The mix is the entry's
`tests/bench.lua`: eight POST requests, a quarter of them answered 4xx.

| setup | cobasm before | cobasm after | cobol2rust | GnuCOBOL 3.2 |
|---|---:|---:|---:|---:|
| server on 1 CPU, wrk on 3 | 193,000 | 198,000 | 168,000 | 150,000 |
| same, a new connection every 25 requests | 103,000 | 106,000 | 92,000 | 84,000 |
| same, 16 requests per write | 1,806,000 | 1,981,000 | 862,000 | 790,000 |
| server on 2 CPUs, wrk on the other 2 | 303,000 | 361,000 | 321,000 | 328,000 |
| server and wrk on all 4 CPUs | 285,000 | 345,000 | 314,000 | 329,000 |

The hackathon's bench host gives the pot 16 cores of its own and sends 25 requests a
connection, so the second row is the closest of these to it. There the kernel's TCP work is
about 95% of each request: cobasm's code takes about 0.4 to 0.5 µs of the roughly 10 µs, so
a faster compiler moves that row only a little. Pipelined, user time per request went from
about 300 ns to 196 ns (cobol2rust about 780 ns).

Caveats: one VM, wrk instead of the hackathon's gcannon, and the connection turnover
imitated with `Connection: close` on every 25th request. cobol2rust ran as a host binary
(its image could not be built here); GnuCOBOL ran in Docker with host networking.
