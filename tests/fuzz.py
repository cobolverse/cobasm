#!/usr/bin/env python3
"""Random programs for the statements crustsmith doesn't write (or writes
rarely): edited pictures, moves between every kind of item, rounding modes,
SIZE ERROR, STRING, UNSTRING, INSPECT, classes, SEARCH, quotients in sums.

  python3 tests/fuzz.py --out DIR --seed 1 --programs 50     write programs
  python3 tests/fuzz.py --check DIR                          run them through cobc and
                                                             cobasm and compare
  cobreduce.py "tests/differs.sh" prog.cbl                   make one that differs small
"""
import argparse
import os
import re
import random
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
COBASM = os.path.join(HERE, "..", "cobasm.py")
EDITED = """ZZ9 ZZZ9.99 -ZZ9.99 +ZZ9 ---9 ---9.99 +++9.9 $ZZ9.99 $$$9.99 $$,$$9.99 ZZ,ZZ9.99- ZZZ,ZZ9
***9.99 **,**9.99 9(5) 99/99/99 9B999 ZZZ ZZZ.ZZ ---,---.99 +9(3).9 ZZ9CR 9(3)- 9(3)+ Z(4)9V99 099 Z9B99
++++ ---- $$$$ .99 ***.** Z,ZZZ,ZZ9 -(5)9 +(4).99 ZZ/ZZ/99 $*,**9.99CR 990 Z0Z9""".split()


