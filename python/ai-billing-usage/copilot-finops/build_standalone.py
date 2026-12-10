#!/usr/bin/env python3
"""Build dist/copilot_finops_standalone.py, a single-file copy of the tool.

The finops/ package and copilot_finops.py stay the source of truth. This script
joins them into one file that can be copied to a client machine and run with
no other project files (config.yaml is optional; defaults are built in).

Usage:
    python build_standalone.py            # write the file
    python build_standalone.py --check    # exit 1 if the file is out of date

How it works:
  1. Takes the entry script's docstring, __future__ import, standard imports
     and dependency check as the file header.
  2. Appends each finops module in dependency order with its module docstring
     turned into comments and its package-relative imports removed.
  3. Appends the entry script's CLI functions.
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENTRY = ROOT / "copilot_finops.py"
OUT = ROOT / "dist" / "copilot_finops_standalone.py"

# Dependency order: each module only uses names from modules listed before it.
MODULES = [
    "config", "normalize", "loaders", "github_usage", "assumptions", "showback", "tokenomics",
    "unit_economics", "forecast", "quality", "readout", "workbook", "visuals", "report", "pipeline",
]


def _drop_lines(source: str, nodes: list[ast.stmt]) -> list[str | None]:
    """Return source lines with the line ranges of nodes replaced by None."""
    lines: list[str | None] = list(source.splitlines())
    for node in nodes:
        for i in range(node.lineno - 1, node.end_lineno):
            lines[i] = None
    return lines


def _is_internal_import(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        return node.level > 0 or (node.module or "").split(".")[0] == "finops" or node.module == "__future__"
    return False


def module_body(name: str) -> str:
    """One module's code with its docstring as comments and internal imports removed."""
    path = ROOT / "finops" / f"{name}.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    drop: list[ast.stmt] = []
    doc = ast.get_docstring(tree)
    if doc:
        drop.append(tree.body[0])
    drop += [n for n in ast.walk(tree) if _is_internal_import(n)]
    lines = _drop_lines(source, drop)
    header = [
        "",
        "",
        "# " + "=" * 76,
        f"# finops/{name}.py",
        *[("# " + d).rstrip() for d in (doc or "").splitlines()],
        "# " + "=" * 76,
    ]
    body = [ln for ln in lines if ln is not None]
    while body and not body[0].strip():
        body.pop(0)
    return "\n".join(header + [""] + body).rstrip() + "\n"


def entry_parts() -> tuple[str, str]:
    """Split the entry script into (header, cli body) around its finops imports."""
    source = ENTRY.read_text(encoding="utf-8")
    tree = ast.parse(source)
    finops_imports = [n for n in tree.body if _is_internal_import(n) and n.module != "__future__"]
    first = min(n.lineno for n in finops_imports) - 1
    last = max(n.end_lineno for n in finops_imports)
    lines = source.splitlines()
    header = "\n".join(lines[:first]).rstrip() + "\n"
    body = "\n".join(lines[last:]).strip() + "\n"
    return header, body


def build() -> str:
    """Return the full standalone source."""
    header, body = entry_parts()
    notice = (
        "# GENERATED FILE. Do not edit by hand.\n"
        "# Built by build_standalone.py from copilot_finops.py and the finops/ package.\n"
        "# Edit those files, then run: python build_standalone.py\n"
    )
    shebang, rest = header.split("\n", 1) if header.startswith("#!") else ("", header)
    parts = [(shebang + "\n" if shebang else "") + notice + rest]
    parts += [module_body(m) for m in MODULES]
    parts += ["\n\n# " + "=" * 76 + "\n# CLI\n# " + "=" * 76 + "\n\n" + body]
    out = "".join(parts)
    compile(out, str(OUT), "exec")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="exit 1 if the built file is out of date")
    args = ap.parse_args(argv)
    content = build()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != content:
            print(f"{OUT.relative_to(ROOT)} is out of date. Run: python build_standalone.py")
            return 1
        print(f"{OUT.relative_to(ROOT)} is up to date.")
        return 0
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(content, encoding="utf-8")
    print(f"Wrote {OUT.relative_to(ROOT)} ({content.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
