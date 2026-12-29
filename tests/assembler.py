#!/usr/bin/env python3
"""The assembler (assembler/COBAS.cbl) and the machine (machine/), which the website runs, held to the real ones.

The assembler: every test program, the site's examples, the assembler itself, random programs, random instructions and
random section sizes must come out as the same bytes at the same addresses as from GNU as and ld. Compiled by cobasm,
it is assembled by itself, and the result must do it again. What it refuses, it must refuse with the right line.

The machine: every test program must print what GnuCOBOL printed for it, and lockstep runs programs and random
instructions on it and on this processor at once, comparing every register after every instruction.

    tests/assembler.py [--programs N] [--instructions N]     needs as, ld and cargo, on x86-64 Linux
"""
import argparse
import os
import random
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TOOLS = ROOT / "machine" / "target" / "release"

# Assembly it must refuse: the line it must name, and a word of the reason.
REFUSED = [
    ("\t.text\n\tfrob %rax\n", 2, "instruction"),
    ("\t.text\n\tmovq %rax\n", 2, "operands"),
    ("\t.text\nx:\nx:\n", 3, "twice"),
    ("\t.text\n\tmovq %rfx, %rax\n", 2, "register"),
    ("\t.text\n\n\tjmp nowhere\n", 3, "nowhere"),
    ("\t.text\n\tmovl $99999999999, %eax\n", 2, "too big"),
    ("\t.data\n\taddq $1, %rax\n", 2, ".text"),
    ("\t.text\n\tmovq (%rax,%rbx,3), %rax\n", 2, "scale"),
]


# These ask what time it is, and two clocks don't say the same.
CLOCKED = {"syscall", "site-guess"}


def run(*words, **more):
    return subprocess.run([str(w) for w in words], capture_output=True, **more)


def compiled(sources, out):
    """The assembly cobasm writes for some COBOL, or None if it refuses it."""
    return out if run(sys.executable, ROOT / "cobasm.py", "-I", sources[0].parent, *sources, "-S", "-o", out).returncode == 0 else None


def loaded(elf):
    """What a program is once it is loaded: where it begins, and each segment's flags, address, length and bytes."""
    entry, first, count = *struct.unpack_from("<QQ", elf, 24), struct.unpack_from("<H", elf, 56)[0]
    segments = []
    for i in range(count):
        kind, flags, offset, at, _, in_file, in_memory, _ = struct.unpack_from("<IIQQQQQQ", elf, first + 56 * i)
        # The first one is the headers, and ld writes as many as it needs.
        if kind == 1 and in_memory and offset:
            segments.append((flags, at, in_memory, elf[offset:offset + in_file]))
    return entry, segments


def gnu(source, tmp):
    """The program GNU as and ld make of it."""
    o, out = tmp / (source.stem + ".o"), tmp / (source.stem + ".gnu")
    subprocess.run(["as", source, "-o", o], check=True)
    subprocess.run(["ld", o, "-o", out], check=True, stderr=subprocess.DEVNULL)
    return out


def differs(cobas, source, tmp):
    """What is wrong with cobas's program for this source, or None."""
    theirs, r = loaded(gnu(source, tmp).read_bytes()), run(cobas, stdin=open(source))
    if r.returncode:
        return r.stderr.decode() or "it stopped with %d" % r.returncode
    ours = loaded(r.stdout)
    if theirs == ours:
        return None
    for a, b in zip(theirs[1], ours[1]):
        if a[:3] != b[:3]:
            return "a segment is %s and should be %s" % (b[:3], a[:3])
        for i, (x, y) in enumerate(zip(a[3], b[3])):
            if x != y:
                return "at %x: %02x and should be %02x" % (a[1] + i, y, x)
    return "it begins at %x with %d segments, and should at %x with %d" % (ours[0], len(ours[1]), theirs[0], len(theirs[1]))


