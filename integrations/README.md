# cobasm in the other cobolverse repositories

Those repositories are public and this one isn't yet, so what they need waits here. Once this one
is public, `integrations/apply.sh REPOSITORY CHECKOUT` puts each patch into a checkout with the
newest commit of `main`; open a pull request there from it.

| Patch | What it does | Made against | Tried on 2026-12-29 |
|---|---|---|---|
| `cobol-bench` | cobasm as a compiler in the benchmark | af39b42 | all 8 programs right; the published numbers need one full run |
| `cobol-conformance` | cobasm on the scoreboard | 71e40fa | 210 of 242 features, 32 refused, none wrong; 15 of 15 tier tests |
| `cobolt` | cobasm's assembly in the compiler explorer, each line next to its COBOL | 122121b | all 9 examples compile, run and are mapped |
| `ourobol` | `make BOOT=cobasm`: bootstrap without GnuCOBOL or gcobol, and a third compiler for `make ddc` | ecb68f6 | reaches the fixpoint; 41 of 41 tests |
| `crustsmith` | `--compat cobasm`: everything but `REDEFINES` | daa52a1 | its tests pass |

The `cobolt` patch changes a workflow, which is a protected path there: its pull request needs the
label `approved: protected-paths`.

Also waiting:

- `catalog.txt`: the line for `data/projects.dat` of cobolverse.github.io, and with the same words
  an entry for `data/resources.json` of Awesome-COBOL.
- [corn](https://github.com/cobolverse/corn) and [cobol-mcp](https://github.com/cobolverse/cobol-mcp)
  could offer cobasm as a compiler. Both promise what they do in a spec, so that starts with one.
- The table "Where it differs from GnuCOBOL 3.2" in the README has candidates for the
  [bug museum](https://github.com/cobolverse/bug-museum).
