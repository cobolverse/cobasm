#!/usr/bin/env python3
"""cobasm: a COBOL compiler that writes x86-64 assembly.

    cobasm.py prog.cbl -o prog        # compile, assemble (as) and link (ld)
    cobasm.py prog.cbl -S -o prog.s   # stop at the assembly

The output is a static Linux x86-64 binary with no C library and no runtime:
every CALL of a C library function that cobasm knows (socket, recv, epoll_wait,
fork, ...) becomes the Linux system call itself, with the C library's return
convention (-1 on failure) kept, so a program written against the C library runs
unchanged.

One file, Python 3 standard library only. The COBOL it takes is a subset; see
README.md. Anything outside it is a compile error with a line number, never a
silent guess.
"""
import argparse
import hashlib
import struct
import os
import re
import subprocess
import sys
import tempfile
import time
from math import gcd

__version__ = "0.2.0"


class CobolError(Exception):
    def __init__(self, msg, line=None):
        super().__init__(msg)
        self.line = line


# ---------------------------------------------------------------------------
# source: fixed or free format into logical lines
# ---------------------------------------------------------------------------

def strip_inline_comment(code):
    """Remove a floating '*>' comment that is not inside a literal."""
    q = None
    i = 0
    while i < len(code):
        c = code[i]
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "*" and code[i + 1:i + 2] == ">":
            return code[:i]
        i += 1
    return code


def open_quote(text):
    """The quote character left open at the end of text, or None."""
    q = None
    for c in text:
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
    return q


class Line(int):
    """A line number that knows the copybook it is in."""
    file = None

    @staticmethod
    def of(n, file):
        n = Line(n)
        n.file = file
        return n


class Directives:
    """>>IF, >>EVALUATE and >>DEFINE, and Micro Focus's $IF and $SET: which
    lines of a source count."""

    def __init__(self, defines=None):
        self.vars = dict(defines or {})
        self.stack = []  # [this branch counts, one has counted already, subject, outer counts]

    @property
    def on(self):
        return all(x[0] for x in self.stack)

    def value(self, text):
        text = text.strip()
        if text[:1] in "\"'" and text[-1:] == text[:1] and len(text) > 1:
            return text[1:-1]
        if re.fullmatch(r"[+-]?\d+", text):
            return int(text)
        return self.vars.get(text.upper())

    def condition(self, text, n):
        m = re.fullmatch(r"(\S+)\s+(?:IS\s+)?(NOT\s+)?(?:DEFINED|SET)", text, re.I)
        if m:
            return (m[1].upper() in self.vars) != bool(m[2])
        m = re.fullmatch(r"(\S+)\s+(?:IS\s+)?(NOT\s+)?(<=|>=|<>|=|<|>|EQUAL(?:\s+TO)?|"
                         r"GREATER(?:\s+THAN)?|LESS(?:\s+THAN)?)\s+(.+)", text, re.I)
        if not m:
            raise CobolError("cannot read the condition %r" % text, n)
        a, b = self.value(m[1]), self.value(m[4])
        op = {"E": "=", "G": ">", "L": "<"}.get(m[3][0].upper(), m[3])
        if a is None or b is None or type(a) is not type(b):
            yes = op == "<>"
        else:
            yes = {"=": a == b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b, "<>": a != b}[op]
        return yes != bool(m[2])

    def line(self, text, n):
        """Take a directive, without its >> or $."""
        text = strip_inline_comment(text).strip().rstrip(".").strip()
        word, _, rest = text.partition(" ")
        word, rest = word.upper(), rest.strip()
        if word == "IF":
            yes = self.on and self.condition(rest, n)
            self.stack.append([yes, yes, None])
        elif word == "EVALUATE":
            self.stack.append([False, not self.on, rest])
        elif word in ("ELSE", "ELIF", "ELSE-IF", "WHEN"):
            if not self.stack:
                raise CobolError(">>%s without >>IF" % word, n)
            top = self.stack[-1]
            if word == "WHEN" and rest.upper() != "OTHER":
                yes = self.value(top[2]) == self.value(rest) if top[2].upper() != "TRUE" else \
                    self.condition(rest, n)
            else:
                yes = word in ("ELSE", "WHEN") or self.condition(rest, n)
            top[0] = yes and not top[1]
            top[1] = top[1] or yes
        elif word in ("END-IF", "END-EVALUATE", "END"):
            if not self.stack:
                raise CobolError(">>%s without >>IF" % word, n)
            self.stack.pop()
        elif not self.on:
            return None
        elif word in ("DEFINE", "SET"):
            # Micro Focus writes $SET CONSTANT NAME(VALUE)
            m = re.match(r"(?:CONSTANT\s+)?([^\s(]+)\s*(?:AS\s+)?(.*)", rest, re.I)
            if word == "SET" and not re.match("CONSTANT", rest, re.I):
                return None  # a compiler option of Micro Focus
            name, what = m[1].upper(), re.sub(r"\s+OVERRIDE$", "", m[2], flags=re.I).strip()
            if what.upper() == "OFF":
                self.vars.pop(name, None)
            elif what.upper() != "PARAMETER":
                self.vars[name] = self.value(what.strip("()"))
        elif word == "SOURCE":
            return "FREE" in rest.upper().split()
        return None  # LISTING, PAGE, TURN and so on change nothing here


LISTING_WORDS = re.compile(r"\s*(EJECT|SKIP[123]|TITLE\s+(\"[^\"]*\"|'[^']*')|\*(CONTROL|CBL)\b.*)\s*\.?\s*$",
                           re.I)


def read_source(text, free=False, directives=None, file=None):
    lines = []  # (lineno, code)
    raw = text.split("\n")
    d = directives or Directives()
    depth = len(d.stack)
    if not free:
        for ln in raw[:5]:
            if ">>SOURCE" in ln.upper() and "FREE" in ln.upper():
                free = True
    for n, line in enumerate(raw, 1):
        if file:
            n = Line.of(n, file)
        line = line.rstrip("\r").expandtabs(8)
        s = line.strip()
        if s.startswith(">>") or s.startswith("$") and (free or len(line) - len(line.lstrip()) in (0, 6, 7)):
            now = d.line(s.lstrip(">$").strip(), n)
            if now is not None:
                free = now
            continue
        if not d.on:
            continue
        if free:
            if s.startswith("*>"):
                continue
            lines.append((n, strip_inline_comment(line)))
            continue
        if len(line) < 7:
            continue
        ind = line[6]
        code = line[7:72]
        if ind in "*/":
            continue
        if ind in "dD":
            continue
        if LISTING_WORDS.match(line[6:72]):
            continue
        if ind == "-":
            if not lines:
                raise CobolError("continuation line with nothing to continue", n)
            pn, prev = lines[-1]
            q = open_quote(prev)
            body = code.lstrip()
            if q:
                # an open literal runs to column 72; the continuation
                # resumes after its own opening quote
                prev = prev.ljust(65)
                if not body.startswith(q):
                    raise CobolError("continued literal must restart with a quote", n)
                lines[-1] = (pn, prev + body[1:])
            else:
                lines[-1] = (pn, prev.rstrip() + body)
            continue
        if ind != " ":
            raise CobolError("unknown indicator %r in column 7" % ind, n)
        lines.append((n, strip_inline_comment(code)))
    if len(d.stack) > depth:
        raise CobolError(">>IF without >>END-IF", len(raw))
    return lines


# ---------------------------------------------------------------------------
# tokens
# ---------------------------------------------------------------------------

class Tok:
    __slots__ = ("kind", "val", "raw", "line", "sp")

    def __init__(self, kind, val, raw, line, sp):
        self.kind = kind  # word str hex num punct
        self.val = val
        self.raw = raw
        self.line = line
        self.sp = sp  # preceded by white space

    def __repr__(self):
        return "Tok(%s,%r)" % (self.kind, self.val)

    def is_(self, *words):
        return self.kind in ("word", "punct") and self.val in words


TOKEN_RE = re.compile(r"""
    (?P<ws>[\s,;]+(?=\s|$)|\s+)
  | (?P<hex>[Xx](?P<hq>["'])(?P<hx>[0-9A-Fa-f]*)(?P=hq))
  | (?P<str>"(?:[^"]|"")*"|'(?:[^']|'')*')
  | (?P<num>[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?![A-Za-z0-9-]*[A-Za-z]))
  | (?P<word>[A-Za-z0-9][A-Za-z0-9_-]*[A-Za-z0-9_]|[A-Za-z0-9])
  | (?P<period>\.(?=\s|$))
  | (?P<op>\*\*|<=|>=|<>|[()+\-*/=<>:&,;])
""", re.X)


PIC_RE = re.compile(r"\s*(\S*[^\s.,;])")


def tokenize(lines):
    toks = []
    for n, code in lines:
        pos = 0
        sp = True
        while pos < len(code):
            if toks and toks[-1].kind == "word" and (
                    toks[-1].val in ("PIC", "PICTURE") or toks[-1].val == "IS" and len(toks) > 1
                    and toks[-2].val in ("PIC", "PICTURE")):
                m = PIC_RE.match(code, pos)
                if m and m.group(1).upper() != "IS":
                    toks.append(Tok("pic", m.group(1), m.group(1), n, True))
                    pos = m.end()
                    sp = False
                    continue
            m = TOKEN_RE.match(code, pos)
            if not m:
                raise CobolError("cannot read %r" % code[pos:pos + 20], n)
            kind = m.lastgroup
            text = m.group(0)
            pos = m.end()
            if kind == "ws":
                sp = True
                continue
            if kind == "hex":
                hx = m.group("hx")
                if len(hx) % 2:
                    raise CobolError("odd number of hex digits", n)
                toks.append(Tok("str", bytes.fromhex(hx), text, n, sp))
            elif kind == "str":
                q = text[0]
                body = text[1:-1].replace(q + q, q)
                toks.append(Tok("str", body.encode("latin-1"), text, n, sp))
            elif kind == "num":
                # a sign belongs to the number only after a space or "("
                if text[0] in "+-" and not sp and toks and toks[-1].val != "(":
                    toks.append(Tok("punct", text[0], text[0], n, sp))
                    text = text[1:]
                    sp = False
                toks.append(Tok("num", text, text, n, sp))
            elif kind == "word":
                toks.append(Tok("word", text.upper(), text, n, sp))
            elif kind == "period":
                toks.append(Tok("punct", ".", ".", n, sp))
            else:
                if text in ",;":
                    sp = True
                    continue
                toks.append(Tok("punct", text, text, n, sp))
            sp = False
    return toks


# ---------------------------------------------------------------------------
# COPY and REPLACE
# ---------------------------------------------------------------------------

class Library:
    """Finds copybooks, and puts them in the place of COPY."""

    def __init__(self, folders, free=False, directives=None):
        self.folders = folders
        self.free = free
        self.directives = directives
        self.open = []

    def find(self, name, line):
        names = [name + ext for ext in ("", ".cpy", ".CPY", ".cbl", ".CBL", ".cob", ".COB")]
        names += [n.lower() for n in names]
        for folder in self.folders:
            for n in names:
                path = os.path.join(folder, n)
                if os.path.isfile(path):
                    return path
        raise CobolError("no copybook %s in %s (-I adds a folder)" % (
            name, ", ".join(f or "." for f in self.folders)), line)

    def read(self, path, line):
        if path in self.open:
            raise CobolError("%s copies itself" % path, line)
        self.open.append(path)
        with open(path, encoding="latin-1") as f:
            toks = tokenize(read_source(f.read(), self.free, self.directives, path))
        toks = self.expand(toks)
        self.open.pop()
        return toks

    @staticmethod
    def pseudo(toks, i):
        """==text== at i, or one word, literal or name: (tokens, where it ends)"""
        def fence(k):
            return k + 1 < len(toks) and toks[k].is_("=") and toks[k + 1].is_("=") and \
                not toks[k + 1].sp
        if i >= len(toks):
            raise CobolError("REPLACING ends too early", toks[-1].line)
        if not fence(i):
            j = i + 1
            while j + 1 < len(toks) and toks[j].is_("OF", "IN"):
                j += 2
            return toks[i:j], j
        j = i + 2
        while not fence(j):
            j += 1
            if j >= len(toks):
                raise CobolError("== without its other ==", toks[i].line)
        return toks[i + 2:j], j + 2

    def pairs(self, toks, i):
        out = []
        while i < len(toks) and not toks[i].is_("."):
            part = None
            if toks[i].is_("LEADING", "TRAILING"):
                part = toks[i].val
                i += 1
            a, i = self.pseudo(toks, i)
            if i >= len(toks) or not toks[i].is_("BY"):
                raise CobolError("REPLACING needs BY", toks[min(i, len(toks) - 1)].line)
            b, i = self.pseudo(toks, i + 1)
            if not a:
                raise CobolError("REPLACING nothing", toks[min(i, len(toks) - 1)].line)
            out.append((part, a, b))
        return out, i + 1

    @staticmethod
    def replace(toks, pairs):
        """The tokens with the pairs replaced, read again: a replacement can be
        a piece of a word."""
        if not pairs:
            return toks
        def key(t):
            return t.val if t.kind != "pic" else t.raw.upper()
        out = []
        i = 0
        while i < len(toks):
            for part, a, b in pairs:
                if part:
                    word, new = a[0].raw.upper(), b[0].raw if b else ""
                    t = toks[i]
                    if t.kind != "word" or len(t.raw) < len(word):
                        continue
                    if part == "LEADING" and t.raw.upper().startswith(word):
                        out.append((new + t.raw[len(word):], t.sp, t.line))
                    elif part == "TRAILING" and t.raw.upper().endswith(word):
                        out.append((t.raw[:len(t.raw) - len(word)] + new, t.sp, t.line))
                    else:
                        continue
                    i += 1
                    break
                if [key(t) for t in toks[i:i + len(a)]] == [key(t) for t in a]:
                    for k, t in enumerate(b):
                        out.append((t.raw, t.sp if k else toks[i].sp, toks[i].line))
                    i += len(a)
                    if not b and i < len(toks):
                        out.append(("", True, toks[i - 1].line))
                    break
            else:
                out.append((toks[i].raw, toks[i].sp, toks[i].line))
                i += 1
        lines = []
        for raw, sp, line in out:
            if lines and lines[-1][0] is line:
                lines[-1][1].append((" " if sp else "") + raw)
            else:
                lines.append((line, [(" " if sp else "") + raw]))
        return tokenize([(n, "".join(x) + " ") for n, x in lines])

    def expand(self, toks):
        if not any(t.is_("COPY", "REPLACE") for t in toks):
            return toks
        out = []
        start = 0  # of the tokens a REPLACE counts for
        active = []
        i = 0
        while i < len(toks):
            t = toks[i]
            if t.is_("COPY"):
                name = toks[i + 1]
                i += 2
                text = name.val.decode("latin-1") if name.kind == "str" else name.raw
                if i < len(toks) and toks[i].is_("OF", "IN"):
                    lib = toks[i + 1]
                    where = lib.val.decode("latin-1") if lib.kind == "str" else lib.raw
                    i += 2
                    if any(os.path.isdir(os.path.join(f, where)) for f in self.folders):
                        text = os.path.join(where, text)
                if i < len(toks) and toks[i].is_("SUPPRESS"):
                    i += 1
                pairs = []
                if i < len(toks) and toks[i].is_("REPLACING"):
                    pairs, i = self.pairs(toks, i + 1)
                elif i < len(toks) and toks[i].is_("."):
                    i += 1
                else:
                    raise CobolError("COPY %s needs a full stop" % text, t.line)
                out += self.replace(self.read(self.find(text, t.line), t.line), pairs)
            elif t.is_("REPLACE"):
                out[start:] = self.replace(out[start:], active)
                start = len(out)
                if toks[i + 1].is_("OFF"):
                    active, i = [], i + 3
                else:
                    active, i = self.pairs(toks, i + 1)
            else:
                out.append(t)
                i += 1
        out[start:] = self.replace(out[start:], active)
        return out


def programs(toks):
    """The tokens of each program: programs that follow each other or are
    contained in one another, in the order they begin."""
    out = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t.is_("IDENTIFICATION", "ID") and i + 1 < len(toks) and toks[i + 1].is_("DIVISION"):
            out.append([])
        elif t.is_("END") and i + 1 < len(toks) and toks[i + 1].is_("PROGRAM"):
            i += 3
            if i < len(toks) and toks[i].is_("."):
                i += 1
            continue
        if not out:
            out.append([])
        out[-1].append(t)
        i += 1
    return out or [[]]


def constants(toks):
    """Level 78, and 01 ... CONSTANT AS: put the value where the name is."""
    known = {}

    def value(k):
        """The value that begins at token k: a literal, or a sum of whole numbers"""
        t = toks[k]
        if t.kind == "word" and t.val in FIGURATIVE or toks[k + 1].is_(".") and t.val not in known:
            return t
        now, op = None, "+"
        while not toks[k].is_("."):
            t = known.get(toks[k].val, toks[k]) if toks[k].kind == "word" else toks[k]
            if toks[k + 1].is_(".") and now is None:
                return t
            if op is None and t.kind == "punct" and t.val in ("+", "-", "*", "/"):
                op = t.val
            elif op and t.kind == "num" and re.fullmatch(r"[+-]?\d+", str(t.val)) and \
                    (op != "/" or int(t.val)):
                n = int(t.val)
                now = {"+": lambda: (now or 0) + n, "-": lambda: now - n, "*": lambda: now * n,
                       "/": lambda: int(now / n)}[op]()
                op = None
            else:
                raise CobolError("the value of a constant is a literal, or whole numbers with "
                                 "+ - * / between them", t.line)
            k += 1
        return Tok("num", str(now), str(now), toks[k].line, True)

    out = []
    i = 0
    begins = True  # an entry of the data division
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1:i + 5]
        if begins and t.kind == "num" and len(nxt) == 4 and nxt[0].kind == "word" and (
                t.val == "78" or t.val in ("1", "01") and nxt[1].is_("CONSTANT")):
            k = i + 2
            while toks[k].is_("CONSTANT", "IS", "GLOBAL", "AS", "VALUE"):
                k += 1
            known[nxt[0].val] = value(k)
            while not toks[k].is_("."):
                k += 1
            i = k + 1
            continue
        begins = t.is_(".")
        if known and t.kind == "word" and t.val in known:
            c = known[t.val]
            t = Tok(c.kind, c.val, c.raw, t.line, t.sp)
        elif known and t.kind == "pic" and "(" in t.raw:
            raw = re.sub(r"\(([A-Za-z][\w-]*)\)", lambda m: "(%s)" % (
                known[m[1].upper()].val if m[1].upper() in known else m[1]), t.raw)
            t = Tok(t.kind, raw if t.val == t.raw else raw.upper(), raw, t.line, t.sp)
        out.append(t)
        i += 1
    return out


# ---------------------------------------------------------------------------
# data items
# ---------------------------------------------------------------------------

FIGURATIVE = {
    "SPACE": b" ", "SPACES": b" ",
    "ZERO": b"0", "ZEROS": b"0", "ZEROES": b"0",
    "LOW-VALUE": b"\x00", "LOW-VALUES": b"\x00",
    "HIGH-VALUE": b"\xff", "HIGH-VALUES": b"\xff",
    "QUOTE": b'"', "QUOTES": b'"',
}

BINARY_USAGE = {
    "BINARY-CHAR": 1, "BINARY-SHORT": 2, "BINARY-LONG": 4,
    "BINARY-DOUBLE": 8, "BINARY-C-LONG": 8, "BINARY-LONG-LONG": 8,
}
DISPLAY_DIGITS = {1: 3, 2: 5, 4: 10, 8: 20}


class Item:
    def __init__(self, level, name, line):
        self.level = level
        self.name = name  # None for FILLER
        self.line = line
        self.parent = None
        self.children = []
        self.pic = None
        self.usage = None
        self.kind = None  # group alnum bin
        self.size = 0  # one occurrence, in bytes
        self.signed = True
        self.digits = 0
        self.occurs = None
        self.redefines = None
        self.external = False  # one record for all programs that have it
        self.value = None  # ('str', bytes) ('num', int) ('fig', bytes) ('all', bytes)
        self.conds = []  # 88 levels: list of (name, [(lo, hi or None)])
        self.offset = 0
        self.dims = []  # [(stride, count)] outermost first
        self.const = None  # bytes or int when nothing ever writes it
        # numbers other than native binary (kind "num")
        self.pdigits = 0  # digits in the PICTURE
        self.scale = 0  # digits after the V
        self.enc = None  # disp comp3 comp comp5: how the bytes look
        self.raw = False  # something looks at the bytes, so they must be COBOL's
        self.sign_lead = False
        self.sign_sep = False
        self.just = False
        self.blank_zero = False
        self.link = False  # a record at an address that comes from elsewhere
        self.ptr = None  # where that address is kept
        self.template = None  # LOCAL-STORAGE: where its first contents are
        self.room = 0  # the size of a record and of those that redefine it
        self.edit = None  # expanded PICTURE of an edited item
        self.key = None  # [(ascending, name)] of a table
        self.indexes = []
        self.sym = "WS"  # the storage it is in

    def record(self):
        it = self
        while it.parent is not None:
            it = it.parent
        return it

    def __repr__(self):
        return "Item(%s)" % self.name


class CondName:
    def __init__(self, name, parent, values, line):
        self.name = name
        self.parent = parent
        self.values = values  # [(lo, hi)] where each is ('str',b)|('num',n)|('fig',b)
        self.line = line


def pic_expand(pic, line):
    p = pic.upper()
    out = []
    i = 0
    while i < len(p):
        c = p[i]
        i += 1
        n = 1
        if i < len(p) and p[i] == "(":
            j = p.find(")", i)
            if j < 0 or not p[i + 1:j].isdigit():
                raise CobolError("cannot read PICTURE %s" % pic, line)
            n = int(p[i + 1:j])
            i = j + 1
        out.append((c, n))
    return out


def pic_info(pic, line):
    """What a PICTURE says: ('alnum', size), ('num', digits, signed, scale),
    ('edited', size, digits, scale, symbols) or ('aedited', size, symbols)."""
    out = pic_expand(pic, line)
    chars = set(c for c, _ in out)
    if chars <= set("XA"):
        return ("alnum", sum(n for _, n in out))
    if chars <= set("S9V"):
        digits = sum(n for c, n in out if c == "9")
        scale = 0
        if "V" in chars:
            k = [c for c, _ in out].index("V")
            scale = sum(n for c, n in out[k:] if c == "9")
        if digits == 0 or digits > 18:
            raise CobolError("PICTURE %s: 1 to 18 digits are supported" % pic, line)
        return ("num", digits, "S" in chars, scale)
    sym = "".join(c * n for c, n in out)
    if chars <= set("XA9B0/") and chars & set("XA"):
        return ("aedited", len(sym), sym)
    if chars <= set("9ZVB0/,.+-*$CDR") and "P" not in chars:
        sym = sym.replace("CR", "C").replace("DB", "D")
        if "R" in sym:
            raise CobolError("cannot read PICTURE %s" % pic, line)
        size = len(sym.replace("V", "")) + sym.count("C") + sym.count("D")
        ints, fracs = edit_positions(sym)
        if ints + fracs > 18:
            raise CobolError("PICTURE %s: 1 to 18 digits are supported" % pic, line)
        return ("edited", size, ints, fracs, sym)
    raise CobolError("PICTURE %s is not supported" % pic, line)


def edit_positions(sym):
    """Digits before and after the decimal point of an edited PICTURE. The
    first of a string of floating symbols holds no digit."""
    ints = fracs = 0
    point = False
    floats = {}
    fixed = any(c in "9Z*" for c in sym)
    for c in sym:
        if c in "+-$":
            floats[c] = floats.get(c, 0) + 1
    seen = {}
    for c in sym:
        if c in ".V":
            point = True
        elif c in "9Z*":
            if point:
                fracs += 1
            else:
                ints += 1
        elif c in "+-$" and floats[c] > 1:
            seen[c] = seen.get(c, 0) + 1
            if seen[c] > 1:
                if point:
                    fracs += 1
                else:
                    ints += 1
    del fixed
    return ints, fracs


def edit_number(sym, digits, scale, neg, blank_zero, zero=b"0"):
    """The bytes of an edited item, as COBOL's editing rules write them.

    digits: the number's digits, `scale` of them after the point, as bytes;
    any byte but b"0" counts as a digit that is not zero, which lets the
    compiler run this once for each count of leading zeros and keep the
    result as a template."""
    before = 0
    sign_run = cur_run = True
    for c in sym:
        if c in "9Z*":
            before += 1
            sign_run = cur_run = False
        elif c == "$" and cur_run:
            before += 1
        elif c in "+-" and sign_run:
            before += 1
        elif c in ".V":
            break
    pos = len(digits) - scale - before

    def take():
        nonlocal pos
        d = digits[pos] if 0 <= pos < len(digits) else 48
        pos += 1
        return d

    out = []
    pad = 32
    is_zero = suppress = True
    after = {"s": False, "$": False}  # a digit position has been seen
    point = None
    sign_sym = cur_sym = None
    sign_first = False
    floating = False
    fixed_pos = fixed_char = None
    trailing = 0
    runs = [(m.group(0)[0], len(m.group(0))) for m in re.finditer(r"(.)\1*", sym)]
    has_b = []
    for c, count in runs:
        for _ in range(count):
            if c == "9":
                d = take()
                if d != 48:
                    is_zero = False
                suppress = False
                after = {"s": True, "$": True}
                out.append(d)
            elif c in "Z*":
                d = take()
                if d != 48:
                    is_zero = suppress = False
                after = {"s": True, "$": True}
                pad = 42 if c == "*" else 32
                out.append(pad if suppress else d)
            elif c in "+-$":
                kind = "$" if c == "$" else "s"
                d = take()
                if d != 48:
                    is_zero = suppress = False
                if after[kind]:
                    if c == "$":
                        out.append(36)
                    elif neg and not is_zero:
                        out.append(45)
                    else:
                        out.append(43 if c == "+" else 32)
                    trailing += 1
                elif not out or suppress:
                    out.append(pad)
                    if c == "$":
                        cur_sym = 36
                    else:
                        sign_sym = c
                        if cur_sym is None:
                            sign_first = True
                else:
                    out.append(d)
                if count > 1 or fixed_char == c:
                    floating = True
                elif not after[kind]:
                    if fixed_pos is not None:
                        out[fixed_pos] = ord(fixed_char)
                    fixed_pos, fixed_char = len(out) - 1, c
            elif c == ".":
                point = len(out)
                out.append(46)
            elif c == "V":
                point = len(out) - 1
            elif c == ",":
                out.append(pad if suppress else 44)
            elif c in "0/":
                out.append(ord(c))
            elif c == "B":
                if suppress:
                    out.append(pad)
                else:
                    has_b.append(len(out))
                    out.append(32)
            elif c in "CD":
                trailing = 2
                out += (list(b"CR") if c == "C" else list(b"DB")) if neg and not is_zero else [32, 32]
    size = len(out)
    end = size - trailing
    if suppress or (is_zero and blank_zero):
        if pad == 32 or blank_zero:
            return bytes([32]) * size
        return bytes(b if b == 46 else pad for b in out)
    if point is not None:
        keep = set(b"0123456789,.+-/")
        for k in range(point + 1, end):
            if out[k] not in keep and out[k] < 128 and k not in has_b:
                out[k] = 48
    sign_out = None
    if sign_sym:
        sign_out = 45 if neg and not is_zero else 43 if sign_sym == "+" else 32
    if sign_out is not None or cur_sym is not None:
        if floating:
            k = end - 1
            while k > 0 and out[k] != 32 or k in has_b:
                k -= 1
            if sign_out is not None and cur_sym is not None:
                out[k] = cur_sym if sign_first else sign_out
            else:
                out[k] = sign_out if sign_out is not None else cur_sym
        elif fixed_pos is not None:
            out[fixed_pos] = cur_sym if fixed_char == "$" else sign_out
    return bytes(out)


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------

VERBS = {
    "MOVE", "ADD", "SUBTRACT", "MULTIPLY", "DIVIDE", "COMPUTE", "IF", "EVALUATE",
    "PERFORM", "EXIT", "CONTINUE", "STOP", "GOBACK", "CALL", "DISPLAY", "SET",
    "INSPECT", "INITIALIZE", "GO", "STRING", "UNSTRING", "ACCEPT", "READ",
    "WRITE", "OPEN", "CLOSE", "SEARCH", "SORT", "MERGE", "RETURN", "RELEASE",
    "ALLOCATE", "FREE", "CANCEL", "ENTRY", "NEXT", "START", "DELETE", "REWRITE",
    "GENERATE", "INITIATE", "TERMINATE", "ALTER", "UNLOCK",
}
STMT_END = {
    "END-IF", "END-PERFORM", "END-EVALUATE", "ELSE", "WHEN", "END-CALL",
    "END-ADD", "END-SUBTRACT", "END-MULTIPLY", "END-DIVIDE", "END-COMPUTE",
    "END-DISPLAY", "END-STRING", "END-UNSTRING", "END-SEARCH", "END-ACCEPT",
    "END-READ", "END-WRITE", "END-REWRITE", "END-DELETE", "END-START", "END-RETURN", "END",
    "NOT", "ON", "SIZE", "AT", "OVERFLOW", "INVALID", "EXCEPTION",  # these begin a phrase, never a statement
}
RELOPS = {"=", "<", ">", "<=", ">=", "<>"}
KEYWORDS_NOT_NAMES = VERBS | STMT_END | {
    "TO", "FROM", "BY", "UNTIL", "VARYING", "GIVING", "USING", "RETURNING",
    "OR", "AND", "NOT", "THEN", "OTHER", "TIMES", "INTO", "REMAINDER", "THRU",
    "THROUGH", "IS", "EQUAL", "GREATER", "LESS", "THAN", "CONVERTING", "UPON",
    "WITH", "NO", "ADVANCING", "VALUE", "REFERENCE", "CONTENT", "TRUE", "FALSE",
    "ALSO", "ANY", "AFTER", "BEFORE", "TEST", "OF", "IN", "UP", "DOWN", "ON",
    "SIZE", "ERROR", "RUN", "PARAGRAPH", "SECTION", "CYCLE", "ROUNDED", "ALL",
}


class File:
    """A SELECT and its FD"""
    def __init__(self, name, line):
        self.name = name
        self.line = line
        self.org = "seq"  # seq, line, rel or sort
        self.access = "SEQUENTIAL"
        self.optional = False
        self.assign = None  # ('lit', bytes), or where the parser finds the name
        self.status = None
        self.relkey = None
        self.varying = None  # RECORD VARYING ... DEPENDING ON
        self.is_varying = False
        self.records = []
        self.handler = None  # the section of its USE AFTER ERROR
        self.label = None

    @property
    def variable(self):
        """Records of different lengths carry their length in the file."""
        return self.org == "seq" and (self.is_varying or len(set(r.size for r in self.records)) > 1)


class FileParser:
    """The part of the parser that knows files."""

    SELECT_WORDS = ("ASSIGN", "ORGANIZATION", "ORGANISATION", "ACCESS", "FILE", "STATUS", "RELATIVE",
                    "RECORD", "ALTERNATE", "LINE", "SEQUENTIAL", "INDEXED", "LOCK", "SHARING", "RESERVE",
                    "PADDING", ".")

    def parse_select(self):
        optional = bool(self.accept("OPTIONAL"))
        tok = self.next()
        f = File(tok.val, tok.line)
        f.optional = optional
        while not self.at("."):
            t = self.next()
            if t.kind == "eof":
                raise CobolError("SELECT without a full stop", tok.line)
            if t.is_("ASSIGN"):
                self.accept("TO", "USING")
                while self.at("DISK", "EXTERNAL", "DYNAMIC", "FILE", "PRINTER") and \
                        not self.peek(1).is_(*self.SELECT_WORDS):
                    self.next()
                a = self.peek()
                if a.kind == "str":
                    f.assign = ("lit", self.next().val)
                else:
                    f.assign = ("at", self.i)
                    while not self.at(*self.SELECT_WORDS):
                        self.next()
            elif t.is_("ORGANIZATION", "ORGANISATION", "LINE", "SEQUENTIAL", "INDEXED"):
                if t.val.startswith("ORGANI"):
                    self.accept("IS")
                    t = self.next()
                if t.is_("RECORD", "BINARY"):
                    t = self.next()
                if t.is_("LINE"):
                    self.accept("SEQUENTIAL")
                    f.org = "line"
                elif t.is_("RELATIVE"):
                    f.org = "rel"
                elif not t.is_("SEQUENTIAL"):
                    raise CobolError("ORGANIZATION %s is not supported" % t.raw, t.line)
            elif t.is_("ACCESS"):
                self.accept("MODE")
                self.accept("IS")
                f.access = self.expect("SEQUENTIAL", "RANDOM", "DYNAMIC").val
            elif t.is_("FILE", "STATUS"):
                if t.is_("FILE"):
                    self.expect("STATUS")
                self.accept("IS")
                f.status = ("at", self.i)
                self.skip_name()
            elif t.is_("RELATIVE"):
                self.accept("KEY")
                self.accept("IS")
                if self.at(*self.SELECT_WORDS):
                    f.org = "rel"
                    continue
                f.relkey = ("at", self.i)
                self.skip_name()
            elif t.is_("RECORD") and self.at("DELIMITER"):
                while not self.at(*self.SELECT_WORDS):
                    self.next()
            elif t.is_("RECORD", "ALTERNATE"):
                raise CobolError("indexed files are not supported", t.line)
            elif t.is_("LOCK", "SHARING", "RESERVE", "PADDING"):
                while not self.at(*self.SELECT_WORDS):
                    self.next()
            else:
                raise CobolError("unexpected %r in a SELECT" % t.raw, t.line)
        if f.assign is None:
            f.assign = ("lit", f.name.encode())
        self.files[f.name] = f

    def skip_name(self):
        self.next()
        while self.accept("OF", "IN"):
            self.next()

    def resolve_files(self):
        """The names in a SELECT stand before the data they name."""
        keep = self.i

        def ref(x):
            self.i = x[1]
            return self.identifier()[1]
        for f in self.files.values():
            if f.org != "sort" and not f.records:
                raise CobolError("%s has no FD" % f.name, f.line)
            if f.assign[0] == "at":
                tok = self.t[f.assign[1]]
                if tok.is_("KEYBOARD"):
                    f.assign = ("lit", b"/dev/stdin")
                elif tok.is_("DISPLAY"):
                    f.assign = ("lit", b"/dev/stdout")
                elif tok.val in self.names:
                    f.assign = ("ref", ref(f.assign))
                else:
                    f.assign = ("lit", tok.raw.encode())
            for what in ("status", "relkey", "varying"):
                if getattr(f, what):
                    setattr(f, what, ref(getattr(f, what)))
        self.i = keep

    def parse_fd(self):
        sort = self.next().val == "SD"
        tok = self.next()
        f = self.files.get(tok.val)
        if f is None:
            raise CobolError("%s has no SELECT" % tok.raw, tok.line)
        if sort:
            f.org = "sort"
        while not self.accept("."):
            if self.at("LINAGE", "REPORT", "REPORTS", "EXTERNAL", "GLOBAL", "CODE-SET"):
                raise self.err("%s is not supported in an FD" % self.peek().raw)
            if self.accept("RECORD"):
                self.accept("IS")
                if self.accept("VARYING"):
                    f.is_varying = True
                elif self.peek(1).is_("TO") or self.at("CONTAINS") and self.peek(2).is_("TO"):
                    f.is_varying = True
            elif self.accept("DEPENDING"):
                self.accept("ON")
                f.varying = ("at", self.i)
                self.skip_name()
            elif self.next().kind == "eof":
                raise CobolError("FD without a full stop", tok.line)
        return f

    def file(self):
        tok = self.next()
        f = self.files.get(tok.val)
        if f is None:
            raise CobolError("%s is not a file" % tok.raw, tok.line)
        return f

    def record_name(self):
        ref = self.identifier()
        it = ref[1]["item"] if ref[0] == "ref" else None
        for f in self.files.values():
            if it in f.records:
                return f, ref[1]
        raise self.err("%s is not the record of a file" % self.t[self.i - 1].raw)

    def io(self, op, f, w=(), **more):
        w = list(w) + [x for x in (f.status, ) if x]
        return dict(op="io", what=op, file=f, w=w, **more)

    def file_phrases(self, st, end):
        """AT END, INVALID KEY and their NOT"""
        while True:
            save = self.i
            neg = bool(self.accept("NOT"))
            self.accept("AT")
            key = "end"
            if self.accept("END"):
                pass
            elif self.accept("INVALID"):
                self.accept("KEY")
                key = "invalid"
            elif self.at("END-OF-PAGE", "EOP"):
                raise self.err("END-OF-PAGE is not supported")
            else:
                self.i = save
                break
            body = self.statements({"NOT", "INVALID", "AT", "END"})
            if neg:
                st["good"] = st.get("good", []) + body
            else:
                st[key] = body
        self.accept(end)
        return st

    def st_OPEN(self):
        body = []
        mode = None
        while True:
            if self.at("INPUT", "OUTPUT", "I-O", "EXTEND"):
                mode = self.next().val
            elif self.peek().kind == "word" and self.peek().val in self.files and mode:
                f = self.file()
                body.append(self.io("open", f, mode=mode))
                if self.accept("WITH"):
                    self.accept("NO")
                    self.expect("LOCK", "REWIND")
                self.accept("REVERSED")
            elif self.accept("SHARING"):
                self.accept("WITH")
                self.accept("ALL", "NO", "READ")
                self.accept("OTHER", "ONLY")
            else:
                break
        if not body:
            raise self.err("OPEN of what?")
        return {"op": "block", "body": body}

    def st_CLOSE(self):
        body = []
        while self.peek().kind == "word" and self.peek().val in self.files:
            body.append(self.io("close", self.file()))
            self.accept("REEL", "UNIT")
            if self.accept("WITH"):
                self.accept("NO")
                self.expect("LOCK", "REWIND")
        if not body:
            raise self.err("CLOSE of what?")
        return {"op": "block", "body": body}

    def st_READ(self):
        f = self.file()
        if f.org == "sort":
            raise self.err("READ of a sort file")
        step = self.accept("NEXT", "PREVIOUS")
        self.accept("RECORD")
        w = [self.whole(f)]
        if f.varying:
            w.append(f.varying)
        if f.relkey:
            w.append(f.relkey)
        st = self.io("read", f, w, step=step.val if step else None)
        if self.accept("INTO"):
            into = self.target_list()[0]
            st["good"] = [{"op": "move", "src": ("ref", self.whole(f)), "dst": [into],
                           "line": self.line()}]
        while self.accept("WITH", "KEEP", "NO", "LOCK", "IGNORE"):
            pass
        if self.accept("KEY"):
            self.accept("IS")
            self.identifier()
        if step and step.val == "PREVIOUS" and f.org != "rel":
            raise self.err("READ PREVIOUS needs a relative file")
        return self.file_phrases(st, "END-READ")

    @staticmethod
    def whole(f):
        return {"item": f.records[0], "subs": [], "rs": None, "rl": None, "line": f.line}

    def st_WRITE(self, op="write"):
        f, rec = self.record_name()
        if f.org == "sort":
            raise self.err("a sort file takes RELEASE")
        body = []
        if self.accept("FROM"):
            body.append({"op": "move", "src": self.operand(), "dst": [rec], "line": self.line()})
        st = self.io(op, f, [f.relkey] if f.relkey and op == "write" else (), rec=rec)
        if op == "write" and self.at("BEFORE", "AFTER"):
            if f.org == "rel" or f.variable:
                raise self.err("ADVANCING needs a file of lines")
            st["adv"] = self.next().val
            self.accept("ADVANCING")
            if self.accept("PAGE"):
                st["lines"] = "PAGE"
            else:
                st["lines"] = self.expr()
                self.accept("LINE", "LINES")
        body.append(self.file_phrases(st, "END-" + op.upper()))
        return {"op": "block", "body": body}

    def st_REWRITE(self):
        st = self.st_WRITE("rewrite")
        f = st["body"][-1]["file"]
        if f.org == "line" or f.variable:
            raise self.err("REWRITE needs records of one length")
        return st

    def st_DELETE(self):
        f = self.file()
        if f.org != "rel":
            raise self.err("DELETE needs a relative file")
        self.accept("RECORD")
        return self.file_phrases(self.io("delete", f), "END-DELETE")

    def st_START(self):
        f = self.file()
        if f.org != "rel" or not f.relkey:
            raise self.err("START needs a relative file with a RELATIVE KEY")
        op = "="
        key = ("ref", f.relkey)
        if self.accept("KEY"):
            self.accept("IS")
            op = self.relop()
            key = self.identifier()
        return self.file_phrases(self.io("start", f, rel=op, key=key), "END-START")

    def st_USE(self):
        """USE AFTER ERROR PROCEDURE ON file: what happens when nothing else is said"""
        self.accept("GLOBAL")
        self.expect("AFTER")
        self.accept("STANDARD")
        self.expect("ERROR", "EXCEPTION")
        self.accept("PROCEDURE")
        self.accept("ON")
        while not self.at("."):
            if self.at("INPUT", "OUTPUT", "I-O", "EXTEND"):
                self.use[self.next().val] = self.section
            else:
                self.file().handler = self.section
        return {"op": "nop"}


class SortParser:
    def sort_order(self, home):
        """[ON] ASCENDING/DESCENDING [KEY] names..."""
        keys = []
        while True:
            self.accept("ON")
            if not self.at("ASCENDING", "DESCENDING"):
                break
            up = self.next().val == "ASCENDING"
            self.accept("KEY")
            self.accept("IS")
            some = False
            while self.peek().kind == "word" and self.peek().val in self.names:
                tok = self.next()
                quals = []
                while self.accept("OF", "IN"):
                    quals.append(self.next().val)
                keys.append((up, self.lookup(tok.val, quals, tok.line)))
                some = True
            if not some:
                keys.append((up, home))
        while self.at("WITH", "DUPLICATES", "IN", "ORDER", "COLLATING"):
            if self.at("COLLATING"):
                raise self.err("COLLATING SEQUENCE is not supported")
            self.next()
        return keys

    def st_SORT(self):
        tok = self.next()
        f = self.files.get(tok.val)
        if f is None:
            self.i -= 1
            quals = []
            self.next()
            while self.accept("OF", "IN"):
                quals.append(self.next().val)
            it = self.lookup(tok.val, quals, tok.line)
            if not it.occurs:
                raise CobolError("SORT of %s, which has no OCCURS" % tok.raw, tok.line)
            subs = self.paren_list() if self.at("(") else []
            keys = self.sort_order(it)
            if not keys:
                keys = [(up, self.lookup(n, [it.name], tok.line) if n != it.name else it)
                        for up, n in it.key or []] or [(True, it)]
            ref = {"item": it, "subs": subs, "rs": None, "rl": None, "line": tok.line}
            return {"op": "sort_table", "table": ref, "keys": keys, "w": [ref]}
        if f.org != "sort":
            raise CobolError("SORT of %s, which has no SD" % tok.raw, tok.line)
        st = {"op": "sort_file", "file": f, "keys": self.sort_order(None), "using": [], "giving": [],
              "input": None, "output": None, "w": [self.whole(f)]}
        if not st["keys"]:
            raise CobolError("SORT needs a KEY", tok.line)
        for _ in range(2):
            if self.accept("USING"):
                while self.peek().val in self.files:
                    st["using"].append(self.file())
            elif self.accept("GIVING"):
                while self.peek().val in self.files:
                    st["giving"].append(self.file())
            elif self.at("INPUT", "OUTPUT"):
                which = self.next().val.lower()
                self.expect("PROCEDURE")
                self.accept("IS")
                a = b = self.para_name()
                if self.accept("THRU", "THROUGH"):
                    b = self.para_name()
                st[which] = (a, b)
        st["w"] += [self.whole(g) for g in st["using"] + st["giving"]]
        for g in st["using"] + st["giving"]:
            if g.status:
                st["w"].append(g.status)
        st["targets"] = [x for x in (st["input"], st["output"]) if x]
        if not (st["using"] or st["input"]) or not (st["giving"] or st["output"]):
            raise CobolError("SORT needs USING or INPUT PROCEDURE, and GIVING or OUTPUT PROCEDURE",
                             tok.line)
        return st

    def st_RELEASE(self):
        f, rec = self.record_name()
        body = []
        if self.accept("FROM"):
            body.append({"op": "move", "src": self.operand(), "dst": [rec], "line": self.line()})
        return {"op": "block", "body": body + [{"op": "release", "file": f, "line": self.line()}]}

    def st_RETURN(self):
        f = self.file()
        self.accept("RECORD")
        st = {"op": "return", "file": f, "w": [self.whole(f)]}
        if self.accept("INTO"):
            st["good"] = [{"op": "move", "src": ("ref", self.whole(f)),
                           "dst": [self.target_list()[0]], "line": self.line()}]
        return self.file_phrases(st, "END-RETURN")


class Parser(FileParser, SortParser):
    def __init__(self, toks, main=None, programs=()):
        self.t = toks
        self.i = 0
        self.items = []  # every item, in order
        self.records = []  # level 01 and 77
        self.names = {}  # name -> [Item]
        self.pending_index = []
        self.conds = {}  # name -> [CondName]
        self.paras = []  # [(name, [stmts], line, section)]
        self.para_names = set()
        self.para_homes = {}  # paragraph -> the sections that have one of that name
        self.section = None
        self.program_id = "PROGRAM"
        self.classes = {}  # SPECIAL-NAMES CLASS name -> set of byte values
        self.mnemonics = {}  # SPECIAL-NAMES device names
        self.next_sentence = False
        self.main = main  # the first program, when this isn't it
        self.programs = programs  # the names of all programs
        self.shared = main.shared if main else {}  # RETURN-CODE belongs to all
        self.recursive = self.initial = False
        self.using = []  # [(mode, item)]
        self.returning = None
        self.files = {}
        self.use = {}  # INPUT, OUTPUT... -> the section of a USE
        self.first = 0  # the paragraph it begins with, after the DECLARATIVES
        self.uses_goto = False  # GO TO or PERFORM THRU: paragraphs are laid out in a line

    # --- token helpers
    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else Tok("eof", None, "", self.line(), True)

    def line(self):
        if self.i < len(self.t):
            return self.t[self.i].line
        return self.t[-1].line if self.t else 0

    def next(self):
        tok = self.peek()
        self.i += 1
        return tok

    def at(self, *words):
        return self.peek().is_(*words)

    def accept(self, *words):
        if self.at(*words):
            return self.next()
        return None

    def expect(self, *words):
        tok = self.peek()
        if not tok.is_(*words):
            raise CobolError("expected %s, found %r" % ("/".join(words), tok.raw), tok.line)
        return self.next()

    def err(self, msg):
        return CobolError(msg, self.line())

    # --- divisions
    def parse(self):
        self.expect("IDENTIFICATION", "ID")
        self.expect("DIVISION")
        self.expect(".")
        while not self.at("ENVIRONMENT", "DATA", "PROCEDURE") and self.peek().kind != "eof":
            if self.accept("PROGRAM-ID"):
                self.accept(".")
                tok = self.next()
                self.program_id = tok.val.decode("latin-1").upper() if tok.kind == "str" else tok.val
                while not self.at(".") and self.peek().kind != "eof":
                    self.recursive |= self.at("RECURSIVE")
                    self.initial |= self.at("INITIAL")
                    self.next()
            else:
                self.next()
        if self.accept("ENVIRONMENT"):
            self.expect("DIVISION")
            while not self.at("DATA", "PROCEDURE") and self.peek().kind != "eof":
                if self.accept("CLASS"):
                    self.class_name()
                elif self.accept("SELECT"):
                    self.parse_select()
                elif self.at("CURRENCY", "DECIMAL-POINT", "ALPHABET", "SYMBOLIC") and \
                        self.peek(1).kind == "word" and self.peek(1).val != ".":
                    raise self.err("%s is not supported" % self.peek().val)
                elif self.at("CONSOLE", "SYSOUT", "SYSERR", "STDERR", "SYSIN") and \
                        self.peek(1).is_("IS"):
                    dev = self.next().val
                    self.next()
                    self.mnemonics[self.next().val] = dev
                else:
                    self.next()
        if self.accept("DATA"):
            self.expect("DIVISION")
            self.expect(".")
            self.parse_data()
        self.expect("PROCEDURE")
        self.expect("DIVISION")
        self.resolve_files()
        self.parameters()
        self.expect(".")
        self.parse_procedure()
        for _, stmts, _, _ in self.paras:
            for st in walk_statements(stmts or []):
                if st["op"] == "io":
                    mode = st.get("mode") or ("INPUT" if st["what"] in ("read", "start") else "OUTPUT")
                    st["handler"] = st["file"].handler or self.use.get(mode)

    def parameters(self):
        """PROCEDURE DIVISION USING ... RETURNING ..."""
        if self.main is None and self.at("USING", "RETURNING"):
            raise self.err("the first program has nothing to be called with")
        if self.accept("USING"):
            mode = "ref"
            while not self.at(".", "RETURNING"):
                if self.accept("BY"):
                    mode = "val" if self.expect("VALUE", "REFERENCE").val == "VALUE" else "ref"
                self.accept("OPTIONAL")
                self.using.append((mode, self.parameter()))
        if self.accept("RETURNING", "GIVING"):
            self.returning = self.parameter()

    def parameter(self):
        tok = self.next()
        it = self.lookup(tok.val, [], tok.line)
        if not it.link or it.parent is not None or it.template is not None:
            raise CobolError("%s is not a record in the LINKAGE SECTION" % tok.raw, tok.line)
        return it

    def class_name(self):
        name = self.next().val
        self.accept("IS")
        chars = set()
        while self.peek().kind in ("str", "num") or self.peek().val in FIGURATIVE:
            def one(x):
                return x[1] if x[0] in ("str", "fig") else bytes([x[1] - 1])
            lo = one(self.literal())
            if self.accept("THRU", "THROUGH"):
                hi = one(self.literal())
                a, b = sorted((lo[0], hi[0]))
                chars.update(range(a, b + 1))
            else:
                chars.update(lo)
        self.classes[name] = chars

    def parse_data(self):
        stack = []
        section = "WORKING-STORAGE"
        while self.peek().kind != "eof" and not self.at("PROCEDURE"):
            if self.at("WORKING-STORAGE", "LOCAL-STORAGE", "LINKAGE", "FILE"):
                section = self.next().val
                self.expect("SECTION")
                self.expect(".")
                fd = None
                continue
            if section == "FILE" and self.at("FD", "SD"):
                fd = self.parse_fd()
                continue
            if self.at("SCREEN", "REPORT"):
                raise self.err("%s SECTION is not supported" % self.peek().val)
            tok = self.next()
            if tok.kind != "num":
                raise CobolError("expected a level number, found %r" % tok.raw, tok.line)
            level = int(tok.val)
            name = None
            if self.peek().kind == "word" and not self.at("FILLER") and \
                    self.peek().val not in ("PIC", "PICTURE", "VALUE", "VALUES",
                                            "REDEFINES", "OCCURS", "USAGE", "COMP", "COMP-3",
                                            "COMP-5", "BINARY", "INDEX", "PACKED-DECIMAL",
                                            "SIGN", "BLANK", "JUST", "JUSTIFIED") and \
                    self.peek().val not in BINARY_USAGE:
                name = self.next().val
            else:
                self.accept("FILLER")
            if level == 88:
                self.parse_88(name, stack, tok.line)
                continue
            if level == 66:
                raise CobolError("level 66 (RENAMES) is not supported", tok.line)
            it = Item(level, name, tok.line)
            self.parse_clauses(it)
            if level in (1, 77):
                stack = [it]
                self.records.append(it)
                it.link = section == "LINKAGE" or section == "LOCAL-STORAGE" and self.main is not None
                if section == "LOCAL-STORAGE" and it.link:
                    it.template = 0
                if section == "FILE":
                    if fd is None:
                        raise CobolError("a record before the FD", tok.line)
                    if fd.records:
                        it.redefines = fd.records[0]
                    fd.records.append(it)
            else:
                while stack and stack[-1].level >= level:
                    stack.pop()
                if not stack:
                    raise CobolError("level %d item outside a record" % level, tok.line)
                it.parent = stack[-1]
                stack[-1].children.append(it)
                stack.append(it)
            self.items.append(it)
            if name:
                self.names.setdefault(name, []).append(it)
        for ix in self.pending_index:
            self.items.append(ix)
            self.records.append(ix)

    def literal(self):
        tok = self.next()
        if tok.kind == "str":
            val = tok.val
            while self.at("&"):
                self.next()
                nxt = self.next()
                if nxt.kind != "str":
                    raise CobolError("& joins literals only", nxt.line)
                val += nxt.val
            return ("str", val)
        if tok.kind == "num":
            if "." in tok.val:
                a, b = tok.val.split(".")
                b = b.rstrip("0")
                n = int((a if a not in ("", "+", "-") else a + "0") + b)
                if not b:
                    return ("num", n)
                return ("dec", n if not a.startswith("-") or n < 0 else -n, len(b))
            return ("num", int(tok.val))
        if tok.kind == "word" and tok.val in FIGURATIVE:
            return ("fig", FIGURATIVE[tok.val])
        if tok.is_("NULL", "NULLS"):
            return ("num", 0)
        if tok.is_("ALL"):
            nxt = self.next()
            if nxt.kind == "word" and nxt.val in FIGURATIVE:
                return ("fig", FIGURATIVE[nxt.val])
            if nxt.kind != "str":
                raise CobolError("ALL needs a literal", nxt.line)
            return ("all", nxt.val)
        raise CobolError("expected a literal, found %r" % tok.raw, tok.line)

    def parse_88(self, name, stack, line):
        if not stack:
            raise CobolError("level 88 with no item above it", line)
        parent = stack[-1]
        self.expect("VALUE", "VALUES")
        self.accept("IS", "ARE")
        vals = []
        false = None
        while not self.at("."):
            if self.accept("WHEN"):
                self.accept("SET")
                self.accept("TO")
                self.expect("FALSE")
                self.accept("IS")
                false = self.literal()
                continue
            if self.at("FALSE"):
                self.next()
                self.accept("IS")
                false = self.literal()
                continue
            lo = self.literal()
            hi = None
            if self.accept("THRU", "THROUGH"):
                hi = self.literal()
            vals.append((lo, hi))
        self.expect(".")
        cn = CondName(name, parent, vals, line)
        cn.false = false
        parent.conds.append(cn)
        self.conds.setdefault(name, []).append(cn)

    def pic_string(self):
        tok = self.next()
        if tok.kind != "pic":
            raise CobolError("expected a PICTURE, found %r" % tok.raw, tok.line)
        return tok.raw

    def parse_clauses(self, it):
        while not self.at("."):
            tok = self.peek()
            if self.accept("PIC", "PICTURE"):
                self.accept("IS")
                it.pic = self.pic_string()
            elif self.accept("USAGE"):
                self.accept("IS")
                self.usage_word(it)
            elif tok.kind == "word" and (tok.val in BINARY_USAGE or tok.val.startswith("COMP")
                                         or tok.val in ("BINARY", "DISPLAY", "INDEX",
                                                        "POINTER", "PACKED-DECIMAL")):
                self.usage_word(it)
            elif self.accept("VALUE"):
                self.accept("IS")
                it.value = self.literal()
            elif self.accept("REDEFINES"):
                target = self.next().val
                cands = [x for x in self.names.get(target, []) if x.level == it.level]
                if not cands:
                    raise CobolError("REDEFINES of unknown %s" % target, tok.line)
                it.redefines = cands[-1]
            elif self.accept("OCCURS"):
                n = self.next()
                if n.kind != "num":
                    raise CobolError("OCCURS needs a count", n.line)
                if self.accept("TO"):
                    raise CobolError("OCCURS DEPENDING ON is not supported", n.line)
                it.occurs = int(n.val)
                self.accept("TIMES")
                if self.at("DEPENDING"):
                    raise CobolError("OCCURS DEPENDING ON is not supported", n.line)
            elif self.at("ASCENDING", "DESCENDING"):
                up = self.next().val == "ASCENDING"
                self.accept("KEY")
                self.accept("IS")
                it.key = it.key or []
                while self.peek().kind == "word" and not self.at(
                        "INDEXED", "PIC", "PICTURE", "ASCENDING", "DESCENDING", "VALUE", "USAGE",
                        "COMP", "COMP-3", "COMP-5", "BINARY"):
                    it.key.append((up, self.next().val))
            elif self.accept("INDEXED"):
                self.accept("BY")
                while self.peek().kind == "word" and self.peek().val not in (
                        "PIC", "PICTURE", "VALUE", "USAGE", "ASCENDING", "DESCENDING",
                        "COMP", "COMP-3", "COMP-5", "BINARY"):
                    t2 = self.next()
                    ix = Item(77, t2.val, t2.line)
                    ix.usage = "INDEX"
                    ix.value = ("num", 1)
                    it.indexes.append(ix)
                    self.pending_index.append(ix)
                    self.names.setdefault(t2.val, []).append(ix)
            elif self.accept("JUST", "JUSTIFIED"):
                self.accept("RIGHT")
                it.just = True
            elif self.accept("BLANK"):
                self.accept("WHEN")
                self.expect("ZERO", "ZEROS", "ZEROES")
                it.blank_zero = True
            elif self.at("SIGN", "LEADING", "TRAILING"):
                if self.accept("SIGN"):
                    self.accept("IS")
                it.sign_lead = self.expect("LEADING", "TRAILING").val == "LEADING"
                if self.accept("SEPARATE"):
                    self.accept("CHARACTER")
                    it.sign_sep = True
            elif self.accept("SIGNED"):
                it.signed = True
            elif self.accept("UNSIGNED"):
                it.signed = False
            elif self.at("EXTERNAL", "IS") and it.level in (1, 77) and it.name and \
                    (self.at("EXTERNAL") or self.peek(1).is_("EXTERNAL")):
                self.accept("IS")
                self.next()
                it.external = True
            elif self.at("SYNC", "SYNCHRONIZED", "EXTERNAL", "GLOBAL"):
                raise CobolError("%s is not supported" % tok.val, tok.line)
            else:
                raise CobolError("unexpected %r in a data entry" % tok.raw, tok.line)
        self.expect(".")

    def usage_word(self, it):
        tok = self.next()
        v = tok.val
        if v in BINARY_USAGE:
            it.usage = v
        elif v in ("COMP-5", "COMPUTATIONAL-5"):
            it.usage = "COMP-5"
        elif v == "DISPLAY":
            it.usage = None
        elif v in ("COMP-3", "COMPUTATIONAL-3", "PACKED-DECIMAL"):
            it.usage = "COMP-3"
        elif v in ("COMP", "COMPUTATIONAL", "BINARY", "COMP-4", "COMPUTATIONAL-4"):
            it.usage = "COMP"
        elif v == "INDEX":
            it.usage = "INDEX"
        elif v == "POINTER":
            it.usage = "BINARY-DOUBLE"
            it.signed = False
        else:
            raise CobolError(
                "USAGE %s is not supported" % v,
                tok.line)

    # --- procedure division
    def parse_procedure(self):
        declaring = bool(self.accept("DECLARATIVES"))
        if declaring:
            self.expect(".")
        # paragraph names first, so PERFORM can tell them from statements
        prev = "."
        where = None
        for k, tok in enumerate(self.t[self.i:]):
            j = self.i + k
            nxt = self.t[j + 1] if j + 1 < len(self.t) else None
            if prev == "." and tok.kind == "word" and tok.val not in VERBS and nxt is not None \
                    and (nxt.is_(".") or nxt.is_("SECTION")):
                self.para_names.add(tok.val)
                if nxt.is_("SECTION"):
                    where = tok.val
                else:
                    self.para_homes.setdefault(tok.val, []).append(where)
            prev = tok.val if tok.kind == "punct" else None
        section = None
        cur = None
        while self.peek().kind != "eof":
            tok = self.peek()
            if declaring and tok.is_("END") and self.peek(1).is_("DECLARATIVES"):
                self.i += 2
                self.expect(".")
                declaring = False
                self.first = len(self.paras)
                section = self.section = cur = None
                continue
            if tok.kind == "word" and tok.val in self.para_names and \
                    (self.peek(1).is_(".") or self.peek(1).is_("SECTION")):
                self.next()
                if self.accept("SECTION"):
                    self.expect(".")
                    section = self.section = tok.val
                    self.paras.append([tok.val, None, tok.line, section])
                    cur = None
                    continue
                self.expect(".")
                cur = [self.para_key(tok.val, section), [], tok.line, section]
                self.paras.append(cur)
                continue
            if cur is None:
                name = "(main)" if not any(x[0] == "(main)" for x in self.paras) else \
                    "(main) OF %s" % (section or "the program")
                cur = [name, [], tok.line, section]
                self.paras.append(cur)
            self.next_sentence = False
            stmts = self.statements(set())
            if self.next_sentence:
                stmts = [{"op": "sentence", "body": stmts, "line": tok.line}]
            cur[1].extend(stmts)
            if self.at("."):
                self.next()
            elif self.peek().kind != "eof" and not (self.peek().kind == "word"
                                                    and self.peek().val in self.para_names):
                raise self.err("unexpected %r" % self.peek().raw)

    def para_key(self, name, section):
        """Two sections may each have a paragraph of the same name."""
        if len(self.para_homes.get(name, ())) > 1:
            return "%s OF %s" % (name, section)
        return name

    def para_name(self):
        """The paragraph or section that a PERFORM or a GO TO names"""
        tok = self.next()
        if tok.val not in self.para_names:
            raise CobolError("no paragraph %s" % tok.raw, tok.line)
        homes = self.para_homes.get(tok.val, [])
        if self.accept("OF", "IN"):
            home = self.next().val
            if home not in homes:
                raise CobolError("no paragraph %s in %s" % (tok.raw, home), tok.line)
            return self.para_key(tok.val, home)
        if len(homes) > 1:
            if self.section not in homes:
                raise CobolError("%s is in more than one section; say OF which" % tok.raw, tok.line)
            return self.para_key(tok.val, self.section)
        return tok.val

    def statements(self, stops):
        out = []
        while True:
            tok = self.peek()
            if tok.kind == "eof" or tok.is_("."):
                return out
            if tok.kind == "word" and (tok.val in stops or tok.val in STMT_END):
                return out
            if tok.kind == "word" and tok.val in self.para_names and \
                    (self.peek(1).is_(".") or self.peek(1).is_("SECTION")):
                return out
            out.append(self.statement())

    def statement(self):
        tok = self.next()
        if tok.kind != "word":
            raise CobolError("expected a statement, found %r" % tok.raw, tok.line)
        fn = getattr(self, "st_" + tok.val.replace("-", "_"), None)
        if fn is None:
            raise CobolError("statement %s is not supported" % tok.val, tok.line)
        st = fn()
        st["line"] = tok.line
        return st

    # identifiers and expressions -----------------------------------------
    def is_data_name(self, tok):
        return tok.kind == "word" and (tok.val in self.names or tok.val in self.conds
                                       or tok.val in ("RETURN-CODE", "TALLY", "FUNCTION")
                                       or tok.val == "LENGTH" and self.peek(1).is_("OF"))

    def lookup(self, name, quals, line):
        cands = self.names.get(name, [])
        for q in quals:
            cands = [c for c in cands if self._has_ancestor(c, q)]
        if not cands:
            raise CobolError("unknown data name %s" % name, line)
        if len(cands) > 1:
            raise CobolError("%s is ambiguous; qualify it with OF" % name, line)
        return cands[0]

    @staticmethod
    def _has_ancestor(it, name):
        p = it.parent
        while p is not None:
            if p.name == name:
                return True
            p = p.parent
        return False

    def identifier(self):
        tok = self.next()
        if tok.kind != "word":
            raise CobolError("expected a data name, found %r" % tok.raw, tok.line)
        name = tok.val
        if name == "LENGTH" and self.at("OF") and name not in self.names:
            self.next()
            if self.peek().kind == "str":
                return ("num", len(self.next().val))
            return ("length", self.identifier())
        if name == "FUNCTION":
            return self.function()
        if name == "RETURN-CODE" and name not in self.names:
            self.special("RETURN-CODE")
        if name == "TALLY" and name not in self.names:
            self.special("TALLY")
        quals = []
        while self.at("OF", "IN"):
            self.next()
            quals.append(self.next().val)
        if name in self.conds and name not in self.names:
            cands = self.conds[name]
            if quals:
                cands = [c for c in cands if c.parent.name in quals or
                         any(self._has_ancestor(c.parent, q) for q in quals)]
            if len(cands) != 1:
                raise CobolError("condition name %s is unknown or ambiguous" % name, tok.line)
            cn = cands[0]
            subs = []
            if self.at("(") and cn.parent.dims_count() > 0:
                self.next()
                subs = self.subscripts()
            return ("cond", cn, subs)
        it = self.lookup(name, quals, tok.line)
        ref = {"item": it, "subs": [], "rs": None, "rl": None, "line": tok.line}
        if self.at("(") and it.dims_count() > 0:
            self.next()
            ref["subs"] = self.subscripts()
        if self.at("(") and it.kind != "bin" and self.has_colon_ahead():
            self.next()
            ref["rs"] = self.expr()
            self.expect(":")
            if not self.at(")"):
                ref["rl"] = self.expr()
            self.expect(")")
        return ("ref", ref)

    def special(self, name):
        """RETURN-CODE and TALLY exist once something names them."""
        if name in self.shared:
            self.names[name] = [self.shared[name]]
            return
        it = Item(77, name, self.line())
        if name == "RETURN-CODE":
            self.shared[name] = it
        it.usage = "BINARY-LONG"
        it.value = ("num", 0)
        if name == "TALLY":
            it.signed = False
        self.names[name] = [it]
        self.items.append(it)
        self.records.append(it)

    FUNCTIONS = {"LENGTH", "MOD", "REM", "MAX", "MIN", "ABS", "UPPER-CASE", "LOWER-CASE",
                 "REVERSE", "INTEGER", "INTEGER-PART", "ORD", "SUM", "TRIM", "CHAR", "NUMVAL",
                 "INTEGER-OF-DATE", "DATE-OF-INTEGER",
                 "CURRENT-DATE", "WHEN-COMPILED"}

    def function(self):
        tok = self.next()
        if tok.val not in self.FUNCTIONS:
            raise CobolError("FUNCTION %s is not supported" % tok.raw, tok.line)
        if tok.val == "CURRENT-DATE":
            return ("func", tok.val, [])
        if tok.val == "WHEN-COMPILED":
            return ("str", time.strftime("%Y%m%d%H%M%S00+0000", time.gmtime()).encode())
        if tok.val == "TRIM":
            self.expect("(")
            x = self.operand()
            side = self.accept("LEADING", "TRAILING")
            self.expect(")")
            return ("func", "TRIM-" + side.val if side else "TRIM", [x])
        self.expect("(")
        args = self.subscripts()
        need = {"MOD": 2, "REM": 2, "MAX": 0, "MIN": 0, "SUM": 0}.get(tok.val, 1)
        if need and len(args) != need or not args:
            raise CobolError("FUNCTION %s takes %d argument(s)" % (tok.val, need or 1), tok.line)
        if tok.val == "LENGTH":
            if args[0][0] == "str":
                return ("num", len(args[0][1]))
            return ("length", args[0])
        if tok.val == "SUM":
            e = args[0]
            for a in args[1:]:
                e = ("bin", "+", e, a)
            return e
        return ("func", tok.val, args)

    def has_colon_ahead(self):
        depth = 0
        k = 0
        while True:
            tok = self.peek(k)
            if tok.kind == "eof":
                return False
            if tok.is_("("):
                depth += 1
            elif tok.is_(")"):
                depth -= 1
                if depth == 0:
                    return False
            elif tok.is_(":") and depth == 1:
                return True
            k += 1

    def subscripts(self):
        subs = []
        while not self.at(")"):
            subs.append(self.expr())
        self.expect(")")
        return subs

    def paren_list(self):
        self.expect("(")
        return self.subscripts()

    def operand(self):
        """A literal, figurative constant or identifier (no arithmetic)."""
        tok = self.peek()
        if tok.kind in ("str", "num") or (tok.kind == "word" and
                                           (tok.val in FIGURATIVE or tok.val in ("ALL", "NULL", "NULLS"))):
            return self.literal()
        return self.identifier()

    def expr(self):
        left = self.term()
        while self.at("+", "-"):
            op = self.next().val
            left = ("bin", op, left, self.term())
        return left

    def term(self):
        left = self.factor()
        while self.at("*", "/"):
            op = self.next().val
            left = ("bin", op, left, self.factor())
        return left

    def factor(self):
        if self.accept("-"):
            return ("neg", self.factor())
        if self.accept("+"):
            return self.factor()
        if self.accept("("):
            e = self.expr()
            self.expect(")")
            if self.accept("**"):
                return ("bin", "**", e, self.factor())
            return e
        x = self.operand()
        if self.accept("**"):
            return ("bin", "**", x, self.factor())
        return x

    # conditions ----------------------------------------------------------
    def condition(self):
        self.last_rel = None
        return self.cond_or()

    def cond_or(self):
        left = self.cond_and()
        while self.accept("OR"):
            left = ("or", left, self.cond_and())
        return left

    def cond_and(self):
        left = self.cond_not()
        while self.accept("AND"):
            left = ("and", left, self.cond_not())
        return left

    def cond_not(self):
        if self.last_rel is not None:
            c = self.abbreviated()
            if c is not None:
                return c
        if self.at("NOT") and not self.peek(1).is_(*RELOPS) and \
                not self.peek(1).is_("EQUAL", "GREATER", "LESS"):
            self.next()
            return ("not", self.cond_not())
        return self.cond_primary()

    def abbreviated(self):
        """IF A = 1 OR 3, IF A > 1 AND < 9: the subject (and the operator)
        come from the relation before."""
        subj, op0, neg0 = self.last_rel
        save = self.i
        k = 1 if self.at("NOT") else 0
        if self.peek(k).is_(*RELOPS) or self.peek(k).is_("EQUAL", "GREATER", "LESS"):
            neg, op = self.relop()
            right = self.expr()
            self.last_rel = (subj, op, neg)
            c = ("rel", op, subj, right)
            return ("not", c) if neg else c
        if self.at("("):
            return None
        neg = bool(self.accept("NOT"))
        if self.peek().kind == "word" and self.peek().val in self.conds \
                and self.peek().val not in self.names:
            self.i = save
            return None
        try:
            right = self.expr()
        except CobolError:
            self.i = save
            return None
        if self.relop_ahead():
            self.i = save
            return None
        self.last_rel = (subj, op0, neg0)
        c = ("rel", op0, subj, right)
        return ("not", c) if neg0 != neg else c

    CLASSES = {"NUMERIC", "ALPHABETIC", "ALPHABETIC-UPPER", "ALPHABETIC-LOWER"}

    def cond_primary(self):
        if self.at("("):
            save = self.i
            keep = self.last_rel
            self.next()
            try:
                self.last_rel = None
                c = self.cond_or()
                if self.accept(")") and not self.relop_ahead() and not self.at("+", "-", "*", "/"):
                    self.last_rel = None
                    return c
            except CobolError:
                pass
            self.i = save
            self.last_rel = keep
        tok = self.peek()
        if tok.kind == "word" and tok.val in self.conds and tok.val not in self.names:
            return self.identifier()
        left = self.expr()
        k = 1 if self.at("IS") else 0
        neg = self.peek(k).is_("NOT")
        what = self.peek(k + neg)
        if what.kind == "word" and (what.val in self.CLASSES or what.val in self.classes
                                    or what.val in ("POSITIVE", "NEGATIVE", "ZERO", "ZEROS", "ZEROES")):
            self.i += k + neg + 1
            if what.val in self.CLASSES or what.val in self.classes:
                c = ("class", what.val, left, self.classes.get(what.val))
            else:
                op = {"POSITIVE": ">", "NEGATIVE": "<"}.get(what.val, "=")
                c = ("rel", op, left, ("num", 0) if left[0] != "ref" or op != "=" else
                     ("fig", b"0"))
            self.last_rel = None
            return ("not", c) if neg else c
        neg, op = self.relop()
        if op is None:
            raise self.err("expected a relational operator, found %r" % self.peek().raw)
        right = self.expr()
        self.last_rel = (left, op, neg)
        c = ("rel", op, left, right)
        return ("not", c) if neg else c

    def relop_ahead(self):
        return self.at(*RELOPS) or self.at("NOT", "IS", "EQUAL", "GREATER", "LESS", "EXCEEDS",
                                           "NUMERIC", "POSITIVE", "NEGATIVE") or \
            self.peek().kind == "word" and (self.peek().val in self.CLASSES
                                            or self.peek().val in self.classes)

    def relop(self):
        self.accept("IS")
        neg = bool(self.accept("NOT"))
        if self.at(*RELOPS):
            op = self.next().val
            if op == "<>":
                return not neg, "="
            self.accept("TO", "THAN")
            return neg, op
        if self.accept("EQUAL", "EQUALS"):
            self.accept("TO")
            return neg, "="
        if self.accept("GREATER"):
            self.accept("THAN")
            if self.accept("OR"):
                self.expect("EQUAL")
                self.accept("TO")
                return neg, ">="
            return neg, ">"
        if self.accept("LESS"):
            self.accept("THAN")
            if self.accept("OR"):
                self.expect("EQUAL")
                self.accept("TO")
                return neg, "<="
            return neg, "<"
        return neg, None

    # statements ----------------------------------------------------------
    def target_list(self):
        out = []
        while self.peek().kind == "word" and self.is_data_name(self.peek()):
            k, ref = self.identifier()
            if k != "ref":
                raise self.err("a condition name cannot be a target")
            out.append(ref)
            if self.accept("ROUNDED"):
                ref["round"] = "NEAREST-AWAY-FROM-ZERO"
                if self.accept("MODE"):
                    self.accept("IS")
                    ref["round"] = self.next().val
        if not out:
            tok = self.peek()
            if tok.kind == "word" and tok.val not in KEYWORDS_NOT_NAMES:
                raise self.err("unknown data name %s" % tok.val)
            raise self.err("expected a data name, found %r" % tok.raw)
        return out

    def phrases(self, on, *words):
        """[NOT] [ON] SIZE ERROR and its cousins: (statements, NOT statements)"""
        yes = no = None
        while True:
            save = self.i
            neg = bool(self.accept("NOT"))
            self.accept(on)
            if not self.at(words[0]):
                self.i = save
                return yes, no
            for w in words:
                self.expect(w)
            body = self.statements({"NOT", "ON"} | {words[0]})
            if neg:
                no = body
            else:
                yes = body

    def size_error(self, st):
        yes, no = self.phrases("ON", "SIZE", "ERROR")
        if yes is not None or no is not None:
            st["szerr"] = yes or []
            st["nszerr"] = no or []
        return st

    def st_MOVE(self):
        if self.accept("CORRESPONDING", "CORR"):
            a = self.identifier()[1]
            self.expect("TO")
            b = self.identifier()[1]
            body = [{"op": "move", "src": ("ref", x), "dst": [y], "line": a["line"]}
                    for x, y in self.corresponding(a, b, False)]
            return {"op": "block", "body": body}
        src = self.operand()
        self.expect("TO")
        return {"op": "move", "src": src, "dst": self.target_list()}

    def corresponding(self, a, b, numeric):
        """Pairs of items with the same name in two groups."""
        def sub(ref, it):
            return dict(ref, item=it)
        out = []
        for x in a["item"].children:
            if x.name is None or x.occurs or x.redefines:
                continue
            for y in b["item"].children:
                if y.name != x.name or y.occurs or y.redefines:
                    continue
                if x.children and y.children:
                    out += self.corresponding(sub(a, x), sub(b, y), numeric)
                elif not x.children and not y.children or not numeric:
                    out.append((sub(a, x), sub(b, y)))
        return out

    def arith_corr(self, word, sign):
        a = self.identifier()[1]
        self.expect(word)
        b = self.identifier()[1]
        body = [{"op": "add", "expr": ("ref", x), "dst": [y], "sign": sign, "line": a["line"]}
                for x, y in self.corresponding(a, b, True)]
        return {"op": "block", "body": body}

    def arith_operands(self, stop):
        out = []
        while not self.at(*stop):
            out.append(self.operand())
        return out

    def st_ADD(self):
        if self.accept("CORRESPONDING", "CORR"):
            return self.arith_corr("TO", 1)
        srcs = self.arith_operands(("TO", "GIVING"))
        giving = None
        tgts = []
        if self.accept("TO"):
            if self.at("GIVING"):
                raise self.err("ADD ... TO GIVING needs an operand")
            tgts = self.target_list() if not self.giving_ahead() else [self.operand()]
        if self.accept("GIVING"):
            giving = self.target_list()
        if giving:
            e = None
            for s in srcs + [("ref", t) if isinstance(t, dict) else t for t in tgts]:
                e = s if e is None else ("bin", "+", e, s)
            st = {"op": "compute", "dst": giving, "expr": e}
        else:
            e = None
            for s in srcs:
                e = s if e is None else ("bin", "+", e, s)
            st = {"op": "add", "expr": e, "dst": tgts, "sign": 1}
        self.size_error(st)
        self.accept("END-ADD")
        return st

    def giving_ahead(self):
        k = 0
        while self.peek(k).kind not in ("eof",) and not self.peek(k).is_("."):
            if self.peek(k).is_("GIVING"):
                return True
            if self.peek(k).kind == "word" and self.peek(k).val in VERBS:
                return False
            k += 1
        return False

    def st_SUBTRACT(self):
        if self.accept("CORRESPONDING", "CORR"):
            return self.arith_corr("FROM", -1)
        srcs = self.arith_operands(("FROM",))
        self.expect("FROM")
        if self.giving_ahead():
            base = self.operand()
            self.expect("GIVING")
            giving = self.target_list()
            e = base
            for s in srcs:
                e = ("bin", "-", e, s)
            st = self.size_error({"op": "compute", "dst": giving, "expr": e})
            self.accept("END-SUBTRACT")
            return st
        tgts = self.target_list()
        e = None
        for s in srcs:
            e = s if e is None else ("bin", "+", e, s)
        st = self.size_error({"op": "add", "expr": e, "dst": tgts, "sign": -1})
        self.accept("END-SUBTRACT")
        return st

    def st_MULTIPLY(self):
        a = self.operand()
        self.expect("BY")
        if self.giving_ahead():
            b = self.operand()
            self.expect("GIVING")
            dst = self.target_list()
            st = self.size_error({"op": "compute", "dst": dst, "expr": ("bin", "*", a, b)})
            self.accept("END-MULTIPLY")
            return st
        dst = self.target_list()
        st = self.size_error({"op": "update", "dst": dst, "fn": lambda t: ("bin", "*", t, a), "arg": a})
        self.accept("END-MULTIPLY")
        return st

    def st_DIVIDE(self):
        a = self.operand()
        if self.accept("INTO"):
            num, den = None, a
            if self.giving_ahead():
                num = self.operand()
        else:
            self.expect("BY")
            num, den = a, self.operand()
        if num is None:
            st = {"op": "update", "dst": self.target_list(), "fn": lambda t: ("bin", "/", t, a),
                  "arg": a}
        else:
            self.expect("GIVING")
            st = {"op": "divide", "dst": self.target_list(), "num": num, "den": den, "rem": None}
            if self.accept("REMAINDER"):
                st["rem"] = self.target_list()[0]
        self.size_error(st)
        self.accept("END-DIVIDE")
        return st

    def st_COMPUTE(self):
        dst = self.target_list()
        if not self.accept("="):
            self.expect("EQUAL")
        e = self.expr()
        st = self.size_error({"op": "compute", "dst": dst, "expr": e})
        self.accept("END-COMPUTE")
        return st

    def st_IF(self):
        c = self.condition()
        self.accept("THEN")
        then = self.statements({"ELSE", "END-IF"})
        els = []
        if self.accept("ELSE"):
            els = self.statements({"END-IF"})
        self.accept("END-IF")
        return {"op": "if", "cond": c, "then": then, "else": els}

    def st_NEXT(self):
        self.expect("SENTENCE")
        self.next_sentence = True
        return {"op": "next_sentence"}

    def st_EVALUATE(self):
        subjs = []
        while True:
            if self.accept("TRUE"):
                subjs.append(("true",))
            elif self.accept("FALSE"):
                subjs.append(("false",))
            else:
                save = self.i
                try:
                    c = self.condition()
                    subjs.append(("truth", c))
                except CobolError:
                    self.i = save
                    subjs.append(self.expr())
            if not self.accept("ALSO"):
                break
        whens = []
        while self.accept("WHEN"):
            if self.accept("OTHER"):
                whens.append((None, self.statements({"WHEN", "END-EVALUATE"})))
                continue
            objs = [self.when_objects(subjs)]
            while self.at("WHEN") and not self.peek(1).is_("OTHER"):
                self.next()
                objs.append(self.when_objects(subjs))
            if self.at("WHEN") and self.peek(1).is_("OTHER"):
                self.next()
                self.next()
                objs = None
            whens.append((objs, self.statements({"WHEN", "END-EVALUATE"})))
        self.accept("END-EVALUATE")
        return {"op": "evaluate", "subj": subjs[0] if len(subjs) == 1 else ("also", subjs),
                "whens": whens}

    def when_objects(self, subjs):
        objs = []
        for k, subj in enumerate(subjs):
            if k:
                self.expect("ALSO")
            objs.append(self.when_object(subj))
        return objs[0] if len(subjs) == 1 else ("also", objs)

    def when_object(self, subj):
        if self.accept("ANY"):
            return ("any",)
        if subj[0] in ("true", "false", "truth"):
            if self.at("TRUE", "FALSE"):
                return ("cond", ("rel", "=", ("num", 1 if self.next().val == "TRUE" else 0),
                                 ("num", 1)))
            return ("cond", self.condition())
        neg = bool(self.accept("NOT"))
        lo = self.expr()
        hi = None
        if self.accept("THRU", "THROUGH"):
            hi = self.expr()
        return ("val", neg, lo, hi)

    def st_PERFORM(self):
        target = None
        if self.peek().kind == "word" and self.peek().val in self.para_names:
            target = self.para_name()
        st = {"op": "perform", "target": target, "kind": "once"}
        if target is not None and self.accept("THRU", "THROUGH"):
            st["thru"] = self.para_name()
            self.uses_goto = True
        test_after = False
        if self.accept("WITH"):
            self.expect("TEST")
            test_after = bool(self.accept("AFTER"))
            if not test_after:
                self.expect("BEFORE")
        elif self.at("TEST"):
            self.next()
            test_after = bool(self.accept("AFTER"))
            if not test_after:
                self.expect("BEFORE")
        st["after"] = test_after
        if self.accept("UNTIL"):
            st["kind"] = "until"
            st["cond"] = ("rel", "=", ("num", 0), ("num", 1)) if self.accept("EXIT") else self.condition()
        elif self.accept("VARYING"):
            st["kind"] = "varying"
            k, var = self.identifier()
            if k != "ref":
                raise self.err("VARYING needs a data name")
            st["var"] = var
            self.expect("FROM")
            st["from"] = self.expr()
            self.expect("BY")
            st["by"] = self.expr()
            self.expect("UNTIL")
            st["cond"] = self.condition()
            st["afters"] = []
            while self.accept("AFTER"):
                k, var = self.identifier()
                self.expect("FROM")
                a = self.expr()
                self.expect("BY")
                b = self.expr()
                self.expect("UNTIL")
                st["afters"].append((var, a, b, self.condition()))
        elif not self.at(".") and self.peek(1).is_("TIMES"):
            st["kind"] = "times"
            st["count"] = self.expr()
            self.expect("TIMES")
        if target is None:
            st["body"] = self.statements({"END-PERFORM"})
            self.expect("END-PERFORM")
        if st.get("afters"):
            # AFTER is a loop inside the loop, which starts over each time
            inner = {k: v for k, v in st.items() if k in ("op", "target", "body", "after", "thru")}
            var, a, b, c = st["afters"][-1]
            inner.update(kind="varying", var=var, cond=c, line=self.line(), by=b)
            inner["from"] = a
            for var, a, b, c in reversed(st["afters"][:-1]):
                nxt = {"op": "perform", "target": None, "kind": "varying", "var": var, "by": b,
                       "cond": c, "after": st["after"], "body": [inner], "line": self.line()}
                nxt["from"] = a
                inner = nxt
            st["target"] = None
            st.pop("thru", None)
            st["body"] = [inner]
            if any(x["op"] == "exit_perform" for x in inner.get("body", [])):
                raise self.err("EXIT PERFORM in PERFORM VARYING ... AFTER is not supported")
        return st

    def st_EXIT(self):
        if self.accept("PARAGRAPH"):
            return {"op": "exit_para"}
        if self.accept("PERFORM"):
            return {"op": "exit_perform", "cycle": bool(self.accept("CYCLE"))}
        if self.accept("PROGRAM"):
            return {"op": "goback" if self.main else "nop"}  # a main program goes on
        if self.accept("SECTION"):
            return {"op": "exit_section"}
        return {"op": "nop"}

    def st_CONTINUE(self):
        return {"op": "nop"}

    def st_STOP(self):
        if self.peek().kind in ("str", "num"):
            # say it and wait for Enter
            line = self.line()
            return {"op": "block", "body": [
                {"op": "display", "items": [self.display_operand()], "nl": True, "fd": 1, "line": line},
                {"op": "wait", "line": line}]}
        self.expect("RUN")
        st = {"op": "stop"}
        self.accept("WITH")
        if self.accept("NORMAL", "ERROR"):
            st["code"] = ("num", 1 if self.t[self.i - 1].val == "ERROR" else 0)
            self.accept("STATUS")
            if self.peek().kind == "num" or self.is_data_name(self.peek()):
                st["code"] = self.operand()
        elif self.peek().kind == "num" or self.at("RETURNING", "GIVING"):
            self.accept("RETURNING", "GIVING")
            st["code"] = self.operand()
        return st

    def st_GOBACK(self):
        if self.at("RETURNING", "GIVING"):
            raise self.err("GOBACK RETURNING is not supported")
        return {"op": "goback" if self.main else "stop"}

    def st_CANCEL(self):
        names = []
        while self.peek().kind == "str":
            names.append(self.next().val.decode("latin-1").upper())
        if not names:
            raise self.err("CANCEL needs the name of a program as a literal")
        return {"op": "cancel", "names": names}

    def st_GO(self):
        self.accept("TO")
        self.uses_goto = True
        names = []
        while self.peek().kind == "word" and self.peek().val in self.para_names:
            names.append(self.para_name())
        if not names:
            raise self.err("GO TO: no paragraph %s" % self.peek().raw)
        if self.accept("DEPENDING"):
            self.accept("ON")
            return {"op": "goto", "names": names, "on": self.identifier()}
        if len(names) != 1:
            raise self.err("GO TO takes one name without DEPENDING ON")
        return {"op": "goto", "names": names, "on": None}

    def st_ACCEPT(self):
        dst = self.target_list()[:1]
        src = None
        if self.accept("FROM"):
            tok = self.next()
            src = tok.val
            if src == "DATE" and self.accept("YYYYMMDD"):
                src = "YYYYMMDD"
            elif src == "DAY" and self.accept("YYYYDDD"):
                src = "YYYYDDD"
            if self.mnemonics.get(src, src) in ("SYSIN", "CONSOLE"):
                src = None
            elif src in ("ENVIRONMENT", "ARGUMENT-VALUE"):
                st = {"op": "accept", "dst": dst, "from": src}
                if src == "ENVIRONMENT":
                    st["name"] = self.operand()
                while True:
                    neg = self.at("NOT") and self.peek(1).is_("ON", "EXCEPTION")
                    if neg:
                        self.next()
                    if not self.at("EXCEPTION") and not (self.at("ON") and self.peek(1).is_("EXCEPTION")):
                        break
                    self.accept("ON")
                    self.next()
                    st["good" if neg else "end"] = self.statements({"NOT", "ON", "EXCEPTION"})
                self.accept("END-ACCEPT")
                return st
            elif src not in ("ARGUMENT-NUMBER", "COMMAND-LINE", "DATE", "YYYYMMDD", "DAY", "YYYYDDD", "TIME", "DAY-OF-WEEK"):
                raise CobolError("ACCEPT FROM %s is not supported" % tok.raw, tok.line)
        self.accept("END-ACCEPT")
        return {"op": "accept", "dst": dst, "from": src}

    def display_operand(self):
        """A literal prints as it was written: 007 is not 7."""
        tok = self.peek()
        if tok.kind == "num":
            self.next()
            return ("str", tok.raw.encode())
        return self.operand()

    def st_STRING(self):
        srcs = []
        while not self.at("INTO"):
            batch = []
            while not self.at("DELIMITED", "INTO"):
                batch.append(self.display_operand())
            delim = None
            if self.accept("DELIMITED"):
                self.accept("BY")
                if not self.accept("SIZE"):
                    delim = self.display_operand()
            srcs += [(x, delim) for x in batch]
        self.expect("INTO")
        into = self.target_list()[0]
        ptr = None
        save = self.i
        self.accept("WITH")
        if self.accept("POINTER"):
            ptr = self.target_list()[0]
        else:
            self.i = save
        yes, no = self.phrases("ON", "OVERFLOW")
        self.accept("END-STRING")
        return {"op": "string", "srcs": srcs, "into": into, "ptr": ptr, "over": yes, "nover": no,
                "w": [into] + ([ptr] if ptr else [])}

    def st_UNSTRING(self):
        src = self.identifier()[1]
        delims = []
        if self.accept("DELIMITED"):
            self.accept("BY")
            while True:
                every = bool(self.accept("ALL"))
                delims.append((self.display_operand(), every))
                if not self.accept("OR"):
                    break
        self.expect("INTO")
        into = []
        w = []
        while self.is_data_name(self.peek()):
            ref = self.identifier()[1]
            d = c = None
            if self.accept("DELIMITER"):
                self.accept("IN")
                d = self.identifier()[1]
            if self.accept("COUNT"):
                self.accept("IN")
                c = self.identifier()[1]
            into.append((ref, d, c))
            w += [x for x in (ref, d, c) if x]
        ptr = tally = None
        save = self.i
        self.accept("WITH")
        if self.accept("POINTER"):
            ptr = self.identifier()[1]
        else:
            self.i = save
        if self.accept("TALLYING"):
            self.accept("IN")
            tally = self.identifier()[1]
        w += [x for x in (ptr, tally) if x]
        yes, no = self.phrases("ON", "OVERFLOW")
        self.accept("END-UNSTRING")
        return {"op": "unstring", "src": src, "delims": delims, "into": into, "ptr": ptr,
                "tally": tally, "over": yes, "nover": no, "w": w}

    def st_SEARCH(self):
        every = bool(self.accept("ALL"))
        table = self.lookup(self.next().val, [], self.line())
        if not table.occurs:
            raise self.err("SEARCH needs a table (OCCURS)")
        if not table.indexes:
            raise self.err("SEARCH needs a table that is INDEXED BY")
        ix = {"item": table.indexes[0], "subs": [], "rs": None, "rl": None, "line": self.line()}
        also = None
        if self.accept("VARYING"):
            v = self.identifier()[1]
            if v["item"] in table.indexes:
                ix = v
            else:
                also = v
        atend = None
        if self.at("AT", "END"):
            self.accept("AT")
            self.expect("END")
            atend = self.statements({"WHEN"})
        whens = []
        while self.accept("WHEN"):
            c = self.condition()
            whens.append((c, self.statements({"WHEN", "END-SEARCH"})))
        self.accept("END-SEARCH")
        return {"op": "search", "all": every, "table": table, "ix": ix, "also": also,
                "over": atend, "whens": whens, "w": [ix] + ([also] if also else [])}

    def st_CALL(self):
        tok = self.peek()
        if tok.kind == "str":
            self.next()
            name = tok.val.decode("latin-1")
        elif self.is_data_name(tok):
            name = self.identifier()
        else:
            raise CobolError("CALL needs the name of a program", tok.line)
        args = []
        mode = "ref"
        if self.accept("USING"):
            while True:
                if self.accept("BY"):
                    m = self.expect("VALUE", "REFERENCE", "CONTENT").val
                    mode = {"VALUE": "val", "REFERENCE": "ref", "CONTENT": "content"}[m]
                    continue
                tok = self.peek()
                if self.accept("OMITTED"):
                    args.append(("ref", None))
                    continue
                if tok.kind in ("str", "num") or (tok.kind == "word" and
                                                   (self.is_data_name(tok) or tok.val in FIGURATIVE)):
                    args.append((mode, self.operand()))
                    continue
                break
        ret = None
        if self.accept("RETURNING", "GIVING"):
            ret = self.target_list()[0]
        word = "EXCEPTION"
        if self.at("OVERFLOW") or self.peek(1).is_("OVERFLOW"):
            word = "OVERFLOW"
        yes, no = self.phrases("ON", word)
        self.accept("END-CALL")
        if not isinstance(name, str) or name.upper() in self.programs or \
                name not in SYSCALLS and yes is not None:
            w = [a[1] for mode, a in args if mode == "ref" and a and a[0] == "ref"]
            return {"op": "invoke", "name": ("str", name.encode()) if isinstance(name, str) else name,
                    "args": args, "ret": ret, "except": yes, "noexcept": no,
                    "w": w + ([ret] if ret else [])}
        if yes is not None or no is not None:
            raise CobolError("a system call has no ON EXCEPTION", tok.line)
        if any(a is None for _, a in args):
            raise CobolError("a system call takes no OMITTED", tok.line)
        return {"op": "call", "name": name, "args": args, "ret": ret}

    def st_DISPLAY(self):
        items = []
        while True:
            tok = self.peek()
            if tok.kind in ("str", "num") or (tok.kind == "word" and
                                               (self.is_data_name(tok) or tok.val in FIGURATIVE)):
                items.append(self.display_operand())
            else:
                break
        upon = None
        if self.accept("UPON"):
            upon = self.next().val
            upon = self.mnemonics.get(upon, upon)
        nl = True
        if self.accept("WITH"):
            self.expect("NO")
            self.expect("ADVANCING")
            nl = False
        elif self.accept("NO"):
            self.expect("ADVANCING")
            nl = False
        self.accept("END-DISPLAY")
        return {"op": "display", "items": items, "nl": nl,
                "fd": 2 if upon in ("SYSERR", "STDERR") else 1}

    def pointer_target(self):
        """ADDRESS OF record, or a pointer: ('of', ref), ('pointer', ref) or None"""
        if self.accept("ADDRESS"):
            self.accept("OF")
            return "of", self.identifier()[1]
        if self.accept("NULL", "NULLS"):
            return "null", None
        return "pointer", self.identifier()[1]

    def st_SET(self):
        if self.accept("ENVIRONMENT"):
            name = self.operand()
            self.expect("TO")
            value = self.operand()
            on = (b"TRUE", b"YES", b"Y", b"ON", b"1", b"T")
            off = (b"FALSE", b"NO", b"N", b"OFF", b"0", b"F")
            if name != ("str", b"COB_LS_SPLIT") or value[0] != "str" or value[1].upper() not in on + off:
                raise self.err("SET ENVIRONMENT is supported for COB_LS_SPLIT, with TRUE or FALSE")
            return {"op": "ls_split", "on": value[1].upper() in on}
        tgt = []
        save = self.i
        depth = 0
        while self.at("ADDRESS") or self.peek().kind == "word" and self.is_data_name(self.peek()):
            tgt.append(self.pointer_target())
            depth += tgt[-1][0] == "of"
        if self.accept("TO") and (depth or self.at("ADDRESS", "NULL", "NULLS")):
            src = self.pointer_target()
            for kind, ref in tgt + [src]:
                if kind == "of" and (kind, ref) != src and not ref["item"].link:
                    raise self.err("SET ADDRESS OF needs a record in the LINKAGE SECTION")
                if kind == "pointer" and (ref["item"].kind, ref["item"].usage) != (None, "BINARY-DOUBLE"):
                    raise self.err("%s is not a pointer" % ref["item"].name)
            return {"op": "set_pointer", "to": tgt, "src": src,
                    "w": [ref for kind, ref in tgt if kind == "pointer"]}
        self.i = save
        tgt = []
        while self.peek().kind == "word" and self.is_data_name(self.peek()):
            tgt.append(self.identifier())
        if self.accept("TO"):
            if self.accept("TRUE"):
                for x in tgt:
                    if x[0] != "cond":
                        raise self.err("SET ... TO TRUE needs a condition name")
                return {"op": "set_true", "conds": tgt}
            if self.accept("FALSE"):
                return {"op": "set_true", "conds": tgt, "false": True}
            e = self.expr()
            return {"op": "compute", "dst": [x[1] for x in tgt], "expr": e}
        if self.accept("UP"):
            self.expect("BY")
            return {"op": "add", "expr": self.expr(), "dst": [x[1] for x in tgt], "sign": 1}
        if self.accept("DOWN"):
            self.expect("BY")
            return {"op": "add", "expr": self.expr(), "dst": [x[1] for x in tgt], "sign": -1}
        raise self.err("this SET is not supported")

    def st_INSPECT(self):
        k, ref = self.identifier()
        if k != "ref":
            raise self.err("INSPECT needs a data name")
        st = {"op": "inspect", "dst": ref, "tally": [], "repl": [], "w": []}

        def region():
            out = []
            while self.at("BEFORE", "AFTER"):
                w = self.next().val
                self.accept("INITIAL")
                out.append((w, self.display_operand()))
            return out, None

        if self.accept("TALLYING"):
            while self.is_data_name(self.peek()):
                cnt = self.identifier()[1]
                st["w"].append(cnt)
                self.expect("FOR")
                while self.at("CHARACTERS", "ALL", "LEADING", "TRAILING"):
                    kind = self.next().val
                    if kind == "CHARACTERS":
                        st["tally"].append((cnt, kind, None, None) + region())
                        continue
                    while True:
                        x = self.display_operand()
                        st["tally"].append((cnt, kind, x, None) + region())
                        tok = self.peek()
                        if tok.kind not in ("str", "num") and not (
                                tok.kind == "word" and tok.val in FIGURATIVE) and not (
                                self.is_data_name(tok) and not self.peek(1).is_("FOR")):
                            break
        if self.accept("REPLACING"):
            st["w"].append(ref)
            kind = None
            while True:
                if self.accept("CHARACTERS"):
                    self.expect("BY")
                    x = self.display_operand()
                    st["repl"].append((None, "CHARACTERS", None, x) + region())
                    continue
                if self.at("ALL", "LEADING", "FIRST", "TRAILING"):
                    kind = self.next().val
                elif kind is None or not (self.peek().kind in ("str", "num")
                                          or self.is_data_name(self.peek())
                                          or self.peek().val in FIGURATIVE):
                    break
                x = self.display_operand()
                self.expect("BY")
                y = self.display_operand()
                st["repl"].append((None, kind, x, y) + region())
        if self.accept("CONVERTING"):
            a = self.operand()
            self.expect("TO")
            b = self.operand()
            before, _ = region()
            if st["tally"] or st["repl"]:
                raise self.err("CONVERTING stands alone")
            conv = {"op": "convert", "dst": ref, "from": a, "to": b}
            if before:
                conv["before"] = before
            return conv
        if not st["tally"] and not st["repl"]:
            raise self.err("INSPECT needs TALLYING, REPLACING or CONVERTING")
        return st

    def st_INITIALIZE(self):
        st = {"op": "initialize", "dst": self.target_list()}
        self.accept("WITH")
        if self.accept("FILLER"):
            st["filler"] = True
        save = self.i
        if self.accept("ALL") and self.accept("TO"):
            self.expect("VALUE")
            st["tovalue"] = True
        else:
            self.i = save
        self.accept("THEN")
        if self.accept("REPLACING"):
            st["by"] = {}
            while self.at("NUMERIC", "ALPHANUMERIC", "ALPHABETIC", "NUMERIC-EDITED",
                          "ALPHANUMERIC-EDITED"):
                cat = self.next().val
                self.accept("DATA")
                self.expect("BY")
                st["by"][cat] = self.operand()
        if self.accept("DEFAULT") or self.at("THEN"):
            raise self.err("INITIALIZE ... DEFAULT is not supported")
        return st


def _dims_count(self):
    n = 0
    it = self
    while it is not None:
        if it.occurs:
            n += 1
        it = it.parent
    return n


Item.dims_count = _dims_count


# ---------------------------------------------------------------------------
# storage layout
# ---------------------------------------------------------------------------

def classify(it):
    """What an elementary item is, from its PICTURE and USAGE."""
    if it.children:
        if it.pic:
            raise CobolError("a group item cannot have a PICTURE", it.line)
        if it.usage:  # it is that of the items in it
            for ch in it.children:
                ch.usage = ch.usage or it.usage
            it.usage = None
        it.kind = "group"
        for ch in it.children:
            classify(ch)
        return
    if it.usage in BINARY_USAGE or it.usage == "INDEX":
        if it.pic:
            raise CobolError("%s takes no PICTURE" % it.usage, it.line)
        it.kind = "bin"
        it.size = BINARY_USAGE.get(it.usage, 4)
        it.digits = DISPLAY_DIGITS[it.size]
        if it.usage == "INDEX":
            it.digits = 9
        return
    if it.pic is None:
        raise CobolError("%s needs a PICTURE or a USAGE" % (it.name or "FILLER"), it.line)
    info = pic_info(it.pic, it.line)
    if it.usage is not None and info[0] != "num":
        raise CobolError("%s needs a numeric PICTURE" % it.usage, it.line)
    if info[0] == "num" and it.blank_zero:
        _, d, signed, scale = info
        if signed or it.usage is not None:
            raise CobolError("BLANK WHEN ZERO needs an edited or an unsigned DISPLAY item", it.line)
        info = ("edited", d, d - scale, scale, "9" * (d - scale) + "V" * (scale > 0) + "9" * scale)
    if info[0] == "num":
        _, d, it.signed, it.scale = info
        it.pdigits = d
        binsize = 1 if d <= 2 else 2 if d <= 4 else 4 if d <= 9 else 8
        if it.usage == "COMP-5" and it.scale == 0:
            it.kind = "bin"
            it.size = binsize
            it.digits = DISPLAY_DIGITS[it.size]  # GnuCOBOL shows the whole size
            return
        it.kind = "num"
        it.digits = d
        it.enc = {None: "disp", "COMP-3": "comp3", "COMP": "comp", "COMP-5": "comp5"}[it.usage]
        if it.sign_lead or it.sign_sep:
            if not it.signed:
                raise CobolError("SIGN needs an S in the PICTURE", it.line)
        it.size = {"disp": d + it.sign_sep, "comp3": d // 2 + 1}.get(it.enc, binsize)
        return
    it.kind = info[0]
    it.size = info[1]
    if it.kind == "edited":
        it.pdigits = info[2] + info[3]
        it.scale = info[3]
        it.edit = info[4]
    elif it.kind == "aedited":
        it.edit = info[2]


def refs_in(x):
    """Every reference in an expression, a condition or a statement, without
    the statements nested in it."""
    if isinstance(x, dict):
        if "item" in x and "subs" in x:
            yield x
        for k, v in x.items():
            if k == "whens":
                for w in v:
                    yield from refs_in(w[0])
            elif k not in NESTED and k not in ("fn", "line", "item"):
                yield from refs_in(v)
    elif isinstance(x, (list, tuple)):
        if len(x) == 3 and x[0] == "cond" and isinstance(x[1], CondName):
            yield {"item": x[1].parent, "subs": x[2], "rs": None, "rl": None}
            yield from refs_in(x[2])
            return
        for v in x:
            yield from refs_in(v)


NESTED = ("then", "else", "body", "over", "nover", "szerr", "nszerr", "good", "end", "invalid",
          "except", "noexcept")


def find_raw(parser):
    """Mark the numbers whose bytes something looks at.

    A PIC 9 or COMP-3 number that is only ever used as a number doesn't need
    COBOL's bytes: cobasm keeps it as a machine integer. It needs them when a
    group around it is moved, compared, displayed or redefined, when it is
    reference-modified, and when its address is passed on."""
    def tree(it):
        it.raw = True
        for ch in it.children:
            tree(ch)

    for it in parser.items:
        if it.redefines is not None:
            tree(it)
            tree(it.redefines)
        if it.children and it.value is not None:
            tree(it)
    for it in parser.records:
        if it.link:
            tree(it)
    for f in parser.files:
        for it in f.records:
            tree(it)
        if f.status:
            f.status["item"].raw = True
    for _, stmts, _, _ in parser.paras:
        for st in walk_statements(stmts or []):
            op = st["op"]
            free = [id(r) for r in st["dst"]] if op == "initialize" else []
            for r in refs_in(st):
                it = r["item"]
                if it.children and id(r) not in free:
                    tree(it)
                elif r["rs"] is not None:
                    it.raw = True
            look = []
            if op in ("inspect", "convert"):
                look = [st["dst"]]
            elif op == "unstring":
                look = [st["src"]]
            elif op == "string":
                look = [st["into"]]
            elif op in ("call", "invoke"):
                look = [a[1] for m, a in st["args"] if m != "val" and a and a[0] == "ref"]
                if op == "invoke" and st["ret"]:
                    look.append(st["ret"])
            elif op == "set_pointer":
                look = [ref for kind, ref in st["to"] + [st["src"]] if kind == "of"]
            elif op == "sort_table":
                tree(st["table"]["item"])
            elif op == "move":
                src = st["src"]
                group = src[0] == "ref" and src[1]["item"].children
                for r in st["dst"]:
                    if group:
                        look.append(r)
                    elif r["item"].children and src[0] == "ref":
                        look.append(src[1])
            for r in look:
                r["item"].raw = True


def encode_number(it, v):
    """The bytes of a number item that holds v (scaled to the item)."""
    mag = abs(v) % 10 ** it.pdigits
    neg = v < 0 and it.signed and mag
    if not it.raw or it.enc == "comp5":
        return ((-mag if neg else mag) % (1 << 8 * it.size)).to_bytes(it.size, "little")
    if it.enc == "comp":
        return ((-mag if neg else mag) % (1 << 8 * it.size)).to_bytes(it.size, "big")
    if it.enc == "comp3":
        text = "%0*d" % (it.size * 2 - 1, mag)
        return bytes.fromhex(text + ("d" if neg else "c" if it.signed else "f"))
    text = bytearray(b"%0*d" % (it.pdigits, mag))
    if it.sign_sep:
        sign = b"-" if neg else b"+"
        return bytes(sign + text if it.sign_lead else text + sign)
    if neg:
        text[0 if it.sign_lead else -1] += 0x40
    return bytes(text)


def text_to_number(text, ints, scale):
    """MOVE of text to a number: its digits lined up on the decimal point."""
    body = text.lstrip(b" \t\n\v\f\r")
    neg = body[:1] == b"-"
    if body[:1] in (b"+", b"-"):
        body = body[1:]
    before = body.split(b".")[0]
    count = sum(48 <= c <= 57 for c in before)
    k = 0
    while count > ints:
        while not 48 <= body[k] <= 57:
            k += 1
        k += 1
        count -= 1
    room = count + scale
    digits = b""
    points = 0
    for c in body[k:]:
        if len(digits) == room:
            break
        if 48 <= c <= 57:
            digits += bytes([c])
        elif c == 46 and not points:
            points = 1
        elif c not in b" \t\n\v\f\r,":
            return 0
    v = int(digits.ljust(room, b"0") or b"0")
    return -v if neg else v


def finish_items(parser):
    """Sizes, offsets, dimensions and the initial storage image."""
    shared = {}
    for rec in parser.records:
        if rec.external and shared.setdefault(rec.name, rec) is not rec:
            rec.redefines = shared[rec.name]
    for rec in parser.records:
        classify(rec)
    find_raw(parser)

    def size_of(it):
        if it.children:
            cur = end = 0
            for ch in it.children:
                sz = size_of(ch) * (ch.occurs or 1)
                if ch.redefines is None:
                    ch.offset = cur
                    cur += sz
                    end = max(end, cur)
                else:
                    ch.offset = ch.redefines.offset
                    end = max(end, ch.offset + sz)
            it.size = end
        elif it.kind == "num" and not it.raw and it.enc != "comp5":
            d = it.pdigits
            it.size = 1 if d <= 2 else 2 if d <= 4 else 4 if d <= 9 else 8
            if it.parent is None:
                it.size = max(4, it.size)  # so that a register can hold it
        return it.size

    def place(it, base, dims):
        rel = it.offset
        it.offset = base
        if it.occurs:
            dims = dims + [(it.size, it.occurs)]
        it.dims = dims
        del rel
        for ch in it.children:
            place(ch, base + ch.offset, dims)

    off = 0
    room = {}  # a record that redefines another may be the longer one
    for rec in parser.records:
        size_of(rec)
        base = rec
        while base.redefines is not None:
            base = base.redefines
        room[id(base)] = max(room.get(id(base), 0), rec.size * (rec.occurs or 1))
    for rec in parser.records:
        base = rec
        while base.redefines is not None:
            base = base.redefines
        rec.room = room[id(base)]
        if rec.link and rec.template is None:
            place(rec, 0, [])
            continue
        if rec.redefines is not None:
            place(rec, rec.redefines.offset, [])
            continue
        off = (off + 15) & ~15
        place(rec, off, [])
        off += room[id(rec)]
    total = (off + 63) & ~63
    image = bytearray(total)

    def put_value(it, at):
        kind, v = it.value[:2]
        if it.kind == "bin":
            if kind == "num":
                n = v
            elif kind == "fig" and v == b"0":
                n = 0
            else:
                raise CobolError("%s needs a numeric VALUE" % it.name, it.line)
            lim = 1 << (8 * it.size)
            if it.signed and not (-(lim >> 1) <= n < lim >> 1) or \
                    not it.signed and not (0 <= n < lim):
                raise CobolError("VALUE %d does not fit %s" % (n, it.name), it.line)
            image[at:at + it.size] = (n % lim).to_bytes(it.size, "little")
            return
        if it.kind == "num":
            it.const = number_value(it)
            image[at:at + it.size] = encode_number(it, it.const)
            return
        if kind == "str":
            data = v
        elif kind in ("fig", "all"):
            data = (v * (it.size // max(1, len(v)) + 1))
        elif it.kind == "edited":
            sc = it.value[2] if kind == "dec" else 0
            data = edit_number(it.edit, b"%018d" % abs(v), sc, v < 0, it.blank_zero)
        else:
            data = str(v).encode()
        data = (data + b" " * it.size)[:it.size]
        image[at:at + it.size] = data

    def number_value(it):
        kind, v = it.value[:2]
        if kind == "fig" and v == b"0":
            return 0
        if kind not in ("num", "dec"):
            raise CobolError("%s needs a numeric VALUE" % it.name, it.line)
        sc = it.value[2] if kind == "dec" else 0
        if sc > it.scale or abs(v) * 10 ** (it.scale - sc) >= 10 ** it.pdigits:
            raise CobolError("the VALUE of %s does not fit its PICTURE" % it.name, it.line)
        if v < 0 and not it.signed:
            raise CobolError("a negative VALUE for unsigned %s" % it.name, it.line)
        return v * 10 ** (it.scale - sc)

    def init(it, at):
        for k in range(it.occurs or 1):
            here = at + k * it.size
            if it.value is not None:
                put_value(it, here)
            elif it.kind == "num":
                image[here:here + it.size] = encode_number(it, 0)
                it.const = 0
            elif it.kind == "edited":
                image[here:here + it.size] = edit_number(it.edit, b"0", 0, False, it.blank_zero)
            elif it.kind in ("alnum", "aedited"):
                image[here:here + it.size] = b" " * it.size
            elif it.kind == "group":
                for ch in it.children:
                    if ch.redefines is None:
                        init(ch, here + (ch.offset - it.offset))
                    elif ch.value is not None:
                        init(ch, here + (ch.offset - it.offset))

    for rec in parser.records:
        if (rec.redefines is None or rec.value is not None) and \
                not (rec.link and rec.template is None):
            init(rec, rec.offset)

    def move(it, by):
        it.offset -= by
        it.sym = ""
        for ch in it.children:
            move(ch, by)
    for rec in parser.records:
        if rec.link:
            if rec.template is not None:
                rec.template = rec.offset
            move(rec, rec.offset)
    return total, image


# ---------------------------------------------------------------------------
# which items are never written: those become constants
# ---------------------------------------------------------------------------

def walk_statements(stmts):
    for st in stmts:
        yield st
        for key in NESTED:
            if st.get(key):
                yield from walk_statements(st[key])
        for w in st.get("whens", ()):
            yield from walk_statements(w[1])


def written_by(st):
    """The references a statement stores into."""
    op = st["op"]
    out = list(st.get("w", ()))
    if op in ("move", "add", "compute", "update", "initialize", "divide", "accept"):
        out += st["dst"]
    if op == "divide" and st["rem"]:
        out.append(st["rem"])
    elif op == "perform" and st["kind"] == "varying":
        out.append(st["var"])
    elif op == "convert":
        out.append(st["dst"])
    elif op == "set_true":
        out += [{"item": cn.parent, "subs": subs, "rs": None} for _, cn, subs in st["conds"]]
    elif op == "set_pointer":
        # who knows what is written through the pointer
        out += [ref for kind, ref in st["to"] + [st["src"]] if kind == "of"]
    elif op == "call":
        out += [a[1] for mode, a in st["args"] if mode == "ref" and a[0] == "ref"]
        if st["ret"]:
            out.append(st["ret"])
    return out


def performs(st):
    """The paragraphs a statement performs: (first, last)"""
    if st.get("target"):
        return [(st["target"], st.get("thru") or st["target"])]
    if st.get("handler"):
        return [(st["handler"], st["handler"])]
    return st.get("targets", ())


def find_constants(parser, image):
    dirty = set()  # records written somewhere

    def mark(item):
        rec = item.record()
        dirty.add(id(rec))
        # a record that redefines another, or is redefined, shares its bytes
        for r in parser.records:
            if r.redefines is rec or rec.redefines is r:
                dirty.add(id(r))

    for _, stmts, _, _ in parser.paras:
        for st in walk_statements(stmts or []):
            for r in written_by(st):
                mark(r["item"])
    for it in parser.items:
        rec = it.record()
        value, it.const = it.const, None
        if id(rec) in dirty or it.dims or it.redefines is not None or rec.link:
            continue
        if rec.redefines is not None or it.name == "RETURN-CODE":
            continue
        if it.kind == "num":
            it.const = value
        elif it.kind == "bin":
            raw = bytes(image[it.offset:it.offset + it.size])
            it.const = int.from_bytes(raw, "little", signed=it.signed)
        else:
            it.const = bytes(image[it.offset:it.offset + it.size])


# ---------------------------------------------------------------------------
# code generation
# ---------------------------------------------------------------------------

R64 = ["rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "r8", "r9", "r10", "r11",
       "r12", "r13", "r14", "r15"]
SUB = {
    "rax": ("eax", "ax", "al"), "rbx": ("ebx", "bx", "bl"), "rcx": ("ecx", "cx", "cl"),
    "rdx": ("edx", "dx", "dl"), "rsi": ("esi", "si", "sil"), "rdi": ("edi", "di", "dil"),
    "rbp": ("ebp", "bp", "bpl"),
}
for _r in ("r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"):
    SUB[_r] = (_r + "d", _r + "w", _r + "b")


def reg(r, size):
    if size == 8:
        return "%" + r
    return "%" + SUB[r][{4: 0, 2: 1, 1: 2}[size]]


SUFFIX = {1: "b", 2: "w", 4: "l", 8: "q"}
POOL = ["rbx", "rbp", "r12", "r13", "r14", "r15", "r8", "r9", "r10", "r11", "rsi", "rdi", "rcx"]

# The C library calls cobasm turns into system calls: (number, argument count,
# how the result maps back to the C library's).
SYSCALLS = {
    "read": (0, 3, "libc"), "write": (1, 3, "libc"), "close": (3, 1, "libc"),
    "socket": (41, 3, "libc"), "connect": (42, 3, "libc"),
    "accept": (43, 3, "libc"), "sendto": (44, 6, "libc"), "recvfrom": (45, 6, "libc"),
    "send": (44, 4, "libc"), "recv": (45, 4, "libc"),
    "shutdown": (48, 2, "libc"), "bind": (49, 3, "libc"), "listen": (50, 2, "libc"),
    "setsockopt": (54, 5, "libc"), "getsockopt": (55, 5, "libc"),
    "fork": (57, 0, "libc"), "getpid": (39, 0, "libc"), "kill": (62, 2, "libc"),
    "exit": (231, 1, "libc"), "_exit": (231, 1, "libc"),
    "epoll_wait": (232, 4, "libc"), "epoll_ctl": (233, 4, "libc"),
    "epoll_create1": (291, 1, "libc"), "accept4": (288, 4, "libc"),
    "sched_getaffinity": (204, 3, "affinity"), "sched_yield": (24, 0, "libc"),
    "writev": (20, 3, "libc"), "dup2": (33, 2, "libc"), "pipe": (22, 1, "libc"),
    "nanosleep": (35, 2, "libc"), "time": (201, 1, "libc"),
}
ARGREGS = ["rdi", "rsi", "rdx", "r10", "r8", "r9"]


class Pool:
    def __init__(self, regs=None):
        self.free = list(regs or POOL)
        self.all = tuple(self.free)

    def take(self):
        if not self.free:
            raise CobolError("expression too complex (out of registers)")
        return self.free.pop(0)

    def give(self, r):
        if r is not None and r not in self.free and r in self.all:
            self.free.insert(0, r)


class Mem:
    """A memory operand: sym+disp(base,index,scale)."""

    def __init__(self, sym, disp, base=None, index=None, scale=1):
        self.sym, self.disp, self.base, self.index, self.scale = sym, disp, base, index, scale

    def at(self, delta):
        return Mem(self.sym, self.disp + delta, self.base, self.index, self.scale)

    def regs(self):
        return [r for r in (self.base, self.index) if r]

    def __str__(self):
        d = "%s%+d" % (self.sym, self.disp) if self.disp else self.sym
        if self.base is None and self.index is None:
            return "%s(%%rip)" % d
        if self.index is None:
            return "%s(%%%s)" % (d, self.base)
        return "%s(%s,%%%s,%d)" % (d, "%" + self.base if self.base else "", self.index, self.scale)


def imm_ok(n):
    return -(1 << 31) <= n < (1 << 31)


# ---------------------------------------------------------------------------
# decimal numbers: exact arithmetic on integers
# ---------------------------------------------------------------------------
#
# A COBOL number is an integer with a decimal point somewhere in it. An
# expression becomes one integer expression over one denominator, so nothing is
# rounded on the way: COMPUTE D = P * R / 3650000 + 0.005 is
# trunc((P * R + 1825000) / 3650000) in cents. Every node knows the range its
# value can have, from the PICTUREs, and that decides whether 64-bit registers
# are enough, whether a sign can happen and whether a result can overflow.

class Int:
    """An integer expression: k is c (constant), ld (load), hid (a hidden
    slot), + - * or neg."""
    __slots__ = ("k", "a", "b", "lo", "hi", "wide")

    def __init__(self, k, a, b, lo, hi):
        self.k, self.a, self.b, self.lo, self.hi = k, a, b, lo, hi
        self.wide = not (-(1 << 63) <= lo and hi < 1 << 63)
        if k in ("+", "-", "*", "neg"):
            self.wide = self.wide or a.wide or (b is not None and b.wide)


def ic(n):
    return Int("c", n, None, n, n)


def iadd(a, b):
    if a.k == "c" and b.k == "c":
        return ic(a.a + b.a)
    if a.k == "c":
        a, b = b, a
    if b.k == "c" and b.a == 0:
        return a
    return Int("+", a, b, a.lo + b.lo, a.hi + b.hi)


def isub(a, b):
    if b.k == "c":
        return iadd(a, ic(-b.a))
    return Int("-", a, b, a.lo - b.hi, a.hi - b.lo)


def imul(a, b):
    if a.k == "c" and b.k == "c":
        return ic(a.a * b.a)
    if a.k == "c":
        a, b = b, a
    if b.k == "c":
        if b.a == 1:
            return a
        if b.a == 0:
            return ic(0)
        if a.k == "*" and a.b.k == "c":
            return imul(a.a, ic(a.b.a * b.a))
    ends = (a.lo * b.lo, a.lo * b.hi, a.hi * b.lo, a.hi * b.hi)
    return Int("*", a, b, min(ends), max(ends))


def ineg(a):
    return ic(-a.a) if a.k == "c" else Int("neg", a, None, -a.hi, -a.lo)


def ends(d):
    """Does 1/d end as a decimal?"""
    for p in (2, 5):
        while d % p == 0:
            d //= p
    return d == 1


class Frac:
    """n / (d * dd): d is a positive constant, dd an Int or None.

    GnuCOBOL cuts a quotient at 38 digits and goes on, so 1 / 3 * 3 is a hair
    less than 1. That shows only when the exact value lies on the boundary
    between two results. inexact is None or (terms, scaled): a term is (signs, a,
    b), a quotient a / b in the value and numbers whose signs multiply to the
    sign it has there; scaled says that a term was multiplied. One quotient that wasn't can't land on a boundary
    unless it ends there, and then nothing was cut."""
    __slots__ = ("n", "d", "dd", "inexact")

    def __init__(self, n, d=1, dd=None, inexact=None):
        self.n, self.d, self.dd, self.inexact = n, d, dd, inexact


class Numbers:
    """The part of the code generator that knows decimal numbers."""

    # --- from an expression to a Frac
    def lower(self, e):
        k = e[0]
        if k == "num":
            return Frac(ic(e[1]))
        if k == "dec":
            return Frac(ic(e[1]), 10 ** e[2])
        if k == "fig" and e[1] == b"0":
            return Frac(ic(0))
        if k == "int":  # an Int made earlier: (int, node, denominator)
            return Frac(e[1], e[2])
        if k == "ref":
            r = e[1]
            it = r["item"]
            if it.kind == "bin":
                c = self.const(e)
                if c is not None:
                    return Frac(ic(c))
                bits = 8 * it.size
                if it.signed:
                    return Frac(Int("ld", r, None, -(1 << bits - 1), (1 << bits - 1) - 1))
                return Frac(Int("ld", r, None, 0, (1 << bits) - 1))
            if it.kind == "num" and r["rs"] is None:
                if it.const is not None and not r["subs"]:
                    return Frac(ic(it.const), 10 ** it.scale)
                if it.enc == "comp5":
                    top = (1 << 8 * it.size - (1 if it.signed else 0)) - 1
                else:
                    top = 10 ** it.pdigits - 1
                return Frac(Int("ld", r, None, -top if it.signed else 0, top), 10 ** it.scale)
            if it.kind == "edited":
                raise self.err("%s is edited; it is not a number" % it.name)
            raise self.err("%s is not numeric" % it.name)
        if k == "neg":
            x = self.lower(e[1])
            ix = x.inexact
            if ix:
                ix = [(s + (ic(-1),), p, q) for s, p, q in ix[0]], ix[1]
            return Frac(ineg(x.n), x.d, x.dd, ix)
        if k == "bin":
            op = e[1]
            if op == "**":
                p = self.lower(e[3])
                if p.n.k != "c" or p.dd or p.n.a % p.d or not 0 <= p.n.a // p.d <= 18:
                    raise self.err("** needs a whole number from 0 to 18 as the exponent")
                out = Frac(ic(1))
                x = self.lower(e[2])
                for _ in range(p.n.a // p.d):
                    out = self.f_mul(out, x)
                return out
            a, b = self.lower(e[2]), self.lower(e[3])
            if op == "*":
                return self.f_mul(a, b)
            if op == "/":
                return self.f_div(a, b)
            return self.f_add(a, b, op == "-")
        if k == "length":
            return Frac(self.length_of(e[1]))
        if k == "func":
            return self.func_number(e[1], e[2])
        if k in ("str", "all"):
            raise self.err("a string is not a number")
        raise self.err("not a number")

    @staticmethod
    def sign_range(signs):
        lo = hi = 1
        for x in signs:
            a, b = (x.lo > 0) - (x.lo < 0), (x.hi > 0) - (x.hi < 0)
            ends = (lo * a, lo * b, hi * a, hi * b)
            lo, hi = min(ends), max(ends)
        return lo, hi

    def scaled(self, f, by):
        """The terms of the quotients in f after a multiplication by `by`."""
        terms, was = f.inexact
        if by.n.k == "c" and by.dd is None:
            if by.n.a == 0:
                return None
            if by.n.a == 1 and by.d == 1:
                return f.inexact
        return [(s + (by.n,) + ((by.dd,) if by.dd else ()), x, y) for s, x, y in terms], True

    def f_mul(self, a, b):
        ix = None
        if a.inexact:
            ix = self.scaled(a, b)
        if b.inexact:
            iy = self.scaled(b, a)
            ix = (ix[0] + iy[0], True) if ix and iy else ix or iy
        dd = imul(a.dd, b.dd) if a.dd and b.dd else a.dd or b.dd
        return self.reduce(Frac(imul(a.n, b.n), a.d * b.d, dd, ix))

    def reduce(self, f):
        """Take a constant factor out of both sides."""
        n = f.n
        c = n.a if n.k == "c" else n.b.a if n.k == "*" and n.b.k == "c" else 1
        g = gcd(c, f.d)
        if g > 1:
            f.d //= g
            f.n = ic(c // g) if n.k == "c" else imul(n.a, ic(c // g))
        return f

    def f_div(self, a, b):
        if b.inexact or b.dd:
            raise self.err("division by a quotient is not supported; compute it in steps")
        if b.n.k == "c":
            if b.n.a == 0:  # the program finds out, if it gets there
                return self.f_div(a, Frac(Int("hid", self.hidden_slot(8), None, 0, 1)))
            flip = b.n.a < 0
            f = self.reduce(Frac(imul(a.n, ic(-b.d if flip else b.d)), a.d * abs(b.n.a), a.dd))
            if a.inexact:
                terms, was = a.inexact
                f.inexact = ([(s + (ic(-1),) if flip else s, x, imul(y, ic(abs(b.n.a))) if not was else y)
                              for s, x, y in terms], was)
            elif f.dd is None and not ends(f.d):
                f.inexact = ([((f.n,), f.n, ic(f.d))], False)
            return f
        f = self.reduce(Frac(imul(a.n, ic(b.d)), a.d))
        f.dd = imul(a.dd, b.n) if a.dd else b.n
        if a.inexact:
            terms, was = a.inexact
            f.inexact = ([(s + (b.n,), x, y if was else imul(y, b.n)) for s, x, y in terms], was)
        else:
            f.inexact = ([((f.n, b.n), f.n, imul(b.n, ic(f.d)))], False)
        return f

    def f_add(self, a, b, minus):
        lcm = a.d // gcd(a.d, b.d) * b.d
        x = imul(a.n, ic(lcm // a.d))
        y = imul(b.n, ic(lcm // b.d))
        dd = a.dd or b.dd
        if a.dd is not b.dd:
            if b.dd:
                x = imul(x, b.dd)
            if a.dd:
                y = imul(y, a.dd)
            if a.dd and b.dd:
                dd = imul(a.dd, b.dd)
        ia, ib = a.inexact, b.inexact
        if ib and minus:
            ib = [(s + (ic(-1),), p, q) for s, p, q in ib[0]], ib[1]
        ix = ia or ib
        if ia and ib:
            ix = ia[0] + ib[0], ia[1] or ib[1]
        return self.reduce(Frac(isub(x, y) if minus else iadd(x, y), lcm, dd, ix))

    def is_plain(self, x):
        """Only what the first cobasm knew: whole numbers in binary items."""
        k = x[0]
        if k == "num":
            return True
        if k == "fig":
            return x[1] == b"0"
        if k == "ref":
            return x[1]["item"].kind == "bin" and all(self.is_plain(s) for s in x[1]["subs"])
        if k == "neg":
            return self.is_plain(x[1])
        if k == "bin":
            return x[1] != "**" and self.is_plain(x[2]) and self.is_plain(x[3])
        return False

    # --- registers: 64 bits
    def g64(self, n, pool):
        """The value as ('imm', v), ('pin', r) (borrowed) or ('reg', r) (ours)."""
        k = n.k
        if k == "c":
            return ("imm", n.a)
        if k == "ld":
            return self.load_number(n.a, pool)
        if k == "hid":
            r = pool.take()
            self.e("movq %s, %%%s" % (n.a, r))
            return ("reg", r)
        if k == "neg":
            r = self.own(self.g64(n.a, pool), pool)
            self.e("negq %%%s" % r)
            return ("reg", r)
        a = self.g64(n.a, pool)
        if k == "*" and n.b.k == "c":
            c = n.b.a
            if a[0] == "pin" and imm_ok(c):
                r = pool.take()
                if c in (3, 5, 9):
                    self.e("leaq (%%%s,%%%s,%d), %%%s" % (a[1], a[1], c - 1, r))
                elif c in (2, 4, 8):
                    self.e("leaq (,%%%s,%d), %%%s" % (a[1], c, r))
                else:
                    self.e("imulq $%d, %%%s, %%%s" % (c, a[1], r))
                return ("reg", r)
            r = self.own(a, pool)
            if c > 0 and c & (c - 1) == 0:
                self.e("shlq $%d, %%%s" % (c.bit_length() - 1, r))
            elif c in (3, 5, 9):
                self.e("leaq (%%%s,%%%s,%d), %%%s" % (r, r, c - 1, r))
            elif imm_ok(c):
                self.e("imulq $%d, %%%s, %%%s" % (c, r, r))
            else:
                self.e("movabsq $%d, %%rax" % c)
                self.e("imulq %%rax, %%%s" % r)
            return ("reg", r)
        if k == "+" and n.b.k == "c" and a[0] == "pin" and imm_ok(n.b.a):
            r = pool.take()
            self.e("leaq %d(%%%s), %%%s" % (n.b.a, a[1], r))
            return ("reg", r)
        b = self.g64(n.b, pool)
        if k in "+*" and b[0] == "reg" and a[0] != "reg":
            a, b = b, a
        r = self.own(a, pool)
        self.op64({"+": "addq", "-": "subq", "*": "imulq"}[k], b, r, pool)
        return ("reg", r)

    def op64(self, ins, v, r, pool):
        """ins v, r"""
        if v[0] == "imm":
            if imm_ok(v[1]):
                self.e("%s $%d, %%%s" % (ins, v[1], r))
            else:
                self.e("movabsq $%d, %%rax" % v[1])
                self.e("%s %%rax, %%%s" % (ins, r))
            return
        self.e("%s %%%s, %%%s" % (ins, v[1], r))
        if v[0] == "reg":
            pool.give(v[1])

    def own(self, v, pool):
        if v[0] == "reg":
            return v[1]
        r = pool.take()
        self.set_reg(r, v)
        return r

    def set_reg(self, r, v):
        if v[0] == "imm":
            if v[1] == 0:
                self.e("xorl %s, %s" % (reg(r, 4), reg(r, 4)))
            elif 0 < v[1] < 1 << 32:
                self.e("movl $%d, %s" % (v[1], reg(r, 4)))
            elif imm_ok(v[1]):
                self.e("movq $%d, %%%s" % (v[1], r))
            else:
                self.e("movabsq $%d, %%%s" % (v[1], r))
        elif v[1] != r:
            self.e("movq %%%s, %%%s" % (v[1], r))

    # --- 128 bits, in rdx:rax, partial results on the stack
    def g128(self, n):
        k = n.k
        if k == "c":
            v = n.a & ((1 << 128) - 1)
            for r, w in (("rax", v & (1 << 64) - 1), ("rdx", v >> 64)):
                self.set_reg(r, ("imm", w - (1 << 64) if w >> 63 else w))
            return
        if n.lo < -(1 << 127) or n.hi >= 1 << 127:
            raise self.err("this needs more than 38 digits on the way; compute it in steps")
        if not n.wide:
            pool = self.mkpool()
            v = self.g64(n, pool)
            self.set_reg("rax", v)
            self.e("cqto")
            return
        if k == "ld":  # an unsigned 64-bit item
            pool = self.mkpool()
            pin = self.pinned.get(n.a["item"])
            self.e("movq %s, %%rax" % ("%" + pin if pin else self.addr(n.a, pool)[0]))
            self.e("xorl %edx, %edx")
            return
        if k == "hid":
            self.e("movq %s, %%rax" % n.a)
            self.e("movq %s, %%rdx" % n.b if n.b else "xorl %edx, %edx")
            return
        if k == "neg":
            self.g128(n.a)
            self.e("negq %rax")
            self.e("adcq $0, %rdx")
            self.e("negq %rdx")
            return
        first, second = (n.b, n.a) if k == "-" else (n.a, n.b)
        self.g128(first)
        if k == "*" and not first.wide and not second.wide:
            self.push("rax")
            self.g128(second)
            self.e("imulq (%rsp)")
            self.pop(None, 1)
            return
        self.push("rdx")
        self.push("rax")
        self.g128(second)
        if k == "*":
            self.pop("r8")
            self.pop("r9")
            self.e("movq %rdx, %rcx")
            self.e("imulq %rax, %r9")
            self.e("imulq %r8, %rcx")
            self.e("mulq %r8")
            self.e("addq %rcx, %rdx")
            self.e("addq %r9, %rdx")
            return
        self.e("%s (%%rsp), %%rax" % ("addq" if k == "+" else "subq"))
        self.e("%s 8(%%rsp), %%rdx" % ("adcq" if k == "+" else "sbbq"))
        self.pop(None, 2)

    def push(self, r):
        self.e("pushq %%%s" % r)

    def pop(self, r, n=1):
        if r:
            self.e("popq %%%s" % r)
        else:
            self.e("addq $%d, %%rsp" % (8 * n))

    # --- loading and storing items
    def load_number(self, ref, pool):
        it = ref["item"]
        if it in self.pinned:
            if it.kind == "bin":
                return self.ev(("ref", ref), pool)
            return ("pin", self.pinned[it])
        if it.kind == "bin":
            return self.ev(("ref", ref), pool)
        m, _ = self.addr(ref, pool)
        if not it.raw or it.enc == "comp5":
            self.release_mem(m, pool)
            r = pool.take()
            self.load_item(m, it, r)
            return ("reg", r)
        if it.enc == "comp":
            self.release_mem(m, pool)
            r = pool.take()
            s = it.size
            self.load_item(m, it, r)
            if s == 2:
                self.e("rolw $8, %s" % reg(r, 2))
                self.e("%s %s, %%%s" % ("movswq" if it.signed else "movzwq", reg(r, 2), r))
            elif s > 2:
                self.e("bswap%s %s" % (SUFFIX[s], reg(r, s)))
                if s == 4 and it.signed:
                    self.e("movslq %s, %%%s" % (reg(r, 4), r))
            return ("reg", r)
        if it.enc == "comp3":
            self.helpers.add("getpacked")
            self.lea(m, "rdx")
            self.e("movl $%d, %%eax" % it.size)
            self.e("call _cob_getpacked")
            last = m.at(it.size - 1)
        else:
            self.helpers.add("getdisp")
            self.lea(m.at(1) if it.sign_sep and it.sign_lead else m, "rdx")
            self.e("movl $%d, %%eax" % it.pdigits)
            self.e("call _cob_getdisp")
            last = m if it.sign_lead else m.at(it.size - 1)
        if it.signed:
            plus = self.new("pos")
            if it.enc == "comp3":
                self.e("movb %s, %%dl" % last)
                self.e("andb $15, %dl")
                self.e("cmpb $13, %dl")
                self.e("jne %s" % plus)
            elif it.sign_sep:
                self.e("cmpb $45, %s" % last)
                self.e("jne %s" % plus)
            else:
                self.e("testb $64, %s" % last)
                self.e("je %s" % plus)
            self.e("negq %rax")
            self.label(plus)
        self.release_mem(m, pool)
        r = pool.take()
        self.e("movq %%rax, %%%s" % r)
        return ("reg", r)

    def store_number(self, ref, v, pool):
        """Store a value that fits the item; v is imm, pin or reg."""
        it = ref["item"]
        if it in self.pinned and it.kind == "num":
            p = self.pinned[it]
            if v[0] == "imm":
                self.set_reg(p, v)
            elif it.enc == "comp5" and it.size < 8:  # what doesn't fit wraps around, as in memory
                how = {(4, 1): "slq", (4, 0): "l", (2, 1): "swq", (2, 0): "zwl",
                       (1, 1): "sbq", (1, 0): "zbl"}[it.size, int(it.signed)]
                self.e("mov%s %s, %s" % (how, reg(v[1], it.size), reg(p, 8 if it.signed else 4)))
            elif v[1] != p:
                self.set_reg(p, v)
            return
        if it.kind == "bin":
            s = it.size
            m = reg(self.pinned[it], s) if it in self.pinned else self.addr(ref, pool)[0]
            if v[0] == "imm":
                n = v[1] % (1 << 8 * s)
                n -= 1 << 8 * s if n >> 8 * s - 1 else 0
                if not imm_ok(n):
                    self.set_reg("rax", ("imm", n))
                    self.e("movq %%rax, %s" % m)
                    return
                self.e("mov%s $%d, %s" % (SUFFIX[s], n, m))
                return
            self.e("mov%s %s, %s" % (SUFFIX[s], reg(v[1], s), m))
            return
        m, _ = self.addr(ref, pool)
        s = it.size
        if v[0] == "imm":
            if it.enc == "comp5":  # may hold more than its PICTURE says
                self.store_bytes(m, (v[1] % (1 << 8 * s)).to_bytes(s, "little"), pool)
            else:
                self.store_bytes(m, encode_number(it, v[1]), pool)
            return
        r = v[1]
        if not it.raw or it.enc == "comp5":
            self.e("mov%s %s, %s" % (SUFFIX[s], reg(r, s), m))
            return
        if it.enc == "comp":
            if s == 1:
                self.e("movb %s, %s" % (reg(r, 1), m))
                return
            self.e("movq %%%s, %%rax" % r)
            if s == 2:
                self.e("rolw $8, %ax")
            else:
                self.e("bswap%s %s" % (SUFFIX[s], reg("rax", s)))
            self.e("mov%s %s, %s" % (SUFFIX[s], reg("rax", s), m))
            return
        self.e("movq %%%s, %%rax" % r)
        if it.signed:
            self.e("cqto")
            self.e("xorq %rdx, %rax")
            self.e("subq %rdx, %rax")
        if it.enc == "comp3":
            self.helpers.add("putpacked")
            self.lea(m, "rdx")
            self.e("pushq $%d" % s)
            self.e("call _cob_putpacked")
            self.pop(None)
            last = m.at(s - 1)
            if not it.signed:
                self.e("orb $15, %s" % last)
                return
            self.e("testq %%%s, %%%s" % (r, r))
            self.e("sets %al")
            self.e("addb $12, %al")
            self.e("orb %%al, %s" % last)
            return
        self.put_digits(m.at(1) if it.sign_sep and it.sign_lead else m, it.pdigits)
        if it.signed:
            last = m if it.sign_lead else m.at(s - 1)
            self.e("testq %%%s, %%%s" % (r, r))
            self.e("sets %al")
            if it.sign_sep:
                self.e("addb %al, %al")
                self.e("addb $43, %al")
                self.e("movb %%al, %s" % last)
            else:
                self.e("shlb $6, %al")
                self.e("orb %%al, %s" % last)

    def put_digits(self, m, n):
        """rax (not negative) as n digits at m; only rax and rdx change."""
        self.helpers.add("putdisp")
        self.lea(m, "rdx")
        self.e("pushq $%d" % n)
        self.e("call _cob_putdisp")
        self.pop(None)

    # --- division by a constant, with a multiplication
    def magic(self, d, top):
        """(m, s): n * m >> (64 + s) is n // d for 0 <= n <= top"""
        for s in range(64):
            m = -(-(1 << 64 + s) // d)
            if m >> 64:
                break
            if (m * d - (1 << 64 + s)) * top < 1 << 64 + s:
                return m, s
        return None

    def div_const(self, r, d, lo, hi, pool):
        """r = r / d, towards zero"""
        if d == 1:
            return
        top = max(abs(lo), abs(hi))
        if d > top:
            self.e("xorl %s, %s" % (reg(r, 4), reg(r, 4)))
            return
        t = None
        if lo < 0:
            t = pool.take()
            self.e("movq %%%s, %%%s" % (r, t))
            self.e("sarq $63, %%%s" % t)
            self.e("xorq %%%s, %%%s" % (t, r))
            self.e("subq %%%s, %%%s" % (t, r))
        ms = self.magic(d, top)
        small = None
        for k in range(1, 62):
            m = -(-(1 << k) // d)
            if m >= 1 << 31 or m * top >= 1 << 64:
                break
            if (m * d - (1 << k)) * top < 1 << k:
                small = (m, k)
                break
        if d & (d - 1) == 0:
            self.e("shrq $%d, %%%s" % (d.bit_length() - 1, r))
        elif small:
            self.e("imulq $%d, %%%s, %%%s" % (small[0], r, r))
            self.e("shrq $%d, %%%s" % (small[1], r))
        elif ms:
            self.set_reg("rax", ("imm", ms[0] - (1 << 64) if ms[0] >> 63 else ms[0]))
            self.e("mulq %%%s" % r)
            if ms[1]:
                self.e("shrq $%d, %%rdx" % ms[1])
            self.e("movq %%rdx, %%%s" % r)
        else:
            u = pool.take()
            self.set_reg(u, ("imm", d))
            self.e("movq %%%s, %%rax" % r)
            self.e("xorl %edx, %edx")
            self.e("divq %%%s" % u)
            self.e("movq %%rax, %%%s" % r)
            pool.give(u)
        if t:
            self.e("xorq %%%s, %%%s" % (t, r))
            self.e("subq %%%s, %%%s" % (t, r))
            pool.give(t)

    def aside(self, body):
        """Code that rarely runs goes behind the paragraph."""
        keep, self.out = self.out, []
        body()
        self.cold += self.out
        self.out = keep

    # --- storing a Frac
    BIAS = {  # what to add to n before dividing: (n > 0, n < 0) as a function of d
        "TRUNCATION": lambda d: (0, 0),
        "NEAREST-AWAY-FROM-ZERO": lambda d: (d // 2, -(d // 2)),
        "NEAREST-EVEN": lambda d: (d // 2, -(d // 2)),
        "NEAREST-TOWARD-ZERO": lambda d: ((d - 1) // 2, -((d - 1) // 2)),
        "AWAY-FROM-ZERO": lambda d: (d - 1, 1 - d),
        "TOWARD-GREATER": lambda d: (d - 1, 0),
        "TOWARD-LESSER": lambda d: (0, 1 - d),
    }

    def assign(self, ref, f, fail=None):
        """ref = f, rounded or cut to the item. With `fail`, a value that does
        not fit goes there and leaves the item alone."""
        it = ref["item"]
        mode = ref.get("round") or "TRUNCATION"
        if it.kind == "edited":
            t = self.temp(it.pdigits, it.scale)
            self.assign(dict(t, round=ref.get("round")), f, fail)
            self.edit(ref, t)
            return
        if it.kind not in ("bin", "num") or ref["rs"] is not None:
            raise self.err("%s is not numeric" % it.name)
        if mode not in self.BIAS:
            raise self.err("ROUNDED MODE IS %s is not supported" % mode)
        n, d, dd = f.n, f.d, f.dd
        scale = it.scale if it.kind == "num" else 0
        skip = None
        if dd is not None:
            if mode not in ("TRUNCATION", "NEAREST-AWAY-FROM-ZERO"):
                raise self.err("ROUNDED MODE IS %s with a division by a data item is not supported"
                               % mode)
            # n / dd first, to one digit more when it is to be rounded
            skip = self.new("dz")
            n, d = self.quotient(f, scale + (mode != "TRUNCATION"), fail or skip)
            f = Frac(n, d)
        g = gcd(10 ** scale, d)
        n = imul(n, ic(10 ** scale // g))
        d //= g
        if n.k == "c":
            # known now
            q = self.round_const(n.a, d, mode, f.inexact)
            self.store_known(ref, q, fail)
            if skip:
                self.label(skip)
            return
        up, down = self.BIAS[mode](d)
        wide = n.wide or n.hi + up >= 1 << 63 or n.lo + down < -(1 << 63) or d >= 1 << 63
        exact_check = f.inexact and (f.inexact[1] or len(f.inexact[0]) > 1) and \
            any(self.on_edges(mode, d))
        lo = self.cut(n.lo + (down if n.lo < 0 else up), d)
        hi = self.cut(n.hi + (up if n.hi > 0 else down), d)
        if n.lo > 0 or n.hi < 0:
            lo, hi = min(lo, 0), max(hi, 0)
        if wide or exact_check or (mode == "NEAREST-EVEN" and d > 1):
            self.wide_quotient(n, d, up, down, f.inexact if exact_check else None, mode)
            self.finish_wide(ref, lo, hi, fail)
        else:
            self.assign64(ref, n, d, up, down, lo, hi, fail)
        if skip:
            self.label(skip)

    @staticmethod
    def cut(n, d):
        return n // d if n >= 0 else -(-n // d)

    def round_const(self, n, d, mode, inexact):
        up, down = self.BIAS[mode](d)
        m = n + (up if n > 0 else down if n < 0 else 0)
        q = self.cut(m, d)
        if inexact and m % d == 0 and q and (inexact[1] or len(inexact[0]) > 1) and \
                self.on_edges(mode, d)[n < 0]:
            terms = inexact[0]
            signs = [self.sign_range(s)[0] for s, x, y in terms if x.a * 10 ** 38 % y.a]
            if signs and all(s and (s > 0) == (q > 0) for s in signs):
                return q - 1 if q > 0 else q + 1
        if mode == "NEAREST-EVEN" and d % 2 == 0 and abs(n) % d == d // 2 and q % 2:
            q -= 1 if n > 0 else -1
        return q

    def on_edges(self, mode, d):
        """For n > 0 and n < 0: whether n plus the bias being a multiple of d
        means that anything less than n is rounded to the number below. Not when
        rounding a third to the nearest, because that has no half."""
        up, down = self.BIAS[mode](d)
        if d == 1:
            return [mode in ("TRUNCATION", "TOWARD-LESSER"),
                    mode in ("TRUNCATION", "TOWARD-GREATER")]
        return [up == 0 or 2 * up == d, down == 0 or -2 * down == d]

    def limits(self, it):
        """The range an item can hold, and whether a store cuts to digits."""
        if it.kind == "bin" or it.enc == "comp5":
            bits = 8 * it.size
            if it.signed:
                return -(1 << bits - 1), (1 << bits - 1) - 1, False
            return 0, (1 << bits) - 1, False
        top = 10 ** it.pdigits - 1
        return -top if it.signed else 0, top, True

    def store_known(self, ref, q, fail):
        it = ref["item"]
        lo, hi, dec = self.limits(it)
        if not it.signed:
            q = abs(q)
        if fail and not lo <= q <= hi:
            self.e("jmp %s" % fail)
            return
        if dec:
            q = self.cut(abs(q) % 10 ** it.pdigits * (1 if q >= 0 else -1), 1)
        elif not lo <= q <= hi:
            span = hi - lo + 1
            q = (q - lo) % span + lo
        self.store_number(ref, ("imm", q), self.mkpool())

    def quotient(self, f, scale, zero):
        """trunc(n * 10^scale / (d * dd)) into a hidden slot: (Int, 10^scale)"""
        g = gcd(10 ** scale, f.d)
        num = imul(f.n, ic(10 ** scale // g))
        den = imul(f.dd, ic(f.d // g))
        q, r = self.divide_slots(num, den, zero)
        if f.inexact and (f.inexact[1] or len(f.inexact[0]) > 1):
            ok, fix = self.new("ok"), self.new("hair")
            self.g128(r)
            self.e("orq %rdx, %rax")
            self.e("je %s" % fix)
            self.label(ok)

            def body():
                self.label(fix)
                self.g128(q)
                done = self.new("ok")
                self.hair(f.inexact[0], done)
                self.label(done)
                self.e("movq %%rax, %s" % q.a)
                if q.b:
                    self.e("movq %%rdx, %s" % q.b)
                self.e("jmp %s" % ok)
            self.aside(body)
        return q, 10 ** scale

    def divide_slots(self, num, den, zero):
        """num / den and the remainder, both in hidden slots; `zero` is where
        a zero divisor goes."""
        top = max(abs(num.lo), abs(num.hi))
        dtop = max(abs(den.lo), abs(den.hi))
        slots = [self.hidden_slot(8) for _ in range(4)]
        # the lowest whole number a divisor can be is 1 (or -1)
        neg = num.lo < 0 or den.lo < 0
        if not num.wide and not den.wide and num.lo > -(1 << 63):
            pool = self.mkpool()
            a = self.g64(num, pool)
            b = self.own(self.g64(den, pool), pool)
            self.e("testq %%%s, %%%s" % (b, b))
            self.e("je %s" % zero)
            self.set_reg("rax", a)
            if neg:
                self.e("cqto")
                self.e("idivq %%%s" % b)
            else:
                self.e("xorl %edx, %edx")
                self.e("divq %%%s" % b)
            self.e("movq %%rax, %s" % slots[0])
            self.e("movq %%rdx, %s" % slots[2])
        else:
            self.g128(num)
            self.push("rdx")
            self.push("rax")
            self.g128(den)
            self.e("movq %rax, %r8")
            self.e("movq %rdx, %r9")
            self.pop("rax")
            self.pop("rdx")
            self.e("movq %r8, %rcx")
            self.e("orq %r9, %rcx")
            self.e("je %s" % zero)
            self.helpers.add("div128")
            self.e("call _cob_div128")
            self.e("movq %%rax, %s" % slots[0])
            self.e("movq %%rdx, %s" % slots[1])
            self.e("movq %%r8, %s" % slots[2])
            self.e("movq %%r9, %s" % slots[3])
        q = Int("hid", slots[0], slots[1], -top if neg else 0, top)
        r = Int("hid", slots[2], slots[3], -min(top, dtop) if num.lo < 0 else 0, min(top, dtop))
        return q, r

    def assign64(self, ref, n, d, up, down, lo, hi, fail):
        it = ref["item"]
        ilo, ihi, dec = self.limits(it)
        pool = self.mkpool()
        # X = X + something, with X in a register: work on the register itself
        pin = self.pinned.get(it) if it.kind == "num" else None
        r = None
        if pin and d == 1 and not fail and n.k in "+-" and n.a.k == "ld" and n.a.a["item"] is it:
            b = self.g64(n.b, pool)
            self.op64("addq" if n.k == "+" else "subq", b, pin, pool)
            r = pin
        if r is None:
            r = self.own(self.g64(n, pool), pool)
        if d > 1:
            if up or down:
                if n.lo >= 0:
                    self.op64("addq", ("imm", up), r, pool)
                elif up == -down:
                    t = pool.take()
                    self.e("movq %%%s, %%%s" % (r, t))
                    self.e("sarq $63, %%%s" % t)
                    self.e("subq %%%s, %%%s" % (t, r))
                    self.op64("xorq", ("imm", up), t, pool)
                    self.e("addq %%%s, %%%s" % (t, r))
                    pool.give(t)
                else:
                    plus, over = self.new("pos"), self.new("ok")
                    self.e("testq %%%s, %%%s" % (r, r))
                    self.e("jns %s" % plus)
                    self.op64("addq", ("imm", down), r, pool)
                    self.e("jmp %s" % over)
                    self.label(plus)
                    self.op64("addq", ("imm", up), r, pool)
                    self.label(over)
            self.div_const(r, d, n.lo + down, n.hi + up, pool)
        if not it.signed and lo < 0 and not ref.get("wraps"):
            back, neg = self.new("ok"), self.new("neg")
            self.e("testq %%%s, %%%s" % (r, r))
            self.e("js %s" % neg)
            self.label(back)

            def fix():
                self.label(neg)
                self.e("negq %%%s" % r)
                self.e("jmp %s" % back)
            self.aside(fix)
            lo, hi = 0, max(hi, -lo)
        self.keep_range(r, lo, hi, ilo, ihi, dec, it, fail, pool)
        self.store_number(ref, ("reg", r), pool)

    def keep_range(self, r, lo, hi, ilo, ihi, dec, it, fail, pool):
        """Cut r to the item's digits, or go to `fail`, when it can be too big."""
        if lo >= ilo and hi <= ihi or not dec and not fail:
            return
        big = fail or self.new("big")
        if ilo == 0 or lo >= 0:
            self.op64("cmpq", ("imm", ihi), r, pool)
            self.e("ja %s" % big)
        else:
            if hi > ihi:
                self.op64("cmpq", ("imm", ihi), r, pool)
                self.e("jg %s" % big)
            if lo < ilo:
                self.op64("cmpq", ("imm", ilo), r, pool)
                self.e("jl %s" % big)
        if fail:
            return
        back = self.new("ok")
        self.label(back)
        lim = ihi + 1

        def fix():
            self.label(big)
            if lo >= 0 and hi < 2 * lim and imm_ok(lim):
                self.e("subq $%d, %%%s" % (lim, r))
            else:
                p2 = Pool([x for x in pool.free if x != r])
                q = p2.take()
                self.e("movq %%%s, %%%s" % (r, q))
                self.div_const(q, lim, lo, hi, p2)
                self.op64("imulq", ("imm", lim), q, p2)
                self.e("subq %%%s, %%%s" % (q, r))
            self.e("jmp %s" % back)
        self.aside(fix)

    def wide_quotient(self, n, d, up, down, inexact, mode):
        """rdx:rax = n / d with the rounding of `mode`"""
        self.g128(n)
        if d == 1:
            if inexact:
                done = self.new("ok")
                edges = self.on_edges(mode, d)
                if not all(edges):
                    self.e("testq %rdx, %rdx")
                    self.e("%s %s" % ("js" if edges[0] else "jns", done))
                self.hair(inexact[0], done)
                self.label(done)
            return
        if up or down:
            if n.lo >= 0:
                self.add128(up)
            else:
                plus, over = self.new("pos"), self.new("ok")
                self.e("testq %rdx, %rdx")
                self.e("jns %s" % plus)
                self.add128(down)
                self.e("jmp %s" % over)
                self.label(plus)
                self.add128(up)
                self.label(over)
        if mode == "NEAREST-EVEN" and d % 2 == 0:
            self.push("rdx")
        self.set_reg("r8", ("imm", self.word(d, 0)))
        self.set_reg("r9", ("imm", self.word(d, 1)))
        self.helpers.add("div128")
        self.e("call _cob_div128")
        edges = self.on_edges(mode, d)
        if mode == "NEAREST-EVEN" and d % 2 == 0:
            # n + half was a multiple of d: a tie, which goes to the even one
            self.pop("rcx")
            ok = self.new("ok")
            self.e("orq %r9, %r8")
            self.e("jne %s" % ok)
            if inexact:  # unless a quotient in it was cut, so that it is less
                was = self.hidden_slot(8)
                sign = self.hidden_slot(8)
                self.e("movq %%rax, %s" % was)
                self.e("movq %%rcx, %s" % sign)
                self.hair(inexact[0], ok)
                self.e("cmpq %%rax, %s" % was)
                self.e("jne %s" % ok)
                self.e("movq %s, %%rcx" % sign)
                inexact = None
            self.e("testb $1, %al")
            self.e("je %s" % ok)
            self.step_to_zero("rcx")
            self.label(ok)
        if inexact:
            ok, fix = self.new("ok"), self.new("hair")
            self.e("orq %r9, %r8")
            self.e("je %s" % fix)
            self.label(ok)

            def body():
                self.label(fix)
                if not all(edges):
                    self.e("testq %rdx, %rdx")
                    self.e("%s %s" % ("js" if edges[0] else "jns", ok))
                self.hair(inexact[0], ok)
                self.e("jmp %s" % ok)
            self.aside(body)

    def hair(self, terms, done):
        """rdx:rax lies on a boundary: one less when a quotient in it was cut."""
        self.push("rdx")
        self.push("rax")
        back, cut, gone = self.new("end"), self.new("cut"), self.new("zero")
        seen = None
        if len(terms) > 1:
            seen = self.hidden_slot(8)
            self.e("movq $0, %s" % seen)
        for signs, a, b in terms:
            if b.wide:
                raise self.err("this quotient is too long to be part of a product; "
                               "compute it in steps")
            whole = self.new("ends")
            self.g128(b)
            self.push("rdx")
            self.push("rax")
            self.g128(a)
            self.pop("r8")
            self.pop("r9")
            self.helpers.add("ends")
            self.helpers.add("div128")
            self.e("call _cob_ends")
            self.e("testq %rdx, %rdx")
            self.e("je %s" % whole)
            # it was cut: which way does that pull the value?
            self.push("rax")
            self.e("movq 16(%rsp), %rdx")
            self.e("movq %rdx, (%rsp)")
            for x in signs:
                self.g128(x)
                self.e("orq %rdx, %rax")
                self.e("je %s" % gone)
                self.e("xorq %rdx, (%rsp)")
            self.pop("rdx")
            self.e("testq %rdx, %rdx")
            self.e("js %s" % back)
            self.e("movq $1, %s" % seen if seen else "jmp %s" % cut)
            self.label(whole)
        if seen:
            self.e("cmpq $0, %s" % seen)
            self.e("jne %s" % cut)
        self.e("jmp %s" % back)
        self.label(cut)
        self.pop("rax")
        self.pop("rdx")
        self.e("movq %rax, %rcx")
        self.e("orq %rdx, %rcx")
        self.e("je %s" % done)
        self.e("movq %rdx, %rcx")
        self.step_to_zero("rcx")
        self.e("jmp %s" % done)
        self.label(gone)
        self.pop(None)
        self.label(back)
        self.pop("rax")
        self.pop("rdx")

    def step_to_zero(self, sign):
        """rdx:rax one nearer to zero; the register holds a word with its sign"""
        self.e("sarq $63, %%%s" % sign)
        self.e("movq %%%s, %%r8" % sign)
        self.e("orq $1, %r8")
        self.e("subq %r8, %rax")
        self.e("sbbq %%%s, %%rdx" % sign)

    @staticmethod
    def word(n, k):
        w = n >> 64 * k & (1 << 64) - 1
        return w - (1 << 64) if w >> 63 else w

    def add128(self, c):
        if c == 0:
            return
        self.set_reg("r8", ("imm", self.word(c, 0)))
        self.set_reg("r9", ("imm", self.word(c, 1)))
        self.e("addq %r8, %rax")
        self.e("adcq %r9, %rdx")

    def finish_wide(self, ref, lo, hi, fail):
        """Store rdx:rax, whose range is lo to hi."""
        it = ref["item"]
        ilo, ihi, dec = self.limits(it)
        if not it.signed and lo < 0:
            ok = self.new("pos")
            self.e("testq %rdx, %rdx")
            self.e("jns %s" % ok)
            self.e("negq %rax")
            self.e("adcq $0, %rdx")
            self.e("negq %rdx")
            self.label(ok)
            lo, hi = 0, max(hi, -lo)
        if lo < ilo or hi > ihi:
            if fail:
                for edge, jcc in ((ihi, "jl"), (ilo, "jge")):
                    # edge - value < 0 is too big; ilo - 1 - value >= 0 is too small
                    if edge == ilo and lo >= ilo:
                        continue
                    c = edge if edge == ihi else ilo - 1
                    self.set_reg("r8", ("imm", self.word(c, 0)))
                    self.set_reg("r9", ("imm", self.word(c, 1)))
                    self.e("subq %rax, %r8")
                    self.e("sbbq %rdx, %r9")
                    self.e("%s %s" % (jcc, fail))
            elif dec and (hi >= 1 << 63 or lo < -(1 << 63)):
                self.set_reg("r8", ("imm", ihi + 1))
                self.e("xorl %r9d, %r9d")
                self.helpers.add("div128")
                self.e("call _cob_div128")
                self.e("movq %r8, %rax")
                lo, hi = max(lo, -ihi), ihi
        pool = self.mkpool()
        r = pool.take()
        self.e("movq %%rax, %%%s" % r)
        if not fail:
            self.keep_range(r, lo, hi, ilo, ihi, dec, it, None, pool)
        self.store_number(ref, ("reg", r), pool)

    # --- arithmetic statements
    def plain_arith(self, st):
        """Can the first cobasm's code do this statement? Binary items only."""
        if "szerr" in st or any(r["item"].kind != "bin" or r.get("round") for r in st["dst"]):
            return False
        if st.get("rem") and st["rem"]["item"].kind != "bin":
            return False
        for r in st["dst"]:
            if not all(self.is_plain(x) for x in r["subs"]):
                return False
        es = [st[k] for k in ("expr", "arg", "num", "den") if k in st]
        if not all(self.is_plain(x) for x in es):
            return False
        if st["op"] == "compute" and len(es) == 1:
            e = es[0]
            if e[0] == "bin" and (self.contains_div(e[2]) or self.contains_div(e[3])) or \
                    e[0] == "neg" and self.contains_div(e):
                return False
        return True

    def arith(self, st):
        op = st["op"]
        check = "szerr" in st
        if check:
            flag = self.hidden_slot(8)
            self.e("movq $0, %s" % flag)
        targets = []
        if op == "divide":
            self.divide(st, flag if check else None)
        else:
            exprs = []
            shared = None
            if op == "compute":
                shared = st["expr"]
            elif op == "add" and st["expr"][0] == "bin":
                shared = st["expr"]
            if shared is not None and len(st["dst"]) > 1:
                shared = self.keep_operands(shared, st["dst"])
            for dst in st["dst"]:
                me = ("ref", {k: v for k, v in dst.items() if k != "round"})
                if op == "add" and not check and not dst.get("round") and self.whole(st["expr"]) and \
                        (dst["item"].kind == "bin" or dst["item"].enc == "comp5"):
                    dst["wraps"] = True  # as adding to the register would
                if op == "compute":
                    exprs.append(shared)
                elif op == "add":
                    exprs.append(("bin", "+" if st["sign"] > 0 else "-", me, shared or st["expr"]))
                else:
                    exprs.append(st["fn"](me))
            targets = list(zip(st["dst"], exprs))
        for dst, e in targets:
            self.assign_checked(dst, self.lower(e), flag if check else None)
        if check:
            self.after_check(flag, st["szerr"], st["nszerr"])

    def whole(self, e):
        """Whether an expression has no decimals anywhere in it."""
        if e[0] == "bin":
            return e[1] != "/" and self.whole(e[2]) and self.whole(e[3])
        if e[0] == "neg":
            return self.whole(e[1])
        if e[0] == "ref":
            return e[1]["item"].kind != "num" or not e[1]["item"].scale
        return e[0] == "num" and len(e) < 3

    def assign_checked(self, dst, f, flag):
        if flag is None:
            self.assign(dst, f)
            return
        fail, ok = self.new("size"), self.new("ok")
        self.assign(dst, f, fail)
        self.label(ok)

        def body():
            self.label(fail)
            self.e("movq $1, %s" % flag)
            self.e("jmp %s" % ok)
        self.aside(body)

    def after_check(self, flag, yes, no):
        """IF flag, the ON ... statements, or else the NOT ON ... ones"""
        if not yes and not no:
            return
        other, end = self.new("else"), self.new("fi")
        self.e("cmpq $0, %s" % flag)
        self.e("je %s" % other)
        self.gen_stmts(yes or [])
        if no:
            self.e("jmp %s" % end)
        self.label(other)
        self.gen_stmts(no or [])
        self.label(end)

    def keep_operands(self, e, dsts):
        """COMPUTE A B = A + 1 reads A once: copy what the first stores change."""
        changed = set(id(r["item"]) for r in dsts[:-1])
        refs = [r for r in refs_in(e) if id(r["item"]) in changed]
        if not refs:
            return e
        f = self.lower(e)
        if f.dd is None and not f.inexact:
            slots = [self.hidden_slot(8), self.hidden_slot(8)]
            self.g128(f.n)
            self.e("movq %%rax, %s" % slots[0])
            self.e("movq %%rdx, %s" % slots[1])
            return ("int", Int("hid", slots[0], slots[1], f.n.lo, f.n.hi), f.d)
        raise self.err("a quotient with several results that are also operands is not supported")

    def divide(self, st, flag):
        a, b = self.lower(st["num"]), self.lower(st["den"])
        rem = st["rem"]
        if rem is None:
            f = self.f_div(a, b)
            for dst in st["dst"]:
                self.assign_checked(dst, f, flag)
            return
        if a.dd or b.dd or a.inexact or b.inexact:
            raise self.err("DIVIDE takes items and literals")
        dst = st["dst"][0]
        if len(st["dst"]) > 1:
            raise self.err("DIVIDE ... REMAINDER takes one quotient")
        scale = dst["item"].scale if dst["item"].kind != "bin" else 0
        zero, end = self.new("dz"), self.new("ok")
        num = imul(a.n, ic(b.d * 10 ** scale))
        den = imul(b.n, ic(a.d))
        q, r = self.divide_slots(num, den, zero)
        if dst.get("round"):
            self.assign_checked(dst, self.f_div(a, b), flag)
        else:
            self.assign_checked(dst, Frac(q, 10 ** scale), flag)
        self.assign_checked(rem, Frac(r, a.d * b.d * 10 ** scale), flag)
        self.label(end)

        def body():
            self.label(zero)
            if flag:
                self.e("movq $1, %s" % flag)
            self.e("jmp %s" % end)
        self.aside(body)

    # --- comparing numbers
    def compare_numbers(self, op, a, b, target):
        """Jump to target when a op b."""
        x, y = self.lower(a), self.lower(b)
        if x.dd or y.dd or x.inexact and x.inexact[1] or y.inexact and y.inexact[1] or \
                x.inexact and y.inexact:
            self.compare_quotients(op, self.f_add(x, y, True), target)
            return
        lcm = x.d // gcd(x.d, y.d) * y.d
        na, nb = imul(x.n, ic(lcm // x.d)), imul(y.n, ic(lcm // y.d))
        if na.k == "c" and nb.k == "c":
            if self.static_true(op, na.a, nb.a):
                self.e("jmp %s" % target)
            return
        if na.k == "c":
            na, nb, op = nb, na, self.MIRROR[op]
        if nb.k == "c" and (nb.a > na.hi or nb.a < na.lo):
            if self.static_true(op, 0, 1 if nb.a > na.hi else -1):
                self.e("jmp %s" % target)
            return
        if na.wide or nb.wide:
            if op in (">", "<="):
                na, nb, op = nb, na, self.MIRROR[op]
            self.g128(nb)
            self.push("rdx")
            self.push("rax")
            self.g128(na)
            self.pop("r8")
            self.pop("r9")
            self.e("subq %r8, %rax")
            self.e("sbbq %r9, %rdx")
            if op in ("=", "!="):
                self.e("orq %rdx, %rax")
            self.e("%s %s" % (self.JCC_S[op], target))
            return
        pool = self.mkpool()
        if nb.k == "c" and na.k == "ld" and imm_ok(nb.a):
            it = na.a["item"]
            if it.kind == "num" and not it.raw and it not in self.pinned and it.size != 2:
                m, _ = self.addr(na.a, pool)
                self.e("cmp%s $%d, %s" % (SUFFIX[it.size], nb.a, m))
                self.e("%s %s" % (self.JCC_S[op], target))
                return
        va = self.g64(na, pool)
        vb = self.g64(nb, pool)
        if vb[0] == "imm" and vb[1] == 0:
            self.e("testq %%%s, %%%s" % (va[1], va[1]))
        else:
            self.op64("cmpq", vb, va[1], pool)
        self.e("%s %s" % (self.JCC_S[op], target))

    def compare_quotients(self, op, f, target):
        """f op 0, where f has a quotient in it"""
        end = self.new("c")
        zero = self.new("tie")
        self.g128(f.n)
        self.e("movq %rax, %rcx")
        self.e("orq %rdx, %rcx")
        self.e("je %s" % zero)
        self.e("sarq $63, %rdx")
        self.e("orq $1, %rdx")
        if f.dd is not None:
            self.push("rdx")
            self.g128(f.dd)
            self.pop("rcx")
            self.e("xorq %rcx, %rdx")
            self.e("sarq $63, %rdx")
            self.e("orq $1, %rdx")
        self.label(end)
        self.e("testq %rdx, %rdx")
        self.e("%s %s" % (self.JCC_S[op], target))

        def tie():
            self.label(zero)
            terms, was = f.inexact or ([], False)
            if was or len(terms) > 1:
                # the exact value is 0: a cut quotient pulls it to the other side
                for n in (1, -1):
                    back = self.new("ok")
                    self.set_reg("rax", ("imm", n))
                    self.set_reg("rdx", ("imm", n >> 1))
                    self.hair(terms, back)
                    self.label(back)
                    self.e("cmpq $%d, %%rax" % n)
                    self.e("movl $%d, %%edx" % -n if n < 0 else "movq $-1, %rdx")
                    self.e("jne %s" % end)
            self.e("xorl %edx, %edx")
            self.e("jmp %s" % end)
        self.aside(tie)

    # --- functions that give a number
    def length_of(self, x):
        if x[0] == "func" and x[1] in self.TEXT_FUNCTIONS:
            pool = self.mkpool()
            s = self.alnum_src(x, pool)
            if s[0] == "lit":
                return ic(len(s[1]))
            if s[2][0] == "c":
                return ic(s[2][1])
            at = self.hidden_slot(8)
            self.e("movq %%%s, %s" % (s[2][1], at))
            return Int("hid", at, None, 0, 1 << 31)
        if x[0] == "ref":
            r = x[1]
            if r["rs"] is None:
                size = r["item"].size
                if r["item"].kind == "num" and not r["item"].raw:
                    r["item"].raw, keep = True, r["item"].raw
                    size = len(encode_number(r["item"], 0)) if r["item"].enc == "disp" else \
                        r["item"].pdigits // 2 + 1 if r["item"].enc == "comp3" else size
                    r["item"].raw = keep
                return ic(size)
            if r["rl"] is not None:
                f = self.lower(r["rl"])
            else:
                f = self.lower(("bin", "-", ("num", r["item"].size + 1), r["rs"]))
            return f.n
        if x[0] == "func":
            return self.length_of(x[2][0])
        raise self.err("LENGTH needs a data name or a literal")

    def to_slot(self, f):
        """A Frac without a quotient, in a hidden slot: (Int, denominator)"""
        if f.dd or f.inexact or f.n.wide:
            raise self.err("this argument is too long for a FUNCTION; COMPUTE it first")
        slot = self.hidden_slot(8)
        pool = self.mkpool()
        self.e("movq %%%s, %s" % (self.own(self.g64(f.n, pool), pool), slot))
        return Int("hid", slot, None, f.n.lo, f.n.hi)

    def func_number(self, name, args):
        if name in ("INTEGER-OF-DATE", "DATE-OF-INTEGER"):
            t = self.temp(18)
            self.assign(t, self.lower(args[0]))
            self.e("movq %s, %%rax" % self.addr(t, self.mkpool())[0])
            self.helpers.add("dates")
            self.e("call _cob_%s" % ("days" if name == "INTEGER-OF-DATE" else "date"))
            slot = self.hidden_slot(8)
            self.e("movq %%rax, %s" % slot)
            return Frac(Int("hid", slot, None, 0, 99999999))
        if name == "NUMVAL":
            pool = self.mkpool()
            s = self.alnum_src(args[0], pool)
            if s[0] == "lit":
                m, ln, n = Mem(self.lit(s[1] or b" "), 0), ("imm", len(s[1])), len(s[1])
            else:
                m, ln = s[1], ("imm", s[2][1]) if s[2][0] == "c" else ("reg", s[2][1])
                n = s[2][1] if s[2][0] == "c" else 37
            whole = min(n, 19)
            scale = min(max(n - 1, 0), 18)
            self.parallel_moves([("rsi", ("lea", m)), ("rcx", ln), ("r8", ("imm", scale))])
            self.helpers.add("numval")
            self.e("call _cob_numval")
            a = self.hidden_slot(8)
            top = 10 ** (whole + scale)
            wide = top >= 1 << 63
            self.e("movq %%rax, %s" % a)
            b = self.hidden_slot(8) if wide else None
            if wide:
                self.e("movq %%rdx, %s" % b)
            return Frac(Int("hid", a, b, -top, top), 10 ** scale)
        if name == "ORD":
            pool = self.mkpool()
            s = self.alnum_src(args[0], pool)
            if s[0] == "lit":
                return Frac(ic(s[1][0] + 1))
            slot = self.hidden_slot(8)
            self.e("movzbl %s, %%eax" % s[1])
            self.e("incl %eax")
            self.e("movq %%rax, %s" % slot)
            return Frac(Int("hid", slot, None, 1, 256))
        fs = [self.lower(a) for a in args]
        if all(f.n.k == "c" and not f.inexact for f in fs):
            from fractions import Fraction
            v = [Fraction(f.n.a, f.d) for f in fs]
            x = v[0]
            if name in ("MAX", "MIN"):
                x = max(v) if name == "MAX" else min(v)
            elif name == "ABS":
                x = abs(x)
            elif name == "INTEGER":
                x = Fraction(x.numerator // x.denominator)
            elif name == "INTEGER-PART":
                x = Fraction(self.cut(x.numerator, x.denominator))
            else:
                if v[1] == 0:
                    raise self.err("FUNCTION %s by zero" % name)
                q = v[0] / v[1]
                q = q.numerator // q.denominator if name == "MOD" else self.cut(q.numerator, q.denominator)
                x = v[0] - q * v[1]
            return Frac(ic(x.numerator), x.denominator)
        if name in ("MAX", "MIN"):
            d = 1
            for f in fs:
                d = d // gcd(d, f.d) * f.d
            slots = [self.to_slot(Frac(imul(f.n, ic(d // f.d)), 1, f.dd, f.inexact)) for f in fs]
            pick = max if name == "MAX" else min
            slot = self.hidden_slot(8)
            pool = self.mkpool()
            r = pool.take()
            self.e("movq %s, %%%s" % (slots[0].a, r))
            for x in slots[1:]:
                self.e("cmpq %s, %%%s" % (x.a, r))
                self.e("cmov%s %s, %%%s" % ("lq" if name == "MAX" else "gq", x.a, r))
            self.e("movq %%%s, %s" % (r, slot))
            return Frac(Int("hid", slot, None, pick(x.lo for x in slots), pick(x.hi for x in slots)), d)
        if name in ("ABS", "INTEGER", "INTEGER-PART"):
            f = fs[0]
            x = self.to_slot(f)
            top = max(abs(x.lo), abs(x.hi))
            pool = self.mkpool()
            r = pool.take()
            self.e("movq %s, %%%s" % (x.a, r))
            if name == "ABS":
                self.e("movq %%%s, %%rax" % r)
                self.e("negq %rax")
                self.e("cmovnsq %%rax, %%%s" % r)
                self.e("movq %%%s, %s" % (r, x.a))
                return Frac(Int("hid", x.a, None, 0, top), f.d)
            if name == "INTEGER" and x.lo < 0 and f.d > 1:
                ok = self.new("pos")
                self.e("testq %%%s, %%%s" % (r, r))
                self.e("jns %s" % ok)
                self.op64("subq", ("imm", f.d - 1), r, pool)
                self.label(ok)
            self.div_const(r, f.d, x.lo - f.d, x.hi, pool)
            self.e("movq %%%s, %s" % (r, x.a))
            return Frac(Int("hid", x.a, None, self.cut(x.lo, f.d) - 1, self.cut(x.hi, f.d)))
        # MOD and REM
        a, b = fs
        if a.dd or b.dd or a.inexact or b.inexact:
            raise self.err("FUNCTION %s takes items and literals" % name)
        d = a.d // gcd(a.d, b.d) * b.d
        zero, end = self.new("dz"), self.new("ok")
        den = self.to_slot(Frac(imul(b.n, ic(d // b.d))))
        _, r = self.divide_slots(imul(a.n, ic(d // a.d)), den, zero)
        lo, hi = r.lo, r.hi
        if name == "MOD":
            # the result takes the divisor's sign
            self.e("movq %s, %%rax" % r.a)
            self.e("testq %rax, %rax")
            self.e("je %s" % end)
            self.e("movq %s, %%rdx" % den.a)
            self.e("xorq %rax, %rdx")
            self.e("jns %s" % end)
            self.e("addq %s, %%rax" % den.a)
            self.e("movq %%rax, %s" % r.a)
            top = max(abs(den.lo), abs(den.hi))
            lo, hi = (0 if den.lo >= 0 else -top), (0 if den.hi <= 0 else top)
        self.label(end)

        def body():
            self.label(zero)
            self.e("movq $0, %s" % r.a)
            self.e("jmp %s" % end)
        self.aside(body)
        return Frac(Int("hid", r.a, None, lo, hi), d)


# ---------------------------------------------------------------------------
# text: numbers as digits, editing, STRING, UNSTRING, INSPECT
# ---------------------------------------------------------------------------

TEXT_DIGITS = {1: 2, 2: 4, 4: 9, 8: 18}  # a native binary item moved to text


class Text:
    """The part of the code generator that moves numbers and text around."""

    BUFFER = Item(1, "(buffer)", 0)
    BUFFER.kind = "alnum"

    def temp(self, digits, scale=0):
        """A hidden signed number: a reference like any other."""
        it = Item(1, "(temp)", 0)
        it.kind, it.enc, it.size = "num", "comp5", 8
        it.pdigits = it.digits = digits
        it.scale = scale
        it.sym = "HID"
        it.offset = self.hidden_room(8)
        return {"item": it, "subs": [], "rs": None, "rl": None, "line": self.line}

    def hidden_room(self, n):
        self.hidden = (self.hidden + 7) & ~7
        off = self.hidden
        self.hidden += n
        return off

    def buffer(self, n):
        return Mem("HID", self.hidden_room(n))

    def memref(self, at):
        """A reference to bytes that are not a data item's: at(pool) gives
        their Mem and length."""
        return {"item": self.BUFFER, "subs": [], "rs": None, "rl": None, "line": self.line,
                "at": at if callable(at) else lambda pool: at}

    def guarded(self, pool, fn):
        """Run fn, which may use every register, in the middle of something."""
        busy = [r for r in pool.all if r not in pool.free]
        for r in busy:
            self.push(r)
        x = fn()
        for r in reversed(busy):
            self.pop(r)
        return x

    def slot(self):
        return Mem("HID", self.hidden_room(8))

    # --- numbers as text
    def is_number(self, x):
        """A reference to a number, not to a part of its bytes"""
        return x[0] == "ref" and x[1]["item"].kind in ("bin", "num") and x[1]["rs"] is None

    def text_digits(self, it):
        return it.pdigits or TEXT_DIGITS[it.size]

    def number_text(self, ref, pool, sign=False):
        """The digits of a number as text: ('lit', ...) or ('mem', ...), like
        alnum_src. With sign, the bytes that PIC 9 storage would have."""
        it = ref["item"]
        n = self.text_digits(it)
        plain = it.kind == "num" and it.raw and it.enc == "disp"
        if plain and (sign or not it.signed):
            m, ln = self.addr(ref, pool)
            return ("mem", m, ln)
        if it.const is not None and not ref["subs"]:
            if sign:
                keep, it.raw = it.raw, True
                data = encode_number(it, it.const)
                it.raw = keep
                return ("lit", data, b" ")
            return ("lit", b"%0*d" % (n, abs(it.const) % 10 ** n), b" ")
        size = n + (1 if sign and it.sign_sep else 0)
        buf = self.buffer(size + 1)

        def make():
            p = self.mkpool()
            r = self.own(self.load_number(ref, p), p)
            self.e("movq %%%s, %%rax" % r)
            if it.signed:
                self.e("cqto")
                self.e("xorq %rdx, %rax")
                self.e("subq %rdx, %rax")
            self.put_digits(buf.at(1) if size > n and it.sign_lead else buf, n)
            if sign and it.signed:
                last = buf if it.sign_lead else buf.at(size - 1)
                self.e("testq %%%s, %%%s" % (r, r))
                self.e("sets %al")
                if it.sign_sep:
                    self.e("addb %al, %al")
                    self.e("addb $43, %al")
                    self.e("movb %%al, %s" % last)
                else:
                    self.e("shlb $6, %al")
                    self.e("orb %%al, %s" % last)
        self.guarded(pool, make)
        return ("mem", buf, ("c", size))

    TEXT_FUNCTIONS = {"UPPER-CASE", "LOWER-CASE", "REVERSE", "TRIM", "TRIM-LEADING", "TRIM-TRAILING",
                      "CHAR", "CURRENT-DATE"}
    CASE = {"UPPER-CASE": bytes(b - 32 if 97 <= b <= 122 else b for b in range(256)),
            "LOWER-CASE": bytes(b + 32 if 65 <= b <= 90 else b for b in range(256))}

    def function_text(self, name, args, pool):
        """A function that gives text, in a buffer"""
        if name == "CURRENT-DATE":
            buf = self.buffer(24)

            def make():
                day, time = self.temp(18), self.temp(18)
                self.g_accept({"from": "YYYYMMDD", "dst": [day]})
                self.g_accept({"from": "TIME", "dst": [time]})
                for t, at in (day, 0), (time, 8):
                    self.e("movq %s, %%rax" % self.addr(t, self.mkpool())[0])
                    self.put_digits(buf.at(at), 8)
                self.store_bytes(buf.at(16), b"+0000", self.mkpool())
            self.guarded(pool, make)
            return ("mem", buf, ("c", 21))
        if name == "CHAR":
            buf = self.buffer(1)

            def make():
                t = self.temp(9)
                self.assign(t, self.lower(args[0]))
                self.e("movl %s, %%eax" % self.addr(t, self.mkpool())[0])
                self.e("decl %eax")
                self.e("movb %%al, %s" % buf)
            self.guarded(pool, make)
            return ("mem", buf, ("c", 1))
        if name.startswith("TRIM"):
            at, size = self.slot(), self.slot()

            def make():
                p = self.mkpool()
                x = self.alnum_src(args[0], p)
                if x[0] == "lit":
                    m, ln = Mem(self.lit(x[1]), 0), ("imm", len(x[1]))
                else:
                    m, ln = x[1], ("imm", x[2][1]) if x[2][0] == "c" else ("reg", x[2][1])
                self.parallel_moves([("rsi", ("lea", m)), ("rcx", ln)])
                self.helpers.add("trim")
                if name != "TRIM-LEADING":
                    self.e("call _cob_trim_right")
                if name != "TRIM-TRAILING":
                    self.e("call _cob_trim_left")
                self.e("movq %%rsi, %s" % at)
                self.e("movq %%rcx, %s" % size)
            self.guarded(pool, make)
            a, b = pool.take(), pool.take()
            self.e("movq %s, %%%s" % (at, a))
            self.e("movq %s, %%%s" % (size, b))
            return ("mem", Mem("", 0, a), ("r", b))
        if name not in self.TEXT_FUNCTIONS:
            t = self.temp(18)
            self.guarded(pool, lambda: self.assign(t, self.func_number(name, args)))
            return self.number_text(t, pool)
        x = args[0]
        if x[0] == "str" or x[0] == "ref" and x[1]["item"].const is not None \
                and x[1]["item"].kind == "alnum" and not x[1]["subs"] and x[1]["rs"] is None:
            data = x[1] if x[0] == "str" else x[1]["item"].const
            return ("lit", data[::-1] if name == "REVERSE" else data.translate(self.CASE[name]), b" ")
        size = x[1]["item"].size if x[0] == "ref" else 0
        if x[0] == "func":
            size = 4096
        if not size:
            raise self.err("FUNCTION %s takes a data name or a literal" % name)
        buf = self.buffer(size)
        slot = self.slot()

        def make():
            p = self.mkpool()
            _, m, ln = self.alnum_src(x, p)
            self.parallel_moves([("rsi", ("lea", m)),
                                 ("rcx", ("imm", ln[1]) if ln[0] == "c" else ("reg", ln[1]))])
            self.lea(buf, "rdi")
            self.e("movq %%rcx, %s" % slot)
            if name == "REVERSE":
                self.helpers.add("reverse")
                self.e("call _cob_reverse")
            else:
                self.helpers.add("translate")
                self.e("leaq %s(%%rip), %%rdx" % self.lit(self.CASE[name]))
                self.e("call _cob_translate")
            return ln
        ln = self.guarded(pool, make)
        if ln[0] == "c":
            return ("mem", buf, ln)
        r = pool.take()
        self.e("movq %s, %%%s" % (slot, r))
        return ("mem", buf, ("r", r))

    # --- MOVE
    def g_move(self, st):
        src = st["src"]
        for dst in st["dst"]:
            self.move(dst, src)

    def move(self, dst, src):
        it = dst["item"]
        pool = self.mkpool()
        number = it.kind in ("bin", "num") and dst["rs"] is None
        if src[0] == "ref" and src[1]["item"].kind == "group" and src[1]["rs"] is None and \
                it.kind != "alnum" and dst["rs"] is None:
            # a group moves as bytes, whatever the target is
            self.move_alnum(self.bytes_of(dst), src, pool)
            return
        if it.kind == "bin" and number and self.is_plain(src):
            self.store_num(dst, self.ev(src, pool), pool)
            return
        edited = it.kind == "edited" and dst["rs"] is None
        if number and src[0] == "ref" and src[1]["rs"] is None and self.same_digits(it, src[1]["item"]):
            # one like the other: GnuCOBOL copies the bytes, even if they are not digits
            self.move_alnum(self.bytes_of(dst), ("ref", self.bytes_of(src[1])), pool)
            return
        if number or edited:
            if self.is_numeric(src) or src[0] == "fig" and src[1] == b"0":
                self.assign(dst, self.lower(src))
                return
            self.text_to(dst, src)
            return
        if it.kind == "aedited" and dst["rs"] is None:
            n = sum(c in "XA9" for c in it.edit)
            buf = self.buffer(n)
            self.move_alnum(self.memref((buf, ("c", n))), src, pool)
            pool = self.mkpool()
            m, _ = self.addr(dst, pool)
            at = k = 0
            for c, run in runs(it.edit):
                if c in "XA9":
                    self.copy_bytes(m.at(at), buf.at(k), run, pool)
                    k += run
                else:
                    self.store_bytes(m.at(at), (b" " if c == "B" else c.encode()) * run, pool)
                at += run
            return
        if src[0] in ("dec", "neg") or src[0] == "num" and src[1] < 0:
            raise self.err("MOVE of a number that is not a whole number to %s" % it.name)
        if src[0] in ("length", "bin"):
            t = self.temp(9)
            self.assign(t, self.lower(src))
            src = ("ref", t)
        if self.is_number(src) and src[1]["item"].kind == "num" and src[1]["item"].scale and \
                it.kind != "group":
            raise self.err("MOVE of %s, which is not a whole number, to %s"
                           % (src[1]["item"].name, it.name))
        if it.just and dst["rs"] is None:
            self.move_right(dst, src, pool)
            return
        self.move_alnum(dst, src, pool)

    @staticmethod
    def same_digits(a, b):
        return a.enc == b.enc == "disp" and a.kind == b.kind == "num" and a.raw and b.raw and \
            (a.pdigits, a.scale, a.signed, a.sign_lead, a.sign_sep) == \
            (b.pdigits, b.scale, b.signed, b.sign_lead, b.sign_sep) and not a.blank_zero

    def bytes_of(self, ref):
        return self.memref(lambda pool: self.addr(ref, pool))

    def move_right(self, dst, src, pool):
        s = self.alnum_src(src, pool)
        n = dst["item"].size
        if s[0] == "lit":
            data = s[1].rjust(n)[-n:] if s[1] and s[2] is not None else self.lit_fill(s[1], s[2], n)
            self.store_bytes(self.addr(dst, pool)[0], data, pool)
            return
        if s[2][0] != "c":
            m, _ = self.addr(dst, pool)
            self.parallel_moves([("rdi", ("lea", m)), ("rsi", ("lea", s[1])),
                                 ("rax", ("reg", s[2][1]))])
            self.e("movl $%d, %%ecx" % n)
            self.helpers.add("just")
            self.e("call _cob_just")
            return
        k = s[2][1]
        m, _ = self.addr(dst, pool)
        if k >= n:
            self.copy_bytes(m, s[1].at(k - n), n, pool)
        else:
            self.store_bytes(m, b" " * (n - k), pool)
            self.copy_bytes(m.at(n - k), s[1], k, pool)

    def text_to(self, dst, src):
        """MOVE of text to a number or an edited item"""
        it = dst["item"]
        pool = self.mkpool()
        if src[0] == "ref" and src[1]["item"].kind == "edited" and src[1]["rs"] is None:
            # take the digits out of an edited item
            e = src[1]["item"]
            t = self.temp(18, e.scale)
            self.lea(self.addr(src[1], pool)[0], "rsi")
            self.e("movl $%d, %%ecx" % e.size)
            self.helpers.add("deedit")
            self.e("call _cob_deedit")
            self.e("movq %%rax, %s" % self.addr(t, pool)[0])
            self.assign(dst, self.lower(("ref", t)))
            return
        disp = it.kind == "num" and it.enc == "disp"
        scale = 0 if it.kind == "bin" else it.scale
        ints = (it.pdigits if it.kind != "bin" else 18) - scale
        s = self.alnum_src(src, pool)
        if s[0] == "lit":
            data = s[1]
            if s[2] is None or not s[1]:
                fill = data or s[2]
                if not set(fill) <= set(b"0123456789"):
                    raise self.err("MOVE of %s to the number %s" % (
                        "SPACES" if fill == b" " else "a figurative constant", it.name))
                data = self.lit_fill(fill, None, ints + scale)
                if scale:
                    data = data[:ints] + b"." + data[ints:]
            self.assign(dst, Frac(ic(text_to_number(data, ints, scale)), 10 ** scale))
            return
        t = self.temp(18, scale)
        ln = s[2]
        self.parallel_moves([("rsi", ("lea", s[1])),
                             ("rcx", ("imm", ln[1]) if ln[0] == "c" else ("reg", ln[1]))])
        self.e("movl $%d, %%edx" % ints)
        self.e("movl $%d, %%r8d" % scale)
        self.e("movl $%d, %%r11d" % (0 if disp else 2))
        self.helpers.add("textnum")
        self.e("call _cob_textnum")
        self.e("movq %%rax, %s" % self.addr(t, pool)[0])
        self.assign(dst, self.lower(("ref", t)))

    def edit(self, dst, t):
        """Edit the hidden number t into dst. The compiler runs the editing
        rules once for each count of leading zeros; what is left to do here is
        to pick a row and fill its digits in."""
        it = dst["item"]
        d = it.pdigits
        rows = []
        for neg in (False, True):
            for k in range(d + 1):
                digits = b"0" * k + bytes(range(0x80 + k, 0x80 + d))
                rows.append(edit_number(it.edit, digits, it.scale, neg, it.blank_zero))
        if rows[:d + 1] == rows[d + 1:]:
            rows = rows[:d + 1]
        buf = self.buffer(d + 1)
        pool = self.mkpool()
        tm = self.addr(t, pool)[0]
        self.e("movq %s, %%rax" % tm)
        self.e("cqto")
        self.e("xorq %rdx, %rax")
        self.e("subq %rdx, %rax")
        self.put_digits(buf, d)
        self.lea(self.addr(dst, pool)[0], "rdi")
        self.lea(buf, "rsi")
        self.e("movl $%d, %%ecx" % d)
        self.e("movl $%d, %%r8d" % it.size)
        self.e("leaq %s(%%rip), %%r9" % self.lit(b"".join(rows)))
        if len(rows) > d + 1:
            self.e("leaq %d(%%r9), %%rax" % (it.size * (d + 1)))
            self.e("cmpq $0, %s" % tm)
            self.e("cmovlq %rax, %r9")
        self.helpers.add("edit")
        self.e("call _cob_edit")

    # --- STRING
    def g_string(self, st):
        self.helpers |= {"string", "copy"}
        into = st["into"]
        pool = self.mkpool()
        if into["item"].kind not in ("alnum", "group", "edited", "aedited") and into["rs"] is None:
            raise self.err("STRING ... INTO needs text")
        m, ln = self.addr(into, pool)
        if ln[0] == "c":
            self.lea(m, "rdi")
            self.e("movq %rdi, SBASE(%rip)")
            self.e("leaq %d(%%rdi), %%rax" % ln[1])
        else:
            self.parallel_moves([("rdi", ("lea", m)), ("rax", ("reg", ln[1]))])
            self.e("movq %rdi, SBASE(%rip)")
            self.e("addq %rdi, %rax")
        self.e("movq %rax, SEND(%rip)")
        flag = st["over"] or st["nover"]
        self.e("movq $0, SOVR(%rip)")
        if st["ptr"]:
            f = self.lower(("ref", st["ptr"]))
            p = self.mkpool(["r8", "r9", "r10", "r11", "rsi", "rdi", "rcx"])
            r = self.own(self.g64(f.n, p), p)
            bad, ok = self.new("bad"), self.new("ok")
            self.e("movq SBASE(%rip), %rax")
            self.e("leaq -1(%%rax,%%%s), %%rdx" % r)
            self.e("movq %rdx, SDST(%rip)")
            self.e("cmpq %rax, %rdx")
            self.e("jb %s" % bad)
            self.e("cmpq SEND(%rip), %rdx")
            self.e("jae %s" % bad)
            self.label(ok)

            def body():
                self.label(bad)
                self.e("movq %rdx, SEND(%rip)")
                self.e("movq $1, SOVR(%rip)")
                self.e("jmp %s" % ok)
            self.aside(body)
        else:
            self.e("movq %rdi, SDST(%rip)")
        pend = b""  # literals next to each other are appended together
        items = list(st["srcs"])
        for k, (x, delim) in enumerate(items):
            pool = self.mkpool()
            if self.is_number(x):
                if x[1]["item"].kind == "bin" or x[1]["item"].enc != "disp":
                    raise self.err("STRING takes text and DISPLAY items; %s is binary"
                                   % x[1]["item"].name)
                s = self.number_text(x[1], pool, sign=True)
            else:
                s = self.alnum_src(x, pool)
            if delim is not None:
                d = self.alnum_src(delim, pool)
                if d[0] == "lit":
                    dl = d[1] or d[2]
                    if s[0] == "lit":
                        s = ("lit", (s[1] or s[2]).split(dl)[0], b" ")
                        if not s[1]:
                            continue
                    d = ("mem", Mem(self.lit(dl), 0), ("c", len(dl)))
                if s[0] != "lit":
                    self.find_in(s, d)
                    self.helpers.add("find")
                    self.e("call _cob_find")
                    self.e("call _cob_sapp")
                    continue
            if s[0] == "lit":
                pend += s[1] or s[2]
                nx = items[k + 1] if k + 1 < len(items) else None
                if nx and nx[0][0] in ("str", "fig") and nx[1] is None:
                    continue
                s = ("mem", None, ("c", len(pend)))
            if s[2][0] == "c" and s[2][1] <= 32:
                n = s[2][1]
                slow, ok = self.new("full"), self.new("ok")
                p = Pool([r for r in pool.free if r not in ("rdi", "rax")])
                if s[1] is not None and "rdi" in s[1].regs():
                    t = p.take()
                    self.e("movq %%rdi, %%%s" % t)
                    s = ("mem", self.sub_reg(s[1], "rdi", t), s[2])
                self.e("movq SDST(%rip), %rdi")
                self.e("leaq %d(%%rdi), %%rax" % n)
                self.e("cmpq SEND(%rip), %rax")
                self.e("ja %s" % slow)
                self.e("movq %rax, SDST(%rip)")
                to = Mem("0", 0, "rdi")
                if s[1] is None:
                    self.store_bytes(to, pend, p)
                else:
                    self.copy_bytes(to, s[1], n, p)
                self.label(ok)
                sm = s[1] or Mem(self.lit(pend), 0)

                def body():
                    self.label(slow)
                    self.lea(sm, "rsi")
                    self.e("movl $%d, %%ecx" % n)
                    self.e("call _cob_sapp")
                    self.e("jmp %s" % ok)
                self.aside(body)
            else:
                sm = s[1] or Mem(self.lit(pend), 0)
                self.parallel_moves([("rsi", ("lea", sm)), ("rcx", ("imm", s[2][1]) if
                                                            s[2][0] == "c" else ("reg", s[2][1]))])
                self.e("call _cob_sapp")
            pend = b""
        if st["ptr"]:
            slot = self.slot()
            self.e("movq SDST(%rip), %rax")
            self.e("subq SBASE(%rip), %rax")
            self.e("incq %rax")
            self.e("movq %%rax, %s" % slot)
            self.assign(st["ptr"], Frac(Int("hid", slot, None, 0, 1 << 31)))
        if flag:
            self.after_check("SOVR(%rip)", st["over"], st["nover"])

    def find_in(self, s, d):
        """Registers for _cob_find: rsi, rcx the text, r8, r9 what to look for"""
        cv = lambda ln: ("imm", ln[1]) if ln[0] == "c" else ("reg", ln[1])
        self.parallel_moves([("rsi", ("lea", s[1])), ("rcx", cv(s[2])),
                             ("r8", ("lea", d[1])), ("r9", cv(d[2]))])

    # --- UNSTRING
    def g_unstring(self, st):
        base, end, off, count, flag = [self.slot() for _ in range(5)]
        pool = self.mkpool()
        m, ln = self.addr(st["src"], pool)
        self.parallel_moves([("rsi", ("lea", m)),
                             ("rax", ("imm", ln[1]) if ln[0] == "c" else ("reg", ln[1]))])
        self.e("movq %%rsi, %s" % base)
        self.e("addq %rsi, %rax")
        self.e("movq %%rax, %s" % end)
        self.e("movq $0, %s" % count)
        self.e("movq $0, %s" % flag)
        fin = self.new("fin")
        if st["ptr"]:
            t = self.temp(18)
            self.assign(t, self.lower(("ref", st["ptr"])))
            self.e("movq %s, %%rax" % self.addr(t, pool)[0])
            self.e("addq %s, %%rax" % base)
            self.e("decq %rax")
            self.e("movq %%rax, %s" % off)
            ok, bad = self.new("ok"), self.new("bad")
            self.e("cmpq %s, %%rax" % base)
            self.e("jb %s" % bad)
            self.e("cmpq %s, %%rax" % end)
            self.e("jb %s" % ok)
            self.label(bad)
            self.e("movq $1, %s" % flag)
            self.e("jmp %s" % fin)
            self.label(ok)
        else:
            self.e("movq %%rsi, %s" % off)
        n = len(st["delims"])
        table = self.buffer(24 * n)
        for k, (d, every) in enumerate(st["delims"]):
            p = self.mkpool()
            s = self.alnum_src(d, p) if not self.is_number(d) else self.number_text(d[1], p, True)
            if s[0] == "lit":
                data = s[1] or s[2]
                s = ("mem", Mem(self.lit(data), 0), ("c", len(data)))
            self.lea(s[1], "rax")
            self.e("movq %%rax, %s" % table.at(24 * k))
            self.e("movq %s, %s" % ("$%d" % s[2][1] if s[2][0] == "c" else "%" + s[2][1],
                                    table.at(24 * k + 8)))
            self.e("movq $%d, %s" % (every, table.at(24 * k + 16)))
        size, which = self.slot(), self.slot()
        for dst, dlm, cnt in st["into"]:
            self.e("movq %s, %%rsi" % off)
            self.e("movq %s, %%rdi" % end)
            self.e("cmpq %rdi, %rsi")
            self.e("jae %s" % fin)
            start = self.slot()
            self.e("movq %%rsi, %s" % start)
            if n:
                self.helpers.add("unstring")
                self.lea(table, "r8")
                self.e("movl $%d, %%r9d" % n)
                self.e("call _cob_unstr")
                self.e("movq %%rax, %s" % size)
                self.e("movq %%rdx, %s" % which)
                self.e("addq %%rcx, %s" % off)
            else:
                it = dst["item"]
                width = it.size
                if it.kind in ("bin", "num") and dst["rs"] is None:
                    # the bytes COBOL gives it, whatever cobasm does with it
                    width = it.size if it.kind == "bin" else it.pdigits if it.enc == "disp" else \
                        it.pdigits // 2 + 1 if it.enc == "comp3" else \
                        next(k for k, d in TEXT_DIGITS.items() if it.pdigits <= d)
                p = self.mkpool()
                if dst["rs"] is not None:
                    _, w = self.addr(dst, p)
                    width = w[1]
                    if w[0] == "r":
                        self.e("movq %%%s, %%rax" % w[1])
                if isinstance(width, int):
                    self.e("movl $%d, %%eax" % width)
                self.e("movq %s, %%rcx" % end)
                self.e("subq %s, %%rcx" % start)
                self.e("cmpq %rcx, %rax")
                self.e("cmovaq %rcx, %rax")
                self.e("movq %%rax, %s" % size)
                self.e("addq %%rax, %s" % off)

            def piece(pool, a=start, b=size):
                r, ln = pool.take(), pool.take()
                self.e("movq %s, %%%s" % (a, r))
                self.e("movq %s, %%%s" % (b, ln))
                return Mem("0", 0, r), ("r", ln)
            self.move(dst, ("ref", self.memref(piece)))
            self.e("incq %s" % count)
            if dlm:
                none, ok = self.new("none"), self.new("ok")
                if n:
                    self.e("movq %s, %%rax" % which)
                    self.e("testq %rax, %rax")
                    self.e("js %s" % none)

                    def found(pool):
                        r, ln = pool.take(), pool.take()
                        self.e("imulq $24, %s, %%%s" % (which, ln))
                        self.lea(table, r)
                        self.e("addq %%%s, %%%s" % (ln, r))
                        self.e("movq 8(%%%s), %%%s" % (r, ln))
                        self.e("movq (%%%s), %%%s" % (r, r))
                        return Mem("0", 0, r), ("r", ln)
                    self.move(dlm, ("ref", self.memref(found)))
                    self.e("jmp %s" % ok)
                self.label(none)
                num = dlm["item"].kind in ("bin", "num")
                self.move(dlm, ("fig", b"0") if num else ("fig", b" "))
                self.label(ok)
            if cnt:
                self.assign(cnt, Frac(Int("hid", size, None, 0, 1 << 31)))
        self.label(fin)
        if st["tally"]:
            t = ("ref", st["tally"])
            self.assign(st["tally"], self.f_add(self.lower(t), Frac(
                Int("hid", count, None, 0, 1 << 31)), False))
        self.e("movq %s, %%rax" % off)
        if st["over"] or st["nover"]:
            ok = self.new("ok")
            self.e("cmpq %s, %%rax" % end)
            self.e("jae %s" % ok)
            self.e("movq $1, %s" % flag)
            self.label(ok)
        if st["ptr"]:
            self.e("subq %s, %%rax" % base)
            self.e("incq %rax")
            self.e("movq %%rax, %s" % off)
            self.assign(st["ptr"], Frac(Int("hid", off, None, 0, 1 << 31)))
        self.after_check(str(flag), st["over"], st["nover"])

    # --- INSPECT
    def g_inspect(self, st):
        dst = st["dst"]
        for clauses in (st["tally"], st["repl"]):
            if clauses:
                self.inspect(dst, clauses)

    def one_byte(self, x):
        c = self.byte_const(x) if x is not None else None
        if c is None and x is not None and x[0] == "num" and 0 <= x[1] <= 9:
            c = 48 + x[1]
        return c

    def inspect(self, dst, clauses):
        base, size = self.slot(), self.slot()
        fixed = None

        def open_():
            p = self.mkpool()
            m, ln = self.addr(dst, p)
            self.parallel_moves([("rsi", ("lea", m)),
                                 ("rcx", ("imm", ln[1]) if ln[0] == "c" else ("reg", ln[1]))])
            return ln
        chars = [(self.one_byte(c[2]), self.one_byte(c[3])) for c in clauses]
        easy = all(c[1] == "ALL" and not c[4] and a is not None for c, (a, _) in zip(clauses, chars))
        if easy and clauses[0][0] is None and all(b is not None for _, b in chars):
            if len(clauses) == 1:
                open_()
                self.e("movl $%d, %%edx" % (chars[0][0] * 0x01010101))
                self.e("movl $%d, %%eax" % (chars[0][1] * 0x01010101))
                self.helpers.add("replace1")
                self.e("call _cob_replace1")
                return
            table = bytearray(range(256))
            for a, b in reversed(chars):
                table[a] = b
            self.g_convert({"dst": dst, "table": bytes(table)})
            return
        if easy and clauses[0][0] is not None and len(set(a for a, _ in chars)) == len(chars):
            for c, (a, _) in zip(clauses, chars):
                open_()
                self.e("movl $%d, %%edx" % (a * 0x01010101))
                self.helpers.add("count1")
                self.e("call _cob_count1")
                self.count_into(c[0])
            return
        fixed = open_()
        self.e("movq %%rsi, %s" % base)
        self.e("movq %%rcx, %s" % size)
        many = len(clauses) > 1
        if many:
            room = dst["item"].size
            self.inspect_room = max(self.inspect_room, room)
            # compare with a copy, and remember which bytes were dealt with
            self.helpers.add("copy")
            self.e("leaq ICOPY(%rip), %rdi")
            self.e("call _cob_copy")
            self.e("leaq IMARK(%rip), %rdi")
            self.e("movq %s, %%rcx" % size)
            self.e("xorl %eax, %eax")
            self.e("rep stosb")
        del fixed
        for cnt, kind, pat, new, region, _ in clauses:
            at, ln = self.slot(), self.slot()
            if many:
                self.e("leaq ICOPY(%rip), %rax")
            else:
                self.e("movq %s, %%rax" % base)
            self.e("movq %%rax, %s" % at)
            self.e("movq %s, %%rax" % size)
            self.e("movq %%rax, %s" % ln)
            self.region(region, at, ln)
            if kind == "CHARACTERS" and cnt is not None and not many:
                self.e("movq %s, %%rax" % ln)
                self.count_into(cnt)
                continue
            p = self.mkpool()
            pm = None
            n = None
            if pat is not None:
                s = self.pattern(pat, p, None)
                pm, n = s[1], s[2]
            rm = None
            if new is not None:
                p2 = self.mkpool()
                want = n[1] if n and n[0] == "c" else 1 if n is None else None
                if pm is not None and pm.regs() or n and n[0] == "r":
                    # keep the first pattern's address while the second is found
                    ps, ns = self.slot(), self.slot()
                    self.lea(pm, "rax")
                    self.e("movq %%rax, %s" % ps)
                    self.e("movq %s, %s" % ("$%d" % n[1] if n[0] == "c" else "%" + n[1], ns))
                    s = self.pattern(new, p2, want)
                    rm = s[1]
                    p2 = Pool([r for r in p2.free if r not in rm.regs()])
                    a, b = p2.take(), p2.take()
                    self.e("movq %s, %%%s" % (ps, a))
                    self.e("movq %s, %%%s" % (ns, b))
                    pm, n = Mem("0", 0, a), ("r", b)
                else:
                    s = self.pattern(new, p2, want)
                    rm = s[1]
                if want is not None and s[2] != ("c", want):
                    raise self.err("INSPECT REPLACING needs strings of the same length")
            moves = []
            if pm is not None:
                moves += [("r8", ("lea", pm)),
                          ("r9", ("imm", n[1]) if n[0] == "c" else ("reg", n[1]))]
            if rm is not None:
                moves.append(("r10", ("lea", rm)))
            self.parallel_moves(moves)
            if rm is None:
                self.e("xorl %r10d, %r10d")
            self.e("movq %s, %%rsi" % at)
            self.e("movq %s, %%rcx" % ln)
            if many:
                self.e("leaq ICOPY(%rip), %rax")
                self.e("leaq IMARK(%rip), %r11")
                self.e("subq %rax, %r11")
                self.e("movq %s, %%rdi" % base)
                self.e("subq %rax, %rdi")
            else:
                self.e("xorl %r11d, %r11d")
                self.e("xorl %edi, %edi")
            self.e("movl $%d, %%edx" % ("ALL", "LEADING", "FIRST", "TRAILING",
                                        "CHARACTERS").index(kind))
            self.helpers.add("inspect")
            self.e("call _cob_insp")
            if cnt is not None:
                self.count_into(cnt)

    def pattern(self, x, pool, want):
        """Text as ('mem', Mem, length); a figurative constant takes the length
        it is compared with."""
        s = self.number_text(x[1], pool, True) if self.is_number(x) else self.alnum_src(x, pool)
        if s[0] == "lit":
            data = s[1] or s[2]
            if s[2] != b" " and not s[1] and want:
                data = data * want
            elif not s[1] and want:
                data = data * want
            return ("mem", Mem(self.lit(data), 0), ("c", len(data)))
        return s

    def count_into(self, cnt):
        """Add the count in rax."""
        slot = self.slot()
        self.e("movq %%rax, %s" % slot)
        self.assign(cnt, self.f_add(self.lower(("ref", cnt)),
                                    Frac(Int("hid", slot, None, 0, 1 << 31)), False))

    def region(self, region, at, ln):
        """BEFORE and AFTER: narrow the text at (address, length)"""
        for what, x in region or ():
            p = self.mkpool()
            d = self.pattern(x, p, None)
            r1 = Pool([r for r in p.free if r not in d[1].regs()])
            a, b = r1.take(), r1.take()
            self.e("movq %s, %%%s" % (at, a))
            self.e("movq %s, %%%s" % (ln, b))
            self.find_in(("mem", Mem("0", 0, a), ("r", b)), d)
            self.helpers.add("find")
            self.e("call _cob_find")
            if what == "BEFORE":
                self.e("movq %%rcx, %s" % ln)
                continue
            # rax: where it was found, or -1
            ok, none = self.new("ok"), self.new("none")
            self.e("testq %rax, %rax")
            self.e("js %s" % none)
            self.e("addq %r9, %rax")
            self.e("addq %%rax, %s" % at)
            self.e("subq %%rax, %s" % ln)
            self.e("jmp %s" % ok)
            self.label(none)
            self.e("movq $0, %s" % ln)
            self.label(ok)

    # --- class conditions
    CLASS_BYTES = {
        "NUMERIC": b"0123456789",
        "ALPHABETIC": b" ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
        "ALPHABETIC-UPPER": b" ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "ALPHABETIC-LOWER": b" abcdefghijklmnopqrstuvwxyz",
    }

    def class_table(self, chars):
        return self.lit(bytes(1 if b in chars else 0 for b in range(256)))

    def class_condition(self, c, sense, target):
        _, name, x, charset = c
        chars = charset if charset is not None else self.CLASS_BYTES[name]
        yes = target if sense else self.new("c")
        no = self.new("c") if sense else target
        if self.is_number(x) and name == "NUMERIC":
            it = x[1]["item"]
            if it.kind == "bin" or not it.raw or it.enc in ("comp", "comp5"):
                self.e("jmp %s" % yes)
            else:
                self.number_class(x[1], it, yes, no)
            self.label(no if sense else yes)
            return
        pool = self.mkpool()
        s = self.alnum_src(x, pool)
        if s[0] == "lit":
            self.e("jmp %s" % (yes if all(b in chars for b in s[1] or s[2]) else no))
        else:
            self.parallel_moves([("rsi", ("lea", s[1])), ("rcx", ("imm", s[2][1]) if
                                                          s[2][0] == "c" else ("reg", s[2][1]))])
            self.class_call(chars, yes, no)
        self.label(no if sense else yes)

    def class_call(self, chars, yes, no):
        self.helpers.add("class")
        self.e("leaq %s(%%rip), %%rdi" % self.class_table(chars))
        self.e("call _cob_class")
        self.e("jne %s" % no)
        if yes:
            self.e("jmp %s" % yes)

    def number_class(self, ref, it, yes, no):
        pool = self.mkpool()
        m, _ = self.addr(ref, pool)
        self.lea(m, "rsi")
        n = it.size
        if it.enc == "comp3":
            self.e("movl $%d, %%ecx" % (n - 1))
            self.e("movzbl %d(%%rsi), %%edx" % (n - 1))
            self.e("movl %edx, %eax")
            self.e("andl $15, %eax")
            if it.signed:
                ok = self.new("ok")
                self.e("cmpl $12, %eax")
                self.e("je %s" % ok)
                self.e("cmpl $13, %eax")
                self.e("jne %s" % no)
                self.label(ok)
            else:
                self.e("cmpl $15, %eax")
                self.e("jne %s" % no)
            self.e("cmpl $160, %edx")
            self.e("jae %s" % no)
            if n == 1:
                self.e("jmp %s" % yes)
                return
            self.class_call(bytes(b for b in range(256) if b & 15 < 10 and b >> 4 < 10), yes, no)
            return
        digits = b"0123456789"
        if it.signed:
            at = 0 if it.sign_lead else n - 1
            self.e("movzbl %d(%%rsi), %%edx" % at)
            last = b"+-" if it.sign_sep else digits + b"pqrstuvwxy"
            self.e("cmpb $0, %s(%%rdx)" % self.class_table(last))
            self.e("je %s" % no)
            if it.sign_lead:
                self.e("incq %rsi")
            n -= 1
            if n == 0:
                self.e("jmp %s" % yes)
                return
        self.e("movl $%d, %%ecx" % n)
        self.class_call(digits, yes, no)

    # --- INITIALIZE
    def g_initialize(self, st):
        for dst in st["dst"]:
            self.initialize(dst, st, True)

    def initialize(self, ref, st, top=False):
        it = ref["item"]
        if ref["rs"] is not None:
            self.move(ref, ("fig", b" "))
            return
        if not it.children:
            v = self.initial_value(it, st)
            if v is not None:
                self.move(ref, v)
            return
        if not it.raw or not top:
            kids = [ch for ch in it.children if ch.redefines is None]
        else:
            kids = [ch for ch in it.children if ch.redefines is None]
        image = self.initial_image(it, st)
        if image is not None and it.size <= 4096:
            pool = self.mkpool()
            self.store_bytes(self.addr(dict(ref, line=self.line), pool)[0], image, pool)
            return
        for ch in kids:
            sub = dict(ref, item=ch)
            if not ch.occurs:
                self.initialize(sub, st)
                continue
            # the first one, and then copies of it
            first = dict(sub, subs=ref["subs"] + [("num", 1)])
            if self.initial_image(ch, st) is None and self.leaves_filler(ch, st):
                ix = self.temp(9)
                body = {"op": "init_one", "ref": dict(sub, subs=ref["subs"] + [("ref", ix)]), "st": st}
                self.g_perform({"op": "perform", "target": None, "kind": "varying", "var": ix,
                                "from": ("num", 1), "by": ("num", 1), "after": False,
                                "cond": ("rel", ">", ("ref", ix), ("num", ch.occurs)),
                                "body": [body], "dst": [ref]})
                continue
            self.initialize(first, st)
            if ch.occurs > 1:
                pool = self.mkpool()
                self.lea(self.addr(first, pool)[0], "rsi")
                self.e("leaq %d(%%rsi), %%rdi" % ch.size)
                self.e("movq $%d, %%rcx" % (ch.size * (ch.occurs - 1)))
                self.helpers.add("repeat")
                self.e("movl $%d, %%edx" % ch.size)
                self.e("call _cob_repeat")

    def g_init_one(self, st):
        self.initialize(st["ref"], st["st"])

    def leaves_filler(self, it, st):
        if it.children:
            return any(self.leaves_filler(ch, st) for ch in it.children)
        return self.initial_value(it, st) is None

    def initial_value(self, it, st):
        if it.name is None and not st.get("filler"):
            return None
        cat = {"bin": "NUMERIC", "num": "NUMERIC", "edited": "NUMERIC-EDITED",
               "aedited": "ALPHANUMERIC-EDITED"}.get(it.kind, "ALPHANUMERIC")
        if st.get("tovalue") and it.value is not None:
            return it.value
        if "by" in st:
            return st["by"].get(cat)
        if st.get("tovalue"):
            return None
        return ("num", 0) if cat.startswith("NUMERIC") else ("fig", b" ")

    def initial_image(self, it, st):
        """The bytes of one occurrence after INITIALIZE, or None when some
        stay as they are"""
        if "by" in st or st.get("tovalue"):
            return None
        if it.children:
            out = b""
            for ch in it.children:
                if ch.redefines is not None:
                    continue
                one = self.initial_image(ch, st)
                if one is None or len(out) + len(one) * (ch.occurs or 1) > 1 << 16:
                    return None
                out += one * (ch.occurs or 1)
            return out if len(out) == it.size else None
        v = self.initial_value(it, st)
        if v is None:
            return None
        if it.kind in ("bin", "num"):
            return b"\0" * it.size if it.kind == "bin" else encode_number(it, 0)
        if it.kind == "edited":
            return edit_number(it.edit, b"0", 0, False, it.blank_zero)
        if it.kind == "aedited":
            return None
        return b" " * it.size

    # --- ACCEPT
    def accept_outside(self, st):
        """ACCEPT from the environment and the command line"""
        dst, what = st["dst"][0], st["from"]
        if what == "ARGUMENT-NUMBER":
            at = self.slot()
            self.e("movq ARGS(%rip), %rax")
            self.e("movq (%rax), %rax")
            self.e("decq %rax")
            self.e("movq %%rax, %s" % at)
            t = self.temp(9)
            self.assign(t, Frac(Int("hid", str(at), None, 0, 1 << 30)))
            self.move(dst, ("ref", t))
            return
        self.helpers.add("args")
        if what == "ENVIRONMENT":
            x = self.alnum_src(st["name"], self.mkpool())
            if x[0] == "lit":
                m, ln = Mem(self.lit(x[1]), 0), ("imm", len(x[1]))
            else:
                m, ln = x[1], ("imm", x[2][1]) if x[2][0] == "c" else ("reg", x[2][1])
            self.parallel_moves([("rsi", ("lea", m)), ("rcx", ln)])
        self.e("call _cob_%s" % {"ENVIRONMENT": "getenv", "ARGUMENT-VALUE": "nextarg",
                                 "COMMAND-LINE": "command"}[what])
        at, size = self.slot(), self.slot()
        self.e("movq %%rsi, %s" % at)
        self.e("movq %%rcx, %s" % size)
        none, done = self.new("none"), self.new("done")

        def text(pool):
            a, b = pool.take(), pool.take()
            self.e("movq %s, %%%s" % (at, a))
            self.e("movq %s, %%%s" % (size, b))
            return Mem("", 0, a), ("r", b)
        if what != "COMMAND-LINE":
            self.e("testq %rcx, %rcx")
            self.e("js %s" % none)
        self.move(dst, ("ref", self.memref(text)))
        if what != "COMMAND-LINE":
            self.gen_stmts(st.get("good", []))
            self.e("jmp %s" % done)
            self.label(none)
            if what == "ENVIRONMENT":
                self.move(dst, ("fig", b" "))
            self.gen_stmts(st.get("end", []))
            self.label(done)

    def g_accept(self, st):
        dst = st["dst"][0]
        if st["from"] is None:
            self.flush_display()
            self.helpers.add("accept")
            self.e("call _cob_accept")
            slot = self.slot()
            self.e("movq %%rcx, %s" % slot)

            def line(pool):
                r = pool.take()
                self.e("movq %s, %%%s" % (slot, r))
                return Mem("ALINE", 0), ("r", r)
            self.move(dst, ("ref", self.memref(line)))
            return
        if st["from"] in OUTSIDE:
            self.accept_outside(st)
            return
        self.helpers.add("now")
        sec, hun = self.slot(), self.slot()
        self.e("leaq %s, %%rsi" % sec)
        self.e("xorl %edi, %edi")
        self.e("movl $228, %eax")
        self.e("syscall")
        s = ("int", Int("hid", str(sec), None, 0, 1 << 40), 1)
        ns = ("int", Int("hid", str(hun), None, 0, 10 ** 9), 1)

        def let(e):
            t = self.temp(17)
            self.assign(t, self.lower(e))
            return ("ref", t)

        def op(o, *xs):
            e = xs[0]
            for x in xs[1:]:
                e = ("bin", o, e, ("num", x) if isinstance(x, int) else x)
            return e

        def div(a, n):
            return let(op("/", a, n))
        day = div(s, 86400)
        what = st["from"]
        if what == "TIME":
            left = let(op("-", s, op("*", day, 86400)))
            h, m = div(left, 3600), div(left, 60)
            val = op("+", op("*", h, 1000000), op("*", op("-", m, op("*", h, 60)), 10000),
                     op("*", op("-", left, op("*", m, 60)), 100), div(ns, 10000000))
            n = 8
        elif what == "DAY-OF-WEEK":
            w = op("+", day, 3)
            val = op("+", op("-", w, op("*", div(w, 7), 7)), 1)
            n = 1
        else:
            z = let(op("+", day, 719468))
            era = div(z, 146097)
            doe = let(op("-", z, op("*", era, 146097)))
            yoe = div(op("-", op("+", op("-", doe, div(doe, 1460)), div(doe, 36524)),
                         div(doe, 146096)), 365)
            doy = let(op("-", doe, op("-", op("+", op("*", yoe, 365), div(yoe, 4)), div(yoe, 100))))
            mp = div(op("+", op("*", doy, 5), 2), 153)
            late = div(mp, 10)
            y = let(op("+", yoe, op("*", era, 400), late))
            if what in ("DATE", "YYYYMMDD"):
                d = op("+", op("-", doy, div(op("+", op("*", mp, 153), 2), 5)), 1)
                mon = op("-", op("+", mp, 3), op("*", late, 12))
                val = op("+", op("*", y, 10000), op("*", mon, 100), d)
                n = 8
            else:
                p = let(op("-", y, 1))
                jan1 = op("-", op("+", op("-", op("+", op("*", p, 365), div(p, 4)), div(p, 100)),
                                  div(p, 400)), 719162)
                val = op("+", op("*", y, 1000), op("-", day, jan1), 1)
                n = 7
            if len(what) < 5:
                n -= 2
        t = self.temp(n)
        self.assign(t, self.lower(val))
        t["item"].signed = False
        self.move(dst, ("ref", t))


def runs(sym):
    """'ZZ9' -> [('Z', 2), ('9', 1)]"""
    out = []
    for c in sym:
        if out and out[-1][0] == c:
            out[-1] = (c, out[-1][1] + 1)
        else:
            out.append((c, 1))
    return out


# The run-time routines, as assembly. Each keeps rbx, rbp and r12 to r15.
OUTSIDE = ("ENVIRONMENT", "ARGUMENT-VALUE", "ARGUMENT-NUMBER", "COMMAND-LINE")

HELPERS = {
    # rax = yyyymmdd <-> the day it is, with 1601-01-01 as day 1. What is no date or day gives 0.
    # Years begin in March on the way, so that a leap day is the last of its year.
    "dates": """
_cob_days:
	cmpq $16010101, %rax
	jb 9f
	cmpq $99991231, %rax
	ja 9f
	pushq %rax
	xorl %edx, %edx
	movl $100, %ecx
	divl %ecx
	movl %edx, %r10d
	xorl %edx, %edx
	movl $100, %ecx
	divl %ecx
	movl %eax, %r9d
	leal -3(%rdx), %r8d
	cmpl $3, %edx
	jae 1f
	leal 9(%rdx), %r8d
	decl %r9d
1:	imull $153, %r8d, %eax
	addl $2, %eax
	xorl %edx, %edx
	movl $5, %ecx
	divl %ecx
	leal -584694(%rax,%r10), %esi
	imull $365, %r9d, %eax
	addl %eax, %esi
	movl %r9d, %eax
	shrl $2, %eax
	addl %eax, %esi
	movl %r9d, %eax
	xorl %edx, %edx
	movl $100, %ecx
	divl %ecx
	subl %eax, %esi
	shrl $2, %eax
	addl %esi, %eax
	pushq %rax
	call _cob_date
	popq %rcx
	popq %rdx
	cmpq %rax, %rdx
	movl %ecx, %eax
	je 8f
9:	xorl %eax, %eax
8:	ret
_cob_date:
	leaq -1(%rax), %rdx
	cmpq $3067671, %rdx
	jae 9b
	addl $584693, %eax
	xorl %edx, %edx
	movl $146097, %ecx
	divl %ecx
	movl %eax, %r8d
	movl %edx, %esi
	movl %edx, %edi
	movl %esi, %eax
	xorl %edx, %edx
	movl $1460, %ecx
	divl %ecx
	subl %eax, %edi
	movl %esi, %eax
	xorl %edx, %edx
	movl $36524, %ecx
	divl %ecx
	addl %eax, %edi
	movl %esi, %eax
	xorl %edx, %edx
	movl $146096, %ecx
	divl %ecx
	subl %eax, %edi
	movl %edi, %eax
	xorl %edx, %edx
	movl $365, %ecx
	divl %ecx
	movl %eax, %r9d
	imull $365, %r9d, %ecx
	subl %ecx, %esi
	movl %r9d, %ecx
	shrl $2, %ecx
	subl %ecx, %esi
	movl %r9d, %eax
	xorl %edx, %edx
	movl $100, %ecx
	divl %ecx
	addl %eax, %esi
	imull $400, %r8d
	addl %r8d, %r9d
	leal 2(%rsi,%rsi,4), %eax
	xorl %edx, %edx
	movl $153, %ecx
	divl %ecx
	movl %eax, %edi
	imull $153, %edi, %eax
	addl $2, %eax
	xorl %edx, %edx
	movl $5, %ecx
	divl %ecx
	subl %eax, %esi
	addl $3, %edi
	cmpl $12, %edi
	jbe 1f
	subl $12, %edi
	incl %r9d
1:	imull $10000, %r9d, %eax
	imull $100, %edi, %edi
	addl %edi, %eax
	leal 1(%rax,%rsi), %eax
	ret
""",
    # MOVE ALL: rcx bytes at rdi, from the rdx bytes at rsi again and again
    "repeat": """
_cob_repeat:
	xorl %r8d, %r8d
1:	testq %rcx, %rcx
	jle 2f
	movb (%rsi,%r8), %al
	movb %al, (%rdi)
	incq %rdi
	decq %rcx
	incq %r8
	cmpq %rdx, %r8
	jb 1b
	xorl %r8d, %r8d
	jmp 1b
2:	ret
""",
    # ARGS has the address of argc, argv and, after a zero, the environment
    "args": """
_cob_getenv:
	testq %rcx, %rcx
	jle 5f
	cmpb $32, -1(%rsi,%rcx)
	jne 1f
	decq %rcx
	jmp _cob_getenv
1:	movq ARGS(%rip), %r8
	movq (%r8), %rax
	leaq 16(%r8,%rax,8), %r8
2:	movq (%r8), %rdi
	addq $8, %r8
	testq %rdi, %rdi
	je 5f
	xorl %edx, %edx
3:	movb (%rsi,%rdx), %al
	cmpb %al, (%rdi,%rdx)
	jne 2b
	incq %rdx
	cmpq %rcx, %rdx
	jb 3b
	cmpb $61, (%rdi,%rdx)
	jne 2b
	leaq 1(%rdi,%rdx), %rsi
_cob_strlen:
	xorl %ecx, %ecx
4:	cmpb $0, (%rsi,%rcx)
	je 6f
	incq %rcx
	jmp 4b
5:	movq $-1, %rcx
6:	ret
_cob_nextarg:
	movq ARGS(%rip), %r8
	movq ARGK(%rip), %rax
	incq %rax
	cmpq (%r8), %rax
	jae 5b
	movq %rax, ARGK(%rip)
	movq 8(%r8,%rax,8), %rsi
	jmp _cob_strlen
_cob_command:
	movq ARGS(%rip), %r8
	leaq ALINE(%rip), %rdi
	xorl %ecx, %ecx
	movl $1, %edx
1:	cmpq (%r8), %rdx
	jae 4f
	cmpl $1, %edx
	je 2f
	movb $32, (%rdi,%rcx)
	incq %rcx
2:	movq 8(%r8,%rdx,8), %rsi
3:	cmpq $8000, %rcx
	jae 4f
	movb (%rsi), %al
	incq %rsi
	testb %al, %al
	je 5f
	movb %al, (%rdi,%rcx)
	incq %rcx
	jmp 3b
5:	incq %rdx
	jmp 1b
4:	movq %rdi, %rsi
	ret
""",
    # rcx bytes at rsi, without the spaces at an end
    "trim": """
_cob_trim_right:
	testq %rcx, %rcx
	jle 1f
	cmpb $32, -1(%rsi,%rcx)
	jne 1f
	decq %rcx
	jmp _cob_trim_right
_cob_trim_left:
	testq %rcx, %rcx
	jle 1f
	cmpb $32, (%rsi)
	jne 1f
	incq %rsi
	decq %rcx
	jmp _cob_trim_left
1:	ret
""",
    # FUNCTION NUMVAL: rcx bytes at rsi -> rdx:rax, 10^r8 times the number. What is no part of a
    # number is passed over, as GnuCOBOL does.
    "numval": """
_cob_numval:
	pushq %rbx
	xorl %eax, %eax
	xorl %edx, %edx
	xorl %r9d, %r9d
	xorl %r10d, %r10d
	movl $10, %r11d
1:	testq %rcx, %rcx
	jle 6f
	movzbl (%rsi), %ebx
	incq %rsi
	decq %rcx
	cmpl $46, %ebx
	jne 2f
	movl $1, %r9d
	jmp 1b
2:	cmpl $45, %ebx
	je 3f
	movl %ebx, %edi
	orl $32, %edi
	cmpl $99, %edi
	je 30f
	cmpl $100, %edi
	jne 4f
	cmpq $0, %rcx
	je 1b
	movzbl (%rsi), %edi
	orl $32, %edi
	cmpl $98, %edi
	jne 1b
	jmp 3f
30:	cmpq $0, %rcx
	je 1b
	movzbl (%rsi), %edi
	orl $32, %edi
	cmpl $114, %edi
	jne 1b
3:	movl $1, %r10d
	jmp 1b
4:	subl $48, %ebx
	cmpl $9, %ebx
	ja 1b
	testl %r9d, %r9d
	je 5f
	testq %r8, %r8
	je 1b
	decq %r8
5:	call 9f
	addq %rbx, %rax
	adcq $0, %rdx
	jmp 1b
6:	testq %r8, %r8
	je 7f
	decq %r8
	call 9f
	jmp 6b
7:	testl %r10d, %r10d
	je 8f
	negq %rax
	adcq $0, %rdx
	negq %rdx
8:	popq %rbx
	ret
9:	imulq $10, %rdx, %rdi
	mulq %r11
	addq %rdi, %rdx
	ret
""",
    "nocall": """
_cob_nocall:
	movl $2, %edi
	leaq NOCALL(%rip), %rsi
	movl $43, %edx
	movl $1, %eax
	syscall
	movl $1, %edi
	jmp _cob_leave
	.section .rodata
NOCALL:	.ascii "cobasm: error: CALL of an unknown program \\n"
	.text
""",
    # rax bytes at rsi to the ecx bytes at rdi, against the right edge
    "just": """
_cob_just:
	subq %rax, %rcx
	jbe 1f
	movq %rax, %rdx
	movb $32, %al
	rep stosb
	movq %rdx, %rcx
	rep movsb
	ret
1:	subq %rcx, %rsi
	addq %rax, %rcx
	rep movsb
	ret
""",
    # rdx:rax / r9:r8, signed: quotient in rdx:rax, remainder in r9:r8
    "div128": """
_cob_div128:
	movq %rdx, %r10
	movq %rdx, %r11
	xorq %r9, %r11
	testq %rdx, %rdx
	jns 1f
	negq %rax
	adcq $0, %rdx
	negq %rdx
1:	testq %r9, %r9
	jns 2f
	negq %r8
	adcq $0, %r9
	negq %r9
2:	testq %r9, %r9
	jne 5f
	movq %rax, %rsi
	movq %rdx, %rax
	xorl %edx, %edx
	testq %rax, %rax
	je 3f
	divq %r8
3:	movq %rax, %rcx
	movq %rsi, %rax
	divq %r8
	movq %rdx, %r8
	xorl %r9d, %r9d
	movq %rcx, %rdx
	jmp 8f
5:	movq %rax, %rsi
	movq %rdx, %rdi
	bsrq %r9, %rcx
	xorq $63, %rcx
	pushq %rbx
	movq %r9, %rbx
	shldq %cl, %r8, %rbx
	shrdq $1, %rdx, %rax
	shrq $1, %rdx
	divq %rbx
	xorq $63, %rcx
	shrq %cl, %rax
	subq $1, %rax
	adcq $0, %rax
	movq %rax, %rbx
	mulq %r8
	movq %r9, %rcx
	imulq %rbx, %rcx
	addq %rcx, %rdx
	subq %rax, %rsi
	sbbq %rdx, %rdi
	movq %rsi, %rax
	movq %rdi, %rdx
	subq %r8, %rax
	sbbq %r9, %rdx
	jb 6f
	incq %rbx
	movq %rax, %rsi
	movq %rdx, %rdi
6:	movq %rsi, %r8
	movq %rdi, %r9
	movq %rbx, %rax
	xorl %edx, %edx
	popq %rbx
8:	testq %r10, %r10
	jns 9f
	negq %r8
	adcq $0, %r9
	negq %r9
9:	testq %r11, %r11
	jns 10f
	negq %rax
	adcq $0, %rdx
	negq %rdx
10:	ret
""",
    # rdx is 0 when rdx:rax * 10^38 / r9:r8 is a whole number
    "ends": """
_cob_ends:
	testq %r9, %r9
	jns 1f
	negq %r8
	xorl %r9d, %r9d
1:	pushq %r8
	call _cob_div128
	popq %rcx
	testq %r9, %r9
	jns 2f
	negq %r8
2:	movabsq $-8446744073709551616, %rdi
	movq %r8, %rax
	mulq %rdi
	divq %rcx
	movq %rdx, %rax
	mulq %rdi
	divq %rcx
	ret
""",
    # rax digits at rdx -> rax; keeps the other registers but rdx
    "getdisp": """
_cob_getdisp:
	pushq %rcx
	pushq %r8
	pushq %r9
	movl %eax, %ecx
	xorl %eax, %eax
1:	cmpl $8, %ecx
	jb 3f
	movq (%rdx), %r8
	movabsq $0x0f0f0f0f0f0f0f0f, %r9
	andq %r9, %r8
	leaq (%r8,%r8,4), %r9
	addq %r9, %r9
	shrq $8, %r8
	addq %r9, %r8
	movabsq $0x00ff00ff00ff00ff, %r9
	andq %r9, %r8
	imulq $100, %r8, %r9
	shrq $16, %r8
	addq %r9, %r8
	movabsq $0x0000ffff0000ffff, %r9
	andq %r9, %r8
	imulq $10000, %r8, %r9
	shrq $32, %r8
	addq %r9, %r8
	movl %r8d, %r8d
	imulq $100000000, %rax, %rax
	addq %r8, %rax
	addq $8, %rdx
	subl $8, %ecx
	jmp 1b
2:	movzbl (%rdx), %r8d
	andl $15, %r8d
	leaq (%rax,%rax,4), %rax
	leaq (%r8,%rax,2), %rax
	incq %rdx
	decl %ecx
3:	testl %ecx, %ecx
	jne 2b
	popq %r9
	popq %r8
	popq %rcx
	ret
""",
    # rax as text at rdx, 8(%rsp) digits; keeps the other registers but rax, rdx
    "putdisp": """
_cob_putdisp:
	pushq %rcx
	pushq %rsi
	pushq %rdi
	pushq %r8
	movq 40(%rsp), %rcx
	movq %rdx, %rdi
	movabsq $0x28F5C28F5C28F5C3, %r8
	jmp 2f
1:	movq %rax, %rsi
	shrq $2, %rax
	mulq %r8
	shrq $2, %rdx
	imulq $100, %rdx, %rax
	subq %rax, %rsi
	movzwl DIG2(%rsi,%rsi), %eax
	movw %ax, (%rdi,%rcx)
	movq %rdx, %rax
2:	subq $2, %rcx
	jae 1b
	addq $2, %rcx
	je 3f
	xorl %edx, %edx
	movl $10, %esi
	divq %rsi
	addb $48, %dl
	movb %dl, (%rdi)
3:	popq %r8
	popq %rdi
	popq %rsi
	popq %rcx
	ret
""",
    "getpacked": """
_cob_getpacked:
	pushq %rcx
	pushq %r8
	pushq %r9
	movl %eax, %ecx
	xorl %eax, %eax
	jmp 2f
1:	movzbl (%rdx), %r8d
	incq %rdx
	movl %r8d, %r9d
	shrl $4, %r9d
	leal (%r9,%r9,2), %r9d
	addl %r9d, %r9d
	subl %r9d, %r8d
	imulq $100, %rax, %rax
	addq %r8, %rax
2:	decl %ecx
	jne 1b
	movzbl (%rdx), %r8d
	shrl $4, %r8d
	leaq (%rax,%rax,4), %rax
	leaq (%r8,%rax,2), %rax
	popq %r9
	popq %r8
	popq %rcx
	ret
""",
    # rax as packed digits at rdx, 8(%rsp) bytes, the sign's half byte 0
    "putpacked": """
_cob_putpacked:
	pushq %rcx
	pushq %rsi
	pushq %rdi
	pushq %r8
	movq 40(%rsp), %rcx
	movq %rdx, %rdi
	decq %rcx
	movl $10, %r8d
	xorl %edx, %edx
	divq %r8
	shlb $4, %dl
	movb %dl, (%rdi,%rcx)
	movabsq $0x28F5C28F5C28F5C3, %r8
	jmp 2f
1:	movq %rax, %rsi
	shrq $2, %rax
	mulq %r8
	shrq $2, %rdx
	imulq $100, %rdx, %rax
	subq %rax, %rsi
	imull $103, %esi, %eax
	shrl $10, %eax
	leal (%rax,%rax,2), %eax
	leal (%rsi,%rax,2), %esi
	movb %sil, (%rdi,%rcx)
	movq %rdx, %rax
2:	decq %rcx
	jns 1b
	popq %r8
	popq %rdi
	popq %rsi
	popq %rcx
	ret
""",
    # the number in the text at rsi (rcx bytes), rdx digits before the point and
    # r8 after it; bit 1 of r11: look at all of the text for what is no number
    "textnum": """
_cob_textnum:
	leaq (%rsi,%rcx), %r9
1:	cmpq %r9, %rsi
	jae 20f
	movzbl (%rsi), %eax
	cmpl $32, %eax
	je 2f
	leal -9(%rax), %ecx
	cmpl $5, %ecx
	jae 3f
2:	incq %rsi
	jmp 1b
3:	cmpl $43, %eax
	je 4f
	cmpl $45, %eax
	jne 5f
	orl $1, %r11d
4:	incq %rsi
5:	movq %rsi, %rdi
	xorl %r10d, %r10d
6:	cmpq %r9, %rdi
	jae 7f
	movzbl (%rdi), %eax
	incq %rdi
	cmpl $46, %eax
	je 7f
	subl $48, %eax
	cmpl $10, %eax
	adcq $0, %r10
	jmp 6b
7:	cmpq %rdx, %r10
	jle 9f
8:	movzbl (%rsi), %eax
	incq %rsi
	subl $48, %eax
	cmpl $10, %eax
	jae 8b
	decq %r10
	jmp 7b
9:	addq %r8, %r10
	xorl %eax, %eax
	xorl %ecx, %ecx
	xorl %edi, %edi
10:	cmpq %r9, %rsi
	jae 15f
	cmpq %r10, %rcx
	jb 11f
	testl $2, %r11d
	je 15f
11:	movzbl (%rsi), %edx
	incq %rsi
	leal -48(%rdx), %r8d
	cmpl $10, %r8d
	jae 12f
	cmpq %r10, %rcx
	jae 10b
	leaq (%rax,%rax,4), %rax
	leaq (%r8,%rax,2), %rax
	incq %rcx
	jmp 10b
12:	cmpl $46, %edx
	jne 13f
	testl %edi, %edi
	jne 20f
	incl %edi
	jmp 10b
13:	cmpl $44, %edx
	je 10b
	cmpl $32, %edx
	je 10b
	subl $9, %edx
	cmpl $5, %edx
	jb 10b
20:	xorl %eax, %eax
	ret
14:	leaq (%rax,%rax,4), %rax
	addq %rax, %rax
	incq %rcx
15:	cmpq %r10, %rcx
	jb 14b
	testl $1, %r11d
	je 16f
	negq %rax
16:	ret
""",
    # the digits of an edited item at rsi, rcx bytes, with its sign
    "deedit": """
_cob_deedit:
	xorl %eax, %eax
	xorl %edi, %edi
1:	movzbl (%rsi), %edx
	incq %rsi
	leal -48(%rdx), %r8d
	cmpl $10, %r8d
	jae 2f
	leaq (%rax,%rax,4), %rax
	leaq (%r8,%rax,2), %rax
	jmp 4f
2:	cmpl $45, %edx
	je 3f
	cmpl $67, %edx
	je 3f
	cmpl $68, %edx
	jne 4f
3:	movl $1, %edi
4:	decl %ecx
	jne 1b
	testl %edi, %edi
	je 5f
	negq %rax
5:	ret
""",
    # rdi target, rsi digits, rcx how many, r8 size, r9 the rows
    "edit": """
_cob_edit:
	xorl %eax, %eax
1:	cmpb $48, (%rsi,%rax)
	jne 2f
	incl %eax
	cmpl %ecx, %eax
	jb 1b
2:	imull %r8d, %eax
	addq %rax, %r9
	xorl %ecx, %ecx
3:	movzbl (%r9,%rcx), %eax
	testb %al, %al
	jns 4f
	movb -128(%rsi,%rax), %al
4:	movb %al, (%rdi,%rcx)
	incl %ecx
	cmpl %r8d, %ecx
	jb 3b
	ret
""",
    # rcx bytes from rsi to rdi, forwards; uses rax and r8 too
    "copy": """
_cob_copy:
	cmpq $16, %rcx
	ja 7f
	cmpq $8, %rcx
	jb 4f
	movq (%rsi), %rax
	movq -8(%rsi,%rcx), %r8
	movq %rax, (%rdi)
	movq %r8, -8(%rdi,%rcx)
	ret
4:	cmpq $4, %rcx
	jb 5f
	movl (%rsi), %eax
	movl -4(%rsi,%rcx), %r8d
	movl %eax, (%rdi)
	movl %r8d, -4(%rdi,%rcx)
	ret
5:	testq %rcx, %rcx
	jle 8f
	movzbl (%rsi), %eax
	movb %al, (%rdi)
	cmpq $2, %rcx
	jb 8f
	movzwl -2(%rsi,%rcx), %eax
	movw %ax, -2(%rdi,%rcx)
	ret
7:	cmpq $64, %rcx
	ja 9f
	movdqu -16(%rsi,%rcx), %xmm1
	leaq -16(%rdi,%rcx), %r8
6:	movdqu (%rsi), %xmm0
	movups %xmm0, (%rdi)
	addq $16, %rsi
	addq $16, %rdi
	subq $16, %rcx
	cmpq $16, %rcx
	ja 6b
	movups %xmm1, (%r8)
8:	ret
9:	rep movsb
	ret
""",
    # STRING: append rcx bytes at rsi
    "string": """
_cob_sapp:
	cmpq $0, SOVR(%rip)
	jne 2f
	movq SDST(%rip), %rdi
	movq SEND(%rip), %rdx
	subq %rdi, %rdx
	cmpq %rdx, %rcx
	jbe 1f
	movq %rdx, %rcx
	movq $1, SOVR(%rip)
1:	leaq (%rdi,%rcx), %rax
	movq %rax, SDST(%rip)
	cmpq $0, SOVR(%rip)
	je _cob_copy
	movq %rax, SEND(%rip)
	jmp _cob_copy
2:	ret
""",
    # look for r9 bytes at r8 in rcx bytes at rsi: rcx is what comes before
    # (all of it when they are not there), rax the same or -1
    "find": """
_cob_find:
	pushq %rbx
	movq %rcx, %rdx
	subq %r9, %rdx
	xorl %eax, %eax
	movzbl (%r8), %ebx
1:	cmpq %rdx, %rax
	jg 4f
	cmpb %bl, (%rsi,%rax)
	je 2f
	incq %rax
	jmp 1b
2:	leaq (%rsi,%rax), %r10
	movq %r9, %rdi
3:	decq %rdi
	js 5f
	movb (%r8,%rdi), %r11b
	cmpb (%r10,%rdi), %r11b
	je 3b
	incq %rax
	jmp 1b
4:	movq $-1, %rax
	popq %rbx
	ret
5:	movq %rax, %rcx
	popq %rbx
	ret
""",
    # rsi to rdi is the text, r8 a table of r9 delimiters (address, length, ALL):
    # rax what comes before one, rdx which one or -1, rcx how far to go on
    "unstring": """
_cob_unstr:
	movq %rsi, %r10
	cmpq $1, %r9
	jne 1f
	cmpq $1, 8(%r8)
	jne 1f
	movq (%r8), %rax
	movb (%rax), %al
0:	cmpq %rdi, %r10
	jae 8f
	cmpb %al, (%r10)
	je 1f
	incq %r10
	jmp 0b
1:	cmpq %rdi, %r10
	jae 8f
	xorl %edx, %edx
	movq %r8, %r11
2:	movq 8(%r11), %rcx
	leaq (%r10,%rcx), %rax
	cmpq %rdi, %rax
	ja 4f
	pushq %rsi
	movq (%r11), %rsi
3:	decq %rcx
	js 5f
	movb (%rsi,%rcx), %al
	cmpb (%r10,%rcx), %al
	je 3b
	popq %rsi
4:	addq $24, %r11
	incq %rdx
	cmpq %r9, %rdx
	jb 2b
	incq %r10
	jmp 1b
5:	popq %rsi
	movq %r10, %rax
	subq %rsi, %rax
	pushq %rax
	movq 8(%r11), %rcx
	addq %rcx, %r10
	cmpq $0, 16(%r11)
	je 7f
	movq (%r11), %r8
61:	leaq (%r10,%rcx), %rax
	cmpq %rdi, %rax
	ja 7f
	movq %rcx, %r9
62:	decq %r9
	js 63f
	movb (%r8,%r9), %al
	cmpb (%r10,%r9), %al
	je 62b
	jmp 7f
63:	addq %rcx, %r10
	jmp 61b
7:	movq %r10, %rcx
	subq %rsi, %rcx
	popq %rax
	ret
8:	movq %rdi, %rax
	subq %rsi, %rax
	movq %rax, %rcx
	movq $-1, %rdx
	ret
""",
    # one clause of INSPECT over rcx bytes at rsi: r8, r9 the pattern, r10 what
    # replaces it or 0, edx the kind (ALL LEADING FIRST TRAILING CHARACTERS),
    # r11 from the text to its marks or 0, rdi from the text to what is changed
    "inspect": """
_cob_insp:
	pushq %rbx
	pushq %rbp
	pushq %r12
	pushq %r13
	xorl %eax, %eax
	cmpl $4, %edx
	jne 1f
	movl $1, %r9d
1:	movq %rcx, %rbx
	subq %r9, %rbx
	xorl %ebp, %ebp
	cmpl $3, %edx
	jne 2f
	movq %rbx, %rbp
2:	cmpq %rbx, %rbp
	jg 9f
	testq %rbp, %rbp
	js 9f
	leaq (%rsi,%rbp), %r12
	cmpl $4, %edx
	je 4f
	movq %r9, %rcx
3:	decq %rcx
	js 4f
	movb (%r8,%rcx), %r13b
	cmpb (%r12,%rcx), %r13b
	je 3b
	testl $1, %edx
	jne 9f
	incq %rbp
	jmp 2b
4:	testq %r11, %r11
	je 7f
	leaq (%r12,%r11), %r13
	movq %r9, %rcx
5:	decq %rcx
	js 6f
	cmpb $0, (%r13,%rcx)
	je 5b
	cmpl $3, %edx
	je 51f
	incq %rbp
	jmp 2b
51:	decq %rbp
	jmp 2b
6:	movq %r9, %rcx
61:	movb $1, -1(%r13,%rcx)
	decq %rcx
	jne 61b
7:	incq %rax
	testq %r10, %r10
	je 8f
	addq %rdi, %r12
	movq %r9, %rcx
71:	movb -1(%r10,%rcx), %r13b
	movb %r13b, -1(%r12,%rcx)
	decq %rcx
	jne 71b
8:	cmpl $2, %edx
	je 9f
	cmpl $3, %edx
	je 81f
	addq %r9, %rbp
	jmp 2b
81:	subq %r9, %rbp
	jmp 2b
9:	popq %r13
	popq %r12
	popq %rbp
	popq %rbx
	ret
""",
    # in rcx bytes at rsi, turn the byte in edx (four times) into eax's
    "replace1": """
_cob_replace1:
	movd %edx, %xmm1
	pshufd $0, %xmm1, %xmm1
	movd %eax, %xmm2
	pshufd $0, %xmm2, %xmm2
	pxor %xmm1, %xmm2
	jmp 2f
1:	movdqu (%rsi), %xmm0
	movdqa %xmm0, %xmm3
	pcmpeqb %xmm1, %xmm3
	pand %xmm2, %xmm3
	pxor %xmm3, %xmm0
	movdqu %xmm0, (%rsi)
	addq $16, %rsi
2:	subq $16, %rcx
	jae 1b
	addq $16, %rcx
	je 5f
3:	cmpb %dl, (%rsi)
	jne 4f
	movb %al, (%rsi)
4:	incq %rsi
	decq %rcx
	jne 3b
5:	ret
""",
    # how often the byte in edx (four times) is in rcx bytes at rsi
    "count1": """
_cob_count1:
	movd %edx, %xmm1
	pshufd $0, %xmm1, %xmm1
	xorl %eax, %eax
	pxor %xmm4, %xmm4
	jmp 2f
1:	movdqu (%rsi), %xmm0
	pcmpeqb %xmm1, %xmm0
	pxor %xmm3, %xmm3
	psubb %xmm0, %xmm3
	psadbw %xmm4, %xmm3
	movd %xmm3, %r8d
	addq %r8, %rax
	psrldq $8, %xmm3
	movd %xmm3, %r8d
	addq %r8, %rax
	addq $16, %rsi
2:	subq $16, %rcx
	jae 1b
	addq $16, %rcx
	je 5f
3:	cmpb %dl, (%rsi)
	jne 4f
	incq %rax
4:	incq %rsi
	decq %rcx
	jne 3b
5:	ret
""",
    # equal when the table at rdi has a 1 for each of the rcx bytes at rsi
    "class": """
_cob_class:
	testq %rcx, %rcx
	jle 2f
1:	movzbl (%rsi), %eax
	cmpb $1, (%rdi,%rax)
	jne 3f
	incq %rsi
	decq %rcx
	jne 1b
2:	xorl %eax, %eax
3:	ret
""",
    "translate": """
_cob_translate:
	testq %rcx, %rcx
	jle 2f
1:	movzbl -1(%rsi,%rcx), %eax
	movb (%rdx,%rax), %al
	movb %al, -1(%rdi,%rcx)
	decq %rcx
	jne 1b
2:	ret
""",
    "reverse": """
_cob_reverse:
	testq %rcx, %rcx
	jle 2f
1:	movb -1(%rsi,%rcx), %al
	movb %al, (%rdi)
	incq %rdi
	decq %rcx
	jne 1b
2:	ret
""",
    # copy the edx bytes at rsi over the rcx bytes at rdi, again and again
    "repeat": """
_cob_repeat:
	movq %rdx, %r8
	movq %rsi, %r9
1:	cmpq %rcx, %r8
	jbe 2f
	movq %rcx, %r8
2:	movq %rcx, %r10
	movq %r8, %rcx
	movq %r9, %rsi
	rep movsb
	movq %r10, %rcx
	subq %r8, %rcx
	addq %r8, %r8
	testq %rcx, %rcx
	jne 1b
	ret
""",
    # a line of standard input: ALINE has it, rcx is its length
    "accept": """
_cob_accept:
	pushq %rbx
	xorl %ebx, %ebx
1:	movq IPOS(%rip), %rax
	cmpq IEND(%rip), %rax
	jb 2f
	xorl %edi, %edi
	leaq IBUF(%rip), %rsi
	movl $4096, %edx
	xorl %eax, %eax
	syscall
	testq %rax, %rax
	jle 4f
	movq %rax, IEND(%rip)
	xorl %eax, %eax
2:	movb IBUF(%rax), %dl
	incq %rax
	movq %rax, IPOS(%rip)
	cmpb $10, %dl
	je 4f
	cmpq $8192, %rbx
	jae 1b
	movb %dl, ALINE(%rbx)
	incq %rbx
	jmp 1b
4:	movq %rbx, %rcx
	popq %rbx
	ret
""",
    # DISPLAY of rax: rcx digits, r8 of them after the point, edx 1 for a sign
    # before them, 2 after
    "dfix": """
_cob_dfix:
	subq $56, %rsp
	leaq 48(%rsp), %rdi
	movb $43, %r10b
	testq %rax, %rax
	jns 1f
	movb $45, %r10b
	negq %rax
1:	cmpl $2, %edx
	jne 2f
	decq %rdi
	movb %r10b, (%rdi)
2:	movl %edx, %r11d
	movabsq $0xCCCCCCCCCCCCCCCD, %r9
3:	movq %rax, %rsi
	mulq %r9
	shrq $3, %rdx
	leaq (%rdx,%rdx,4), %rax
	addq %rax, %rax
	subq %rax, %rsi
	movq %rdx, %rax
	addb $48, %sil
	decq %rdi
	movb %sil, (%rdi)
	decq %r8
	jne 4f
	decq %rdi
	movb $46, (%rdi)
4:	decq %rcx
	jne 3b
	cmpl $1, %r11d
	jne 5f
	decq %rdi
	movb %r10b, (%rdi)
5:	movq %rdi, %rsi
	leaq 48(%rsp), %rcx
	subq %rdi, %rcx
	call _cob_dput
	addq $56, %rsp
	ret
""",
}


FILE_HELPERS = r'''
# A file's block: 0 its descriptor + 1, 8 mode (1 input, 2 output, 3 i-o, 4 extend), 16 position
# and 24 end in the buffer, 32 at the end, 40 a record was read, 48 bytes read so far, 56 record number,
# 64 the last line has no line feed yet, 72 START was here, 80 scratch, 128 the buffer
	.set FBUF, 65536
# rdi block, rsi rdx name, ecx mode, r8d 1 optional 2 relative -> eax status
_cob_fopen:
	movl $41, %eax
	cmpq $0, (%rdi)
	jne 9f
	leaq FNAME(%rip), %r9
	cmpq $4095, %rdx
	jbe 1f
	movl $4095, %edx
1:	xorl %eax, %eax
	xorl %r10d, %r10d
2:	cmpq %rdx, %r10
	jae 3f
	movb (%rsi,%r10), %r11b
	testb %r11b, %r11b
	je 3f
	movb %r11b, (%r9,%r10)
	incq %r10
	cmpb $32, %r11b
	je 2b
	movq %r10, %rax
	jmp 2b
3:	movb $0, (%r9,%rax)
	testq %rax, %rax
	movl $31, %eax
	je 9f
	xorl %esi, %esi
	cmpl $1, %ecx
	je 5f
	movl $2, %esi
	cmpl $3, %ecx
	je 5f
	cmpl $4, %ecx
	je 4f
	movl $0x241, %esi
	testb $2, %r8b
	je 5f
	movl $0x242, %esi
	jmp 5f
4:	testb $2, %r8b
	jne 5f
	movl $0x401, %esi
5:	xorl %r10d, %r10d
6:	pushq %rdi
	pushq %rcx
	movq %r9, %rdi
	movl $438, %edx
	movl $2, %eax
	syscall
	popq %rcx
	popq %rdi
	testq %rax, %rax
	js 7f
	incq %rax
	movq %rax, (%rdi)
	movq %rcx, 8(%rdi)
	xorl %eax, %eax
	movq %rax, 16(%rdi)
	movq %rax, 24(%rdi)
	movq %rax, 32(%rdi)
	movq %rax, 40(%rdi)
	movq %rax, 48(%rdi)
	movq %rax, 56(%rdi)
	movq %rax, 64(%rdi)
	movq %rax, 72(%rdi)
	movl %r10d, %eax
	ret
7:	cmpq $-2, %rax
	jne 8f
	movl $35, %eax
	testb $1, %r8b
	je 9f
	testl %r10d, %r10d
	jne 9f
	movl $5, %r10d
	orl $0x40, %esi
	cmpl $1, %ecx
	jne 6b
	xorl %esi, %esi
	leaq FNULL(%rip), %r9
	jmp 6b
8:	movl $37, %edx
	cmpq $-13, %rax
	je 10f
	cmpq $-21, %rax
	je 10f
	cmpq $-30, %rax
	je 10f
	movl $30, %edx
10:	movl %edx, %eax
9:	ret

# rdi block: the next piece of the file; rax its length, 0 at the end. Keeps the rest.
_cob_ffill:
	pushq %rdi
	pushq %rsi
	pushq %rdx
	pushq %rcx
	movq (%rdi), %rax
	leaq 128(%rdi), %rsi
	leaq -1(%rax), %rdi
	movl $FBUF, %edx
	xorl %eax, %eax
	syscall
	popq %rcx
	popq %rdx
	popq %rsi
	popq %rdi
	testq %rax, %rax
	jns 1f
	xorl %eax, %eax
1:	movq $0, 16(%rdi)
	movq %rax, 24(%rdi)
	testq %rax, %rax
	ret

# rdi block, rsi record, rdx size: the next line
_cob_freadl:
	movl $47, %eax
	cmpq $0, (%rdi)
	je 99f
	testb $1, 8(%rdi)
	je 99f
	movl $46, %eax
	cmpq $0, 32(%rdi)
	jne 99f
	pushq %rbx
	pushq %rbp
	xorl %ebp, %ebp
	xorl %ebx, %ebx
	movdqa FCTL(%rip), %xmm7
	movq 16(%rdi), %rcx
1:	leaq 16(%rcx), %rax
	cmpq 24(%rdi), %rax
	ja 2f
	leaq 16(%rbp), %rax
	cmpq %rdx, %rax
	jae 2f
	movdqu 128(%rdi,%rcx), %xmm0
	movdqa %xmm0, %xmm1
	pminub %xmm7, %xmm1
	pcmpeqb %xmm0, %xmm1
	movdqu %xmm0, (%rsi,%rbp)
	pmovmskb %xmm1, %eax
	testl %eax, %eax
	jne 11f
	addq $16, %rcx
	addq $16, %rbp
	jmp 1b
11:	bsfl %eax, %eax
	addq %rax, %rcx
	addq %rax, %rbp
2:	cmpq 24(%rdi), %rcx
	jb 3f
	call _cob_ffill
	je 7f
	xorl %ecx, %ecx
3:	movzbl 128(%rdi,%rcx), %eax
	incq %rcx
	cmpb $32, %al
	jae 5f
	cmpb $10, %al
	je 8f
	cmpb $13, %al
	jne 4f
	call 20f
	cmpl $10, %r8d
	je 6f
	movl $13, %eax
4:	movl $0x08009300, %r8d
	btl %eax, %r8d
	jc 5f
	movl $9, %ebx
5:	movb %al, (%rsi,%rbp)
	incq %rbp
	cmpq %rdx, %rbp
	jb 1b
	# the record is full: a line that goes on is cut in pieces
	call 20f
	cmpl $-1, %r8d
	je 8f
	cmpl $10, %r8d
	je 6f
	cmpl $13, %r8d
	jne 55f
	incq %rcx
	call 20f
	cmpl $10, %r8d
	je 6f
55:	cmpq $0, LSCUT(%rip)
	jne 56f
	movl $6, %ebx
	jmp 8f
56:	movl $4, %ebx
57:	incq %rcx
	call 20f
	cmpl $-1, %r8d
	je 8f
	cmpl $10, %r8d
	jne 57b
6:	incq %rcx
	jmp 8f
7:	xorl %ecx, %ecx
	testq %rbp, %rbp
	jne 8f
	movq $1, 32(%rdi)
	movq $0, 40(%rdi)
	movl $10, %ebx
	jmp 9f
8:	movq %rcx, 16(%rdi)
	movq $1, 40(%rdi)
	subq %rbp, %rdx
	leaq (%rsi,%rbp), %rdi
	movq %rdx, %rcx
	movb $32, %al
	rep stosb
9:	movl %ebx, %eax
	popq %rbp
	popq %rbx
99:	ret
	# r8d the byte at rcx, or -1
20:	movl $-1, %r8d
	cmpq 24(%rdi), %rcx
	jb 21f
	call _cob_ffill
	movl $0, %ecx
	je 22f
21:	movzbl 128(%rdi,%rcx), %r8d
22:	ret

# rdi block, rsi record, rdx size, ecx 1 when records carry their length: eax status, rdx length
_cob_freads:
	movl $47, %eax
	cmpq $0, (%rdi)
	je 99f
	testb $1, 8(%rdi)
	je 99f
	movl $46, %eax
	cmpq $0, 32(%rdi)
	jne 99f
	pushq %rbx
	pushq %rbp
	movq %rdx, %rbp
	testl %ecx, %ecx
	je 1f
	pushq %rsi
	leaq 80(%rdi), %rsi
	movl $4, %edx
	call 20f
	popq %rsi
	cmpq $4, %rbx
	jne 7f
	movzwl 80(%rdi), %edx
	xchgb %dh, %dl
	cmpq %rbp, %rdx
	jbe 2f
	movq %rbp, %rdx
	jmp 2f
1:	movq %rbp, %rdx
2:	call 20f
	testq %rbx, %rbx
	je 7f
	movq $1, 40(%rdi)
	movq %rbx, %rdx
	xorl %eax, %eax
	jmp 8f
7:	movq $1, 32(%rdi)
	movq $0, 40(%rdi)
	movl $10, %eax
8:	popq %rbp
	popq %rbx
99:	ret
	# rdx bytes to rsi: rbx how many there were
20:	xorl %ebx, %ebx
21:	cmpq %rdx, %rbx
	jae 23f
	movq 24(%rdi), %rcx
	subq 16(%rdi), %rcx
	jne 22f
	call _cob_ffill
	jne 21b
	jmp 23f
22:	movq %rdx, %rax
	subq %rbx, %rax
	cmpq %rax, %rcx
	cmovaq %rax, %rcx
	addq %rcx, %rbx
	addq %rcx, 48(%rdi)
	pushq %rdi
	pushq %rsi
	movq 16(%rdi), %rax
	addq %rcx, 16(%rdi)
	leaq 128(%rdi,%rax), %r8
	leaq (%rsi,%rbx), %rdi
	subq %rcx, %rdi
	movq %r8, %rsi
	rep movsb
	popq %rsi
	popq %rdi
	jmp 21b
23:	ret

# rdi block: write what waits in the buffer; eax 0 or a status
_cob_fflush:
	pushq %rsi
	pushq %rdx
	leaq 128(%rdi), %rsi
	movq 16(%rdi), %rdx
	movq $0, 16(%rdi)
	call _cob_fraw
	popq %rdx
	popq %rsi
	ret
# rdi block: write rdx bytes at rsi to it now
_cob_fraw:
	testq %rdx, %rdx
	je 2f
1:	pushq %rdi
	movq (%rdi), %rdi
	decq %rdi
	movl $1, %eax
	syscall
	popq %rdi
	testq %rax, %rax
	jle 3f
	addq %rax, %rsi
	subq %rax, %rdx
	jne 1b
2:	xorl %eax, %eax
	ret
3:	movl $30, %ecx
	cmpq $-28, %rax
	movl $34, %eax
	cmovnel %ecx, %eax
	ret
# rdi block: rdx bytes at rsi, through the buffer
_cob_fput:
	movq 16(%rdi), %rax
	addq %rdx, %rax
	cmpq $FBUF, %rax
	jbe 1f
	call _cob_fflush
	testl %eax, %eax
	jne 2f
	cmpq $FBUF, %rdx
	ja _cob_fraw
1:	pushq %rdi
	movq 16(%rdi), %rax
	addq %rdx, 16(%rdi)
	leaq 128(%rdi,%rax), %rdi
	movq %rdx, %rcx
	cmpq $32, %rcx
	jbe 3f
	rep movsb
	popq %rdi
	xorl %eax, %eax
2:	ret
3:	jrcxz 5f
4:	movb (%rsi), %al
	movb %al, (%rdi)
	incq %rsi
	incq %rdi
	decq %rcx
	jne 4b
5:	popq %rdi
	xorl %eax, %eax
	ret

# rdi block, rsi record, rdx size, rcx lines (-1 a page), r8d: 1 a line, 2 ADVANCING, 4 BEFORE,
# 8 records carry their length
_cob_fwrite:
	movl $48, %eax
	cmpq $0, (%rdi)
	je 99f
	testb $1, 8(%rdi)
	jne 99f
	pushq %rbx
	pushq %rbp
	pushq %r12
	pushq %r13
	movq %rcx, %rbx
	movl %r8d, %ebp
	movq %rsi, %r12
	testb $1, %bpl
	je 4f
1:	testq %rdx, %rdx
	je 2f
	cmpb $32, -1(%rsi,%rdx)
	jne 2f
	decq %rdx
	jmp 1b
2:	movl $71, %eax
	movq %rdx, %rcx
3:	jrcxz 4f
	cmpb $32, -1(%rsi,%rcx)
	jb 9f
	decq %rcx
	jmp 3b
4:	movq %rdx, %r13
	movl %ebp, %eax
	andl $6, %eax
	cmpl $2, %eax
	jne 5f
	call 20f
	testl %eax, %eax
	jne 9f
5:	testb $8, %bpl
	je 6f
	movl %r13d, %eax
	xchgb %ah, %al
	movzwl %ax, %eax
	movl %eax, 80(%rdi)
	leaq 80(%rdi), %rsi
	movl $4, %edx
	call _cob_fput
	testl %eax, %eax
	jne 9f
6:	movq %r12, %rsi
	movq %r13, %rdx
	call _cob_fput
	testl %eax, %eax
	jne 9f
	movl %ebp, %ecx
	andl $6, %ecx
	xorl %eax, %eax
	cmpl $2, %ecx
	sete %al
	movq %rax, 64(%rdi)
	movl $0, %eax
	je 9f
	testb $4, %bpl
	je 7f
	call 20f
	jmp 9f
7:	testb $1, %bpl
	je 9f
	leaq FMARKS(%rip), %rsi
	movl $1, %edx
	call _cob_fput
9:	popq %r13
	popq %r12
	popq %rbp
	popq %rbx
99:	ret
	# the line feeds, or a carriage return for none, or a form feed
20:	leaq FMARKS+1(%rip), %rsi
	testq %rbx, %rbx
	js 22f
	jne 21f
	incq %rsi
	jmp 22f
21:	leaq FMARKS(%rip), %rsi
	movl $1, %edx
	call _cob_fput
	testl %eax, %eax
	jne 23f
	decq %rbx
	jne 21b
	xorl %eax, %eax
	ret
22:	movl $1, %edx
	call _cob_fput
23:	ret

# rdi block, rsi record, rdx size: the record that was read last
_cob_frewrite:
	movl $49, %eax
	cmpq $0, (%rdi)
	je 1f
	cmpq $3, 8(%rdi)
	jne 1f
	movl $43, %eax
	cmpq $0, 40(%rdi)
	je 1f
	movq $0, 40(%rdi)
	movq 48(%rdi), %r10
	subq %rdx, %r10
	movq (%rdi), %rdi
	decq %rdi
	movl $18, %eax
	syscall
	movl $30, %ecx
	cmpq %rdx, %rax
	movl $0, %eax
	cmovnel %ecx, %eax
1:	ret

_cob_fclose:
	movl $42, %eax
	cmpq $0, (%rdi)
	je 2f
	xorl %eax, %eax
	testb $1, 8(%rdi)
	jne 1f
	cmpq $0, 64(%rdi)
	je 3f
	cmpq $2, 8(%rdi)
	jne 3f
	leaq FMARKS(%rip), %rsi
	movl $1, %edx
	call _cob_fput
3:	call _cob_fflush
1:	pushq %rax
	pushq %rdi
	movq (%rdi), %rdi
	decq %rdi
	movl $3, %eax
	syscall
	popq %rdi
	movq $0, (%rdi)
	popq %rax
2:	ret

# eax a status: dx its two digits
_cob_fstat:
	pushq %rax
	movl $10, %ecx
	xorl %edx, %edx
	divl %ecx
	shll $8, %edx
	leal 0x3030(%rax,%rdx), %edx
	popq %rax
	ret

# at the end of the program
_cob_fcloseall:
	pushq %rbx
	leaq FILES(%rip), %rbx
1:	movq (%rbx), %rdi
	testq %rdi, %rdi
	je 2f
	call _cob_fclose
	addq $8, %rbx
	jmp 1b
2:	popq %rbx
	ret

# eax a status nobody looks at, rsi the file's name: say so and stop
_cob_fdie:
	pushq %rax
	pushq %rsi
	leaq FERR(%rip), %rsi
	call 20f
	popq %rsi
	call 20f
	movq (%rsp), %rax
	leaq FWHY(%rip), %rsi
1:	cmpb $0, (%rsi)
	je 3f
	cmpb %al, (%rsi)
	je 3f
2:	incq %rsi
	cmpb $0, (%rsi)
	jne 2b
	incq %rsi
	jmp 1b
3:	incq %rsi
	call 20f
	leaq FSTAT(%rip), %rsi
	call 20f
	popq %rax
	call _cob_fstat
	pushq $0x0a29
	movw %dx, 80+FNAME(%rip)
	movq %rsp, %rsi
	pushq %rsi
	leaq 80+FNAME(%rip), %rsi
	movb $0, 2(%rsi)
	call 20f
	popq %rsi
	call 20f
	popq %rax
	movl $1, %edi
	jmp _cob_leave
	# the text at rsi, up to its 0
20:	xorl %edx, %edx
21:	cmpb $0, (%rsi,%rdx)
	je 22f
	incq %rdx
	jmp 21b
22:	movl $2, %edi
	movl $1, %eax
	syscall
	ret
'''

RELATIVE_HELPERS = r'''
# A relative file: slots of 8 bytes of length (0: nothing there) and a record.
# rdi block, rsi record, rdx size, ecx what, r8 key -> eax status.
# 1 next 2 previous 3 read 4 write next 5 write 6 rewrite last 7 rewrite 8 delete last 9 delete
# 10 to 14 START = > >= < <=
_cob_frel:
	pushq %rbx
	pushq %rbp
	pushq %r12
	pushq %r13
	pushq %r14
	movq %rdi, %rbx
	movq %rsi, %rbp
	movq %rdx, %r12
	movl %ecx, %r13d
	movq %r8, %r14
	cmpl $3, %ecx
	jbe 10f
	cmpl $10, %ecx
	jae 60f
	cmpl $5, %ecx
	jbe 30f
	# rewrite and delete
	movl $49, %eax
	cmpq $0, (%rbx)
	je 99f
	cmpq $3, 8(%rbx)
	jne 99f
	testb $1, %r13b
	jne 1f
	movl $43, %eax
	cmpq $0, 40(%rbx)
	je 99f
	movq $0, 40(%rbx)
	movq 56(%rbx), %r14
1:	call 80f
	cmpl $1, %eax
	jne 23f
	cmpl $8, %r13d
	jae 2f
	movq %r12, 80(%rbx)
	jmp 35f
2:	movq $0, 80(%rbx)
	call 85f
	jmp 99f

10:	movl $47, %eax
	cmpq $0, (%rbx)
	je 99f
	testb $1, 8(%rbx)
	je 99f
	cmpl $3, %ecx
	je 20f
	movl $46, %eax
	cmpq $0, 32(%rbx)
	jne 99f
	movq 56(%rbx), %r14
	addq 72(%rbx), %r14
	cmpq $0, 72(%rbx)
	je 11f
	cmpl $1, %r13d
	jne 13f
	decq %r14
11:	cmpl $1, %r13d
	jne 12f
	incq %r14
	jmp 13f
12:	decq %r14
13:	movq $0, 72(%rbx)
	call 80f
	cmpl $1, %eax
	je 21f
	testl %eax, %eax
	je 11b
	movq $1, 32(%rbx)
	movq $0, 40(%rbx)
	movl $10, %eax
	jmp 99f
20:	call 80f
	cmpl $1, %eax
	jne 23f
21:	movq %rbp, %rsi
	movq %r12, %rdx
	cmpq 80(%rbx), %rdx
	jbe 22f
	movq 80(%rbx), %rdx
22:	call 90f
	addq $8, %r10
	movl $17, %eax
	syscall
	movq %r14, 56(%rbx)
	movq $1, 40(%rbx)
	movq $0, 32(%rbx)
	movq $0, 72(%rbx)
	xorl %eax, %eax
	jmp 99f
23:	movl $23, %eax
	jmp 99f

	# write
30:	movl $48, %eax
	cmpq $0, (%rbx)
	je 99f
	movq 8(%rbx), %rcx
	cmpq $1, %rcx
	je 99f
	cmpl $4, %r13d
	jne 33f
	cmpq $3, %rcx
	je 99f
	cmpq $4, %rcx
	jne 31f
	cmpq $0, 56(%rbx)
	jne 31f
	movq (%rbx), %rdi
	decq %rdi
	xorl %esi, %esi
	movl $2, %edx
	movl $8, %eax
	syscall
	leaq 8(%r12), %rcx
	xorl %edx, %edx
	divq %rcx
	movq %rax, 56(%rbx)
31:	movq 56(%rbx), %r14
	incq %r14
	jmp 34f
33:	movl $24, %eax
	testq %r14, %r14
	jle 99f
	call 80f
	cmpl $1, %eax
	jne 34f
	movl $22, %eax
	jmp 99f
34:	movq %r12, 80(%rbx)
	movq %r14, 56(%rbx)
35:	call 85f
	testl %eax, %eax
	jne 99f
	call 90f
	addq $8, %r10
	movq %rbp, %rsi
	movq %r12, %rdx
	movl $18, %eax
	syscall
	cmpq %r12, %rax
	movl $0, %eax
	je 99f
	movl $30, %eax
	jmp 99f

	# START
60:	movl $47, %eax
	cmpq $0, (%rbx)
	je 99f
	testb $1, 8(%rbx)
	je 99f
	movq $1, 32(%rbx)
	cmpl $11, %r13d
	jne 61f
	incq %r14
61:	cmpl $13, %r13d
	jne 62f
	decq %r14
62:	call 80f
	cmpl $1, %eax
	je 64f
	cmpl $10, %r13d
	je 23b
	cmpl $13, %r13d
	jae 63f
	testl %eax, %eax
	jne 23b
	incq %r14
	jmp 62b
63:	decq %r14
	jg 62b
	jmp 23b
64:	movq $0, 32(%rbx)
	decq %r14
	movq %r14, 56(%rbx)
	movq $1, 72(%rbx)
	xorl %eax, %eax
99:	popq %r14
	popq %r13
	popq %r12
	popq %rbp
	popq %rbx
	ret

	# the length in slot r14: eax 1 there is a record, 0 none, 2 past the end
80:	movl $2, %eax
	testq %r14, %r14
	jle 81f
	call 90f
	leaq 80(%rbx), %rsi
	movl $8, %edx
	movl $17, %eax
	syscall
	cmpq $8, %rax
	movl $2, %eax
	jne 81f
	xorl %eax, %eax
	cmpq $0, 80(%rbx)
	je 81f
	incl %eax
81:	ret
	# write it
85:	call 90f
	leaq 80(%rbx), %rsi
	movl $8, %edx
	movl $18, %eax
	syscall
	cmpq $8, %rax
	movl $0, %eax
	je 86f
	movl $30, %eax
86:	ret
	# where it is
90:	movq (%rbx), %rdi
	decq %rdi
	leaq 8(%r12), %rax
	leaq -1(%r14), %r10
	imulq %rax, %r10
	ret
'''

FILE_DATA = r'''
.balign 16
FCTL:	.fill 16, 1, 31
FMARKS:	.byte 10, 12, 13
FNULL:	.asciz "/dev/null"
FERR:	.asciz "cobasm: error: "
FSTAT:	.asciz " (status "
FWHY:	.byte 10
	.asciz ": end of file"
	.byte 22
	.asciz ": there is a record with that key"
	.byte 23
	.asciz ": no such record"
	.byte 30
	.asciz ": the system refused it"
	.byte 31
	.asciz ": no file name"
	.byte 34
	.asciz ": the disk is full"
	.byte 35
	.asciz ": file does not exist"
	.byte 37
	.asciz ": permission denied"
	.byte 41
	.asciz ": it is open already"
	.byte 42
	.asciz ": it is not open"
	.byte 43
	.asciz ": no record was read before this"
	.byte 46
	.asciz ": read past the end"
	.byte 47
	.asciz ": it is not open for reading"
	.byte 48
	.asciz ": it is not open for writing"
	.byte 49
	.asciz ": it is not open for I-O"
	.byte 71
	.asciz ": a control character in a line"
	.byte 0, 0
'''


SORT_HELPERS = r'''
# Records in memory: SREC where they are, SLEN how many bytes, SROOM how many fit.
# rsi a record, rdx its size
_cob_srelease:
	movq SLEN(%rip), %rax
	addq %rdx, %rax
	cmpq SROOM(%rip), %rax
	jbe 2f
	pushq %rsi
	pushq %rdx
	movq SROOM(%rip), %rsi
	leaq (%rsi,%rsi), %rdx
	cmpq $0x100000, %rdx
	jae 1f
	movl $0x100000, %edx
1:	call _cob_sgrow
	popq %rdx
	popq %rsi
2:	movq SREC(%rip), %rdi
	addq SLEN(%rip), %rdi
	addq %rdx, SLEN(%rip)
	movq %rdx, %rcx
	rep movsb
	ret
# room for rdx bytes, where there was room for rsi
_cob_sgrow:
	pushq %rdx
	testq %rsi, %rsi
	jne 1f
	xorl %edi, %edi
	movq %rdx, %rsi
	movl $3, %edx
	movl $0x22, %r10d
	movq $-1, %r8
	xorl %r9d, %r9d
	movl $9, %eax
	jmp 2f
1:	movq SREC(%rip), %rdi
	movl $1, %r10d
	movl $25, %eax
2:	syscall
	popq %rdx
	cmpq $-4096, %rax
	ja _cob_nomem
	movq %rax, SREC(%rip)
	movq %rdx, SROOM(%rip)
	ret
_cob_nomem:
	movl $2, %edi
	leaq SNOMEM(%rip), %rsi
	movl $28, %edx
	movl $1, %eax
	syscall
	movl $1, %edi
	jmp _cob_leave

# rdi the first record, rsi how many, rdx the size of one, rcx compares SA with SB (eax < 0, 0, > 0):
# rax the pointers to them, in order. A merge sort, so equal records keep their order.
_cob_sort:
	pushq %rbx
	pushq %rbp
	pushq %r12
	pushq %r13
	pushq %r14
	pushq %r15
	movq %rcx, SCMP(%rip)
	movq %rsi, %rbp
	movq %rdi, %r12
	movq %rdx, %r13
	leaq 1(%rsi), %rsi
	shlq $4, %rsi
	movq %rsi, SPLEN(%rip)
	xorl %edi, %edi
	movl $3, %edx
	movl $0x22, %r10d
	movq $-1, %r8
	xorl %r9d, %r9d
	movl $9, %eax
	syscall
	cmpq $-4096, %rax
	ja _cob_nomem
	movq %rax, SPTR(%rip)
	movq %rax, %rbx
	xorl %ecx, %ecx
1:	cmpq %rbp, %rcx
	jae 2f
	movq %r12, (%rbx,%rcx,8)
	addq %r13, %r12
	incq %rcx
	jmp 1b
2:	leaq 8(%rbx,%rbp,8), %r12
	movl $1, %r13d
	# rbx from, r12 to, rbp how many, r13 the length of a run
3:	cmpq %rbp, %r13
	jae 9f
	xorl %r14d, %r14d
4:	cmpq %rbp, %r14
	jae 8f
	leaq (%r14,%r13), %rax
	cmpq %rbp, %rax
	cmovaq %rbp, %rax
	leaq (%rax,%r13), %rcx
	cmpq %rbp, %rcx
	cmovaq %rbp, %rcx
	# left r8 to rax, right r9 to rcx, out r14
	movq %r14, %r8
	movq %rax, %r9
	movq %rax, %r15
5:	cmpq %r15, %r8
	jae 6f
	cmpq %rcx, %r9
	jae 7f
	movq (%rbx,%r8,8), %rax
	movq %rax, SA(%rip)
	movq (%rbx,%r9,8), %rax
	movq %rax, SB(%rip)
	pushq %rbx
	pushq %rbp
	pushq %rcx
	pushq %r8
	pushq %r9
	pushq %r12
	pushq %r13
	pushq %r14
	pushq %r15
	call *SCMP(%rip)
	popq %r15
	popq %r14
	popq %r13
	popq %r12
	popq %r9
	popq %r8
	popq %rcx
	popq %rbp
	popq %rbx
	testl %eax, %eax
	jle 7f
6:	cmpq %rcx, %r9
	jae 4b
	movq (%rbx,%r9,8), %rax
	incq %r9
	movq %rax, (%r12,%r14,8)
	incq %r14
	jmp 5b
7:	movq (%rbx,%r8,8), %rax
	incq %r8
	movq %rax, (%r12,%r14,8)
	incq %r14
	jmp 5b
8:	xchgq %rbx, %r12
	addq %r13, %r13
	jmp 3b
9:	movq %rbx, %rax
	popq %r15
	popq %r14
	popq %r13
	popq %r12
	popq %rbp
	popq %rbx
	ret
_cob_sfree:
	movq SPTR(%rip), %rdi
	movq SPLEN(%rip), %rsi
	movl $11, %eax
	syscall
	ret
'''


class Files:
    """The part of the code generator that knows files and SORT."""

    MODES = {"INPUT": 1, "OUTPUT": 2, "I-O": 3, "EXTEND": 4}

    def file_label(self, f):
        if f.label is None:
            f.label = "F%d" % len(self.file_blocks)
            self.file_blocks.append(f)
        return f.label

    def g_io(self, st):
        f = st["file"]
        block = Mem(self.file_label(f), 0)
        what = st["what"]
        pool = self.mkpool()
        rel = f.org == "rel"
        size = f.records[0].size
        for r in f.records:
            size = max(size, r.size)
        key = ("imm", 0)
        if rel and what != "open" and what != "close" and f.relkey and \
                (f.access != "SEQUENTIAL" or what == "start"):
            key = st["key"] if what == "start" else ("ref", f.relkey)
            t = self.temp(18)
            self.assign(t, self.lower(key))
            pool = self.mkpool()
            r = pool.take()
            self.e("movq %s, %%%s" % (self.addr(t, pool)[0], r))
            key = ("reg", r)
        record = ("lea", Mem("WS", f.records[0].offset))
        if what == "open":
            if f.assign[0] == "lit":
                m, ln = Mem(self.lit(f.assign[1]), 0), ("imm", len(f.assign[1]))
            else:
                m, ln = self.addr(f.assign[1], pool)
                ln = ("imm", ln[1]) if ln[0] == "c" else ("reg", ln[1])
            self.parallel_moves([("rdi", ("lea", block)), ("rsi", ("lea", m)), ("rdx", ln),
                                 ("rcx", ("imm", self.MODES[st["mode"]])),
                                 ("r8", ("imm", f.optional + 2 * rel))])
            self.e("call _cob_fopen")
        elif what == "close":
            self.lea(block, "rdi")
            self.e("call _cob_fclose")
        elif rel:
            self.relative = True
            random = f.access != "SEQUENTIAL"
            if what == "read":
                op = {"NEXT": 1, "PREVIOUS": 2}.get(st["step"]) or (3 if random else 1)
            elif what == "write":
                op = 5 if random else 4
            elif what == "rewrite":
                op = 7 if random else 6
            elif what == "delete":
                op = 9 if random else 8
            else:
                neg, op = st["rel"]
                if neg:
                    op = {"<": ">=", ">": "<="}.get(op)
                if op not in ("=", ">", ">=", "<", "<="):
                    raise self.err("START with that relation is not supported")
                op = 10 + ["=", ">", ">=", "<", "<="].index(op)
            if random and not f.relkey and op in (3, 5, 7, 9):
                raise self.err("%s needs a RELATIVE KEY" % f.name)
            self.parallel_moves([("rdi", ("lea", block)), ("rsi", record), ("rdx", ("imm", size)),
                                 ("rcx", ("imm", op)), ("r8", key)])
            self.e("call _cob_frel")
        elif what == "read":
            self.parallel_moves([("rdi", ("lea", block)), ("rsi", record), ("rdx", ("imm", size)),
                                 ("rcx", ("imm", int(f.variable)))])
            self.e("call _cob_freadl" if f.org == "line" else "call _cob_freads")
        elif what == "write":
            n = ("imm", st["rec"]["item"].size)
            flags = (f.org == "line") + 8 * f.variable
            lines = ("imm", 0)
            if f.varying:
                t = self.temp(9)
                self.assign(t, self.lower(("ref", f.varying)))
                pool = self.mkpool()
                r = pool.take()
                self.e("movslq %s, %%%s" % (self.addr(t, pool)[0], r))
                top = pool.take()
                self.e("movl $%d, %s" % (size, reg(top, 4)))
                self.e("cmpq %%%s, %%%s" % (top, r))
                self.e("cmovaq %%%s, %%%s" % (top, r))
                n = ("reg", r)
            if "adv" in st:
                flags += 2 + 4 * (st["adv"] == "BEFORE")
                lines = ("imm", -1) if st["lines"] == "PAGE" else self.ev(st["lines"], pool)
            m, _ = self.addr(st["rec"], pool)
            self.parallel_moves([("rdi", ("lea", block)), ("rsi", ("lea", m)), ("rdx", n),
                                 ("rcx", lines), ("r8", ("imm", flags))])
            self.e("call _cob_fwrite")
        else:
            m, _ = self.addr(st["rec"], pool)
            self.parallel_moves([("rdi", ("lea", block)), ("rsi", ("lea", m)),
                                 ("rdx", ("imm", size))])
            self.e("call _cob_frewrite")
        self.after_io(st, f, what)

    def after_io(self, st, f, what):
        moved = None
        if what == "read" and f.varying:
            moved = self.hidden_slot(8)
            self.e("movq %%rdx, %s" % moved)
        if f.status:
            it = f.status["item"]
            if it.size != 2 or it.kind == "num" and it.enc != "disp" or it.kind == "bin":
                raise self.err("the FILE STATUS %s has to be two characters" % it.name)
            pool = self.mkpool(["r8", "r9", "r10", "r11", "rsi", "rdi"])
            m, _ = self.addr(f.status, pool)
            self.e("call _cob_fstat")
            self.e("movw %%dx, %s" % m)
        handler = st.get("handler")
        phrases = [k for k in ("end", "invalid") if st.get(k) is not None]
        labels = {k: self.new(k) for k in phrases}
        done, bad = self.new("io"), self.new("ioerr")
        quiet = f.status and not handler and not phrases
        good = st.get("good") or moved or f.org == "rel" and f.relkey and what in ("read", "write")
        if not quiet or good:
            self.e("cmpl $10, %eax")
            self.e("jae %s" % (done if quiet else bad))
        if moved:
            self.assign(f.varying, Frac(Int("hid", moved, None, 0, 65535)))
        if f.org == "rel" and f.relkey and what in ("read", "write") and (
                f.access == "SEQUENTIAL" or st.get("step")):
            self.assign(f.relkey, Frac(Int("hid", "%s+56(%%rip)" % f.label, None, 0, 10 ** 17)))
        self.gen_stmts(st.get("good") or [])
        if phrases:
            self.e("jmp %s" % done)
            for k in phrases:
                self.label(labels[k])
                self.gen_stmts(st[k])
                if k != phrases[-1]:
                    self.e("jmp %s" % done)

        def body():
            self.label(bad)
            for k, top in (("end", 20), ("invalid", 30)):
                if k in labels:
                    if k == "invalid":
                        rest = self.new("no")
                        self.e("cmpl $20, %eax")
                        self.e("jb %s" % rest)
                    self.e("cmpl $%d, %%eax" % top)
                    self.e("jb %s" % labels[k])
                    if k == "invalid":
                        self.label(rest)
            if handler:
                self.call_para(handler)
            elif not f.status:
                name = f.name.encode()
                if f.assign[0] == "lit":
                    name += b" (" + f.assign[1] + b")"
                self.lea(Mem(self.lit(b"file " + name + b"\0"), 0), "rsi")
                self.e("jmp _cob_fdie")
                return
            self.e("jmp %s" % done)
        if not quiet:
            self.aside(body)
        self.label(done)

    # --- SORT
    def sort_keys(self, keys, where):
        """Code that compares the elements at SA and SB. where: the item the
        keys are in, or None when the key is the whole element."""
        name = "_cob_cmp%d" % len(self.sorts)

        def body():
            less, more = self.new("less"), self.new("more")
            self.label(name)
            keep, self.pinned = self.pinned, {}
            for up, it in keys:
                def side(sym, it=it):
                    def at(pool):
                        r = pool.take()
                        self.e("movq %s(%%rip), %%%s" % (sym, r))
                        return Mem("", it.offset - where.offset, r), ("c", it.size)
                    return ("ref", {"item": it, "subs": [], "rs": None, "rl": None, "at": at})
                self.jump(("rel", "<", side("SA"), side("SB")), True, less if up else more)
                self.jump(("rel", ">", side("SA"), side("SB")), True, more if up else less)
            self.e("xorl %eax, %eax")
            self.e("ret")
            self.label(less)
            self.e("movl $-1, %eax")
            self.e("ret")
            self.label(more)
            self.e("movl $1, %eax")
            self.e("ret")
            self.pinned = keep
        self.sorts.append(body)
        self.aside(body)
        return name

    def g_sort_table(self, st):
        ref = st["table"]
        it = ref["item"]
        stride, count = it.dims[-1]
        name = self.sort_keys(st["keys"], it)
        first = dict(ref, subs=ref["subs"] + [("num", 1)])
        pool = self.mkpool()
        m, _ = self.addr(first, pool)
        base = self.hidden_slot(8)
        t = pool.take()
        self.lea(m, t)
        self.e("movq %%%s, %s" % (t, base))
        self.parallel_moves([("rdi", ("reg", t)), ("rsi", ("imm", count)), ("rdx", ("imm", stride)),
                             ("rcx", ("lea", Mem(name, 0)))])
        self.e("call _cob_sort")
        # through the stream, in their order, and back
        self.e("movq $0, SLEN(%rip)")
        top = self.new("sort")
        for r in ("rbx", "rbp"):
            self.push(r)
        self.e("movq %rax, %rbx")
        self.e("movl $%d, %%ebp" % count)
        self.label(top)
        self.e("movq (%rbx), %rsi")
        self.e("addq $8, %rbx")
        self.e("movl $%d, %%edx" % stride)
        self.e("call _cob_srelease")
        self.e("decl %ebp")
        self.e("jne %s" % top)
        for r in ("rbp", "rbx"):
            self.pop(r)
        self.e("movq SREC(%rip), %rsi")
        self.e("movq %s, %%rdi" % base)
        self.e("movq SLEN(%rip), %rcx")
        self.e("rep movsb")
        self.e("movq $0, SLEN(%rip)")
        self.e("call _cob_sfree")

    def g_sort_file(self, st):
        f = st["file"]
        rec = f.records[0]
        size = max(r.size for r in f.records)
        name = self.sort_keys(st["keys"], rec)
        self.e("movq $0, SLEN(%rip)")
        whole = {"item": rec, "subs": [], "rs": None, "rl": None}
        if st["input"]:
            self.call_para(*st["input"])
        for g in st["using"]:
            self.g_io({"op": "io", "what": "open", "file": g, "mode": "INPUT"})
            top, end = self.new("sort"), self.new("sorted")
            self.label(top)
            self.g_io({"op": "io", "what": "read", "file": g, "step": None,
                       "end": [{"op": "jump", "to": end}],
                       "good": [{"op": "move", "src": ("ref", self.record_of(g)), "dst": [whole]},
                                {"op": "release", "file": f}, {"op": "jump", "to": top}]})
            self.label(end)
            self.g_io({"op": "io", "what": "close", "file": g})
        self.e("movq SREC(%rip), %rdi")
        self.e("movq SLEN(%rip), %rax")
        self.e("xorl %edx, %edx")
        self.e("movl $%d, %%ecx" % size)
        self.e("divq %rcx")
        self.parallel_moves([("rsi", ("reg", "rax")), ("rdx", ("imm", size)),
                             ("rcx", ("lea", Mem(name, 0)))])
        self.e("movq %rsi, SLEFT(%rip)")
        self.e("call _cob_sort")
        self.e("movq %rax, SNEXT(%rip)")
        if st["output"]:
            self.call_para(*st["output"])
        else:
            for k, g in enumerate(st["giving"]):
                if k:
                    raise self.err("SORT ... GIVING more than one file is not supported")
                self.g_io({"op": "io", "what": "open", "file": g, "mode": "OUTPUT"})
                top, end = self.new("sort"), self.new("sorted")
                self.label(top)
                self.g_return({"op": "return", "file": f, "end": [{"op": "jump", "to": end}],
                               "good": [{"op": "move", "src": ("ref", whole), "dst": [self.record_of(g)]},
                                        {"op": "io", "what": "write", "file": g,
                                         "rec": self.record_of(g)}, {"op": "jump", "to": top}]})
                self.label(end)
                self.g_io({"op": "io", "what": "close", "file": g})
        self.e("call _cob_sfree")
        self.e("movq $0, SLEN(%rip)")

    @staticmethod
    def record_of(f):
        return {"item": max(f.records, key=lambda r: r.size), "subs": [], "rs": None, "rl": None}

    def g_jump(self, st):
        self.e("jmp %s" % st["to"])

    def g_release(self, st):
        f = st["file"]
        self.lea(Mem("WS", f.records[0].offset), "rsi")
        self.e("movl $%d, %%edx" % max(r.size for r in f.records))
        self.e("call _cob_srelease")

    def g_return(self, st):
        f = st["file"]
        end, done = self.new("end"), self.new("ret")
        self.e("subq $1, SLEFT(%rip)")
        self.e("jb %s" % end)
        self.e("movq SNEXT(%rip), %rax")
        self.e("addq $8, SNEXT(%rip)")
        self.e("movq (%rax), %rsi")
        self.lea(Mem("WS", f.records[0].offset), "rdi")
        self.e("movl $%d, %%ecx" % max(r.size for r in f.records))
        self.e("rep movsb")
        self.gen_stmts(st.get("good") or [])
        self.e("jmp %s" % done)
        self.label(end)
        self.e("movq $0, SLEFT(%rip)")
        self.gen_stmts(st.get("end") or [])
        self.label(done)


class Programs:
    """The part of the code generator that knows CALL between programs."""

    def g_ls_split(self, st):
        if any(p.files for p in self.programs):
            self.cuts = True
            self.e("movq $%d, LSCUT(%%rip)" % (not st["on"]))

    def g_wait(self, st):
        self.helpers.add("accept")
        self.e("call _cob_accept")

    def g_goback(self, st):
        self.e("jmp %s" % self.leave)

    def pointer(self, it):
        """Where the address of a LINKAGE or LOCAL-STORAGE record is kept"""
        root = it.record()
        while root.redefines is not None:
            root = root.redefines
        if root.ptr is None:
            root.ptr = "HID+%d(%%rip)" % self.hidden_room(8)
        return root.ptr

    def prologue(self, p, n):
        """A program that is called: keep what a caller of itself may need."""
        self.label("_cob_prog%d" % n)
        self.leave = self.new("leave")
        roots = [r for r in p.records if r.link and r.redefines is None]
        saved = [self.pointer(r) for r in roots]
        frame = "HID+%d(%%rip)" % self.hidden_room(8)
        self.hidden = (self.hidden + 7) & ~7
        self.frame = saved + [frame]
        self.frame_at = self.hidden
        self.frame_size = "HLEN%d" % n if p.recursive else None
        for s in self.frame:
            self.e("pushq %s" % s)
        if p.recursive:
            self.e("subq $%s, %%rsp" % self.frame_size)
            self.e("leaq HID+%d(%%rip), %%rsi" % self.frame_at)
            self.e("movq %rsp, %rdi")
            self.e("movl $%s, %%ecx" % self.frame_size)
            self.e("rep movsb")
        self.e("movq %%rsp, %s" % frame)
        for k, (mode, it) in enumerate(p.using):
            self.e("movq ARGV+%d(%%rip), %%rax" % (8 * k))
            self.e("movq %%rax, %s" % self.pointer(it))
        if p.returning is not None:
            self.e("movq ARGV+%d(%%rip), %%rax" % (8 * self.most_args))
            self.e("movq %%rax, %s" % self.pointer(p.returning))
        for r in roots:
            if r.template is not None:
                room = (r.room + 15) & ~15
                self.e("subq $%d, %%rsp" % room)
                self.e("movq %%rsp, %s" % r.ptr)
                self.copy_words("WS+%d(%%rip)" % r.template, "(%rsp)", r.room)
        if p.initial:
            self.reset(p)
        if "RETURN-CODE" in self.shared:
            self.e("movl $0, WS+%d(%%rip)" % self.shared["RETURN-CODE"].offset)

    def copy_words(self, src, dst, n):
        self.e("leaq %s, %%rsi" % src)
        self.e("leaq %s, %%rdi" % dst)
        self.e("movl $%d, %%ecx" % n)
        self.e("rep movsb")

    def reset(self, p):
        """Give the WORKING-STORAGE of a program its VALUEs again."""
        for r in p.records:
            if r.redefines is None and not r.link and r.name != "RETURN-CODE":
                data = bytes(self.image[r.offset:r.offset + r.room])
                self.copy_words("%s(%%rip)" % self.lit(data), "WS+%d(%%rip)" % r.offset, r.room)

    def epilogue(self, n):
        self.label(self.leave)
        self.e("movq %s, %%rsp" % self.frame[-1])
        if self.frame_size:
            self.e("movq %rsp, %rsi")
            self.e("leaq HID+%d(%%rip), %%rdi" % self.frame_at)
            self.e("movl $%s, %%ecx" % self.frame_size)
            self.e("rep movsb")
            self.e("movq %rsi, %rsp")
        for s in reversed(self.frame):
            self.e("popq %s" % s)
        self.e("ret")

    def end_program(self, n):
        if self.frame_size:
            self.out.append("\t.set %s, %d" % (self.frame_size, self.hidden - self.frame_at))

    def g_invoke(self, st):
        names = [p.program_id for p in self.programs]
        known = [k for k, p in enumerate(self.programs) if k and (
            st["name"][0] != "str" or p.program_id == st["name"][1].decode("latin-1").strip().upper())]
        there = self.new("called")
        room = 0
        callee = self.programs[known[0]] if st["name"][0] == "str" and known else None
        if callee is not None and len(st["args"]) < len(callee.using):
            raise self.err("%s needs %d argument(s), has %d" % (
                callee.program_id, len(callee.using), len(st["args"])))
        for k, (mode, a) in enumerate(st["args"]):
            pool = self.mkpool()
            if a is None:
                self.e("movq $0, ARGV+%d(%%rip)" % (8 * k))
                continue
            if mode == "ref" and a[0] == "ref":
                m, _ = self.addr(a[1], pool)
                self.lea(m, "rax")
                self.e("movq %%rax, ARGV+%d(%%rip)" % (8 * k))
                continue
            # the callee gets a copy
            if a[0] == "ref" and (mode == "content" or a[1]["item"].kind not in ("bin", "num")):
                m, ln = self.addr(a[1], pool)
                if ln[0] != "c":
                    raise self.err("a copy of a variable length cannot be passed")
                n = ln[1]
            elif a[0] in ("str", "num", "fig") and mode != "val":
                data = a[1] if a[0] != "num" else str(abs(a[1])).encode()
                m, n = Mem(self.lit(data), 0), len(data)
            else:
                t = self.temp(18)
                self.assign(t, self.lower(a))
                m, n = self.addr(t, pool)[0], 8
            size = (n + 15) & ~15
            room += size
            self.lea(m, "rsi")
            self.e("subq $%d, %%rsp" % size)
            self.e("movq %rsp, %rdi")
            self.e("movq %%rdi, ARGV+%d(%%rip)" % (8 * k))
            self.e("movl $%d, %%ecx" % n)
            self.e("rep movsb")
        for k in range(len(st["args"]), self.most_args):
            self.e("movq $0, ARGV+%d(%%rip)" % (8 * k))
        if any(p.returning for p in self.programs):
            if st["ret"] and callee is not None and callee.returning is not None:
                a, b = st["ret"]["item"], callee.returning
                if (a.kind, a.enc, a.size, a.signed, a.scale) != (b.kind, b.enc, b.size, b.signed, b.scale):
                    raise self.err("RETURNING %s and the %s of %s are not alike" % (
                        a.name, b.name, callee.program_id))
                self.lea(self.addr(st["ret"], self.mkpool())[0], "rax")
            else:
                self.e("leaq ARGR(%rip), %rax")
            self.e("movq %%rax, ARGV+%d(%%rip)" % (8 * self.most_args))
        if callee is not None:
            self.e("call _cob_prog%d" % known[0])
        elif st["name"][0] == "ref":
            for k in known:
                on = self.new("on")
                self.jump(("rel", "=", st["name"], ("str", names[k].encode())), False, on)
                self.e("call _cob_prog%d" % k)
                self.e("jmp %s" % there)
                self.label(on)
        if callee is None:
            if room:
                self.e("addq $%d, %%rsp" % room)
            done = self.new("on")
            if st["except"] is not None:
                self.gen_stmts(st["except"])
                self.e("jmp %s" % done)
            else:
                self.helpers.add("nocall")
                self.e("jmp _cob_nocall")
            self.label(there)
        if room:
            self.e("addq $%d, %%rsp" % room)
        if st["ret"] and (callee is None or callee.returning is None):
            code = self.shared.get("RETURN-CODE")
            self.g_compute({"op": "compute", "dst": [st["ret"]], "expr": ("num", 0) if code is None else (
                "ref", {"item": code, "subs": [], "rs": None, "rl": None})})
        self.gen_stmts(st["noexcept"] or [])
        if callee is None:
            self.label(done)

    def g_cancel(self, st):
        for name in st["names"]:
            for p in self.programs[1:]:
                if p.program_id == name:
                    self.reset(p)

    def g_set_pointer(self, st):
        pool = self.mkpool()
        kind, what = st["src"]
        if kind == "of":
            self.lea(self.addr(what, pool)[0], "rax")
        elif kind == "pointer":
            self.e("movq %s, %%rax" % self.addr(what, pool)[0])
        else:
            self.e("xorl %eax, %eax")
        for kind, what in st["to"]:
            if kind == "of":
                self.e("movq %%rax, %s" % self.pointer(what["item"]))
            else:
                self.e("movq %%rax, %s" % self.addr(what, self.mkpool())[0])


# ---------------------------------------------------------------------------
# code generation: expressions, statements, control flow
# ---------------------------------------------------------------------------

# Profile files are private, little-endian and tied to expanded source and
# compiler revision/options. Only IF arm counts are recorded; never input data.
PROFILE_MAGIC = b"COBPRF1\0"
PROFILE_HEADER = struct.Struct("<8s32sQ")
PROFILE_PAIR = struct.Struct("<QQ")
PROFILE_MAX_SITES = 1000000


def read_branch_profile(path, key):
    try:
        with open(path, "rb") as f:
            data = f.read(PROFILE_HEADER.size + PROFILE_MAX_SITES * PROFILE_PAIR.size + 1)
    except OSError as ex:
        raise CobolError("cannot read branch profile: %s" % ex)
    if len(data) < PROFILE_HEADER.size:
        raise CobolError("invalid or truncated branch profile")
    magic, fingerprint, count = PROFILE_HEADER.unpack_from(data)
    if magic != PROFILE_MAGIC or count > PROFILE_MAX_SITES or \
            len(data) != PROFILE_HEADER.size + count * PROFILE_PAIR.size:
        raise CobolError("invalid or truncated branch profile")
    if fingerprint != key:
        raise CobolError("branch profile does not match this source, compiler and options")
    return list(PROFILE_PAIR.iter_unpack(data[PROFILE_HEADER.size:]))


def branch_profile_key(parts, opts):
    h = hashlib.sha256(PROFILE_MAGIC)
    # Match the exact compiler build as well as expanded COPY/REPLACE tokens.
    with open(__file__, "rb") as f:
        h.update(hashlib.sha256(f.read()).digest())
    for name in ("epoll_spin", "dense_evaluate", "inline_leaves", "inline_single_use"):
        value = opts.get(name, 0)
        h.update(repr((name, int(value))).encode("ascii"))
    for part in parts:
        h.update(repr([(t.kind, t.val) for t in part]).encode("utf-8"))
        h.update(b"\0")
    return h.digest()


class Gen(Numbers, Text, Files, Programs):
    def __init__(self, whole, ws_size, image, opts=None):
        self.opts = opts or {}
        self.profile_ids = {}
        self.profile_path = self.opts.get("profile_generate")
        self.profile_counts = self.opts.get("profile_counts")
        self.profile_active = self.profile_path is not None or self.profile_counts is not None
        self.programs = whole.programs
        self.p = whole.programs[0]
        self.shared = self.p.shared
        self.most_args = max([len(p.using) for p in self.programs] + [
            len(st["args"]) for _, stmts, _, _ in whole.paras for st in walk_statements(stmts or [])
            if st["op"] == "invoke"])
        self.file_blocks = []
        self.cuts = False
        self.relative = False
        self.sorts = []
        self.leave = None
        self.ws_size = ws_size
        self.image = image
        self.out = []
        self.ro = []  # read-only data lines
        self.debug = self.opts.get("debug")  # the source's name, with -g
        self.source_files = [self.debug]
        self.nested = 0
        self.lits = {}  # bytes -> label
        self.nlabel = 0
        self.helpers = set()
        self.para_end = None
        self.loops = []  # (continue_label, break_label) of inline PERFORMs
        self.hidden = 0  # bytes of hidden storage
        self.line = 0
        self.pinned = {}  # Item -> register that holds it inside a loop
        self.cold = []  # code that rarely runs, put behind the paragraph
        self.inspect_room = 0
        self.labels = {}  # paragraph -> its label
        self.taken = set()  # the labels of the programs before
        # only programs with decimal numbers get the optimizations that change
        # the code of the binary-only programs cobasm began with
        self.modern = any(it.kind in ("num", "edited", "aedited") for it in whole.items) or \
            len(self.programs) > 1

    def mkpool(self, regs=None):
        busy = set(self.pinned.values())
        return Pool([r for r in (regs or POOL) if r not in busy])

    # --- emitting
    def e(self, s):
        self.out.append("\t" + s)

    def label(self, name):
        self.out.append(name + ":")

    def new(self, hint="L"):
        self.nlabel += 1
        return ".L%s%d" % (hint, self.nlabel)

    def lit(self, data, align=1):
        key = (data, align)
        if key not in self.lits:
            lab = "LIT%d" % len(self.lits)
            self.lits[key] = lab
            if align > 1:
                self.ro.append(".balign %d" % align)
            self.ro.append("%s:\t.byte %s" % (lab, ",".join(str(b) for b in data) or "0"))
        return self.lits[key]

    def err(self, msg):
        return CobolError(msg, self.line)

    # --- constant folding
    def const(self, e):
        k = e[0]
        if k == "num":
            return e[1]
        if k == "fig" and e[1] == b"0":
            return 0
        if k == "ref":
            r = e[1]
            it = r["item"]
            if it.kind == "bin" and it.const is not None and not r["subs"]:
                return it.const
            if it.kind == "num" and it.const is not None and not r["subs"] and not it.scale \
                    and r["rs"] is None:
                return it.const
            return None
        if k == "neg":
            v = self.const(e[1])
            return None if v is None else -v
        if k == "bin":
            a, b = self.const(e[2]), self.const(e[3])
            if a is None or b is None:
                return None
            if e[1] == "+":
                return a + b
            if e[1] == "-":
                return a - b
            if e[1] == "*":
                return a * b
            if e[1] == "/" and b != 0:
                q = abs(a) // abs(b)
                return q if (a >= 0) == (b >= 0) else -q
        return None

    def is_numeric(self, e):
        k = e[0]
        if k == "num":
            return True
        if k == "ref":
            return e[1]["item"].kind in ("bin", "num") and e[1]["rs"] is None
        if k == "func":
            return e[1] not in self.TEXT_FUNCTIONS
        return k in ("neg", "bin", "dec", "length", "int")

    # --- addressing
    def addr(self, ref, pool):
        """The Mem of a reference and its length: ('c', n) or ('r', reg64)."""
        m, ln = self.address(ref, pool)
        if ref["item"].sym or "at" in ref:
            return m, ln
        # a record that is wherever its pointer says
        r = pool.take()
        self.e("movq %s, %%%s" % (self.pointer(ref["item"]), r))
        if m.base:
            self.e("addq %%%s, %%%s" % (m.base, r))
        return Mem("", m.disp, r, m.index, m.scale), ln

    def address(self, ref, pool):
        it = ref["item"]
        self.line = ref.get("line", self.line)
        if "at" in ref:
            return ref["at"](pool)
        subs = ref["subs"]
        if len(subs) != len(it.dims):
            raise self.err("%s needs %d subscript(s), has %d" % (it.name, len(it.dims), len(subs)))
        disp = it.offset
        dyn = []
        for sub, (stride, _count) in zip(subs, it.dims):
            c = self.const(sub)
            if self.modern and sub[0] == "bin" and sub[1] in "+-" and c is None:
                # T(I + 1) is T(I), a little further on
                k = self.const(sub[3])
                if k is not None and self.is_numeric(sub[2]):
                    disp += (k if sub[1] == "+" else -k) * stride
                    sub = sub[2]
            if c is not None:
                disp += (c - 1) * stride
            else:
                disp -= stride
                dyn.append((sub, stride))
        size = it.size
        length = ("c", size)
        if ref["rs"] is not None:
            c = self.const(ref["rs"])
            if c is not None:
                disp += c - 1
                if ref["rl"] is None:
                    length = ("c", size - (c - 1))
            else:
                disp -= 1
                dyn.append((ref["rs"], 1))
                if ref["rl"] is None:
                    # length is what is left after the start
                    r = pool.take()
                    v = self.ev(ref["rs"], pool)
                    self.e("movq $%d, %%%s" % (size + 1, r))
                    self.sub_from(r, v)
                    self.release(v, pool)
                    length = ("r", r)
            if ref["rl"] is not None:
                c = self.const(ref["rl"])
                if c is not None:
                    length = ("c", c)
                else:
                    v = self.ev(ref["rl"], pool, want_reg=True)
                    length = ("r", v[1])
        if not dyn:
            return Mem(it.sym, disp), length
        base = None
        index = None
        scale = 1
        for sub, stride in dyn:
            if index is None and stride in (1, 2, 4, 8) and sub[0] == "ref" and \
                    sub[1]["item"].kind == "num" and sub[1]["item"] in self.pinned and \
                    not sub[1]["item"].scale:
                index, scale = self.pinned[sub[1]["item"]], stride
                continue
            v = self.ev(sub, pool, want_reg=True)
            r = v[1]
            if index is None and stride in (1, 2, 4, 8):
                index, scale = r, stride
                continue
            if stride in (3, 5, 9):
                self.e("leaq (%%%s,%%%s,%d), %%%s" % (r, r, stride - 1, r))
            elif stride != 1:
                if stride & (stride - 1) == 0:
                    self.e("shlq $%d, %%%s" % (stride.bit_length() - 1, r))
                elif stride % 4 == 0 and index is None and (stride // 4) in (3, 5, 9):
                    s4 = stride // 4
                    self.e("leaq (%%%s,%%%s,%d), %%%s" % (r, r, s4 - 1, r))
                    index, scale = r, 4
                    continue
                else:
                    self.e("imulq $%d, %%%s, %%%s" % (stride, r, r))
            if base is None:
                base = r
            else:
                self.e("addq %%%s, %%%s" % (r, base))
                pool.give(r)
        if base is None and index is not None and scale == 1:
            base, index = index, None
        return Mem(it.sym, disp, base, index, scale), length

    def release_mem(self, m, pool):
        for r in m.regs():
            pool.give(r)

    def release(self, v, pool):
        if v[0] == "reg":
            pool.give(v[1])

    # --- numeric values: ('imm', n) or ('reg', r64)
    def load_item(self, mem, it, r):
        s = it.size
        if s == 8:
            self.e("movq %s, %%%s" % (mem, r))
        elif s == 4:
            if it.signed:
                self.e("movslq %s, %%%s" % (mem, r))
            else:
                self.e("movl %s, %s" % (mem, reg(r, 4)))
        elif s == 2:
            self.e("%s %s, %%%s" % ("movswq" if it.signed else "movzwq", mem, r))
        else:
            self.e("%s %s, %%%s" % ("movsbq" if it.signed else "movzbq", mem, r))

    def ev(self, e, pool, want_reg=False):
        c = self.const(e)
        if c is not None:
            if want_reg:
                r = pool.take()
                self.e("movq $%d, %%%s" % (c, r) if imm_ok(c) else "movabsq $%d, %%%s" % (c, r))
                return ("reg", r)
            return ("imm", c)
        k = e[0]
        if self.modern and not self.is_whole(e):
            return self.ev_any(e, pool)
        if k == "ref":
            ref = e[1]
            it = ref["item"]
            if it.kind == "num":
                return ("reg", self.own(self.load_number(ref, pool), pool))
            if it.kind != "bin":
                raise self.err("%s is not numeric" % it.name)
            if it in self.pinned:
                r = pool.take()
                p = self.pinned[it]
                if it.size == 8:
                    self.e("movq %%%s, %%%s" % (p, r))
                elif it.signed:
                    self.e("movslq %s, %%%s" % (reg(p, 4), r))
                else:
                    self.e("movl %s, %s" % (reg(p, 4), reg(r, 4)))
                return ("reg", r)
            m, _ = self.addr(ref, pool)
            self.release_mem(m, pool)
            r = pool.take()
            self.load_item(m, it, r)
            return ("reg", r)
        if k == "neg":
            v = self.ev(e[1], pool, want_reg=True)
            self.e("negq %%%s" % v[1])
            return v
        if k == "bin":
            op = e[1]
            a = self.ev(e[2], pool, want_reg=True)
            if op == "/":
                b = self.ev(e[3], pool, want_reg=True)
                skip = self.new("dz")
                self.e("testq %%%s, %%%s" % (b[1], b[1]))
                self.e("je %s" % skip)
                self.e("movq %%%s, %%rax" % a[1])
                self.e("cqto")
                self.e("idivq %%%s" % b[1])
                self.e("movq %%rax, %%%s" % a[1])
                self.label(skip)
                self.release(b, pool)
                return a
            b = self.ev(e[3], pool)
            ins = {"+": "addq", "-": "subq", "*": "imulq"}[op]
            if b[0] == "imm" and imm_ok(b[1]):
                self.e("%s $%d, %%%s" % (ins, b[1], a[1]))
            else:
                if b[0] == "imm":
                    t = pool.take()
                    self.e("movabsq $%d, %%%s" % (b[1], t))
                    b = ("reg", t)
                self.e("%s %%%s, %%%s" % (ins, b[1], a[1]))
                self.release(b, pool)
            return a
        if k == "str":
            raise self.err("a string is not a number")
        raise self.err("not a number: %r" % (e,))

    def is_whole(self, e):
        """Can registers do this expression, without a point or a division?"""
        k = e[0]
        if k == "ref":
            it = e[1]["item"]
            return it.kind == "bin" or it.kind == "num" and not it.scale and e[1]["rs"] is None
        if k == "neg":
            return self.is_whole(e[1])
        if k == "bin":
            return e[1] in ("+", "-", "*") and self.is_whole(e[2]) and self.is_whole(e[3])
        return k in ("num", "fig")

    def ev_any(self, e, pool):
        """Any expression, cut to a whole number"""
        def make():
            t = self.temp(18)
            self.assign(t, self.lower(e))
            self.e("movq %s, %%rax" % self.addr(t, self.mkpool())[0])
        self.guarded(pool, make)
        r = pool.take()
        self.e("movq %%rax, %%%s" % r)
        return ("reg", r)

    def sub_from(self, r, v):
        if v[0] == "imm":
            self.e("subq $%d, %%%s" % (v[1], r))
        else:
            self.e("subq %%%s, %%%s" % (v[1], r))

    def store_num(self, ref, v, pool, op="mov"):
        """ref = v (op mov), ref += v (add), ref -= v (sub); v is imm or reg."""
        it = ref["item"]
        if it.kind != "bin":
            raise self.err("%s is not numeric" % it.name)
        if op == "mov" and not it.signed:
            # an unsigned item keeps the absolute value
            if v[0] == "imm":
                v = ("imm", abs(v[1]))
            else:
                t = pool.take()
                self.e("movq %%%s, %%%s" % (v[1], t))
                self.e("negq %%%s" % t)
                self.e("cmovnsq %%%s, %%%s" % (t, v[1]))
                pool.give(t)
        if it in self.pinned:
            p = self.pinned[it]
            s = it.size
            if v[0] == "imm":
                n = v[1] & ((1 << (8 * s)) - 1)
                if s == 8 and n >= 1 << 63:
                    n -= 1 << 64
                if s == 4 and n >= 1 << 31:
                    n -= 1 << 32
                if s == 8 and not imm_ok(n):
                    t = pool.take()
                    self.e("movabsq $%d, %%%s" % (n, t))
                    self.e("%sq %%%s, %%%s" % (op, t, p))
                    pool.give(t)
                elif op == "mov" and n == 0:
                    self.e("xorl %s, %s" % (reg(p, 4), reg(p, 4)))
                else:
                    self.e("%s%s $%d, %s" % (op, SUFFIX[s], n, reg(p, s)))
            else:
                self.e("%s%s %s, %s" % (op, SUFFIX[s], reg(v[1], s), reg(p, s)))
            return
        m, _ = self.addr(ref, pool)
        s = it.size
        ins = op + SUFFIX[s]
        if v[0] == "imm":
            n = v[1]
            n = n & ((1 << (8 * s)) - 1)
            if s == 8 and not imm_ok(n if n < (1 << 63) else n - (1 << 64)):
                t = pool.take()
                self.e("movabsq $%d, %%%s" % (n, t))
                self.e("%s %%%s, %s" % (ins, t, m))
                pool.give(t)
            else:
                if s == 8 and n >= (1 << 63):
                    n -= 1 << 64
                if s == 4 and n >= (1 << 31):
                    n -= 1 << 32
                self.e("%s $%d, %s" % (ins, n, m))
        else:
            self.e("%s %s, %s" % (ins, reg(v[1], s), m))
        self.release_mem(m, pool)

    # --- statements
    def gen_stmts(self, stmts):
        around = self.line
        self.nested += 1
        for st in stmts:
            self.line = st.get("line", self.line)
            if self.debug:
                self.loc(self.line)
            getattr(self, "g_" + st["op"])(st)
        self.nested -= 1
        if self.debug and self.nested:
            self.loc(around)  # the end of an IF or a PERFORM belongs to its first line

    def loc(self, line):
        """With -g: the code from here on comes from this line of the source"""
        if line is None:
            return
        name = getattr(line, "file", None) or self.debug
        if name not in self.source_files:
            self.source_files.append(name)
        self.e(".loc %d %d" % (self.source_files.index(name) + 1, line))

    def g_nop(self, st):
        pass

    def g_stop(self, st):
        if "code" in st:
            t = self.temp(9)
            self.assign(t, self.lower(st["code"]))
            self.e("movl %s, %%edi" % self.addr(t, self.mkpool())[0])
            self.e("jmp _cob_leave")
            return
        self.e("jmp _cob_exit")

    def g_exit_para(self, st):
        self.e("jmp %s" % self.para_end)

    def g_exit_perform(self, st):
        if not self.loops:
            raise self.err("EXIT PERFORM outside an inline PERFORM")
        cont, brk = self.loops[-1]
        self.e("jmp %s" % (cont if st["cycle"] else brk))

    def alnum_src(self, src, pool):
        """('lit', bytes, fill_byte) or ('mem', Mem, length)."""
        k = src[0]
        if k == "str":
            return ("lit", src[1], b" ")
        if k == "fig":
            return ("lit", b"", src[1])
        if k == "all":
            return ("lit", src[1], None)
        if k == "num":
            return ("lit", str(src[1]).encode(), b" ")
        if k == "ref":
            ref = src[1]
            it = ref["item"]
            if self.modern and self.is_number(src):
                return self.number_text(ref, pool)
            if it.const is not None and not ref["subs"] and ref["rs"] is None and it.kind != "bin":
                return ("lit", it.const, b" ")
            m, ln = self.addr(ref, pool)
            return ("mem", m, ln)
        if k == "func":
            return self.function_text(src[1], src[2], pool)
        raise self.err("this expression can't be used here; COMPUTE an item and use that")

    def lit_fill(self, data, fill, n):
        if fill is None:  # ALL literal
            rep = data * (n // max(1, len(data)) + 1)
            return rep[:n]
        if len(data) >= n:
            return data[:n]
        return data + fill * (n - len(data))

    def store_bytes(self, m, data, pool):
        """Store constant bytes at m, in 8/4/2/1 byte pieces."""
        n = len(data)
        if n > 128:
            if len(set(data)) == 1:
                self.rep_fill(m, n, data[0])
            else:
                self.rep_copy(m, Mem(self.lit(bytes(data)), 0), n)
            return
        i = 0
        t = None
        while i < n:
            left = n - i
            if left >= 8:
                q = int.from_bytes(data[i:i + 8], "little")
                if q >= 1 << 63:
                    q -= 1 << 64
                if imm_ok(q):
                    self.e("movq $%d, %s" % (q, m.at(i)))
                else:
                    if t is None:
                        t = pool.take()
                    self.e("movabsq $%d, %%%s" % (q, t))
                    self.e("movq %%%s, %s" % (t, m.at(i)))
                i += 8
            elif left >= 4:
                self.e("movl $%d, %s" % (int.from_bytes(data[i:i + 4], "little"), m.at(i)))
                i += 4
            elif left >= 2:
                self.e("movw $%d, %s" % (int.from_bytes(data[i:i + 2], "little"), m.at(i)))
                i += 2
            else:
                self.e("movb $%d, %s" % (data[i], m.at(i)))
                i += 1
        pool.give(t)

    def copy_bytes(self, dm, sm, n, pool):
        if n > 128:
            self.rep_copy(dm, sm, n)
            return
        t = pool.take()
        i = 0
        while i < n:
            left = n - i
            s = 8 if left >= 8 else 4 if left >= 4 else 2 if left >= 2 else 1
            if s < 8 and n >= 8 and left > 0 and i > 0:
                # finish with one overlapping 8-byte move
                i = n - 8
                s = 8
            self.e("mov%s %s, %s" % (SUFFIX[s], sm.at(i), reg(t, s)))
            self.e("mov%s %s, %s" % (SUFFIX[s], reg(t, s), dm.at(i)))
            i += s
        pool.give(t)

    def lea(self, m, r):
        self.e("leaq %s, %%%s" % (m, r))

    def rep_fill(self, m, n, byte):
        self.lea(m, "rdi")
        self.e("movl $%d, %%ecx" % n)
        self.e("movb $%d, %%al" % byte)
        self.e("rep stosb")

    def rep_copy(self, dm, sm, n):
        if "rsi" in dm.regs() or "rdi" in sm.regs():
            self.e("pushq %%%s" % "rsi")
        self.lea(sm, "rax")
        self.lea(dm, "rdi")
        self.e("movq %rax, %rsi")
        self.e("movl $%d, %%ecx" % n)
        self.e("rep movsb")

    def parallel_moves(self, moves):
        """moves: list of (dst_reg, src) where src is ('reg', r), ('imm', n) or ('lea', Mem)."""
        pending = [(d, s) for d, s in moves if not (s[0] == "reg" and s[1] == d)]
        # register sources must be moved before anything overwrites them
        while pending:
            srcregs = set()
            for d, s in pending:
                if s[0] == "reg":
                    srcregs.add(s[1])
                elif s[0] == "lea":
                    srcregs.update(s[1].regs())
            for k, (d, s) in enumerate(pending):
                if d not in srcregs:
                    self.emit_move(d, s)
                    pending.pop(k)
                    break
            else:
                d, s = pending[0]
                # break the cycle through rax
                self.e("movq %%%s, %%rax" % d)
                pending = [(dd, ("reg", "rax") if ss[0] == "reg" and ss[1] == d else
                            ("lea", self.sub_reg(ss[1], d, "rax")) if ss[0] == "lea" else ss)
                           for dd, ss in pending]

    @staticmethod
    def sub_reg(m, old, new):
        return Mem(m.sym, m.disp, new if m.base == old else m.base,
                   new if m.index == old else m.index, m.scale)

    def emit_move(self, d, s):
        if s[0] == "reg":
            self.e("movq %%%s, %%%s" % (s[1], d))
        elif s[0] == "imm":
            n = s[1]
            if n == 0:
                self.e("xorl %s, %s" % (reg(d, 4), reg(d, 4)))
            elif imm_ok(n):
                self.e("movq $%d, %%%s" % (n, d))
            else:
                self.e("movabsq $%d, %%%s" % (n, d))
        else:
            self.lea(s[1], d)

    def move_alnum(self, dst, src, pool):
        s = self.alnum_src(src, pool)
        dm, dl = self.addr(dst, pool)
        if dl[0] == "c":
            n = dl[1]
            if n <= 0:
                return
            if s[0] == "lit":
                self.store_bytes(dm, self.lit_fill(s[1], s[2], n), pool)
                return
            sm, sl = s[1], s[2]
            if sl[0] == "c":
                k = min(n, sl[1])
                if k > 0:
                    self.copy_bytes(dm, sm, k, pool)
                if n > k:
                    self.store_bytes(dm.at(k), b" " * (n - k), pool)
                return
            dl = ("imm", n)
        else:
            dl = ("reg", dl[1])
        if s[0] == "lit":
            if s[2] is None and len(s[1]) > 1:
                self.helpers.add("repeat")
                self.parallel_moves([("rdi", ("lea", dm)), ("rcx", dl),
                                     ("rsi", ("lea", Mem(self.lit(s[1]), 0))), ("rdx", ("imm", len(s[1])))])
                self.e("call _cob_repeat")
                return
            if s[2] is None:
                s = ("lit", b"", s[1])
            data = s[1] if s[1] else s[2]
            sm, sl = Mem(self.lit(data), 0), ("imm", len(data))
            if s[2] != b" " and not s[1]:
                # figurative: repeat it over the whole target
                self.helpers.add("fill")
                self.parallel_moves([("rdi", ("lea", dm)), ("rcx", dl), ("rax", ("imm", data[0]))])
                self.e("call _cob_fill")
                return
        else:
            sm, sl = s[1], s[2]
            sl = ("imm", sl[1]) if sl[0] == "c" else ("reg", sl[1])
        dl = dl if dl[0] != "c" else ("imm", dl[1])
        self.helpers.add("move")
        self.parallel_moves([("rdi", ("lea", dm)), ("rdx", dl), ("rsi", ("lea", sm)), ("rcx", sl)])
        self.e("call _cob_move")

    def g_block(self, st):
        self.gen_stmts(st["body"])

    def g_add(self, st):
        if not self.plain_arith(st):
            self.arith(st)
            return
        for dst in st["dst"]:
            pool = self.mkpool()
            v = self.ev(st["expr"], pool)
            if v[0] == "imm":
                n = v[1] * st["sign"]
                if n == 0:
                    continue
                self.store_num(dst, ("imm", n), pool, op="add")
            else:
                self.store_num(dst, v, pool, op="add" if st["sign"] > 0 else "sub")

    def g_compute(self, st):
        if not self.plain_arith(st):
            self.arith(st)
            return
        for dst in st["dst"]:
            pool = self.mkpool()
            e = st["expr"]
            if e[0] == "bin" and self.contains_div(e[2]) or self.contains_div(e[3] if e[0] == "bin" else ("num", 0)):
                raise self.err("division inside a larger expression is not supported")
            if e[0] == "bin" and e[1] == "/":
                self.gen_divide(dst, e[2], e[3], None, pool)
                continue
            v = self.ev(e, pool)
            self.store_num(dst, v, pool)

    def contains_div(self, e):
        if e[0] == "bin":
            return e[1] == "/" or self.contains_div(e[2]) or self.contains_div(e[3])
        if e[0] == "neg":
            return self.contains_div(e[1])
        return False

    def g_update(self, st):
        if not self.plain_arith(st):
            self.arith(st)
            return
        for dst in st["dst"]:
            e = st["fn"](("ref", dst))
            self.g_compute({"op": "compute", "dst": [dst], "expr": e})

    def g_divide(self, st):
        if not self.plain_arith(st):
            self.arith(st)
            return
        for dst in st["dst"]:
            self.gen_divide(dst, st["num"], st["den"], st["rem"], self.mkpool())

    def gen_divide(self, dst, num, den, rem, pool):
        a = self.ev(num, pool, want_reg=True)
        b = self.ev(den, pool, want_reg=True)
        skip = self.new("dz")
        self.e("testq %%%s, %%%s" % (b[1], b[1]))
        self.e("je %s" % skip)
        self.e("movq %%%s, %%rax" % a[1])
        self.e("cqto")
        self.e("idivq %%%s" % b[1])
        self.e("movq %%rax, %%%s" % a[1])
        self.e("movq %%rdx, %%%s" % b[1])
        self.store_num(dst, a, pool)
        if rem is not None:
            self.store_num(rem, b, pool)
        self.label(skip)

    def g_set_true(self, st):
        for _, cn, subs in st["conds"]:
            lo, _hi = cn.values[0]
            if st.get("false"):
                if cn.false is None:
                    raise self.err("%s has no WHEN SET TO FALSE" % cn.name)
                lo = cn.false
            ref = {"item": cn.parent, "subs": subs, "rs": None, "rl": None, "line": self.line}
            self.g_move({"src": lo, "dst": [ref]})

    def g_convert(self, st):
        pool = self.mkpool()
        if "table" in st:
            a = b = b""
        else:
            a = self.lit_bytes(st["from"])
            b = self.lit_bytes(st["to"])
        if len(b) == 1 and len(a) > 1:
            b = b * len(a)
        if len(a) != len(b):
            raise self.err("INSPECT CONVERTING needs strings of equal length")
        table = bytearray(range(256))
        seen = set()
        for x, y in zip(a, b):
            if x not in seen:
                table[x] = y
                seen.add(x)
        tab = self.lit(st.get("table") or bytes(table))
        m, ln = self.addr(st["dst"], pool)
        self.helpers.add("convert")
        if st.get("before"):
            at, size = self.slot(), self.slot()
            self.parallel_moves([("rsi", ("lea", m)),
                                 ("rcx", ("imm", ln[1]) if ln[0] == "c" else ("reg", ln[1]))])
            self.e("movq %%rsi, %s" % at)
            self.e("movq %%rcx, %s" % size)
            self.region(st["before"], at, size)
            self.e("movq %s, %%rdi" % at)
            self.e("movq %s, %%rcx" % size)
            self.lea(Mem(tab, 0), "rsi")
            self.e("call _cob_convert")
            return
        ln = ("imm", ln[1]) if ln[0] == "c" else ("reg", ln[1])
        self.parallel_moves([("rdi", ("lea", m)), ("rcx", ln), ("rsi", ("lea", Mem(tab, 0)))])
        self.e("call _cob_convert")

    def lit_bytes(self, x):
        if x[0] == "str":
            return x[1]
        if x[0] == "ref" and x[1]["item"].const is not None and x[1]["item"].kind != "bin" \
                and not x[1]["subs"] and x[1]["rs"] is None:
            return x[1]["item"].const
        if x[0] == "fig":
            return x[1]
        raise self.err("INSPECT CONVERTING takes literals or constants")

    def g_display(self, st):
        self.helpers.add("display")
        for x in st["items"]:
            pool = self.mkpool()
            if x[0] == "length":
                x = ("str", b"%d" % self.length_of(x[1]).a) if self.length_of(x[1]).k == "c" else x
            if x[0] in ("func", "length") and self.is_numeric(x):
                self.display_function(x)
                continue
            if self.is_number(x) and x[1]["item"].kind == "num":
                self.display_number(x[1])
                continue
            if x[0] == "ref" and x[1]["item"].kind == "bin":
                it = x[1]["item"]
                v = self.ev(x, pool, want_reg=True)
                self.parallel_moves([("rax", v), ("rcx", ("imm", it.digits)),
                                     ("rdx", ("imm", 1 if it.signed else 0))])
                self.e("call _cob_dnum")
                continue
            s = self.alnum_src(x, pool)
            if s[0] == "lit":
                data = s[1] if s[1] else s[2]
                if not data:
                    continue
                self.parallel_moves([("rsi", ("lea", Mem(self.lit(data), 0))),
                                     ("rcx", ("imm", len(data)))])
            else:
                ln = ("imm", s[2][1]) if s[2][0] == "c" else ("reg", s[2][1])
                self.parallel_moves([("rsi", ("lea", s[1])), ("rcx", ln)])
            self.e("call _cob_dput")
        if st["nl"]:
            self.e("call _cob_dnl")
        self.e("movl $%d, %%edi" % st["fd"])
        self.e("call _cob_dflush")

    def display_number(self, ref):
        it = ref["item"]
        n, scale = it.digits, it.scale
        if it.enc == "comp5" and it.sym == "WS":
            n, scale = DISPLAY_DIGITS[it.size], 0  # GnuCOBOL shows the integer in it
        if it.const is not None and not ref["subs"]:
            text = "%0*d" % (n, abs(it.const))
            if scale:
                text = text[:-scale] + "." + text[-scale:]
            if it.signed:
                sign = "-" if it.const < 0 else "+"
                text = text + sign if it.sign_sep and not it.sign_lead else sign + text
            self.lea(Mem(self.lit(text.encode()), 0), "rsi")
            self.e("movl $%d, %%ecx" % len(text))
            self.e("call _cob_dput")
            return
        if it.raw and it.enc == "disp":
            self.display_bytes(ref)
            return
        v = self.load_number(ref, self.mkpool())
        self.set_reg("rax", v)
        self.e("movl $%d, %%ecx" % n)
        self.set_reg("r8", ("imm", scale))
        self.set_reg("rdx", ("imm", 0 if not it.signed else
                             2 if it.sign_sep and not it.sign_lead else 1))
        self.helpers.add("dfix")
        self.e("call _cob_dfix")

    def display_bytes(self, ref):
        """DISPLAY of PIC 9 storage shows its bytes, valid digits or not."""
        it = ref["item"]
        n = it.pdigits
        pool = self.mkpool()
        m, _ = self.addr(ref, pool)
        sep_lead = it.sign_sep and it.sign_lead
        if not it.signed and not it.scale:
            self.lea(m, "rsi")
            self.e("movl $%d, %%ecx" % n)
            self.e("call _cob_dput")
            return
        buf = self.buffer(n + 3)
        first = m.at(1) if sep_lead else m
        whole = n - it.scale
        at = 1
        if whole:
            self.copy_bytes(buf.at(1), first, whole, pool)
            at += whole
        if it.scale:
            self.e("movb $46, %s" % buf.at(at))
            self.copy_bytes(buf.at(at + 1), first.at(whole), it.scale, pool)
            at += 1 + it.scale
        start = 1
        if it.signed:
            trail = it.sign_sep and not it.sign_lead
            to = buf.at(at) if trail else buf
            if it.sign_sep:
                self.e("movb %s, %%al" % (m if sep_lead else m.at(n)))
                minus = self.new("neg")
                self.e("cmpb $45, %al")
                self.e("je %s" % minus)
                self.e("movb $43, %al")
                self.label(minus)
            else:
                # the sign is in a digit: p to y are -0 to -9
                k = 1 if it.sign_lead else at - 1
                if it.sign_lead and not whole:
                    k = 2
                pos, fine = self.new("pos"), self.new("ok")
                self.e("movzbl %s, %%edx" % buf.at(k))
                self.e("movb $43, %al")
                self.e("leal -112(%rdx), %ecx")
                self.e("cmpl $10, %ecx")
                self.e("jae %s" % pos)
                self.e("movb $45, %al")
                self.e("subl $64, %edx")
                self.label(pos)
                self.e("cmpb $32, %dl")
                self.e("je %s" % fine)
                self.e("leal -48(%rdx), %ecx")
                self.e("cmpl $10, %ecx")
                self.e("jb %s" % fine)
                self.e("movb $48, %dl")
                self.label(fine)
                self.e("movb %%dl, %s" % buf.at(k))
            self.e("movb %%al, %s" % to)
            if trail:
                at += 1
            else:
                start = 0
        self.lea(buf.at(start), "rsi")
        self.e("movl $%d, %%ecx" % (at - start))
        self.e("call _cob_dput")

    def display_function(self, x):
        f = self.lower(x)
        scale = 0
        while 10 ** scale % f.d and scale < 18:
            scale += 1
        same = [a for a in (x[2] if x[0] == "func" else ()) if self.is_number(a)]
        t = self.temp(18, scale)
        if x[0] == "func" and x[1] in ("ABS", "MAX", "MIN") and same:
            like = same[0][1]["item"]
            t["item"].signed = like.signed
            if len(same) < len(x[2]) or \
                    len({(a[1]["item"].digits, a[1]["item"].scale, a[1]["item"].signed) for a in same}) > 1:
                # it would look like the item it was found in
                raise self.err("DISPLAY FUNCTION %s of items with different PICTUREs is not supported; "
                               "MOVE it to an item first" % x[1])
            t["item"].digits = self.text_digits(like) if like.kind == "num" else like.digits
        else:
            digits = 8 if x[1] == "DATE-OF-INTEGER" else 9 if max(abs(f.n.lo), abs(f.n.hi)) < 1 << 60 else 18
            t["item"].digits, t["item"].signed = digits, False
            if f.n.lo < 0:
                # GnuCOBOL shows a minus, and no plus
                t["item"].signed = True
                self.assign(t, f)
                plus = self.new("plus")
                self.e("cmpq $0, %s" % self.addr(t, self.mkpool())[0])
                self.e("jge %s" % plus)
                self.parallel_moves([("rsi", ("lea", Mem(self.lit(b"-"), 0))), ("rcx", ("imm", 1))])
                self.e("call _cob_dput")
                self.label(plus)
                f = self.lower(("func", "ABS", [("ref", t)]))
                t = self.temp(18, scale)
                t["item"].digits, t["item"].signed = digits, False
        self.assign(t, f)
        self.display_number(t)

    def flush_display(self):
        pass

    def g_call(self, st):
        name = st["name"]
        if name not in SYSCALLS:
            raise self.err("CALL \"%s\": cobasm has no C library; it knows %s"
                           % (name, ", ".join(sorted(SYSCALLS))))
        nr, nargs, post = SYSCALLS[name]
        args = st["args"]
        if len(args) != nargs:
            raise self.err("CALL \"%s\" takes %d argument(s), has %d" % (name, nargs, len(args)))
        pool = self.mkpool(["rbx", "rbp", "r12", "r13", "r14", "r15", "r11", "rcx"])
        moves = []
        for k, (mode, a) in enumerate(args):
            if mode == "val":
                if not self.is_numeric(a):
                    raise self.err("BY VALUE needs a number")
                moves.append((ARGREGS[k], self.ev(a, pool)))
            else:
                if a[0] == "ref":
                    m, _ = self.addr(a[1], pool)
                else:
                    data = a[1] if a[0] == "str" else str(a[1]).encode() if a[0] == "num" else a[1]
                    m = Mem(self.lit(data + b"\0"), 0)
                moves.append((ARGREGS[k], ("lea", m)))
        if name in ("send", "recv"):
            moves += [("r8", ("imm", 0)), ("r9", ("imm", 0))]
        self.parallel_moves(moves)
        if name == "epoll_wait" and self.opts.get("epoll_spin"):
            # poll a few times before sleeping: a server that drains its
            # events quickly then skips the sleep and wake-up that would
            # follow (the result is the same as one blocking call)
            last = self.new("ew")
            done = self.new("ewd")
            top = self.new("ews")
            self.e("movq %r10, %rbx")
            self.e("testq %rbx, %rbx")
            self.e("je %s" % last)
            self.e("movl $%d, %%ebp" % self.opts["epoll_spin"])
            self.label(top)
            self.e("xorl %r10d, %r10d")
            self.e("movl $232, %eax")
            self.e("syscall")
            self.e("testq %rax, %rax")
            self.e("jne %s" % done)
            self.e("decl %ebp")
            self.e("jne %s" % top)
            self.e("movq %rbx, %r10")
            self.label(last)
            self.e("movl $232, %eax")
            self.e("syscall")
            self.label(done)
        else:
            self.e("movl $%d, %%eax" % nr)
            self.e("syscall")
        if post == "affinity":
            # the C library zeroes the rest of the mask and returns 0
            done = self.new("af")
            self.e("testq %rax, %rax")
            self.e("js %s" % done)
            self.e("movq %rsi, %rcx")
            self.e("subq %rax, %rcx")
            self.e("jbe 1f")
            self.e("leaq (%rdx,%rax), %rdi")
            self.e("xorl %eax, %eax")
            self.e("rep stosb")
            self.e("1:")
            self.e("xorl %eax, %eax")
            self.label(done)
        # errors come back as -errno; the C library returns -1
        self.e("movq $-1, %rdx")
        self.e("cmpq $-4095, %rax")
        self.e("cmovaeq %rdx, %rax")
        if st["ret"] is not None and st["ret"]["item"].kind != "bin":
            slot = self.slot()
            self.e("movq %%rax, %s" % slot)
            self.assign(st["ret"], Frac(Int("hid", slot, None, -(1 << 62), 1 << 62)))
        elif st["ret"] is not None:
            p2 = self.mkpool(["rbx", "rbp", "r12", "r13", "r14", "r15", "r11", "rcx"])
            self.store_num(st["ret"], ("reg", "rax"), p2)

    # --- control flow
    def index_profile_ifs(self, p):
        # Assign IDs in source/AST order after the existing inlining passes,
        # before profile-guided emission can visit branches in a different order.
        # A shared inline AST node intentionally aggregates its executions.
        for _, stmts, _, _ in p.paras:
            for st in walk_statements(stmts or []):
                if st["op"] == "if" and id(st) not in self.profile_ids:
                    self.profile_ids[id(st)] = len(self.profile_ids)
        if len(self.profile_ids) > PROFILE_MAX_SITES:
            raise self.err("too many branch profile sites")

    def profile_hit(self, site, truth):
        offset = PROFILE_HEADER.size + PROFILE_PAIR.size * site + (0 if truth else 8)
        # Statement boundaries have no live scratch registers; pinned registers
        # are callee-saved. MAP_SHARED and LOCK preserve counts across fork().
        self.e("movq BRANCH_PROFILE_PTR(%rip), %rax")
        self.e("lock incq %d(%%rax)" % offset)

    def g_if_profile(self, st, site):
        if self.profile_path is not None:
            lelse, lend = self.new("else"), self.new("fi")
            self.jump(st["cond"], False, lelse)
            self.profile_hit(site, True)
            self.gen_stmts(st["then"])
            self.e("jmp %s" % lend)
            self.label(lelse)
            self.profile_hit(site, False)
            self.gen_stmts(st["else"])
            self.label(lend)
            return True
        if site >= len(self.profile_counts):
            raise self.err("branch profile has too few sites")
        true, false = self.profile_counts[site]
        # Only move a genuinely cold nonempty arm. All other IFs keep
        # the original code generation and ordering.
        rare_true = true + false >= 32 and 4 * true < false and st["then"]
        rare_false = true + false >= 32 and 4 * false < true and st["else"]
        if not (rare_true or rare_false):
            return False
        cold_label, join = self.new("ifcold"), self.new("ifjoin")
        self.jump(st["cond"], bool(rare_true), cold_label)
        self.gen_stmts(st["else"] if rare_true else st["then"])
        self.label(join)
        hot = self.out
        self.out = []
        self.label(cold_label)
        self.gen_stmts(st["then"] if rare_true else st["else"])
        self.e("jmp %s" % join)
        self.cold += self.out
        self.out = hot
        return True

    def g_if(self, st):
        if self.profile_active and self.g_if_profile(st, self.profile_ids[id(st)]):
            return
        lelse = self.new("else")
        self.jump(st["cond"], False, lelse)
        self.gen_stmts(st["then"])
        if st["else"]:
            lend = self.new("fi")
            self.e("jmp %s" % lend)
            self.label(lelse)
            self.gen_stmts(st["else"])
            self.label(lend)
        else:
            self.label(lelse)

    def g_evaluate(self, st):
        if self.opts.get("dense_evaluate") and self.g_dense_evaluate(st):
            return
        subj = st["subj"]
        lend = self.new("esac")
        for objs, body in st["whens"]:
            lnext = self.new("when")
            if objs is not None:
                lbody = self.new("then")
                conds = [self.when_cond(subj, o) for o in objs]
                for c in conds[:-1]:
                    if c is True:
                        self.e("jmp %s" % lbody)
                    else:
                        self.jump(c, True, lbody)
                last = conds[-1]
                if last is not True:
                    self.jump(last, False, lnext)
                self.label(lbody)
            self.gen_stmts(body)
            self.e("jmp %s" % lend)
            self.label(lnext)
        self.label(lend)

    def g_dense_evaluate(self, st):
        """Compile dense, disjoint integer WHEN literals to a jump table.

        Ranges, ANY, NOT, nonconstant expressions and overlapping values use
        the normal ordered comparison path. The subject is restricted to
        a numeric data item, and the table is bounded in size.
        """
        subj = st["subj"]
        if subj[0] != "ref" or not self.is_numeric(subj):
            return False
        ref = subj[1]
        item = ref["item"]
        # Restrict to a scalar native binary integer. In particular, do not
        # truncate fractional DISPLAY/COMP-3 subjects or unsigned 64-bit values.
        if (item.kind != "bin" or item.scale or ref["subs"] or
                (item.size == 8 and not item.signed)):
            return False
        values = {}
        default = None
        bodies = []
        for objs, body in st["whens"]:
            label = self.new("densewhen")
            if objs is None:
                if default is not None:
                    return False
                default = label
            else:
                if default is not None:
                    return False
                for obj in objs:
                    if obj[0] != "val" or obj[1] or obj[3] is not None:
                        return False
                    if obj[2][0] != "num" and not (obj[2][0] == "neg" and obj[2][1][0] == "num"):
                        return False
                    val = self.const(obj[2])
                    if val is None or val in values or not imm_ok(val):
                        return False
                    values[val] = label
            bodies.append((label, body))
        if len(values) < 4:
            return False
        lo, hi = min(values), max(values)
        span = hi - lo + 1
        if span > 256 or len(values) * 2 < span:
            return False
        done = self.new("denseend")
        default = default or done
        table = self.new("densetable")
        self.ro.append(".balign 8")
        self.ro.append(table + ":")
        self.ro.extend(".quad " + values.get(n, default) for n in range(lo, hi + 1))
        pool = self.mkpool()
        v = self.ev(subj, pool, want_reg=True)[1]
        if lo:
            self.e("subq $%d, %%%s" % (lo, v))
        # Unsigned comparison also rejects values below lo after subtraction.
        self.e("cmpq $%d, %%%s" % (span - 1, v))
        self.e("ja %s" % default)
        self.e("jmp *%s(,%%%s,8)" % (table, v))
        for label, body in bodies:
            self.label(label)
            self.gen_stmts(body)
            self.e("jmp %s" % done)
        self.label(done)
        return True

    def when_cond(self, subj, obj):
        if obj[0] == "also":
            out = True
            for s, o in zip(subj[1], obj[1]):
                c = self.when_cond(s, o)
                out = c if out is True else out if c is True else ("and", out, c)
            return out
        if obj[0] == "any":
            return True
        if subj[0] == "truth":
            a, b = subj[1], obj[1]
            return ("or", ("and", a, b), ("and", ("not", a), ("not", b)))
        if obj[0] == "cond":
            c = obj[1]
            return c if subj[0] == "true" else ("not", c)
        _, neg, lo, hi = obj
        if hi is None:
            c = ("rel", "=", subj, lo)
        else:
            c = ("and", ("rel", ">=", subj, lo), ("rel", "<=", subj, hi))
        return ("not", c) if neg else c

    def g_goto(self, st):
        if st["on"] is None:
            self.e("jmp %s" % self.para_label(st["names"][0]))
            return
        for k, name in enumerate(st["names"], 1):
            self.jump(("rel", "=", st["on"], ("num", k)), True, self.para_label(name))

    def g_exit_section(self, st):
        self.e("jmp %s" % self.section_end)

    def g_sentence(self, st):
        keep, self.sentence_end = self.sentence_end, self.new("dot")
        self.gen_stmts(st["body"])
        self.label(self.sentence_end)
        self.sentence_end = keep

    def g_next_sentence(self, st):
        self.e("jmp %s" % self.sentence_end)

    def g_inlined(self, st):
        """A paragraph in the place of its PERFORM"""
        keep = self.para_end, self.loops
        self.para_end, self.loops = self.new("end"), []
        self.gen_stmts(st["body"])
        self.label(self.para_end)
        self.para_end, self.loops = keep

    def call_para(self, name, thru=None):
        if not self.linear:
            self.e("call %s" % self.para_label(name))
            return
        # the paragraph where this ends looks for its number on the stack
        self.e("pushq $%d" % self.return_at(thru or name))
        self.e("call %s" % self.para_label(name))
        self.pop(None)

    def return_at(self, name):
        return self.ends_at.setdefault(name, len(self.ends_at) + 1)

    def loop_step(self, st):
        var = st["var"]
        self.g_add({"op": "add", "dst": [var], "expr": st["by"], "sign": 1})

    def g_perform_modern(self, st):
        """The loops of a program with decimal numbers: the test at the end is
        the one that runs"""
        kind = st["kind"]
        inline = not st["target"]
        ltop, lcont, lbrk = self.new("loop"), self.new("next"), self.new("done")
        pins = self.pin_loop(st) if inline else []

        def run_body():
            if inline:
                self.loops.append((lcont, lbrk))
                self.gen_stmts(st["body"])
                self.loops.pop()
            else:
                self.call_para(st["target"], st.get("thru"))
        if kind == "times":
            slot = self.slot()
            pool = self.mkpool()
            v = self.ev(st["count"], pool, want_reg=True)
            self.e("movq %%%s, %s" % (v[1], slot))
            self.e("testq %%%s, %%%s" % (v[1], v[1]))
            self.e("jle %s" % lbrk)
            self.label(ltop)
            run_body()
            self.label(lcont)
            self.e("decq %s" % slot)
            self.e("jne %s" % ltop)
        else:
            if kind == "varying":
                self.g_compute({"op": "compute", "dst": [st["var"]], "expr": st["from"]})
            if not st["after"]:
                self.jump(st["cond"], True, lbrk)
            self.label(ltop)
            run_body()
            self.label(lcont)
            if st["after"]:
                self.jump(st["cond"], True, lbrk)
            if kind == "varying":
                self.loop_step(st)
            if st["after"]:
                self.e("jmp %s" % ltop)
            else:
                self.jump(st["cond"], False, ltop)
        self.label(lbrk)
        self.unpin(pins)

    # --- SEARCH
    def g_search(self, st):
        ix = ("ref", st["ix"])
        count = ("num", st["table"].occurs)
        top, end, out = self.new("srch"), self.new("atend"), self.new("done")
        if st["all"]:
            self.search_all(st, end, out)
        else:
            self.label(top)
            self.jump(("rel", ">", ix, count), True, end)
            self.jump(("rel", "<", ix, ("num", 1)), True, end)
            for cond, body in st["whens"]:
                nxt = self.new("when")
                self.jump(cond, False, nxt)
                self.gen_stmts(body)
                self.e("jmp %s" % out)
                self.label(nxt)
            for r in [st["ix"]] + ([st["also"]] if st["also"] else []):
                self.g_add({"op": "add", "dst": [r], "expr": ("num", 1), "sign": 1})
            self.e("jmp %s" % top)
        self.label(end)
        self.gen_stmts(st["over"] or [])
        self.label(out)

    def search_all(self, st, end, out):
        """A binary search, on the keys that WHEN compares"""
        cond, body = st["whens"][0]
        if len(st["whens"]) != 1:
            raise self.err("SEARCH ALL takes one WHEN")
        ix = ("ref", st["ix"])
        keys = {name: up for up, name in st["table"].key or ()}
        tests = []

        def flat(c):
            if c[0] == "and":
                flat(c[1])
                flat(c[2])
                return
            if c[0] == "cond":
                c = self.cond_expand(c)
            if c[0] != "rel" or c[1] != "=":
                raise self.err("SEARCH ALL compares keys with =")
            for a, b in ((c[2], c[3]), (c[3], c[2])):
                if a[0] == "ref" and a[1]["item"].name in keys and a[1]["subs"]:
                    tests.append((list(keys).index(a[1]["item"].name), keys[a[1]["item"].name], a, b))
                    return
            raise self.err("SEARCH ALL compares the table's KEY items")
        flat(cond)
        tests.sort(key=lambda t: t[0])
        lo, hi = self.temp(9), self.temp(9)
        self.assign(lo, Frac(ic(1)))
        self.assign(hi, Frac(ic(st["table"].occurs)))
        top, less, more = self.new("srch"), self.new("less"), self.new("more")
        self.label(top)
        rlo, rhi = ("ref", lo), ("ref", hi)
        self.jump(("rel", ">", rlo, rhi), True, end)
        self.g_compute({"op": "compute", "dst": [st["ix"]],
                        "expr": ("bin", "/", ("bin", "+", rlo, rhi), ("num", 2))})
        for _, up, a, b in tests:
            self.jump(("rel", "<", a, b), True, less if up else more)
            self.jump(("rel", ">", a, b), True, more if up else less)
        self.gen_stmts(body)
        self.e("jmp %s" % out)
        self.label(less)
        self.assign(lo, self.lower(("bin", "+", ix, ("num", 1))))
        self.e("jmp %s" % top)
        self.label(more)
        self.assign(hi, self.lower(("bin", "-", ix, ("num", 1))))
        self.e("jmp %s" % top)

    def g_perform(self, st):
        if self.modern and st["kind"] != "once":
            self.g_perform_modern(st)
            return
        kind = st["kind"]
        if st["target"]:
            body = lambda: self.call_para(st["target"], st.get("thru"))
            inline = False
        else:
            body = None
            inline = True
        ltop = self.new("loop")
        lcont = self.new("next")
        lbrk = self.new("done")

        def run_body():
            if inline:
                self.loops.append((lcont, lbrk))
                self.gen_stmts(st["body"])
                self.loops.pop()
            else:
                body()

        if kind == "once":
            run_body()
            self.label(lcont)
            self.label(lbrk)
            return
        if kind == "times":
            slot = self.hidden_slot(8)
            pool = self.mkpool()
            v = self.ev(st["count"], pool, want_reg=True)
            self.e("movq %%%s, %s" % (v[1], slot))
            self.label(ltop)
            self.e("decq %s" % slot)
            self.e("js %s" % lbrk)
            run_body()
            self.label(lcont)
            self.e("jmp %s" % ltop)
            self.label(lbrk)
            return
        if inline and kind == "until" and not st["after"] and self.scan_loop(st):
            return
        pins = self.pin_loop(st) if inline else []
        if kind == "varying":
            pool = self.mkpool()
            v = self.ev(st["from"], pool)
            self.store_num(st["var"], v, pool)
        if st["after"]:
            self.label(ltop)
            run_body()
            self.label(lcont)
            if kind == "varying":
                pool = self.mkpool()
                v = self.ev(st["by"], pool)
                self.store_num(st["var"], v, pool, op="add")
            self.jump(st["cond"], False, ltop)
            self.label(lbrk)
            self.unpin(pins)
            return
        self.label(ltop)
        self.jump(st["cond"], True, lbrk)
        run_body()
        self.label(lcont)
        if kind == "varying":
            pool = self.mkpool()
            v = self.ev(st["by"], pool)
            self.store_num(st["var"], v, pool, op="add")
        self.e("jmp %s" % ltop)
        self.label(lbrk)
        self.unpin(pins)

    # --- scans: PERFORM UNTIL X(V:1) = c OR ... ADD 1 TO V, 16 bytes at a time
    def byte_const(self, e):
        if e[0] == "str" and len(e[1]) == 1:
            return e[1][0]
        if e[0] == "fig" and len(e[1]) == 1:
            return e[1][0]
        if e[0] == "ref":
            it = e[1]["item"]
            if it.kind != "bin" and it.const is not None and len(it.const) == 1 \
                    and not e[1]["subs"] and e[1]["rs"] is None:
                return it.const[0]
        return None

    def scan_loop(self, st):
        body = st["body"]
        if len(body) != 1 or body[0]["op"] != "add" or body[0]["sign"] != 1 \
                or len(body[0]["dst"]) != 1 or self.const(body[0]["expr"]) != 1:
            return False
        vref = body[0]["dst"][0]
        v = vref["item"]
        if v.kind != "bin" or v.size not in (4, 8) or vref["subs"] or vref["rs"] is not None:
            return False
        terms = []

        def flat(c):
            if c[0] == "or":
                flat(c[1])
                flat(c[2])
            else:
                terms.append(c)
        flat(st["cond"])
        chars = []
        limit = None
        target = None

        def is_v(e):
            return e[0] == "ref" and e[1]["item"] is v and not e[1]["subs"] and e[1]["rs"] is None

        def uses_v(e):
            if isinstance(e, dict):
                return e.get("item") is v or any(uses_v(x) for x in e.values())
            if isinstance(e, (list, tuple)):
                return any(uses_v(x) for x in e)
            return False

        for t in terms:
            if t[0] != "rel":
                return False
            _, op, a, b = t
            if op == ">" and is_v(a) and self.is_numeric(b) and not uses_v(b) and limit is None:
                limit = b
                continue
            if op != "=":
                return False
            if self.byte_const(a) is not None:
                a, b = b, a
            c = self.byte_const(b)
            if c is None or a[0] != "ref":
                return False
            r = a[1]
            it = r["item"]
            if it.kind == "bin" or r["subs"] or r["rs"] is None or not is_v(r["rs"]) \
                    or r["rl"] is None or self.const(r["rl"]) != 1:
                return False
            if target is None:
                target = it
            elif target is not it:
                return False
            if c not in chars:
                chars.append(c)
        if target is None or not 1 <= len(chars) <= 4:
            return False
        # base: the address of X(V:1) is base + V
        pool = self.mkpool()
        vv = self.ev(("ref", vref), pool, want_reg=True)
        cur = vv[1]
        lim = None
        done = self.new("scand")
        found = self.new("scanf")
        top = self.new("scan")
        base = "WS+%d" % (target.offset - 1)
        if limit is not None:
            lv = self.ev(limit, pool, want_reg=True)
            lim = lv[1]
            # V past the limit already: the loop does not run
            self.e("cmpq %%%s, %%%s" % (lim, cur))
            self.e("jg %s" % done)
            self.e("incq %%%s" % lim)  # the first V that stops the loop
        p = pool.take()
        self.e("leaq %s(%%%s), %%%s" % (base, cur, p))
        consts = [self.lit(bytes([c]) * 16, 16) for c in chars]
        self.label(top)
        self.e("movdqu (%%%s), %%xmm0" % p)
        for k, lab in enumerate(consts):
            dst = "%%xmm%d" % (k + 1)
            self.e("movdqa %%xmm0, %s" % dst)
            self.e("pcmpeqb %s(%%rip), %s" % (lab, dst))
        for k in range(2, len(consts) + 1):
            self.e("por %%xmm%d, %%xmm1" % k)
        self.e("pmovmskb %xmm1, %eax")
        self.e("testl %eax, %eax")
        self.e("jne %s" % found)
        self.e("addq $16, %%%s" % p)
        if lim is not None:
            # stop once a whole block lies past the limit
            t = pool.take()
            self.e("leaq %s(%%%s), %%%s" % (base, lim, t))
            self.e("cmpq %%%s, %%%s" % (t, p))
            pool.give(t)
            self.e("jle %s" % top)
            self.e("movq %%%s, %%%s" % (lim, cur))
            self.e("jmp %s" % done)
        else:
            self.e("jmp %s" % top)
        self.label(found)
        self.e("bsfl %eax, %eax")
        self.e("addq %%rax, %%%s" % p)
        self.e("movq %%%s, %%%s" % (p, cur))
        self.e("subq $%s, %%%s" % (base, cur))
        if lim is not None:
            self.e("cmpq %%%s, %%%s" % (lim, cur))
            self.e("cmovgq %%%s, %%%s" % (lim, cur))
        self.label(done)
        self.store_num(vref, ("reg", cur), pool)
        return True

    # --- loops keep their counters in registers
    PIN_REGS = ["r12", "r13", "r14", "r15", "rbx", "rbp"]
    LEAVES = {"call", "exit_para", "stop", "goto", "exit_section", "next_sentence", "invoke",
              "goback", "sort_file"}
    GONE = {"call", "stop", "goto", "invoke", "goback", "sort_file"}

    def pin_loop(self, st, leaves=None):
        """Put the loop's binary 01-level items in registers while it runs.

        Only for loops that call nothing and cannot leave except through
        their end (or EXIT PERFORM), so every exit passes the store-back."""
        refs = []
        writes = {}
        ok = [True]

        def walk(x):
            if isinstance(x, dict):
                if "item" in x and "subs" in x:
                    refs.append(x)
                op = x.get("op")
                if op == "inlined":
                    # EXIT PARAGRAPH stays inside
                    for y in walk_statements(x["body"]):
                        if y["op"] in self.GONE or performs(y):
                            ok[0] = False
                    keep = ok[0]
                    walk(x["body"])
                    ok[0] = keep
                    return
                if op in (self.LEAVES if leaves is None else leaves) or \
                        (op in ("perform", "io", "sort_file") and performs(x)):
                    ok[0] = False
                for key in ("dst", "var", "rem", "w"):
                    t = x.get(key)
                    for r in (t if isinstance(t, list) else [t]):
                        if isinstance(r, dict) and "item" in r:
                            writes[r["item"]] = writes.get(r["item"], 0) + 1
                if op == "set_true":
                    for r in written_by(x):
                        writes[r["item"]] = writes.get(r["item"], 0) + 1
                for k, v in x.items():
                    if k not in ("fn", "line"):
                        walk(v)
            elif isinstance(x, (list, tuple)):
                if len(x) == 3 and x[0] == "cond" and isinstance(x[1], CondName):
                    refs.append({"item": x[1].parent, "subs": x[2], "rs": None})
                    walk(x[2])
                    return
                for v in x:
                    walk(v)
            elif isinstance(x, CondName):
                pass

        walk({k: v for k, v in st.items() if k != "line"})
        if not ok[0]:
            return []
        redefined = set(id(r.redefines) for r in self.p.records if r.redefines is not None)
        count = {}
        for r in refs:
            it = r["item"]
            good = ((it.kind == "bin" or it.kind == "num" and not it.raw)
                    and it.name != "RETURN-CODE" and it.sym == "WS"
                    and it.size in (4, 8) and it.parent is None and not it.dims
                    and it.redefines is None and id(it) not in redefined and it.const is None
                    and not r["subs"] and r.get("rs") is None)
            if not good:
                count[it] = None
            elif it in count and count[it] is None:
                pass
            else:
                count[it] = count.get(it, 0) + 1
        cands = [it for it, n in count.items() if n and it not in self.pinned]
        cands.sort(key=lambda it: (-(it in writes), -count[it]))
        free = [r for r in self.PIN_REGS if r not in self.pinned.values()]
        pins = []
        for it, r in zip(cands, free):
            m = Mem("WS", it.offset)
            if it.kind == "num":
                self.load_item(m, it, r)
            else:
                self.e("mov%s %s, %s" % (SUFFIX[it.size], m, reg(r, it.size)))
            self.pinned[it] = r
            pins.append((it, it in writes))
        return pins

    def unpin(self, pins):
        for it, written in pins:
            r = self.pinned.pop(it)
            if written:
                self.e("mov%s %s, %s" % (SUFFIX[it.size], reg(r, it.size), Mem("WS", it.offset)))

    def hidden_slot(self, n):
        off = self.hidden
        self.hidden += n
        return "HID+%d(%%rip)" % off

    def para_label(self, name):
        if name not in self.labels:
            lab = "P_" + re.sub(r"[^A-Za-z0-9_]", "_", name)
            while lab in self.labels.values() or lab in self.taken:
                lab += "_"
            self.labels[name] = lab
        return self.labels[name]

    # --- conditions
    def jump(self, c, sense, target):
        """Jump to target when c is sense; fall through otherwise."""
        k = c[0]
        if c is True:
            if sense:
                self.e("jmp %s" % target)
            return
        if k == "not":
            return self.jump(c[1], not sense, target)
        if k in ("and", "or"):
            if (k == "and") != sense:
                # and/false or or/true: either side decides alone
                self.jump(c[1], sense, target)
                self.jump(c[2], sense, target)
            else:
                skip = self.new("c")
                self.jump(c[1], not sense, skip)
                self.jump(c[2], sense, target)
                self.label(skip)
            return
        if k == "cond":
            return self.jump(self.cond_expand(c), sense, target)
        if k == "rel":
            return self.relation(c[1], c[2], c[3], sense, target)
        if k == "class":
            return self.class_condition(c, sense, target)
        raise self.err("bad condition %r" % (c,))

    def cond_expand(self, c):
        _, cn, subs = c
        ref = ("ref", {"item": cn.parent, "subs": subs, "rs": None, "rl": None, "line": self.line})
        out = None
        for lo, hi in cn.values:
            if hi is None:
                one = ("rel", "=", ref, lo)
            else:
                one = ("and", ("rel", ">=", ref, lo), ("rel", "<=", ref, hi))
            out = one if out is None else ("or", out, one)
        return out

    JCC_S = {"=": "je", "<": "jl", ">": "jg", "<=": "jle", ">=": "jge", "!=": "jne"}
    JCC_U = {"=": "je", "<": "jb", ">": "ja", "<=": "jbe", ">=": "jae", "!=": "jne"}
    NEG = {"=": "!=", "!=": "=", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}
    MIRROR = {"=": "=", "!=": "!=", "<": ">", ">": "<", "<=": ">=", ">=": "<="}

    def relation(self, op, a, b, sense, target):
        if not sense:
            op = self.NEG[op]
        if self.is_numeric(a) and (self.is_numeric(b) or b[0] == "fig" and b[1] == b"0") or \
                self.is_numeric(b) and a[0] == "fig" and a[1] == b"0":
            if not self.is_plain(a) or not self.is_plain(b) or \
                    self.contains_div(a) or self.contains_div(b):
                return self.compare_numbers(op, a, b, target)
            return self.num_relation(op, a, b, target)
        return self.alnum_relation(op, a, b, target)

    def static_true(self, op, x, y):
        return {"=": x == y, "!=": x != y, "<": x < y, ">": x > y, "<=": x <= y, ">=": x >= y}[op]

    def num_relation(self, op, a, b, target):
        ca, cb = self.const(a), self.const(b)
        if ca is not None and cb is not None:
            if self.static_true(op, ca, cb):
                self.e("jmp %s" % target)
            return
        if ca is not None:
            a, b, op, ca, cb = b, a, self.MIRROR[op], cb, ca
        pool = self.mkpool()
        # memory operand against an immediate, without a load
        if cb is not None and a[0] == "ref" and imm_ok(cb):
            it = a[1]["item"]
            s = it.size
            lim = 1 << (8 * s)
            fits = (-(lim >> 1) <= cb < (lim >> 1)) if it.signed else (0 <= cb < lim)
            if fits and s in (4, 8) and it in self.pinned and imm_ok(cb):
                n = cb if s == 8 or it.signed or cb < (1 << 31) else cb - (1 << 32)
                self.e("cmp%s $%d, %s" % (SUFFIX[s], n, reg(self.pinned[it], s)))
                self.e("%s %s" % ((self.JCC_S if it.signed else self.JCC_U)[op], target))
                return
            if fits and s in (1, 2, 4) and it not in self.pinned:
                m, _ = self.addr(a[1], pool)
                n = cb if it.signed or s < 4 or cb < (1 << 31) else cb - (1 << 32)
                if not it.signed and n >= (lim >> 1):
                    n -= lim
                self.e("cmp%s $%d, %s" % (SUFFIX[s], n, m))
                self.e("%s %s" % ((self.JCC_S if it.signed else self.JCC_U)[op], target))
                return
        va = self.ev(a, pool, want_reg=True)
        vb = self.ev(b, pool)
        if vb[0] == "imm" and imm_ok(vb[1]):
            self.e("cmpq $%d, %%%s" % (vb[1], va[1]))
        else:
            if vb[0] == "imm":
                t = pool.take()
                self.e("movabsq $%d, %%%s" % (vb[1], t))
                vb = ("reg", t)
            self.e("cmpq %%%s, %%%s" % (vb[1], va[1]))
        self.e("%s %s" % (self.JCC_S[op], target))

    def alnum_relation(self, op, a, b, target):
        pool = self.mkpool()
        if a[0] in ("str", "fig", "all", "num") or (a[0] == "ref" and a[1]["item"].const is not None
                                                     and a[1]["item"].kind != "bin"
                                                     and not a[1]["subs"] and a[1]["rs"] is None):
            a, b, op = b, a, self.MIRROR[op]
        sa = self.alnum_src(a, pool)
        sb = self.alnum_src(b, pool)
        if sa[0] == "lit" and sb[0] == "lit":
            n = max(len(sa[1]) or 1, len(sb[1]) or 1)
            x = self.lit_fill(sa[1], sa[2], n)
            y = self.lit_fill(sb[1], sb[2], n)
            if self.static_true(op, x, y):
                self.e("jmp %s" % target)
            return
        if sa[0] == "mem" and sa[2][0] == "c" and sb[0] == "lit":
            n = sa[2][1]
            data, fill = sb[1], sb[2]
            if fill is None:
                data = self.lit_fill(data, None, n)
                fill = b" "
            if len(data) > n:
                extra = data[n:]
                if extra.strip(b" "):
                    if op in ("=", "!="):
                        if op == "!=":
                            self.e("jmp %s" % target)
                        return
                    # when the bytes both have are equal, the rest decides
                    if extra.lstrip(b" ")[0] > 32:
                        op = {"<": "<=", ">=": ">"}.get(op, op)
                    else:
                        op = {"<=": "<", ">": ">="}.get(op, op)
                data = data[:n]
            data = self.lit_fill(data, fill, n)
            if n == 1 or op in ("=", "!="):
                if op in ("=", "!=") and n <= 64:
                    return self.chunk_eq(op, sa[1], None, data, target, pool)
                if n == 1:
                    self.e("cmpb $%d, %s" % (data[0], sa[1]))
                    self.e("%s %s" % (self.JCC_U[op], target))
                    return
            sb = ("mem", Mem(self.lit(data), 0), ("c", n))
        if sa[0] == "lit":
            data = self.lit_fill(sa[1], sa[2], max(1, len(sa[1])))
            sa = ("mem", Mem(self.lit(data), 0), ("c", len(data)))
        if sb[0] == "lit":
            data = self.lit_fill(sb[1], sb[2], max(1, len(sb[1])))
            sb = ("mem", Mem(self.lit(data), 0), ("c", len(data)))
        la, lb = sa[2], sb[2]
        if la[0] == "c" and lb[0] == "c" and la[1] == lb[1] and op in ("=", "!=") and la[1] <= 64:
            return self.fields_eq(op, sa[1], sb[1], la[1], target)
        if la[0] == "c" and lb[0] == "c" and la[1] == lb[1] == 1:
            t = pool.take()
            self.e("movb %s, %s" % (sb[1], reg(t, 1)))
            self.e("cmpb %s, %s" % (reg(t, 1), sa[1]))
            self.e("%s %s" % (self.JCC_U[op], target))
            return
        self.helpers.add("compare")
        cv = lambda ln: ("imm", ln[1]) if ln[0] == "c" else ("reg", ln[1])
        self.parallel_moves([("rdi", ("lea", sa[1])), ("rsi", cv(la)),
                             ("rdx", ("lea", sb[1])), ("rcx", cv(lb))])
        self.e("call _cob_compare")
        self.e("testl %eax, %eax")
        self.e("%s %s" % (self.JCC_S[op], target))

    def chunk_eq(self, op, ma, mb, data, target, pool):
        """Equality of n bytes at ma with bytes at mb, or with constant data."""
        n = len(data)
        if mb is not None:
            raise self.err("internal")
        return self._chunks(op, ma, lambda i, s, t: self._cmp_imm(ma, i, s, data, t, pool),
                            n, target)

    def _cmp_imm(self, ma, i, s, data, t, pool):
        v = int.from_bytes(data[i:i + s], "little")
        if s == 8:
            if v >= 1 << 63:
                v -= 1 << 64
            if imm_ok(v):
                self.e("cmpq $%d, %s" % (v, ma.at(i)))
            else:
                self.e("movabsq $%d, %%%s" % (v, t))
                self.e("cmpq %%%s, %s" % (t, ma.at(i)))
        else:
            if s == 4 and v >= 1 << 31:
                v -= 1 << 32
            if s == 2 and v >= 1 << 15:
                v -= 1 << 16
            if s == 1 and v >= 128:
                v -= 256
            self.e("cmp%s $%d, %s" % (SUFFIX[s], v, ma.at(i)))

    def fields_eq(self, op, ma, mb, n, target):
        """Equality of the n bytes at ma with the n at mb"""
        def cmp(i, s, t):
            self.e("mov%s %s, %s" % (SUFFIX[s], mb.at(i), reg(t, s)))
            self.e("cmp%s %s, %s" % (SUFFIX[s], reg(t, s), ma.at(i)))
        self._chunks(op, ma, cmp, n, target, mb.regs())

    def _chunks(self, op, ma, emit_cmp, n, target, more=()):
        pool = self.mkpool([r for r in POOL if r not in ma.regs() and r not in more])
        t = pool.take()
        pieces = []
        i = 0
        while i < n:
            left = n - i
            s = 8 if left >= 8 else 4 if left >= 4 else 2 if left >= 2 else 1
            pieces.append((i, s))
            i += s
        if op == "!=":
            for i, s in pieces:
                emit_cmp(i, s, t)
                self.e("jne %s" % target)
        else:
            skip = self.new("ne")
            for i, s in pieces[:-1]:
                emit_cmp(i, s, t)
                self.e("jne %s" % skip)
            i, s = pieces[-1]
            emit_cmp(i, s, t)
            self.e("je %s" % target)
            self.label(skip)

    # --- the program
    def generate(self):
        self.e(".text")
        self.out.append(".globl _start")
        self.label("_start")
        self.uses_args = any(st["op"] == "accept" and st["from"] in OUTSIDE
                             for p in self.programs for x in p.paras for st in walk_statements(x[1] or []))
        if self.uses_args:
            self.e("movq %rsp, ARGS(%rip)")
        if self.profile_path is not None:
            self.e("call _cob_profile_init")
        for n, p in enumerate(self.programs):
            self.program(p, n)
        if self.profile_counts is not None and len(self.profile_counts) != len(self.profile_ids):
            raise self.err("branch profile site count differs")
        if self.debug:
            self.e(".loc 1 0")  # cobasm's own routines have no line
        if self.profile_path is not None:
            self.emit_profile_init()
        self.emit_helpers()
        if self.file_blocks:
            self.out += FILE_HELPERS.split("\n")
            if self.relative:
                self.out += RELATIVE_HELPERS.split("\n")
            self.ro += FILE_DATA.split("\n")
            self.ro.append("FILES:\t.quad %s" % ", ".join([f.label for f in self.file_blocks] + ["0"]))
        if self.sorts:
            self.out += SORT_HELPERS.split("\n")
            self.ro.append("SNOMEM:\t.ascii \"cobasm: error: out of memory\"")
        tail = ["", ".section .rodata", ".balign 16"] + self.ro
        tail += ["", ".bss", ".balign 64", "WS:\t.skip %d" % self.ws_size,
                 ".balign 64", "HID:\t.skip %d" % max(8, self.hidden),
                 "DBUF:\t.skip 4096", "DLEN:\t.skip 8",
                 *self.room(),
                 "", '.section .note.GNU-stack,"",@progbits', ""]
        if self.profile_path is not None:
            tail[tail.index("DLEN:\t.skip 8") + 1:tail.index("DLEN:\t.skip 8") + 1] = [
                ".balign 8", "BRANCH_PROFILE_PTR:\t.skip 8"]
        if self.debug:
            self.out[1:1] = ['\t.file %d "%s"' % (k + 1, f.replace("\\", "\\\\").replace('"', '\\"'))
                             for k, f in enumerate(self.source_files)]
        return "\n".join(self.out + tail)

    def program(self, p, n):
        self.p = p
        self.linear = p.uses_goto or any(
            st["op"] == "exit_section" for _, stmts, _, _ in p.paras for st in walk_statements(stmts or []))
        self.ends_at = {}
        self.taken |= set(self.labels.values())
        self.labels = {}
        self.section_end = self.sentence_end = None
        live = self.inline_paragraphs() if self.modern and not self.linear else None
        if self.opts.get("inline_leaves") and not self.modern and not self.linear:
            self.inline_binary_leaves()
        if self.opts.get("inline_single_use") and not self.modern and not self.linear:
            self.inline_binary_single_use()
        if self.profile_active:
            self.index_profile_ifs(p)
        if n:
            self.out.append("")
            self.out.append("# program %s" % p.program_id)
            self.prologue(p, n)
        else:
            self.emit_init()
        order = []
        sections = {}
        for k, (name, stmts, line, section) in enumerate(p.paras):
            if stmts is None:
                sections[name] = []
                order.append(("S", name))
            elif section is not None and section in sections:
                sections[section].append(name)
            else:
                order.append(("P", name))
            if k < p.first:
                order = []  # the DECLARATIVES wait for an error
        if self.linear:
            self.e("pushq $0")
            self.e("pushq $0")
            for name, stmts, line, section in p.paras[p.first:p.first + 1]:
                self.e("jmp %s" % self.para_label(name))
            order = []
        for kind, name in order:
            if live is None or name in live[0]:
                self.e("call %s" % self.para_label(name))
        if n:
            self.epilogue(n)
        else:
            self.program_end()
        if self.linear:
            self.lay_out_in_line()
            sections = {}
        for name, paras in sections.items():
            self.label(self.para_label(name))
            for pn in paras:
                self.e("call %s" % self.para_label(pn))
            self.e("ret")
        for name, stmts, line, section in p.paras:
            if stmts is None or self.linear or live is not None and name not in live[1]:
                continue
            self.out.append("")
            self.out.append("# %s (line %d)" % (name, line))
            self.label(self.para_label(name))
            self.para_end = self.new("end")
            self.line = line
            # a paragraph that calls nothing keeps its counters in registers;
            # EXIT PARAGRAPH reaches the store-back at its end, STOP RUN needs none
            pins = self.pin_loop({"op": "para", "body": stmts}, leaves={"call", "invoke", "goback", "sort_file"})
            self.gen_stmts(stmts)
            self.label(self.para_end)
            self.unpin(pins)
            self.e("ret")
            self.out += self.cold
            self.cold = []
        if n:
            self.end_program(n)

    def emit_profile_init(self):
        # One newly created 0600 file, never overwrite another file. The shared
        # mapping is readable after a forked server is stopped, even via SIGKILL.
        # No libc, no runtime counter flush, no input bytes written.
        count = len(self.profile_ids)
        length = PROFILE_HEADER.size + count * PROFILE_PAIR.size
        header = PROFILE_HEADER.pack(PROFILE_MAGIC, self.opts["profile_key"], count)
        path = self.lit(os.fsencode(self.profile_path) + b"\0")
        head = self.lit(header)
        error = b"cobasm: cannot create branch profile\n"
        msg = self.lit(error)
        fail = self.new("proffail")
        self.label("_cob_profile_init")
        self.e("movl $257, %eax")  # openat
        self.e("movq $-100, %rdi")
        self.e("leaq %s(%%rip), %%rsi" % path)
        self.e("movl $194, %edx")  # O_RDWR | O_CREAT | O_EXCL
        self.e("movl $384, %r10d")  # 0600
        self.e("syscall")
        self.e("testq %rax, %rax")
        self.e("js %s" % fail)
        self.e("movq %rax, %r8")  # fd
        self.e("movq %rax, %rdi")
        self.e("movq $%d, %%rsi" % length)
        self.e("movl $77, %eax")  # ftruncate
        self.e("syscall")
        self.e("testq %rax, %rax")
        self.e("js %s" % fail)
        self.e("xorl %edi, %edi")
        self.e("movl $3, %edx")  # PROT_READ | PROT_WRITE
        self.e("movl $1, %r10d")  # MAP_SHARED
        self.e("xorl %r9d, %r9d")
        self.e("movl $9, %eax")  # mmap
        self.e("syscall")
        self.e("cmpq $-4095, %rax")
        self.e("jae %s" % fail)
        self.e("movq %rax, BRANCH_PROFILE_PTR(%rip)")
        self.e("movq %rax, %rdi")
        self.e("leaq %s(%%rip), %%rsi" % head)
        self.e("movl $%d, %%ecx" % PROFILE_HEADER.size)
        self.e("rep movsb")
        self.e("movq %r8, %rdi")
        self.e("movl $3, %eax")  # close fd, mapping retains the file
        self.e("syscall")
        self.e("ret")
        self.label(fail)
        self.e("movl $1, %eax")
        self.e("movl $2, %edi")
        self.e("leaq %s(%%rip), %%rsi" % msg)
        self.e("movl $%d, %%edx" % len(error))
        self.e("syscall")
        self.e("movl $231, %eax")
        self.e("movl $125, %edi")
        self.e("syscall")

    def program_end(self):
        self.label("_cob_exit")
        if "RETURN-CODE" in self.shared:
            self.e("movl %s, %%edi" % Mem("WS", self.shared["RETURN-CODE"].offset))
        else:
            self.e("xorl %edi, %edi")
        paras = [stmts or [] for p in self.programs for _, stmts, _, _ in p.paras]
        ops = set(st["op"] for stmts in paras for st in walk_statements(stmts))
        if self.modern or self.linear or ops & {"io", "sort_file", "sort_table"} or any(
                "code" in st for stmts in paras for st in walk_statements(stmts)):
            self.label("_cob_leave")
        if any(st["op"] == "io" or st["op"] == "sort_file" and st["using"] + st["giving"]
               for stmts in paras for st in walk_statements(stmts)):
            self.e("pushq %rdi")
            self.e("call _cob_fcloseall")
            self.e("popq %rdi")
        self.e("movl $231, %eax")
        self.e("syscall")

    def lay_out_in_line(self):
        """GO TO and PERFORM THRU: the paragraphs follow each other, and the
        last one of a PERFORM returns when its number is on the stack."""
        p = self.p
        last = {}  # section -> its last paragraph
        ends = {}  # paragraph -> sections that end with it
        for k, (name, stmts, _, section) in enumerate(p.paras):
            last[section or name] = k
        for sec, k in last.items():
            ends.setdefault(k, []).append(sec)
        for st in [st for x in p.paras for st in walk_statements(x[1] or [])]:
            for _, thru in performs(st):
                self.return_at(thru)
        labels = {name: self.new("secend") for name, stmts, _, _ in p.paras if stmts is None}
        for k, (name, stmts, line, section) in enumerate(p.paras):
            self.out.append("")
            self.out.append("# %s (line %d)" % (name, line))
            self.label(self.para_label(name))
            here = [] if stmts is None else [name]
            if stmts is not None:
                self.para_end = self.new("end")
                self.section_end = labels.get(section, self.para_end)
                self.line = line
                pins = self.pin_loop({"op": "para", "body": stmts},
                                     leaves=self.LEAVES - {"exit_para", "stop"})
                self.gen_stmts(stmts)
                self.label(self.para_end)
                self.unpin(pins)
            for sec in ends.get(k, ()):
                if sec in labels:
                    self.label(labels[sec])
                if sec not in here:
                    here.append(sec)
            for n in here:
                if n in self.ends_at:
                    on = self.new("on")
                    self.e("cmpq $%d, 8(%%rsp)" % self.ends_at[n])
                    self.e("jne %s" % on)
                    self.e("ret")
                    self.label(on)
        self.e("jmp %s" % (self.leave if self.p.main else "_cob_exit"))
        self.out += self.cold
        self.cold = []

    def inline_binary_leaves(self):
        """Opt in to small leaf inlining for binary-only programs.

        The modern path already inlines paragraphs. Preserve the old path's
        reachability and fall-through behavior; only change direct PERFORM-once
        sites whose bodies have no paragraph transfers or external calls.
        """
        allowed = {"sentence", "move", "add", "compute", "if", "evaluate",
                   "perform", "nop", "exit_perform"}
        candidates = {}
        for name, body, _, _ in self.p.paras:
            stmts = list(walk_statements(body or []))
            if (0 < len(stmts) <= 24 and
                    all(st["op"] in allowed and not performs(st) for st in stmts)):
                candidates[name] = body
        # Materialize sites before rewriting so inserted bodies aren't visited
        # again. Keep the original paragraph definition for fall-through.
        sites = [st for _, body, _, _ in self.p.paras
                 for st in walk_statements(body or [])
                 if st["op"] == "perform" and st["kind"] == "once"
                 and not st.get("thru") and st.get("target") in candidates]
        for st in sites:
            st["body"] = [{"op": "inlined", "body": candidates[st["target"]]}]
            st["target"] = None

    def inline_binary_single_use(self):
        """Inline bounded, acyclic single-site PERFORM-once paragraphs.

        The modern path already inlines single-site paragraphs. Keep binary
        fall-through definitions and use the existing scoped inlined node.
        """
        bodies = {name: body for name, body, _, _ in self.p.paras if body is not None}
        uses, edges = {}, {}
        for name, body in bodies.items():
            edges[name] = set()
            for st in walk_statements(body):
                for target, last in performs(st):
                    edges[name].add(target)
                    edges[name].add(last)
                    once = st["op"] == "perform" and st["kind"] == "once" and not st.get("thru")
                    uses.setdefault(target, []).append(once)
                    if last != target:
                        uses.setdefault(last, []).append(False)
        def recursive(node, seen):
            if node not in bodies or node in seen:
                return True
            return any(recursive(t, seen | {node}) for t in edges[node])
        prohibited = {"call", "invoke", "stop", "goback", "goto", "exit_section",
                      "next_sentence", "io", "sort_file", "release", "return"}
        selected = {name for name, body in bodies.items()
                    if uses.get(name) == [True]
                    and 0 < sum(1 for _ in walk_statements(body)) <= 220
                    and not any(st["op"] in prohibited for st in walk_statements(body))
                    and not recursive(name, set())}
        def transform(x):
            if isinstance(x, dict):
                if (x.get("op") == "perform" and x.get("kind") == "once"
                        and not x.get("thru") and x.get("target") in selected):
                    return {**x, "target": None,
                            "body": [{"op": "inlined", "body": transform(bodies[x["target"]])}]}
                return {k: transform(v) for k, v in x.items()}
            if isinstance(x, list):
                return [transform(v) for v in x]
            if isinstance(x, tuple):
                return tuple(transform(v) for v in x)
            return x
        self.p.paras = [(name, transform(body), line, sec)
                        for name, body, line, sec in self.p.paras]

    def inline_paragraphs(self):
        """Put paragraphs in the place of their PERFORM where that is cheap.
        Returns the names the program falls through and those still needed."""
        p = self.p
        paras = {name: stmts for name, stmts, _, _ in p.paras}
        in_section = {name: sec for name, _, _, sec in p.paras}
        first = []
        for name, stmts, _, section in p.paras[p.first:]:
            top = section if section in paras and paras.get(section, 0) is None else name
            if top not in first:
                first.append(top)
            if stmts and stmts[-1]["op"] in ("stop", "goback"):
                break
        sites = {}
        for stmts in paras.values():
            for st in walk_statements(stmts or []):
                if st["op"] == "perform" and st.get("target"):
                    sites.setdefault(st["target"], []).append(st)

        def calls(name, seen):
            """Does the paragraph get back to itself?"""
            for st in walk_statements(paras[name] or []):
                for t, _ in performs(st):
                    if t in seen or paras.get(t, 0) is None or calls(t, seen | {t}):
                        return True
            return False

        def weight(stmts):
            return sum(1 for _ in walk_statements(stmts))
        for name, where in sites.items():
            stmts = paras[name]
            if stmts is None or calls(name, {name}):
                continue
            if len(where) == 1 or weight(stmts) * len(where) <= 24:
                for st in where:
                    st["target"] = None
                    st["body"] = [{"op": "inlined", "body": stmts}]
        need = set()

        def reach(name):
            if name in need:
                return
            need.add(name)
            if paras[name] is None:
                for n, sec in in_section.items():
                    if sec == name and paras[n] is not None:
                        reach(n)
            for st in walk_statements(paras[name] or []):
                for t, _ in performs(st):
                    reach(t)
        for name in first:
            reach(name)
        return first, need

    def emit_init(self):
        img = self.image
        n = len(img)
        i = 0
        copies = []  # (offset, bytes)
        fills = []  # (offset, length, byte)
        while i < n:
            j = i
            while j < n and img[j] == img[i]:
                j += 1
            if j - i >= 32:
                if img[i] != 0:
                    fills.append((i, j - i, img[i]))
                i = j
                continue
            # a stretch of mixed bytes, up to the next long run
            k = i
            while k < n:
                m = k
                while m < n and img[m] == img[k]:
                    m += 1
                if m - k >= 32:
                    break
                k = m
            chunk = bytes(img[i:k])
            if chunk.strip(b"\0"):
                copies.append((i, chunk))
            i = k
        # fills that repeat at a fixed stride (a table's rows) become a loop
        k = 0
        while k < len(fills):
            off, ln, byte = fills[k]
            m = k + 1
            if m < len(fills):
                stride = fills[m][0] - off
                while m < len(fills) and fills[m][1:] == (ln, byte) and \
                        fills[m][0] - fills[m - 1][0] == stride:
                    m += 1
            if m - k >= 4:
                top = self.new("init")
                self.e("leaq WS+%d(%%rip), %%rdx" % off)
                self.e("movl $%d, %%r8d" % (m - k))
                self.label(top)
                self.e("movq %rdx, %rdi")
                self.e("movl $%d, %%ecx" % ln)
                self.e("movb $%d, %%al" % byte)
                self.e("rep stosb")
                self.e("addq $%d, %%rdx" % stride)
                self.e("decl %r8d")
                self.e("jne %s" % top)
                k = m
            else:
                self.rep_fill(Mem("WS", off), ln, byte)
                k += 1
        for off, chunk in copies:
            lab = self.lit(chunk)
            self.e("leaq %s(%%rip), %%rsi" % lab)
            self.e("leaq WS+%d(%%rip), %%rdi" % off)
            self.e("movl $%d, %%ecx" % len(chunk))
            self.e("rep movsb")

    def room(self):
        h = self.helpers
        out = []
        if "string" in h:
            out += ["SBASE:\t.skip 8", "SDST:\t.skip 8", "SEND:\t.skip 8", "SOVR:\t.skip 8"]
        if self.file_blocks or self.cuts:
            out += ["LSCUT:\t.skip 8"]
        if self.file_blocks:
            out += ["FNAME:\t.skip 4200", ".balign 64"]
            out += ["%s:\t.skip 65728" % f.label for f in self.file_blocks]
        if self.sorts:
            out += ["%s:\t.skip 8" % x for x in ("SREC", "SLEN", "SROOM", "SPTR", "SPLEN", "SCMP", "SA",
                                                 "SB", "SLEFT", "SNEXT")]
        if len(self.programs) > 1:
            out += ["ARGV:\t.skip %d" % (8 * self.most_args + 8), "ARGR:\t.skip 4096"]
        if self.inspect_room:
            out += ["ICOPY:\t.skip %d" % (self.inspect_room + 16),
                    "IMARK:\t.skip %d" % (self.inspect_room + 16)]
        if "accept" in h:
            out += ["IPOS:\t.skip 8", "IEND:\t.skip 8", "IBUF:\t.skip 4096"]
        if "accept" in h or "args" in h:
            out += ["ALINE:\t.skip 8192"]
        if self.uses_args:
            out += ["ARGS:\t.skip 8", "ARGK:\t.skip 8"]
        return out

    def emit_helpers(self):
        h = self.helpers
        out = self.out
        for name, text in HELPERS.items():
            if name in h:
                out += text.split("\n")
        if "putdisp" in h:
            self.ro.append("DIG2:\t.ascii \"%s\"" % "".join("%02d" % n for n in range(100)))
        if "move" in h:
            # rdi dst, rdx dst length, rsi src, rcx src length: copy, then pad
            out += """
_cob_move:
	testq %rdx, %rdx
	jle 9f
	testq %rcx, %rcx
	jg 1f
	xorl %ecx, %ecx
1:	cmpq %rcx, %rdx
	jge 2f
	movq %rdx, %rcx
2:	subq %rcx, %rdx
	cmpq $16, %rcx
	ja 7f
	cmpq $8, %rcx
	jb 4f
	movq (%rsi), %rax
	movq -8(%rsi,%rcx), %r8
	movq %rax, (%rdi)
	movq %r8, -8(%rdi,%rcx)
	jmp 8f
4:	cmpq $4, %rcx
	jb 5f
	movl (%rsi), %eax
	movl -4(%rsi,%rcx), %r8d
	movl %eax, (%rdi)
	movl %r8d, -4(%rdi,%rcx)
	jmp 8f
5:	testq %rcx, %rcx
	je 8f
	movzbl (%rsi), %eax
	movb %al, (%rdi)
	cmpq $2, %rcx
	jb 8f
	movzwl -2(%rsi,%rcx), %eax
	movw %ax, -2(%rdi,%rcx)
	jmp 8f
7:	movq %rcx, %r8
	rep movsb
	subq %r8, %rdi
	movq %r8, %rcx
8:	testq %rdx, %rdx
	je 9f
	addq %rcx, %rdi
	movq %rdx, %rcx
	movb $32, %al
	rep stosb
9:	ret
""".split("\n")
        if "fill" in h:
            out += """
_cob_fill:
	testq %rcx, %rcx
	jle 1f
	rep stosb
1:	ret
""".split("\n")
        if "compare" in h:
            # rdi a, rsi a length, rdx b, rcx b length: -1, 0 or 1 in eax,
            # the shorter one padded with spaces
            out += """
_cob_compare:
	testq %rsi, %rsi
	jg 1f
	xorl %esi, %esi
1:	testq %rcx, %rcx
	jg 2f
	xorl %ecx, %ecx
2:	movq %rsi, %r8
	cmpq %rcx, %r8
	jle 3f
	movq %rcx, %r8
3:	xorl %r9d, %r9d
4:	cmpq %r8, %r9
	jge 6f
	movzbl (%rdi,%r9), %eax
	movzbl (%rdx,%r9), %r10d
	incq %r9
	cmpl %r10d, %eax
	je 4b
5:	sbbl %eax, %eax
	orl $1, %eax
	ret
6:	cmpq %rsi, %r9
	jge 7f
	movzbl (%rdi,%r9), %eax
	incq %r9
	cmpl $32, %eax
	je 6b
	jmp 5b
7:	cmpq %rcx, %r9
	jge 8f
	movzbl (%rdx,%r9), %r10d
	incq %r9
	movl $32, %eax
	cmpl %r10d, %eax
	je 7b
	jmp 5b
8:	xorl %eax, %eax
	ret
""".split("\n")
        if "convert" in h:
            out += """
_cob_convert:
	testq %rcx, %rcx
	jle 2f
1:	movzbl (%rdi), %eax
	movb (%rsi,%rax), %al
	movb %al, (%rdi)
	incq %rdi
	decq %rcx
	jne 1b
2:	ret
""".split("\n")
        if "display" in h:
            # a buffer that DISPLAY fills and then writes in one go
            out += """
_cob_dput:
	movq DLEN(%rip), %rdi
1:	testq %rcx, %rcx
	jle 3f
	cmpq $4096, %rdi
	jb 2f
	pushq %rsi
	pushq %rcx
	movq %rdi, DLEN(%rip)
	movl $1, %edi
	call _cob_dflush
	popq %rcx
	popq %rsi
	xorl %edi, %edi
2:	movb (%rsi), %al
	leaq DBUF(%rip), %rdx
	movb %al, (%rdx,%rdi)
	incq %rdi
	incq %rsi
	decq %rcx
	jmp 1b
3:	movq %rdi, DLEN(%rip)
	ret
_cob_dnl:
	leaq NL(%rip), %rsi
	movl $1, %ecx
	jmp _cob_dput
_cob_dflush:
	movq DLEN(%rip), %rdx
	leaq DBUF(%rip), %rsi
	movl $1, %eax
	syscall
	movq $0, DLEN(%rip)
	ret
_cob_dnum:
	subq $32, %rsp
	movq %rsp, %rsi
	testl %edx, %edx
	je 2f
	movb $43, (%rsi)
	testq %rax, %rax
	jns 1f
	movb $45, (%rsi)
	negq %rax
1:	incq %rsi
2:	leaq (%rsi,%rcx), %rdi
	movq %rcx, %r9
	movq %rax, %r8
	movl $10, %r10d
3:	movq %r8, %rax
	xorl %edx, %edx
	divq %r10
	movq %rax, %r8
	addb $48, %dl
	decq %rdi
	movb %dl, (%rdi)
	decq %rcx
	jne 3b
	addq %r9, %rsi
	movq %rsi, %rcx
	subq %rsp, %rcx
	movq %rsp, %rsi
	call _cob_dput
	addq $32, %rsp
	ret
""".split("\n")
            self.ro.append("NL:\t.byte 10")


# ---------------------------------------------------------------------------
# driver
# ---------------------------------------------------------------------------

class Whole:
    """All programs of a source, laid out together"""

    def __init__(self, programs):
        self.programs = programs
        self.records = [r for p in programs for r in p.records]
        self.items = [it for p in programs for it in p.items]
        self.paras = [x for p in programs for x in p.paras]
        self.files = [f for p in programs for f in p.files.values()]


def find_recursion(programs):
    """Programs that may be running already when they are called"""
    calls = {}
    names = [p.program_id for p in programs]
    for p in programs:
        out = calls[p.program_id] = set()
        for _, stmts, _, _ in p.paras:
            for st in walk_statements(stmts or []):
                if st["op"] == "invoke":
                    out |= {st["name"][1].decode("latin-1").upper()} if st["name"][0] == "str" else \
                        set(names[1:])
    for p in programs:
        seen, todo = set(), list(calls[p.program_id])
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                todo += calls.get(n, ())
        p.recursive = p.program_id in seen


def compile_source(text, free=False, opts=None, folders=("",), more=()):
    """The assembly of a program. `more` is the other source files it is made of: (name, text)"""
    opts = dict(opts or {})
    parts = []
    for name, src in [(None, text)] + list(more):
        directives = Directives({k.upper(): v for k, v in opts.get("define", {}).items()})
        toks = tokenize(read_source(src, free, directives, name))
        here = [os.path.dirname(name)] if name else []
        toks = Library(here + list(folders), free, directives).expand(toks)
        parts += [constants(part) for part in programs(toks)]
    if opts.get("profile_generate") is not None or opts.get("profile_use") is not None:
        if opts.get("profile_generate") is not None and opts.get("profile_use") is not None:
            raise CobolError("choose profile generation or profile use, not both")
        opts["profile_key"] = branch_profile_key(parts, opts)
        if opts.get("profile_use") is not None:
            opts["profile_counts"] = read_branch_profile(opts["profile_use"], opts["profile_key"])
    names = []
    for part in parts:
        for k, t in enumerate(part):
            if t.is_("PROGRAM-ID"):
                t = part[k + 2] if part[k + 1].is_(".") else part[k + 1]
                names.append(t.val.decode("latin-1").upper() if t.kind == "str" else t.val)
                break
    done = []
    for part in parts:
        p = Parser(part, done[0] if done else None, names[1:])
        p.parse()
        done.append(p)
    if len(set(names)) < len(names):
        raise CobolError("two programs have the same name")
    find_recursion(done)
    whole = Whole(done)
    size, image = finish_items(whole)
    find_constants(whole, image)
    return Gen(whole, size, image, opts).generate()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cobasm", description="COBOL to x86-64 assembly")
    ap.add_argument("source")
    ap.add_argument("more", nargs="*", help="sources of the programs it CALLs")
    ap.add_argument("-o", dest="output")
    ap.add_argument("-S", action="store_true", help="write the assembly and stop")
    ap.add_argument("-g", action="store_true",
                    help="line numbers for gdb and perf, and .loc lines in the assembly")
    ap.add_argument("--free", action="store_true", help="free-format source")
    ap.add_argument("-I", action="append", default=[], metavar="DIR",
                    help="look for copybooks here too")
    ap.add_argument("-D", action="append", default=[], metavar="NAME[=VALUE]",
                    help="a constant for >>IF")
    ap.add_argument("--epoll-spin", type=int, default=0, metavar="N",
                    help="CALL \"epoll_wait\" polls up to N times before it sleeps (default 0)")
    ap.add_argument("--dense-evaluate", action="store_true",
                    help="lower dense integer EVALUATE to bounded jump tables")
    ap.add_argument("--inline-leaves", action="store_true",
                    help="inline small leaf PERFORM-once paragraphs in binary-only programs")
    ap.add_argument("--inline-single-use", action="store_true",
                    help="inline bounded nonrecursive single-site PERFORM-once paragraphs in binary-only programs")
    profile = ap.add_mutually_exclusive_group()
    profile.add_argument("--profile-generate", metavar="FILE",
                         help="record shared IF arm counts in a new private runtime file")
    profile.add_argument("--profile-use", metavar="FILE",
                         help="place cold IF arms out of line using a matching training profile")
    ap.add_argument("--version", action="version", version="cobasm " + __version__)
    a = ap.parse_args(argv)
    with open(a.source, encoding="latin-1") as f:
        text = f.read()
    more = []
    for name in a.more:
        with open(name, encoding="latin-1") as f:
            more.append((name, f.read()))
    define = {}
    for d in a.D:
        name, _, value = d.partition("=")
        define[name] = int(value) if re.fullmatch(r"-?\d+", value) else value or 1
    try:
        asm = compile_source(text, a.free, {"epoll_spin": a.epoll_spin, "define": define,
                                              "dense_evaluate": a.dense_evaluate, "inline_leaves": a.inline_leaves,
                                              "inline_single_use": a.inline_single_use,
                                              "profile_generate": os.path.abspath(a.profile_generate) if a.profile_generate else None,
                                              "profile_use": a.profile_use,
                                              "debug": a.source if a.g else None},
                             [os.path.dirname(a.source)] + a.I, more)
    except CobolError as ex:
        where = ":%d" % ex.line if ex.line else ""
        print("%s%s: error: %s" % (getattr(ex.line, "file", None) or a.source, where, ex),
              file=sys.stderr)
        return 1
    base = os.path.splitext(os.path.basename(a.source))[0]
    if a.S:
        out = a.output or base + ".s"
        with open(out, "w") as f:
            f.write(asm)
        return 0
    out = a.output or base
    with tempfile.TemporaryDirectory() as tmp:
        s = os.path.join(tmp, "prog.s")
        o = os.path.join(tmp, "prog.o")
        with open(s, "w") as f:
            f.write(asm)
        for cmd in (["as", "--64", "-o", o, s],
                    ["ld", "-static", "-nostdlib", "-z", "noexecstack", "-o", out, o]):
            r = subprocess.run(cmd)
            if r.returncode != 0:
                print("%s: error: %s failed" % (a.source, cmd[0]), file=sys.stderr)
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
