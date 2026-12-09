"""Bounded Python symbol map built with ``ast`` only (no import or execution of repo code)."""

from __future__ import annotations

import ast
import os
import stat
from pathlib import Path
from typing import Callable

MAX_FILES = 200
MAX_FILE_BYTES = 256_000
MAX_TOTAL_BYTES = 2_000_000
MAX_SCANNED_ENTRIES = 5_000  # directory entries visited, so a huge tree of non-.py files still stops

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def is_link(path: Path) -> bool:
    """True for symlinks and Windows junctions/reparse points (``is_symlink`` misses junctions)."""
    if path.is_symlink():
        return True
    try:
        attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return True
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def file_symbols(source: bytes) -> list[str]:
    """Names and line numbers of classes/functions/methods; never bodies, literals or docstrings."""
    tree = ast.parse(source)
    lines: list[str] = []

    def visit(node: ast.AST, depth: int) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _DEFS):
                kind = "class" if isinstance(child, ast.ClassDef) else "def"
                lines.append(f"{'  ' * depth}{kind} {child.name} L{child.lineno}")
                if isinstance(child, ast.ClassDef):
                    visit(child, depth + 1)
            elif not isinstance(child, ast.expr):
                visit(child, depth)  # descend into if/try/with at the same depth

    visit(tree, 1)
    return lines


def build_repo_map(
    start: Path,
    root: Path,
    *,
    skip_dir: Callable[[Path], bool],
    skip_file: Callable[[Path], bool],
    max_chars: int,
) -> str:
    """Deterministic (sorted-path) symbol map of .py files under ``start``, bounded in every dimension."""
    if is_link(start):
        raise ValueError("symlinks and junctions are not followed")
    candidates: list[Path] = []
    notes: list[str] = []
    if start.is_file():
        candidates = [start]
    else:
        scanned = 0
        for current, directories, names in os.walk(start, followlinks=False):
            here = Path(current)
            directories[:] = sorted(
                (d for d in directories if not skip_dir(here / d) and not is_link(here / d)),
                key=str.casefold,
            )
            for name in sorted(names, key=str.casefold):
                scanned += 1
                path = here / name
                if scanned > MAX_SCANNED_ENTRIES:
                    notes.append(f"Scan stopped at the {MAX_SCANNED_ENTRIES}-entry limit.")
                    break
                if name.casefold().endswith(".py") and not skip_file(path) and not is_link(path):
                    candidates.append(path)
            else:
                continue
            break
    if start.is_file() and (not start.name.casefold().endswith(".py") or skip_file(start)):
        raise ValueError("path is not a Python file")

    out: list[str] = []
    used = skipped = parsed = 0
    for path in candidates:
        if parsed >= MAX_FILES:
            notes.append(f"Stopped at the {MAX_FILES}-file limit.")
            break
        try:
            size = path.stat().st_size
            if size > MAX_FILE_BYTES or used + size > MAX_TOTAL_BYTES:
                skipped += 1
                if used + size > MAX_TOTAL_BYTES:
                    notes.append(f"Stopped at the {MAX_TOTAL_BYTES}-byte input limit.")
                    break
                continue
            data = path.read_bytes()
            used += len(data)
            symbols = file_symbols(data)
        except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
            skipped += 1  # unreadable, non-UTF-8, or not parseable: counted, never echoed
            continue
        parsed += 1
        out.append(path.relative_to(root).as_posix())
        out.extend(symbols)
    if skipped:
        notes.append(f"{skipped} file(s) skipped (too large, unreadable or unparseable).")
    text = "\n".join(out + notes) or "No Python files found."
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[output truncated]"
    return text
