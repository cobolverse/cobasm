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
- **Loop counters live in registers.** An inline `PERFORM UNTIL`/`VARYING` that calls
  nothing keeps its binary 01-level items in callee-saved registers and writes them back
  when it ends, so a scan like `PERFORM UNTIL WB(Q:1) = SPACE ... ADD 1 TO Q` runs without
  touching memory for `Q`.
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
python3 tests/run.py -v     # 14 tests, needs as and ld
tests/gnucobol.sh           # rewrite the expected outputs with GnuCOBOL 3.2 (Docker)
```

`tests/progs/*.cbl` cover moves, arithmetic and overflow, comparisons, control flow,
tables and system calls; each one's output must equal what GnuCOBOL 3.2 prints for the
same source (`tests/progs/*.out`). `tests/errors/*.cbl` check that what is not supported
fails with a clear message. CI also checks that the expected outputs still match a fresh
GnuCOBOL run, and that the pot compiles and answers.

The pot itself is tested in the entry repository, `cobolverse/http-arena-cobasm`: the
hackathon's validator (437 of 437 checks) and 22,060 answers identical byte for byte to the
GnuCOBOL build, over six random seeds and pipelined requests.

## Speed

The same `pot.cbl`, built four ways, on one 4-CPU cloud VM with wrk (Dec 20, 2026). Means
of three 8-second runs; the mix is the entry's `tests/bench.lua` (eight POST requests, a
quarter of them 4xx), one request per write or 16 per write (pipelined).

**Server on 1 CPU, wrk on the other 3** (the server is the bottleneck):

| build | 1 per write | 16 per write |
|---|---:|---:|
| cobasm | 159,000 | 1,588,000 |
| cobol2rust | 151,000 | 765,000 |
| GnuCOBOL 3.2 | 132,000 | 735,000 |

**Server on 2 CPUs, wrk on the other 2:**

| build | 1 per write | 16 per write |
|---|---:|---:|
| cobasm | 274,000 | 3,096,000 |
| cobol2rust | 287,000 | 1,703,000 |
| GnuCOBOL 3.2 | 301,000 | 1,729,000 |
| gcobol 16 | 60,000 | 131,000 |

Caveats: wrk shares the machine, so one request per write is mostly the kernel's loopback
TCP and wrk itself; there all builds land within about 10% and cobasm, which leaves its CPUs
idle more often, comes out a little behind. cobasm's own CPU time per request is about 600
ns against cobol2rust's 1,300 ns (user time, one request per write) and 300 ns against 780
ns pipelined. cobol2rust ran as a host binary (its image could not be built here); the
others ran in Docker with host networking. None of this is the hackathon's bench host.