class Maker:
    def __init__(self, seed):
        self.r = random.Random(seed)
        self.data = []
        self.nums = []  # (name, digits, scale, signed, usage)
        self.texts = []  # (name, size)
        self.edits = []
        self.room = []  # digits before the point
        self.scale = []
        self.body = []

    def number(self, k):
        r = self.r
        usage = r.choice(["", "", "", "COMP-3", "COMP-3", "COMP", "COMP-5", "NATIVE", "SEP"])
        if usage == "NATIVE":
            u, digits = r.choice([("BINARY-LONG", 9), ("BINARY-DOUBLE", 18), ("BINARY-CHAR", 2),
                                  ("BINARY-SHORT", 4)])
            self.data.append("       01 N%d %s VALUE %d." % (k, u, r.randint(-99, 99)))
            self.nums.append(("N%d" % k, digits, 0, True, u))
            return
        digits = r.choice([1, 2, 3, 4, 5, 6, 7, 9, 11])
        scale = 0 if usage == "COMP-5" else r.choice([0, 0, 1, 2, 3])
        scale = min(scale, digits)
        signed = r.random() < 0.6 or usage == "SEP"
        pic = ("S" if signed else "") + ("9(%d)" % (digits - scale) if digits > scale else "")
        if scale:
            pic += "V9(%d)" % scale
        v = r.randint(0, 10 ** digits - 1)
        text = str(v)
        if scale:
            text = text.rjust(scale + 1, "0")
            text = text[:-scale] + "." + text[-scale:]
        if signed and r.random() < 0.5 and v:
            text = "-" + text
        clause = {"SEP": "SIGN %s SEPARATE" % r.choice(["LEADING", "TRAILING"])}.get(usage, usage)
        self.data.append("       01 N%d PIC %s %s VALUE %s." % (k, pic, clause, text))
        if r.random() < 0.25:
            # someone looks at the bytes, so they have to be there
            self.data.append("       01 V%d REDEFINES N%d PIC X." % (k, k))
        self.nums.append(("N%d" % k, digits, scale, signed, usage))

    def program(self, name):
        r = self.r
        for k in range(8):
            self.number(k)
        for k in range(4):
            n = r.choice([1, 3, 5, 8, 12, 20])
            v = r.choice(["AB,CD,,E", "  12.5 ", "-7", "00100", "A B  C", "xYz", "1,234", "AAABAA", "+3.25"])
            self.data.append('       01 T%d PIC X(%d) VALUE "%s".' % (k, n, v[:n]))
            self.texts.append(("T%d" % k, n))
        for k in range(6):
            p = r.choice(EDITED)
            self.data.append("       01 E%d PIC %s%s." % (k, p, " BLANK WHEN ZERO" if r.random() < 0.1
                                                          and "*" not in p else ""))
            self.edits.append("E%d" % k)
            whole = re.split(r"[.V]", re.sub(r"(.)\((\d+)\)", lambda m: m[1] * int(m[2]), p))[0]
            self.scale.append(len(re.findall("[9Z*+$-]", re.sub(
                r"(.)\((\d+)\)", lambda m: m[1] * int(m[2]), p))) - len(re.findall("[9Z*+$-]", whole)))
            floats = max(whole.count(c) for c in "+-$")
            self.room.append(len(re.findall("[9Z*]", whole)) + max(0, floats - 1))
        self.data.append("       01 J PIC X(12) JUSTIFIED RIGHT.")
        self.data.append("       01 P PIC 99 VALUE 1.")
        self.data.append("       01 C1 PIC 9(3). 01 C2 PIC 9(3).".replace(". 01", ".\n       01"))
        for _ in range(40):
            getattr(self, r.choice(["move", "move", "edit", "edit", "compute", "compute", "quotient",
                                    "string", "unstring", "inspect", "classes", "compare",
                                    "divide", "slice"]))()
        out = ["       IDENTIFICATION DIVISION.", "       PROGRAM-ID. %s." % name,
               "       DATA DIVISION.", "       WORKING-STORAGE SECTION."] + self.data
        out += ["       PROCEDURE DIVISION."] + self.body + ["           STOP RUN.", ""]
        return "\n".join(out)

    def say(self, *lines):
        for x in lines:
            while len(x) > 60:
                k = x.rfind(" ", 0, 60)
                if x[:k].count('"') % 2:
                    k = x.rfind(" ", 0, x.rfind('"', 0, k))
                self.body.append("           " + x[:k])
                x = "    " + x[k:].strip()
            self.body.append("           " + x)

    def show(self, name):
        self.say('DISPLAY "%d[" %s "]"' % (len(self.body), name))

    def num(self, pred=lambda n: True):
        c = [n for n in self.nums if pred(n)]
        return self.r.choice(c or self.nums)

    def literal(self):
        r = self.r
        v = r.choice([0, 1, 7, 10, 99, 123, 1000, 54321])
        t = r.choice(["%d" % v, "-%d" % (v + 1), "%d.5" % v, "%d.125" % v, "-0.%02d" % (v % 99 + 1)])
        return t

    def move(self):
        r = self.r
        kind = r.randrange(6)
        if kind == 0:
            d = self.num()[0]
            self.say("MOVE %s TO %s" % (self.num()[0], d))
        elif kind == 1:
            d = self.num()[0]
            self.say("MOVE %s TO %s" % (self.literal(), d))
        elif kind == 2:
            d = self.num()[0]
            # text that is no number leaves digits that aren't any
            t = r.choice(self.texts)
            v = r.choice(["12.5", "-7", " 42", "00100", "+3.25", "9", "1,234", "77-", "0"])
            if len(v) > t[1]:
                return
            self.say('MOVE "%s" TO %s' % (v, t[0]), "MOVE %s TO %s" % (t[0], d))
        elif kind == 3:
            n = self.num(lambda n: n[2] == 0)
            d = r.choice(self.texts)[0] if r.random() < 0.6 else "J"
            if n[2]:
                return
            self.say("MOVE %s TO %s" % (n[0], d))
        elif kind == 4:
            d = r.choice([r.choice(self.texts)[0], "J"])
            self.say("MOVE %s TO %s" % (r.choice([r.choice(self.texts)[0], '"HELLO, WORLD"', '"A"',
                                                  "SPACES", 'ALL "xy"', "ZEROS"]), d))
        else:
            d = self.num()[0]
            self.say("MOVE %s TO %s" % (r.choice(self.edits), d))
        self.show(d)

    def edit(self):
        r = self.r
        k = r.randrange(len(self.edits))
        d = self.edits[k]
        # a number that is too big loses digits, and then GnuCOBOL 3.2 writes
        # zeros where the picture has spaces: keep to those that fit
        # (nor one that is cut to nothing, whose sign it keeps in some pictures)
        fits = [n for n in self.nums if n[1] - n[2] <= self.room[k] and (
            n[2] <= self.scale[k] or not n[3]) and (
                n[4][:3] in ("", "SEP") or n[4] == "COMP-3")] or [("ZERO", 1, 0)]
        lits = [x for x in (self.literal() for _ in range(9))
                if len(x.lstrip("-").split(".")[0]) <= self.room[k] and x[:3] != "-0."
                and len(x.partition(".")[2]) <= self.scale[k]] or ["ZERO"]
        n = r.choice(fits)
        if r.random() < 0.3 and n[1] - n[2] < self.room[k]:
            self.say("COMPUTE %s ROUNDED = %s * %s" % (
                d, n[0], r.choice(["1", "-1", "2.5", "0.125", "-0.01", "9.99"])))
        else:
            self.say("MOVE %s TO %s" % (r.choice([n[0], n[0], r.choice(lits), "ZERO"]), d))
        self.show(d)

    MODES = ["", "", "ROUNDED", "ROUNDED", "ROUNDED MODE IS NEAREST-EVEN",
             "ROUNDED MODE IS NEAREST-TOWARD-ZERO", "ROUNDED MODE IS AWAY-FROM-ZERO",
             "ROUNDED MODE IS TOWARD-GREATER", "ROUNDED MODE IS TOWARD-LESSER",
             "ROUNDED MODE IS TRUNCATION"]

    def small(self):
        return self.num(lambda n: n[1] <= 7)[0]

    def compute(self):
        r = self.r
        d = self.num()[0]
        a, b, c = self.small(), self.small(), r.choice([self.small(), self.literal()])
        e = r.choice(["%s + %s", "%s - %s", "%s * %s", "%s + %s * 3", "(%s - %s) * 0.25"]) % (a, b)
        if r.random() < 0.4:
            e += " %s %s" % (r.choice("+-"), c)
        if r.random() < 0.3:
            e = "(%s) / %s" % (e, r.choice(["8", "3", "0.7", "-12", "100"]))
        mode = r.choice(self.MODES)
        line = "COMPUTE %s %s = %s" % (d, mode, e)
        if r.random() < 0.5:
            self.say(line, '    ON SIZE ERROR DISPLAY "SIZE"', '    NOT SIZE ERROR DISPLAY "FITS"',
                     "END-COMPUTE")
        elif r.random() < 0.3:
            v = r.choice(["ADD %s TO %s", "SUBTRACT %s FROM %s", "MULTIPLY %s BY %s"]) % (a, d)
            # GnuCOBOL 3.2 forgets to round a sum in COMP-3
            packed = [n for n in self.nums if n[0] == d][0][4] == "COMP-3"
            self.say(v + (" ROUNDED" if r.random() < 0.5 and not packed else ""))
        else:
            self.say(line)
        self.show(d)

    def quotient(self):
        r = self.r
        a, b, c = self.small(), self.small(), self.small()
        d = self.num()[0]
        e = r.choice(["%s / %s * %s", "%s / %s + %s", "%s * %s / 7", "%s / %s / %s", "%s / 3 * %s",
                      "%s / %s - %s / 3", "(%s + 1) / (%s * %s + 1)"])
        e = e.replace("%s", "{}").format(*[a, b, c][:e.count("%s")])
        self.say("COMPUTE %s %s = %s" % (d, r.choice(["", "ROUNDED"]), e),
                 '    SIZE ERROR DISPLAY "SIZE"', "END-COMPUTE")
        self.show(d)

    def divide(self):
        a, b = self.small(), self.small()
        q, m = self.num()[0], self.num()[0]
        if q == m:
            return
        self.say("DIVIDE %s BY %s GIVING %s REMAINDER %s" % (a, b, q, m),
                 '    ON SIZE ERROR DISPLAY "SIZE"', "END-DIVIDE")
        self.show(q)
        self.show(m)

    def string(self):
        r = self.r
        t = r.choice(self.texts)[0]
        others = [x[0] for x in self.texts if x[0] != t]  # not over itself: that is undefined
        srcs = []
        for _ in range(r.randint(1, 4)):
            x = r.choice(['"abc"', '","', r.choice(others), "SPACE"] +
                         [n[0] for n in self.nums if n[4] in ("", "SEP") and not n[3]][:2])
            # not a signed item: GnuCOBOL can leave a minus on a zero in it
            srcs.append("%s DELIMITED BY %s" % (x, r.choice(["SIZE", "SIZE", "SPACE", '","', '"BA"'])))
        self.say("MOVE %d TO P" % r.randint(0, 6))
        self.say("STRING " + " ".join(srcs), "    INTO %s WITH POINTER P" % t,
                 '    ON OVERFLOW DISPLAY "OVER"', "END-STRING")
        self.show(t)
        self.show("P")

    def unstring(self):
        r = self.r
        s = r.choice(self.texts)[0]
        into = [x[0] for x in self.texts if x[0] != s] + [self.num()[0]]
        r.shuffle(into)
        into = into[:r.randint(1, 3)]
        delim = r.choice(["DELIMITED BY \",\"", "DELIMITED BY ALL SPACES", 'DELIMITED BY "," OR ALL " "',
                          'DELIMITED BY "AA"', ""])
        parts = []
        if any(x[0] == "N" for x in into):
            delim = 'DELIMITED BY "," OR ALL " "'  # so that only digits get to the number
            self.say('MOVE "%s" TO %s' % (r.choice(["12,7,45", "9 8 7", "123456789", "4,,5"]), s))
        for x in into:
            parts.append(x + (" DELIMITER IN J COUNT IN C1" if delim and r.random() < 0.4 else ""))
        self.say("MOVE %d TO P" % r.randint(1, 3), "MOVE 0 TO C2")
        self.say("UNSTRING %s %s" % (s, delim), "    INTO " + " ".join(parts),
                 "    WITH POINTER P TALLYING IN C2", '    ON OVERFLOW DISPLAY "OVER"', "END-UNSTRING")
        for x in into + ["J", "C1", "C2", "P"]:
            self.show(x)

    def inspect(self):
        r = self.r
        t = r.choice(self.texts)[0]
        x = r.choice(['"A"', '"AA"', '" "', '","', "SPACE", '"1"', "ZERO"])
        where = r.choice(["", "", ' BEFORE INITIAL ","', ' AFTER INITIAL "B"', ' BEFORE " "'])
        kind = r.randrange(5)
        if kind == 0:
            self.say("MOVE 0 TO C1", "INSPECT %s TALLYING C1 FOR %s %s%s" % (
                t, r.choice(["ALL", "LEADING", "TRAILING"]), x, where))
            self.show("C1")
            return
        if kind == 1:
            self.say("MOVE 0 TO C1", "INSPECT %s TALLYING C1 FOR CHARACTERS%s" % (t, where))
            self.show("C1")
            return
        if kind == 2:
            y = '"##"' if x == '"AA"' else '"#"'
            self.say("INSPECT %s REPLACING %s %s BY %s%s" % (
                t, r.choice(["ALL", "LEADING", "FIRST", "TRAILING"]), x, y, where))
        elif kind == 3:
            self.say('INSPECT %s REPLACING ALL "A" BY "B" ALL "B" BY "C"%s ALL "AB" BY "zz"' % (t, where))
        else:
            self.say('INSPECT %s CONVERTING "ABCxyz" TO "abcXYZ"%s' % (t, where))
        self.show(t)

    def classes(self):
        r = self.r
        x = r.choice(self.texts)[0] if r.random() < 0.7 else self.num(lambda n: n[4] == "" or n[4] == "COMP-3" and not n[3])[0]
        c = r.choice(["NUMERIC", "ALPHABETIC", "ALPHABETIC-LOWER", "NOT NUMERIC"])
        if x[0] == "N":
            c = "NUMERIC"
        self.say('IF %s IS %s DISPLAY "Y" ELSE DISPLAY "N" END-IF' % (x, c))

    def compare(self):
        r = self.r
        a, b = self.num()[0], r.choice([self.num()[0], self.literal(), "ZERO"])
        n = self.num(lambda n: n[1] - n[2] > 4 and n[3])
        if b[0] in "-0123456789":  # GnuCOBOL 3.2 has 8.016 < -1000 when the item can't hold -1000
            if not n[3] or n[1] - n[2] < 5:
                return
            a = n[0]
        if r.random() < 0.4:
            a, b = r.choice(self.texts)[0], r.choice([r.choice(self.texts)[0], '"AB"', "SPACES", '"00100"'])
        self.say('IF %s %s %s DISPLAY "Y" ELSE DISPLAY "N" END-IF' % (
            a, r.choice(["=", "<", ">", ">=", "<=", "NOT ="]), b))

    def slice(self):
        r = self.r
        t, n = r.choice(self.texts)
        self.say("MOVE %d TO P" % r.randint(1, n))
        self.say("MOVE %s TO %s(P:1)" % (r.choice(['"#"', "T0(1:1)"]), t))
        self.show("%s(P:)" % t)


