"""What the page asks of cobasm: the assembly of a program, and where its data lies. JSON, both ways.

The site's build runs it on the examples, and the page runs it in Pyodide on whatever is typed.
"""
import json
import cobasm


def kind_of(item):
    if item.children:
        return "group"
    if item.kind == "alnum":
        return "edited" if item.edit else "text"
    if item.kind == "bin" or item.enc in ("comp", "comp5") or item.kind == "num" and not item.raw:
        return "binary"
    return "packed" if item.enc == "comp3" else "digits"


def describe(item, path=()):
    """An item and those under it, as the page draws and reads them."""
    name = item.name or "FILLER"
    out = {"name": name, "at": item.offset, "size": item.size, "kind": kind_of(item), "line": int(item.line or 0),
           "times": item.occurs or 0, "signed": bool(item.signed), "scale": item.scale,
           "little": item.kind == "bin" or not item.raw or item.enc != "comp",
           "own": item.kind == "num" and not item.raw,
           "const": item.const is not None, "sym": item.sym, "again": item.redefines is not None}
    if item.children:
        out["under"] = [describe(child, path + (name,)) for child in item.children]
    return out


def compile_for_page(text, free=False):
    """{"asm", "items"} for a program, or {"error", "line"}"""
    kept = []
    finish = cobasm.finish_items

    def keep(whole):
        done = finish(whole)
        kept.extend(whole.records)
        return done

    cobasm.finish_items = keep
    try:
        asm = cobasm.compile_source(text, free, {"debug": "program.cbl"})
    except cobasm.CobolError as ex:
        return json.dumps({"error": str(ex), "line": int(ex.line or 0)})
    except RecursionError:
        return json.dumps({"error": "this program is nested too deeply for the browser", "line": 0})
    finally:
        cobasm.finish_items = finish
    return json.dumps({"asm": asm, "items": [describe(r) for r in kept if r.name or r.children]})
