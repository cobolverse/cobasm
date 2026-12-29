#!/usr/bin/env python3
"""cobasm's tests.

progs/NAME.cbl is compiled with cobasm and run; its output must equal
progs/NAME.out, which GnuCOBOL 3.2 wrote for the same program
(regenerate with tests/gnucobol.sh). errors/NAME.cbl must fail to compile with
the message on its first line ("*> expect: ...").

    tests/run.py [-v]
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COBASM = os.path.join(HERE, "..", "cobasm.py")


def main():
    verbose = "-v" in sys.argv
    failed = 0
    count = 0
    with tempfile.TemporaryDirectory() as tmp:
        progs = os.path.join(HERE, "progs")
        for name in sorted(os.listdir(progs)):
            if not name.endswith(".cbl"):
                continue
            count += 1
            base = name[:-4]
            exe = os.path.join(tmp, base)
            more = os.path.join(progs, base + ".d")  # the other sources of this program
            more = [os.path.join(more, x) for x in sorted(os.listdir(more))] if os.path.isdir(more) else []
            r = subprocess.run([sys.executable, COBASM, os.path.join(progs, name)] + more + ["-o", exe],
                               capture_output=True, text=True)
            if r.returncode != 0:
                print("FAIL %s: did not compile\n%s" % (name, r.stderr))
                failed += 1
                continue
            run = subprocess.run([exe, "one", "two x"], capture_output=True, timeout=30, cwd=tmp,
                                 env=dict(os.environ, COBASM_TEST="it works"))
            want = open(os.path.join(progs, base + ".out"), "rb").read()
            if run.stdout != want:
                failed += 1
                print("FAIL %s: output differs from GnuCOBOL's" % name)
                got = run.stdout.decode("latin-1").splitlines()
                exp = want.decode("latin-1").splitlines()
                for k in range(max(len(got), len(exp))):
                    g = got[k] if k < len(got) else "<none>"
                    e = exp[k] if k < len(exp) else "<none>"
                    if g != e:
                        print("  line %d: want %r, got %r" % (k + 1, e, g))
            elif verbose:
                print("ok   %s" % name)
        errs = os.path.join(HERE, "errors")
        for name in sorted(os.listdir(errs)):
            if not name.endswith(".cbl"):
                continue
            count += 1
            path = os.path.join(errs, name)
            first = open(path).readline()
            want = first.split("expect:", 1)[1].strip()
            r = subprocess.run([sys.executable, COBASM, path, "-S", "-o", os.devnull],
                               capture_output=True, text=True)
            if r.returncode == 0 or want not in r.stderr:
                failed += 1
                print("FAIL %s: wanted an error with %r, got %r" % (name, want, r.stderr.strip()))
            elif verbose:
                print("ok   %s" % name)
    print("%d of %d tests passed" % (count - failed, count))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