def check(where, cobc, show, most_refused, text):
    """Run every program in a folder; how many of them went wrong. NAME.out next to NAME.cbl is
    what it has to print, and where there is none, what it prints with cobc."""
    where = os.path.abspath(where)
    files = sorted(f[:-4] for f in os.listdir(where) if f.endswith(".cbl"))
    copies = ["-I", os.path.join(where, "copy")] if os.path.isdir(os.path.join(where, "copy")) else []

    def one(name):
        """What is wrong with it, and whether that is only that cobasm refuses it"""
        src = os.path.join(where, name + ".cbl")
        out, trim = [], bytes
        known = os.path.join(where, name + ".out")
        if os.path.exists(known):
            out.append(open(known, "rb").read().split(b"\n"))
            trim = bytes.rstrip  # an editor may have cut the spaces at the end of a line
        for build in ([cobc, "-x"], [sys.executable, COBASM])[len(out):]:
            with tempfile.TemporaryDirectory() as tmp:  # each starts without the other's files
                exe = os.path.join(tmp, "prog")
                r = subprocess.run(build + copies + ["-o", exe, src], capture_output=True, text=True)
                if r.returncode:
                    if build[0] == cobc:
                        return None, None  # cobc refuses it, so there is nothing to compare
                    return r.stderr.strip()[-200:], ": error: " in r.stderr
                try:
                    r = subprocess.run([exe], capture_output=True, input=text, timeout=20, cwd=tmp)
                except subprocess.TimeoutExpired:
                    return "%s's does not stop" % os.path.basename(build[-1]), False
                out.append(r.stdout.split(b"\n"))
        for k, (a, b) in enumerate(zip(*out)):
            if trim(a) != trim(b):
                return "line %d: wanted %r, cobasm says %r" % (k + 1, a, b), False
        return (None if len(out[0]) == len(out[1]) else "one of them stopped early"), False

    bad = refused = skipped = 0
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        for name, (what, no) in zip(files, pool.map(one, files)):
            skipped += no is None
            if what:
                refused += no
                bad += not no
                if not no and bad <= show or no and refused <= show:
                    print("%s: %s" % (name, what))
    print("%d programs: %d agree, %d refused, %d wrong%s" % (
        len(files), len(files) - bad - refused - skipped, refused, bad,
        ", %d are not for cobc" % skipped if skipped else ""))
    return bad or refused > most_refused


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", metavar="DIR", help="write programs here")
    ap.add_argument("--check", metavar="DIR", help="compare cobc and cobasm on the programs here")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--programs", type=int, default=50)
    ap.add_argument("--cobc", default="cobc")
    ap.add_argument("--input", default="", metavar="TEXT", help="what they read from standard input")
    ap.add_argument("--refused", type=int, default=0, metavar="N",
                    help="how many programs cobasm may refuse")
    ap.add_argument("--show", type=int, default=10)
    a = ap.parse_args()
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        for k in range(a.programs):
            name = "FZ%d" % (a.seed + k)
            with open(os.path.join(a.out, name + ".cbl"), "w") as f:
                f.write(Maker(a.seed + k).program(name))
    if a.check:
        return 1 if check(a.check, a.cobc, a.show, a.refused, a.input.encode()) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
