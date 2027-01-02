# cobasm

A COBOL compiler that writes x86-64 assembly. The result is a static Linux binary
with **no C library and no runtime**: GNU `as` and `ld` are the only other tools.

```
python3 cobasm.py prog.cbl -o prog              # compile, assemble, link
python3 cobasm.py main.cbl sub.cbl -o prog      # with the programs it CALLs
python3 cobasm.py prog.cbl -S -o prog.s         # stop at the assembly
python3 cobasm.py -I copybooks -D DEBUG=1 prog.cbl
python3 cobasm.py -g prog.cbl -o prog           # then: gdb prog, and step through the COBOL
```

One file, Python 3 standard library only.

**[Watch it work](https://cobolverse.github.io/cobasm/)**: write COBOL in the browser, and see every byte of the
program it becomes run, forwards and backwards. The assembler there is COBOL too ([the site](#the-site)).

[![Every byte of a sorting program, its registers and its WORKING-STORAGE, as blocks](site/card.jpg)](https://cobolverse.github.io/cobasm/)

- **Right:** its output is compared with GnuCOBOL 3.2's on thousands of random programs, and
  with the recorded answers of real ones. What it can't do is an error with a line number,
  never a wrong answer.
- **Fast:** the eight programs of [cobol-bench](https://github.com/cobolverse/cobol-bench) run
  13 to 137 times as fast as with GnuCOBOL, about 57 times on average ([Speed](#speed)).
- **Useful:** it compiles [ourobol](https://github.com/cobolverse/ourobol), a COBOL compiler
  written in COBOL, and that ourobol translates its own 250 KB of source to exactly the C that
  one built with GnuCOBOL writes, in 0.05 seconds instead of 1.9.

`examples/pot.cbl` is a web server: a coffee pot that speaks HTCPCP
([RFC 2324](https://www.rfc-editor.org/rfc/rfc2324)). Its 1,026 lines become a 33 KB binary that
runs from an empty (`scratch`) image.

## How it works

- **CALLs become system calls.** A `CALL "recv"` is `recvfrom` (syscall 45), `CALL "fork"`
  is syscall 57, and so on for the C functions in the table in `cobasm.py`. The C library's
  conventions are kept, so the program needs no change: errors come back as -1, and
  `sched_getaffinity` zeroes the rest of the mask and returns 0 as glibc does. Any other
  `CALL` of a literal is a compile error.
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
  quickly then skips most of the sleeps and wake-ups. Off by default.
- **`--dense-evaluate` lowers dense, disjoint integer WHEN literals to bounded jump tables.**
  Scalar native binary subjects use an unsigned bounds check; overlapping cases, ranges,
  fractional values and other expressions keep ordered comparisons. Off by default.
- **`--inline-leaves` inlines small PERFORM-once leaves in binary-only programs.**
  It excludes external calls and paragraph transfers, preserves fall-through, and keeps
  the existing inlining behavior for modern programs. Off by default.
- **`--inline-single-use` inlines bounded nonrecursive single-site PERFORM-once
  paragraphs in binary-only programs.** Its separate scope preserves EXIT PARAGRAPH
  and EXIT PERFORM. The original body remains for fall-through; linear control flow
  and external calls are excluded. Modern programs already have single-site inlining.
  Off by default.
- **Strings compare and move in 8-byte pieces** against immediates when the lengths are
  known; otherwise a small assembly routine handles any length with COBOL's space padding.
- **A number is digits only when someone looks.** A `PIC S9(7)V99 COMP-3` or a `PIC 9(5)` that
  no `REDEFINES`, group move or reference modification can see is kept as a machine integer.
  Arithmetic is exact, in 64 bits where the pictures allow it and in 128 where they don't;
  quotients inside a larger `COMPUTE` are kept as fractions until the end.
- **Paragraphs are subroutines.** `PERFORM P` is `call P`, `EXIT PARAGRAPH` jumps to its
  `ret`, and falling from one paragraph into the next is a chain of calls.

- **`-g` writes line numbers**, of copybooks too, so gdb can stop at, step through and list the
  COBOL, a backtrace names the paragraphs, and `perf annotate` shows which statement is slow. The
  code is the same with and without it.

## Profile-guided IF layout (experimental)

The opt-in branch profiler records **counts**, not values, requests or
responses. Compile a training executable, exercise representative inputs,
stop all its processes, and compile the same program again:

```sh
python3 cobasm.py job.cbl --profile-generate /tmp/job-branches.prof -o job-train
./job-train
python3 cobasm.py job.cbl --profile-use /tmp/job-branches.prof -o job
```

Use a new filename for each training run. The training executable creates the
file with exclusive creation and mode 0600 and refuses to overwrite existing
files. A shared Linux mmap and atomic counters also let forked worker
processes contribute; it remains readable after the workers are stopped
even if they do not terminate normally. The profile contains only the
format/version, source/compiler/options fingerprint and two 64-bit execution
counts for each IF site. Keep profiles private: even aggregate counts can
disclose workload patterns. Do not run a training binary in production.

Both commands must use the **same compiler revision, expanded source and
other optimization flags**. Profiles from different source/options or
truncated files are rejected. Profiles deliberately do not combine runs
or use runtime input values to specialize semantics. The optimized binary
has no counter instrumentation and does not need the file at runtime.
At sites with at least 32 executions and a more than 4:1 arm imbalance, the
compiler moves a nonempty cold arm behind the paragraph, leaves the hot arm
as fall-through, and jumps back to the original join. All other IFs preserve
their normal layout. Inlining and dense EVALUATE remain independently
opt-in. No condition is reordered within a logical expression, and either
arm may still execute on different inputs.

Tests: `python3 tests/branch_profile.py` trains/rebuilds the existing test
programs, checks debug assembly, changes input after training, rejects a
stale/truncated profile and verifies shared fork counts. Use the clean
paired timings in [cobol-bench](https://github.com/cobolverse/cobol-bench)
to decide whether the layout is beneficial for a particular workload.

## The COBOL it takes

Fixed or free format, one or more programs in one or more files, `COPY` (with `REPLACING`),
`REPLACE`, and conditional compilation with `>>IF`, `>>EVALUATE`, `>>DEFINE` or `$IF`, `$SET`.

- **Data:** levels 01 to 49, 77, 78 and 88, `CONSTANT AS`; `DISPLAY` (with every `SIGN`),
  `COMP-3`, `COMP`, `COMP-5`, `BINARY-CHAR` to `BINARY-DOUBLE`, `INDEX` and `POINTER`, up to 18
  digits with decimals; edited pictures; `JUSTIFIED`, `BLANK WHEN ZERO`; `OCCURS`, nested, with
  keys and indexes; `REDEFINES`; `EXTERNAL`; WORKING-STORAGE, LOCAL-STORAGE, LINKAGE and FILE
  sections.
- **Statements:** `MOVE` (and `CORRESPONDING`), `ADD`, `SUBTRACT`, `MULTIPLY`, `DIVIDE`,
  `COMPUTE`, with the `ROUNDED` modes (but `PROHIBITED`) and `ON SIZE ERROR`; `IF`, `EVALUATE`, `PERFORM` in every
  form, `GO TO` (and `DEPENDING ON`), `EXIT`; `STRING`, `UNSTRING`, `INSPECT`; `SEARCH` and
  `SEARCH ALL`; `SET`, `INITIALIZE`, `ACCEPT`, `DISPLAY`; `CALL`, also recursive and by a name in
  an item, `CANCEL`, `GOBACK`.
- **Files:** `LINE SEQUENTIAL`, `SEQUENTIAL` (also with records of several lengths) and
  `RELATIVE`, in GnuCOBOL's formats, with `FILE STATUS`, `USE` and `WRITE ... ADVANCING`; `SORT`
  of files and of tables, with input and output procedures.
- **Functions:** `ABS`, `CHAR`, `CURRENT-DATE`, `DATE-OF-INTEGER`, `INTEGER`, `INTEGER-OF-DATE`,
  `INTEGER-PART`, `LENGTH`, `LOWER-CASE`, `MAX`, `MIN`, `MOD`, `NUMVAL`, `ORD`, `REM`, `REVERSE`,
  `SUM`, `TRIM`, `UPPER-CASE`, `WHEN-COMPILED`. A function whose number of digits depends on its
  arguments, such as `SUM`, can be computed with but not displayed directly.

Not taken, each an error with its line: `INDEXED` files, `MERGE`, floating point (`COMP-1`,
`COMP-2`), more than 18 digits, `OCCURS DEPENDING ON`, `RENAMES`, `DECIMAL-POINT IS COMMA`,
`ALPHABET`, national text, `ENTRY`, the screen and report sections, and `CALL`s of a C library.
An expression that would need more than 38 digits on the way is refused too.

### Where it differs from GnuCOBOL 3.2

The aim is the same output, byte for byte. These are left different on purpose; in most of them
GnuCOBOL 3.2 is the one that is wrong:

| | GnuCOBOL 3.2 | cobasm |
|---|---|---|
| `ADD` or `SUBTRACT ... ROUNDED` into a `COMP-3` item | doesn't round | rounds |
| `MOVE` of an unsigned number to a shorter `JUSTIFIED` item | keeps the left end | keeps the right end |
| `INSPECT ... TALLYING` with `LEADING` and `CHARACTERS` together | counts some twice | counts each once |
| comparing an item with a literal it can't hold, `IF X < -1000` for a `PIC 9V999` | can say yes | compares the values |
| `MOVE` of an edited item with `DB` to a number | loses the sign | keeps it |
| a number that is cut to zero | can stay minus zero | is zero |
| a last line exactly as long as the record, without a line end | read twice | read once |
| `REWRITE` of a relative record that isn't there | status 00 | status 23 |
| numbers that hold no digits, such as letters | depends on the statement | spaces count as zeros, the rest is undefined |

`ACCEPT ... FROM TIME`, `DATE` and the others give UTC: there is no time zone file in an empty
image.

## Tests

```
python3 tests/run.py -v                  # test programs and their outputs; needs as and ld
tests/cobolverse.sh                      # programs of the other cobolverse repositories
tests/gnucobol.sh                        # write the expected outputs with GnuCOBOL 3.2 (Docker)
python3 tests/fuzz.py --out DIR          # random programs ...
tests/against-gnucobol.sh DIR            # ... or any others, through GnuCOBOL 3.2 and cobasm
```

`tests/progs/*.cbl` have the output GnuCOBOL 3.2 prints for them next to them, and
`tests/errors/*.cbl` the message they have to be refused with. CI runs all of the above and:

- [crustsmith](https://github.com/cobolverse/crustsmith)'s random programs, with files, `SORT` and
  subprograms, and those of `tests/fuzz.py`, which are about editing, rounding and text;
- [cobol-conformance](https://github.com/cobolverse/cobol-conformance): of its 242 programs, one
  or more for each feature, 210 give the right answer and 32 are refused;
- the programs of cobol-bench, ourobol, [The Late Operator](https://github.com/cobolverse/late-operator)
  (a game, played from recordings), the preprocessor of [cobsql](https://github.com/cobolverse/cobsql),
  [cobolt](https://github.com/cobolverse/cobolt)'s line mapper and
  [cob_template](https://github.com/cobolverse/cob_template)'s program.

When a program prints something else than with GnuCOBOL,
[cobreduce](https://github.com/cobolverse/cobreduce) makes it small:
`cobreduce.py tests/differs.sh prog.cbl -o small.cbl`.

## The site

| Path | What |
|---|---|
| `assembler/COBAS.cbl` | an assembler and linker in COBOL, for the assembly cobasm writes: `cobas < prog.s > prog` |
| `machine/` | an x86-64 machine in Rust, for the browser (WebAssembly) and the command line. It can go back to any step |
| `site/cob/` | the COBOL that draws the board: `LAYOUT` works out where the bytes go, `SETTLE` flies them in, `RISE` says how far each stands out and whether it is glass, and `BYTE` and `BOARD` run on the graphics card. The rest is cob3d's: the blocks are a crowd of it |
| `site/app/` | the page: `program.js` from COBOL to a program, `machine.js`, `scene.js`, `editor.js`, `micro.js` and `app.js` |
| `site/examples/` | the programs it offers |
| `site/vendor/cob3d/` | [cob3d](https://github.com/cobolverse/cob3d) with [cobgl](https://github.com/cobolverse/cobgl) in it, unchanged; `VERSION` says from which commits |

```
sh site/build.sh _site                   # needs Rust with wasm32-unknown-unknown, as and ld
python3 -m http.server -d _site          # and open localhost:8000
node site/check.mjs _site                # visits it in Chrome, at desktop and phone size
python3 tests/assembler.py               # the assembler against GNU as and ld, the machine against your processor
tests/site-gnucobol.sh                   # the site's COBOL with GnuCOBOL
```

## Speed

The programs of [cobol-bench](https://github.com/cobolverse/cobol-bench), in milliseconds: the best
of five runs on a 4-CPU cloud VM (Dec 29, 2026), GnuCOBOL 3.2 with `-O2`. Both print the same.

| program | GnuCOBOL | cobasm | times as fast |
|---|---:|---:|---:|
| arith | 1,097 | 22.8 | 48 |
| matrix | 456 | 3.7 | 123 |
| money | 329 | 2.4 | 137 |
| packed | 692 | 22.9 | 30 |
| sieve | 545 | 6.9 | 79 |
| sort | 298 | 2.9 | 103 |
| strings | 430 | 32.1 | 13 |
| txn | 2,580 | 61.8 | 42 |
| geometric mean | | | 57 |
