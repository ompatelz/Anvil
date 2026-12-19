"""Strict, bounded unified-diff parser/applier. The diff is data: nothing is executed or shelled out.

Accepted format (single file, no ---/+++ headers; the path is a separate argument):
    @@ -OLD_START,OLD_COUNT +NEW_START,NEW_COUNT @@
    <' ' context | '-' removed | '+' added lines>
Hunks must be in ascending, non-overlapping order, counts must match, and context/removed lines must
match the file exactly at the stated position (no fuzz, no offset search). Errors never echo diff text.
"""

from __future__ import annotations

import re

MAX_DIFF_BYTES = 64_000
MAX_HUNKS = 20
MAX_DIFF_LINES = 2_000
_HEADER = re.compile(r"^@@ -(\d{1,7})(?:,(\d{1,7}))? \+(\d{1,7})(?:,(\d{1,7}))? @@$")


def apply_unified_diff(text: str, diff: str) -> str:
    """Return `text` (LF-normalized, UTF-8 decoded) with `diff` applied, or raise ValueError."""
    if not isinstance(diff, str) or not diff.strip():
        raise ValueError("diff must be a non-empty string")
    if len(diff.encode("utf-8", errors="replace")) > MAX_DIFF_BYTES:
        raise ValueError(f"diff exceeds {MAX_DIFF_BYTES} bytes")
    diff = diff.replace("\r\n", "\n")
    if "\r" in diff or "\x00" in diff:
        raise ValueError("diff contains a stray carriage return or NUL")
    rows = diff.removesuffix("\n").split("\n")
    if len(rows) > MAX_DIFF_LINES:
        raise ValueError(f"diff exceeds {MAX_DIFF_LINES} lines")

    final_newline = text.endswith("\n") or not text  # a new file gets a trailing newline
    lines = text.removesuffix("\n").split("\n") if text else []
    out: list[str] = []
    cursor = 0  # index into `lines` of the next unconsumed original line
    hunks = 0
    i = 0
    while i < len(rows):
        m = _HEADER.match(rows[i])
        if not m:
            raise ValueError(f"diff line {i + 1}: expected a hunk header '@@ -a,b +c,d @@'")
        hunks += 1
        if hunks > MAX_HUNKS:
            raise ValueError(f"diff has more than {MAX_HUNKS} hunks")
        old_start, old_count = int(m[1]), int(m[2] if m[2] is not None else 1)
        new_start, new_count = int(m[3]), int(m[4] if m[4] is not None else 1)
        # Standard convention: an empty old range names the line *before* the insertion point.
        begin = old_start if old_count == 0 else old_start - 1
        if begin < cursor:
            raise ValueError(f"hunk {hunks}: out of order or overlapping")
        if begin + old_count > len(lines):
            raise ValueError(f"hunk {hunks}: range is beyond the end of the file")
        out.extend(lines[cursor:begin])
        # Strict semantics: the new range must start where the output so far says it does
        # (an empty new range names the line before the gap, like the old-side convention).
        expected_new = len(out) if new_count == 0 else len(out) + 1
        if new_start != expected_new:
            raise ValueError(f"hunk {hunks}: new start does not match the result position")
        pos, seen_old, seen_new = begin, 0, 0
        i += 1
        while i < len(rows) and not rows[i].startswith("@@"):
            row = rows[i]
            tag, body = row[:1], row[1:]
            if tag in (" ", "-"):
                if pos >= len(lines) or lines[pos] != body:
                    raise ValueError(f"hunk {hunks}: diff line {i + 1} does not match the file")
                pos += 1
                seen_old += 1
                if tag == " ":
                    out.append(body)
                    seen_new += 1
            elif tag == "+":
                out.append(body)
                seen_new += 1
            else:
                raise ValueError(f"diff line {i + 1}: lines must start with ' ', '-' or '+'")
            i += 1
        if (seen_old, seen_new) != (old_count, new_count):
            raise ValueError(f"hunk {hunks}: line counts do not match the header")
        cursor = pos
    out.extend(lines[cursor:])
    result = "\n".join(out)
    return result + "\n" if out and final_newline else result
