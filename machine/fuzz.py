#!/usr/bin/env python3
"""Random instructions, each kind cobasm writes and in each size, for lockstep to run on this machine
and on a real processor: fuzz.py SEED > random.s"""
import random
import sys

R = random.Random(int(sys.argv[1]))
Q = "rax rcx rdx rbx rbp rsi rdi r8 r9 r10 r11 r12 r13 r14".split()  # %r15 holds the memory, %rsp the stack
OLD = {"rax": "eax ax al", "rcx": "ecx cx cl", "rdx": "edx dx dl", "rbx": "ebx bx bl", "rbp": "ebp bp bpl",
       "rsi": "esi si sil", "rdi": "edi di dil"}
SIZE = {"b": 1, "w": 2, "l": 4, "q": 8}
CONDS = "o no b ae e ne be a s ns p np l ge le g".split()


def reg(s, among=Q):
    r = R.choice(among)
    if s == "q":
        return "%" + r
    k = "lwb".index(s)
    return "%" + (OLD[r].split()[k] if r in OLD else r + "dwb"[k])


def imm(s):
    top = {"b": 7, "w": 15, "l": 31, "q": 31}[s]
    return "$%d" % R.choice([0, 1, -1, 2, 10, 48, 100, -128, 127, R.randrange(-(1 << top), 1 << top)])


def mem(out):
    kind = R.randrange(4)
    if kind == 0:
        return "ROOM+%d(%%rip)" % R.randrange(2000)
    if kind == 1:
        return "%d(%%r15)" % R.randrange(2000)
    x = R.choice([q for q in Q if q not in ("rax", "rcx", "rdx")])
    out.append("movl $%d, %s" % (R.randrange(200), reg("l", [x])))
    if kind == 2:
        return "%d(%%r15,%%%s,%d)" % (R.randrange(200), x, R.choice([1, 2, 4, 8]))
    return "ROOM+%d(,%%%s,%d)" % (R.randrange(200), x, R.choice([1, 2, 4, 8]))


def place(s, out):
    return reg(s) if R.random() < .5 else mem(out)


def known(out):
    # after some instructions a flag is anything: before one is used, set them all
    out.append("cmpq %s, %s" % (reg("q"), reg("q")))


