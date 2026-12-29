"""Compile the examples as the page would, so that it opens without waiting for Python: one JSON file each, and a list.

    python3 site/examples.py DIRECTORY
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from page import compile_for_page  # noqa: E402

# name, title, steps a second to begin with, what it is
EXAMPLES = [
    ("sort", "Insertion sort", 1500, "The towers are the 64 bytes of TOWERS. Their height is the byte."),
    ("life", "Game of Life", 600_000, "The board of 16 by 48 bytes is WORKING-STORAGE itself."),
    ("mandelbrot", "Mandelbrot set", 250_000, "Fixed point COBOL. PICTURE-ROWS fills up as it is worked out."),
    ("sieve", "Sieve of Eratosthenes", 12_000, "Each stride through FLAGS strikes out the multiples of a prime."),
    ("interest", "Compound interest", 400, "Packed decimal: two digits to a byte, and the sign in the last half."),
    ("guess", "Guess the number", 3000, "It asks you. Or click SECRET and look."),
    ("hello", "Hello", 2, "Slow enough to see every instruction go."),
    ("assembler", "The assembler itself", 400_000, "COBAS, the COBOL that assembles all of these, assembling Hello."),
]


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    listed = []
    for name, title, speed, about in EXAMPLES:
        path = HERE.parent / "assembler" / "COBAS.cbl" if name == "assembler" else HERE / "examples" / f"{name}.cbl"
        text = path.read_text()
        made = json.loads(compile_for_page(text))
        if "error" in made:
            sys.exit(f"{path}:{made['line']}: {made['error']}")
        if name == "assembler":
            made["input"] = json.loads(compile_for_page((HERE / "examples" / "hello.cbl").read_text()))["asm"]
        (out / f"{name}.json").write_text(json.dumps({"cobol": text, **made}))
        listed.append({"name": name, "title": title, "speed": speed, "about": about})
    (out / "list.json").write_text(json.dumps(listed))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
