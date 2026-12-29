"""Put the README's speed table in a page, so that there is only one to keep right: speed.py README.md PAGE > OUT"""
import re
import sys
from pathlib import Path

rows = re.search(r"\| program \| GnuCOBOL \| cobasm \|.*?\n\|[-:| ]+\n((?:\|.*\n?)+)", Path(sys.argv[1]).read_text())
page = Path(sys.argv[2]).read_text()
if not rows or "<!--SPEED-->" not in page:
    sys.exit("speed.py: the README has no speed table, or the page no place for it")
cells = [[c.strip() for c in row.strip("|").split("|")] for row in rows[1].splitlines()]
table = "\n".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in cells)
sys.stdout.write(page.replace("<!--SPEED-->", table))