def one(out):
    s = R.choice("bwllqqq")
    k = R.randrange(24)
    if k < 6:
        op = R.choice("add or adc sbb and sub xor cmp test mov".split()) + s
        f = R.randrange(4)
        if op[1:3] in ("dc", "bb"):
            known(out)
        if f == 0:
            out.append("%s %s, %s" % (op, reg(s), reg(s)))
        elif f == 1 or op.startswith("test"):
            m = mem(out)
            out.append("%s %s, %s" % (op, reg(s), m))
        elif f == 2:
            m = mem(out)
            out.append("%s %s, %s" % (op, m, reg(s)))
        else:
            out.append("%s %s, %s" % (op, imm(s), place(s, out)))
    elif k < 8:
        out.append("%s%s %s" % (R.choice("inc dec neg not".split()), s, place(s, out)))
    elif k < 10:
        n = R.choice(["$%d" % R.randrange(0, 8 * SIZE[s]), "%cl", "$1"])
        out.append("%s%s %s, %s" % (R.choice("shl shr sar rol ror".split()), s, n, place(s, out)))
    elif k == 10:
        s = R.choice("lq")
        n = R.choice(["%cl", "$%d" % R.randrange(1, 32)])
        out.append("%s%s %s, %s, %s" % (R.choice(["shld", "shrd"]), s, n, reg(s), place(s, out)))
    elif k == 11:
        s = R.choice("wlq")
        if R.random() < .5:
            out.append("imul%s %s, %s" % (s, place(s, out), reg(s)))
        else:
            out.append("imul%s %s, %s, %s" % (s, imm(s), reg(s), reg(s)))
    elif k == 12:
        out.append("%s%s %s" % (R.choice(["mul", "imul"]), s, place(s, out)))
    elif k == 13:
        s = R.choice("lq")
        d = reg(s, ["rbx", "rsi", "r9", "r12"])
        if R.random() < .5:
            out += ["or%s $1, %s" % (s, d), "xorl %edx, %edx", "div%s %s" % (s, d)]
        else:
            out += ["or%s $1, %s" % (s, d), "shr%s $1, %s" % (s, "%eax" if s == "l" else "%rax"),
                    "cltd" if s == "l" else "cqto", "idiv%s %s" % (s, d)]
    elif k == 14:
        c, f = R.choice(CONDS), R.randrange(3)
        known(out)
        if f == 0:
            out.append("set%s %s" % (c, place("b", out)))
        else:
            s = "lq"[f - 1]
            out.append("cmov%s%s %s, %s" % (c, s, place(s, out), reg(s)))
    elif k == 15:
        a, b = R.choice([("b", "w"), ("b", "l"), ("b", "q"), ("w", "l"), ("w", "q"), ("l", "q")])
        z = "s" if a == "l" else R.choice("sz")
        out.append("mov%s%s%s %s, %s" % (z, a, b, place(a, out), reg(b)))
    elif k == 16:
        s = R.choice("wlq")
        op = R.choice("bsf bsr bt bts btr btc".split())
        a = reg(s) if op[1] == "s" or R.random() < .5 else "$%d" % R.randrange(16)
        out.append("%s%s %s, %s" % (op, s, a, reg(s)))
    elif k == 17:
        m = mem(out)
        out.append(R.choice([
            "leaq %s, %s" % (m, reg("q")), "leal %s, %s" % (m, reg("l")), "xchg%s %s, %s" % (s, reg(s), reg(s)),
            "xchg%s %s, %s" % (s, reg(s), m), "bswapq %s" % reg("q"), "bswapl %s" % reg("l"),
            "movabsq $%d, %s" % (R.randrange(-(1 << 63), 1 << 63), reg("q"))]))
    elif k == 18:
        out.append(R.choice(["cwtl", "cltq", "cqto", "cltd", "cwtd", "cbtw"]))
    elif k == 19:
        out.append("pushq %s" % R.choice([reg("q"), "$%d" % R.randrange(-300, 300)]))
        out.append("popq %s" % reg("q"))
    elif k == 20:
        out += ["leaq ROOM+%d(%%rip), %%rsi" % R.randrange(100), "leaq ROOM+%d(%%rip), %%rdi" % R.randrange(100),
                "movl $%d, %%ecx" % R.randrange(30)]
        out.append(R.choice(["rep movsb", "rep stosb", "rep movsq", "rep stosl", "repe cmpsb", "repne scasb", "lodsb",
                             "movsq", "stosw", "scasl"]))
    elif k == 21:
        known(out)
        out += ["j%s 1f" % R.choice(CONDS), "%s%s %s, %s" % (R.choice(["add", "xor"]), s, imm(s), reg(s)), "1:"]
    else:
        a, b = "%%xmm%d" % R.randrange(16), "%%xmm%d" % R.randrange(16)
        both = "pcmpeqb pcmpeqw pcmpeqd pminub pmaxub por pand pandn pxor psubb paddb psadbw punpcklbw".split()
        m = mem(out)
        out.append(R.choice([
            "movdqu %s, %s" % (m, a), "movdqu %s, %s" % (a, m), "movdqa %s, %s" % (a, b), "movups %s, %s" % (a, m),
            "%s %s, %s" % (R.choice(both), a, b), "%s %s, %s" % (R.choice(both), a, b),
            "movdqa ROOM+%d(%%rip), %s" % (16 * R.randrange(99), a), "pmovmskb %s, %s" % (a, reg("l")),
            "pshufd $%d, %s, %s" % (R.randrange(256), a, b),
            "%s $%d, %s" % (R.choice(["psrldq", "pslldq"]), R.randrange(18), a),
            "movd %s, %s" % (reg("l"), a), "movd %s, %s" % (a, reg("l")), "movq %s, %s" % (reg("q"), a),
            "movq %s, %s" % (a, reg("q")), "movq %s, %s" % (m, a), "movq %s, %s" % (a, m), "movq %s, %s" % (a, b)]))


def main():
    lines = ["\t.text", ".globl _start", "_start:", "\tleaq ROOM(%rip), %r15"]
    for q in Q:
        lines.append("\tmovabsq $%d, %%%s" % (R.randrange(-(1 << 63), 1 << 63), q))
    body = []
    for _ in range(4000):
        one(body)
    lines += [b if b.endswith(":") else "\t" + b for b in body]
    lines += ["\txorl %edi, %edi", "\tmovl $231, %eax", "\tsyscall", ".data", ".balign 16", "ROOM:"]
    for _ in range(64):
        lines.append("\t.byte " + ",".join(str(R.randrange(256)) for _ in range(64)))
    print("\n".join(lines))


main()
