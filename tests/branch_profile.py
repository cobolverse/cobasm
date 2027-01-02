#!/usr/bin/env python3
"""Exercise real profile generation/use, input changes, debug and forked counters."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from run import COBASM, HERE, debug_lines

FLAGS = ["--dense-evaluate", "--inline-leaves", "--inline-single-use"]
MAGIC = b"COBPRF1\0"


def compile(sources, exe, flags=(), ok=True):
    r = subprocess.run([sys.executable, COBASM, *flags, *map(str, sources),
                        "-o", str(exe)], capture_output=True, text=True)
    if ok:
        assert r.returncode == 0, r.stderr
    else:
        assert r.returncode != 0, r.stdout
    return r


def run(exe, cwd, *args):
    return subprocess.run([str(exe), *args], cwd=cwd, capture_output=True, timeout=30,
                          env=dict(os.environ, COBASM_TEST="it works"))


def pairs(profile):
    data = profile.read_bytes()
    magic, _, n = struct.unpack_from("<8s32sQ", data)
    assert magic == MAGIC and len(data) == 48 + n * 16
    return list(struct.iter_unpack("<QQ", data[48:]))


def profile_program(sources, root, args, flags=FLAGS, expected=None):
    root.mkdir()
    train_dir, tuned_dir = root / "train", root / "tuned"
    train_dir.mkdir()
    tuned_dir.mkdir()
    profile = root / "branch.prof"
    train, tuned = root / "train-bin", root / "tuned-bin"
    compile(sources, train, [*flags, "--profile-generate", str(profile)])
    assert debug_lines(list(map(str, sources)), str(root),
                       [*flags, "--profile-generate", str(profile)]) is None
    first = run(train, train_dir, *args)
    assert profile.exists(), first.stderr
    compile(sources, tuned, [*flags, "--profile-use", str(profile)])
    second = run(tuned, tuned_dir, *args)
    assert (first.returncode, first.stdout, first.stderr) == (second.returncode, second.stdout, second.stderr), sources
    if expected is not None:
        assert first.stdout == expected, sources
    assert debug_lines(list(map(str, sources)), str(root),
                       [*flags, "--profile-use", str(profile)]) is None
    return profile, train, tuned


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        progs = Path(HERE) / "progs"
        n = 0
        for source in sorted(progs.glob("*.cbl")):
            extra = source.with_suffix(".d")
            sources = [source, *sorted(extra.iterdir())] if extra.is_dir() else [source]
            profile_program(sources, root / source.stem, ["one", "two x"],
                            expected=source.with_suffix(".out").read_bytes())
            n += 1
        source = Path(HERE) / "profile/biased.cbl"
        for flags in ([], FLAGS):
            work = root / ("biased-flags" if flags else "biased-default")
            prof, train, tuned = profile_program([source], work, ["A"], flags)
            counts = pairs(prof)
            assert sum(x[0] for x in counts) >= 200 and sum(x[1] for x in counts) >= 200, counts
            asm = work / "tuned.s"
            subprocess.run([sys.executable, COBASM, *flags, "--profile-use", str(prof),
                            "-S", "-o", str(asm), str(source)], check=True)
            assert ".Lifcold" in asm.read_text(), "no cold arm emitted"
            assert "BRANCH_PROFILE_PTR" not in asm.read_text(), "training overhead in production"
            # A training run sees only A; the optimized executable must still answer B.
            plain = work / "plain"
            compile([source], plain, flags)
            for mode in ["A", "B", "C"]:
                assert run(tuned, work, mode).stdout == run(plain, work, mode).stdout
            original = prof.read_bytes()
            second = run(train, work, "A")
            assert second.returncode == 125 and prof.read_bytes() == original
            assert "does not match" in compile([source], work / "wrong",
                [*flags, "--epoll-spin", "1", "--profile-use", str(prof)], ok=False).stderr
            changed = work / "changed.cbl"
            changed.write_text(source.read_text().replace("200 TO N", "201 TO N"))
            assert "does not match" in compile([changed], work / "wrong",
                [*flags, "--profile-use", str(prof)], ok=False).stderr
            invalid = work / "invalid.prof"
            invalid.write_bytes(original[:-1])
            assert "invalid or truncated" in compile([source], work / "wrong",
                [*flags, "--profile-use", str(invalid)], ok=False).stderr

        profile_program([Path(HERE) / "profile/hot-loop.cbl"], root / "hot-loop", [], [])

        # Parent and child share one mmap file, preserving both arm counts.
        f = Path(HERE) / "profile/fork.cbl"
        prof, train = root / "fork.prof", root / "fork-bin"
        compile([f], train, ["--profile-generate", str(prof)])
        r = run(train, root)
        assert r.returncode == 0, r.stderr
        assert pairs(prof) == [(40, 40)], pairs(prof)
        assert sorted(r.stdout.splitlines()) == [b"+0000000040", b"+0000000080"], r.stdout
        print("%d existing programs + cold-path, changed-input, stale/truncated and fork tests passed" % n)


if __name__ == "__main__":
    main()
