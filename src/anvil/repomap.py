"""Bounded Python symbol map built with ``ast`` only (no import or execution of repo code)."""

from __future__ import annotations

import ast
import itertools
import os
import stat
from pathlib import Path
from typing import Callable

MAX_FILES = 200
MAX_FILE_BYTES = 256_000
MAX_TOTAL_BYTES = 2_000_000
MAX_SCANNED_ENTRIES = 5_000  # every directory entry visited (files, dirs, others), skipped or not
MAX_READS = MAX_FILES  # read attempts, including ones that fail to parse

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


def _sort_key(name: str) -> tuple[str, str]:
    return (name.casefold(), name)  # raw name breaks casefold ties (e.g. A.py vs a.py)


def _read_limited(path: Path, limit: int) -> bytes:
    """Read at most limit+1 bytes from a regular file, checked on the opened descriptor."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)  # a FIFO must not block the open
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("not a regular file")
        return stream.read(limit + 1)


def _list_dir(path: Path, allowance: int) -> list[os.DirEntry] | None:
    """Sorted entries, reading at most allowance+1 from the OS; None if the directory is larger."""
    with os.scandir(path) as it:
        entries = list(itertools.islice(it, allowance + 1))
    if len(entries) > allowance:
        return None  # OS order is arbitrary, so never choose a subset of an oversized directory
    return sorted(entries, key=lambda e: _sort_key(e.name))


def _collect(start: Path, skip_dir, skip_file, notes: list[str]) -> list[Path]:
    found: list[Path] = []
    scanned = 0
    stack = [start]
    while stack:
        try:
            entries = _list_dir(stack.pop(), MAX_SCANNED_ENTRIES - scanned)
        except OSError:
            continue
        if entries is None:
            notes.append(f"Scan stopped at the {MAX_SCANNED_ENTRIES}-entry limit.")
            return found
        scanned += len(entries)
        subdirs: list[Path] = []
        for entry in entries:
            path = Path(entry.path)
            if is_link(path):
                continue
            if entry.is_dir(follow_symlinks=False):
                if not skip_dir(path):
                    subdirs.append(path)
            elif (
                entry.is_file(follow_symlinks=False)  # regular files only: no FIFOs or devices
                and entry.name.casefold().endswith(".py")
                and not skip_file(path)
            ):
                found.append(path)
        stack.extend(reversed(subdirs))  # depth-first in sorted order
    return found


def build_repo_map(
    start: Path,
    root: Path,
    *,
    skip_dir: Callable[[Path], bool],
    skip_file: Callable[[Path], bool],
    max_chars: int,
) -> str:
    """Deterministic symbol map of .py files under ``start``, bounded in every dimension."""
    if is_link(start):
        raise ValueError("symlinks and junctions are not followed")
    notes: list[str] = []
    if start.is_dir():
        candidates = _collect(start, skip_dir, skip_file, notes)
    elif (
        start.name.casefold().endswith(".py")
        and not skip_file(start)
        and stat.S_ISREG(os.lstat(start).st_mode)
    ):
        candidates = [start]
    else:
        raise ValueError("path is not a Python file")

    out: list[str] = []
    used = skipped = reads = 0
    for path in candidates:
        remaining = MAX_TOTAL_BYTES - used
        if reads >= MAX_READS or remaining <= 0:
            notes.append(
                f"Stopped at the {MAX_READS}-read limit."
                if reads >= MAX_READS
                else f"Stopped at the {MAX_TOTAL_BYTES}-byte input limit."
            )
            break
        reads += 1
        limit = min(MAX_FILE_BYTES, remaining)
        try:
            data = _read_limited(path, limit)
        except OSError:
            skipped += 1
            continue
        used += min(len(data), limit)
        if len(data) > limit:
            skipped += 1
            continue
        try:
            symbols = file_symbols(data)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            skipped += 1  # non-UTF-8 or unparseable: counted, never echoed
            continue
        out.append(path.relative_to(root).as_posix())
        out.extend(symbols)
    if skipped:
        notes.append(f"{skipped} file(s) skipped (too large, unreadable or unparseable).")
    text = "\n".join(out + notes) or "No Python files found."
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[output truncated]"
    return text