def sections(seed):
    """Sections of odd sizes, for where they are put."""
    r = random.Random(seed)
    out = ["\t.globl _start", "\t.text", "_start:"] + ["\tnop"] * r.choice([1, 5, 63, 4000, 4090, 4096, 9000])
    out += ["\tleaq %s(%%rip), %%rax" % n for n in ("D", "R", "B")]
    for section, name in ((".rodata", "R"), (".data", "D"), (".bss", "B")):
        # cobasm aligns what it writes, and writes no empty ones.
        out.append("\t.section .rodata" if section == ".rodata" else "\t" + section)
        out += ["\t.balign %d" % r.choice([8, 16, 64]), name + ":", "\t.skip %d" % r.choice([1, 3, 8, 100, 4095, 4096, 4097, 20000])]
    return "\n".join(out) + "\n"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--programs", type=int, default=40, help="random programs from tests/fuzz.py")
    a.add_argument("--instructions", type=int, default=60, help="files of random instructions")
    o = a.parse_args()
    subprocess.run(["cargo", "build", "--quiet", "--release", "--bins"], cwd=ROOT / "machine", check=True)
    bad = []

    def report(what, results):
        wrong = [(n, w) for n, w in results if w]
        print("%s: %d of %d" % (what, len(results) - len(wrong), len(results)))
        for n, w in wrong[:10]:
            print("  FAIL %s: %s" % (n, w.strip()[:300]))
        bad.extend(wrong)

    with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor() as pool:
        tmp = Path(d)
        cobas = tmp / "cobas"
        subprocess.run([sys.executable, ROOT / "cobasm.py", ROOT / "assembler" / "COBAS.cbl", "-o", cobas], check=True)
        programs = {}
        for p in sorted((HERE / "progs").glob("*.cbl")):
            programs[p.stem] = [p, *sorted((HERE / "progs" / (p.stem + ".d")).glob("*"))]
        tests = list(programs)
        for p in [*sorted((ROOT / "site" / "examples").glob("*.cbl")), ROOT / "assembler" / "COBAS.cbl"]:
            programs["site-" + p.stem] = [p]
        run(sys.executable, HERE / "fuzz.py", "--out", tmp / "fuzz", "--seed", 7, "--programs", o.programs)
        for p in sorted((tmp / "fuzz").glob("*.cbl")):
            programs["random-" + p.stem] = [p]
        made = dict(zip(programs, pool.map(lambda n: compiled(programs[n], tmp / (n + ".s")), programs)))
        report("compiled", [(n, None if s else "cobasm refuses it") for n, s in made.items()])
        sources = [s for s in made.values() if s]
        report("programs assembled as GNU does", list(zip([s.stem for s in sources], pool.map(lambda s: differs(cobas, s, tmp), sources))))

        randoms, odd = [], []
        for i in range(o.instructions):
            f = tmp / ("instructions-%d.s" % i)
            f.write_bytes(run(sys.executable, ROOT / "machine" / "fuzz.py", i + 1).stdout)
            randoms.append(f)
        for i in range(o.instructions):
            f = tmp / ("sections-%d.s" % i)
            f.write_text(sections(i))
            odd.append(f)
        report("random instructions assembled as GNU does", list(zip([s.stem for s in randoms], pool.map(lambda s: differs(cobas, s, tmp), randoms))))
        report("random sections laid out as GNU does", list(zip([s.stem for s in odd], pool.map(lambda s: differs(cobas, s, tmp), odd))))

        source = made["site-COBAS"].read_bytes()
        again = tmp / "cobas2"
        again.write_bytes(run(cobas, input=source).stdout)
        again.chmod(0o755)
        report("it assembles itself, twice the same", [("COBAS", None if run(again, input=source).stdout == again.read_bytes() else "the second is another program")])

        def refuses(case):
            text, line, word = case
            r = run(cobas, input=text.encode(), cwd=tmp)
            said = (r.stderr + r.stdout).decode(errors="replace")
            return None if r.returncode and "line %d:" % line in said and word in said else "it said " + repr(said[:200])
        report("refused with the line and the reason", [(c[0].split("\n")[c[1] - 1].strip(), refuses(c)) for c in REFUSED])

        def prints(n):
            where = tmp / ("in-" + n)
            where.mkdir()
            r = run(TOOLS / "run", tmp / (n + ".gnu"), "one", "two x", cwd=where, input=b"", env={**os.environ, "COBASM_TEST": "it works"})
            return None if r.stdout == (HERE / "progs" / (n + ".out")).read_bytes() else "another output. " + r.stderr.decode()
        report("test programs right on the machine", list(zip(tests, pool.map(prints, tests))))

        def step(s):
            r = run(TOOLS / "lockstep", tmp / (s.stem + ".gnu"), 20_000, cwd=tmp)
            return (r.stdout + r.stderr).decode() or "it failed" if r.returncode else None
        same = [s for s in randoms + sources if not s.stem.startswith("random-") and s.stem not in CLOCKED]
        report("in step with this processor", list(zip([s.stem for s in same], pool.map(step, same))))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
