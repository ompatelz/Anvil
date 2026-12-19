"""Bounded workspace inspection and approval-gated edit proposal tools."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .checkpoints import Checkpoint, CheckpointError, CheckpointStore
from .models import ToolSpec
from .repomap import build_repo_map, is_link


SEARCH_REPLACE_TOOL = "propose_search_replace"
UNIFIED_DIFF_TOOL = "propose_unified_diff"
REPO_MAP_TOOL = "python_repo_map"
_IGNORED_DIRECTORIES = {".anvil", ".git", ".venv", "__pycache__", "node_modules"}
_SENSITIVE_NAMES = {".netrc", "id_rsa", "id_ed25519"}
_SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore"}


@dataclass(frozen=True)
class ToolOutcome:
    output: str
    ok: bool


class WorkspaceTools:
    """Provide bounded file listing, reading, and plain-text search."""

    def __init__(
        self,
        root: Path,
        *,
        max_output_chars: int = 6_000,
        enable_edit_proposals: bool = False,
        enable_search_replace: bool = False,
        enable_unified_diff: bool = False,
        enable_repo_map: bool = False,
    ) -> None:
        self.root = root.resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError(f"workspace is not a directory: {self.root}")
        if max_output_chars < 1:
            raise ValueError("max_output_chars must be positive")
        self.max_output_chars = max_output_chars
        self.enable_edit_proposals = enable_edit_proposals
        self.enable_search_replace = enable_search_replace
        self.enable_unified_diff = enable_unified_diff
        self.enable_repo_map = enable_repo_map
        self.checkpoints = (
            CheckpointStore(self.root)
            if enable_edit_proposals or enable_search_replace or enable_unified_diff
            else None
        )

    @property
    def specs(self) -> tuple[ToolSpec, ...]:
        base_specs = (
            ToolSpec(
                name="list_dir",
                description="List files and folders beneath the workspace.",
                parameters={
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="read_file",
                description="Read a UTF-8 text file beneath the workspace.",
                parameters={
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="grep",
                description="Find case-sensitive text in files beneath the workspace.",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "path": {"type": "string"},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
            ),
        )
        edit_specs: tuple[ToolSpec, ...] = ()
        if self.enable_edit_proposals:
            edit_specs += (
                ToolSpec(
                    name="propose_file_edit",
                    description=(
                        "Stage a full replacement for an existing UTF-8 file or propose a new UTF-8 file "
                        "in an existing directory as a review checkpoint. This does not change the "
                        "workspace. The user must inspect and explicitly approve it."
                    ),
                    parameters={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["path", "content"],
                        "additionalProperties": False,
                    },
                ),
            )
        if self.enable_search_replace:
            edit_specs += (
                ToolSpec(
                    name=SEARCH_REPLACE_TOOL,
                    description=(
                        "Stage one exact text replacement in an existing UTF-8 file as a review "
                        "checkpoint. `old` must occur exactly once in the file (include enough "
                        "surrounding context to make it unique) and must differ from `new`. This "
                        "does not change the workspace. The user must inspect and explicitly "
                        "approve it."
                    ),
                    parameters={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "old": {"type": "string"},
                            "new": {"type": "string"},
                        },
                        "required": ["path", "old", "new"],
                        "additionalProperties": False,
                    },
                ),
            )
        if self.enable_unified_diff:
            edit_specs += (
                ToolSpec(
                    name=UNIFIED_DIFF_TOOL,
                    description=(
                        "Stage a strict unified diff for one existing UTF-8 file as a review "
                        "checkpoint. `diff` contains only hunks: `@@ -a,b +c,d @@` headers followed "
                        "by lines starting with ' ' (context), '-' (removed) or '+' (added); no "
                        "file headers. Context and removed lines must match the file exactly at "
                        "the stated line numbers (no fuzz). Limits: 20 hunks, 2000 diff lines, "
                        "64 KB. This does not change the workspace. The user must inspect and "
                        "explicitly approve it."
                    ),
                    parameters={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "diff": {"type": "string"},
                        },
                        "required": ["path", "diff"],
                        "additionalProperties": False,
                    },
                ),
            )
        map_specs: tuple[ToolSpec, ...] = ()
        if self.enable_repo_map:
            map_specs = (
                ToolSpec(
                    name=REPO_MAP_TOOL,
                    description=(
                        "List class, function and method names with line numbers for Python files "
                        "beneath the workspace (parsed statically; no bodies, literals or docstrings). "
                        "Bounded to 200 files; use it to choose files to read."
                    ),
                    parameters={
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "additionalProperties": False,
                    },
                ),
            )
        return base_specs + edit_specs + map_specs

    def execute(
        self,
        name: str,
        arguments: Mapping[str, object],
        *,
        run_id: str | None = None,
    ) -> ToolOutcome:
        """Validate and execute one allowlisted workspace tool."""
        if not isinstance(arguments, Mapping):
            return ToolOutcome("Tool arguments must be an object.", False)
        if name == "propose_file_edit":
            if self.checkpoints is None or not self.enable_edit_proposals:
                return ToolOutcome("File edit proposals are disabled for this run.", False)
            try:
                if set(arguments) != {"path", "content"}:
                    raise ValueError("arguments must be exactly path and content")
                path = arguments.get("path")
                content = arguments.get("content")
                if not isinstance(path, str) or not isinstance(content, str):
                    raise ValueError("path and content must be strings")
                self._require_no_prior_proposal(run_id)
                checkpoint = self.checkpoints.stage(path, content, run_id=run_id)
                return ToolOutcome(self._bound(self._proposal_saved(checkpoint)), True)
            except (OSError, UnicodeError, ValueError, CheckpointError) as exc:
                return ToolOutcome(f"{type(exc).__name__}: {exc}", False)
        if name == SEARCH_REPLACE_TOOL:
            if self.checkpoints is None or not self.enable_search_replace:
                return ToolOutcome("Search/replace proposals are disabled for this run.", False)
            try:
                # Error text must never echo old/new (or model-chosen key names) into traces.
                if set(arguments) != {"path", "old", "new"}:
                    raise ValueError("arguments must be exactly path, old and new")
                path = arguments["path"]
                old = arguments["old"]
                new = arguments["new"]
                if not all(isinstance(value, str) for value in (path, old, new)):
                    raise ValueError("path, old and new must be strings")
                self._require_no_prior_proposal(run_id)
                checkpoint = self.checkpoints.stage_replacement(path, old, new, run_id=run_id)
                return ToolOutcome(self._bound(self._proposal_saved(checkpoint)), True)
            except (OSError, UnicodeError, ValueError, CheckpointError) as exc:
                return ToolOutcome(f"{type(exc).__name__}: {exc}", False)
        if name == UNIFIED_DIFF_TOOL:
            if self.checkpoints is None or not self.enable_unified_diff:
                return ToolOutcome("Unified diff proposals are disabled for this run.", False)
            try:
                # Error text must never echo the diff (or model-chosen key names).
                if set(arguments) != {"path", "diff"}:
                    raise ValueError("arguments must be exactly path and diff")
                path = arguments["path"]
                diff = arguments["diff"]
                if not isinstance(path, str) or not isinstance(diff, str):
                    raise ValueError("path and diff must be strings")
                self._require_no_prior_proposal(run_id)
                checkpoint = self.checkpoints.stage_unified_diff(path, diff, run_id=run_id)
                return ToolOutcome(self._bound(self._proposal_saved(checkpoint)), True)
            except (OSError, UnicodeError, ValueError, CheckpointError) as exc:
                return ToolOutcome(f"{type(exc).__name__}: {exc}", False)
        if name == REPO_MAP_TOOL and not self.enable_repo_map:
            return ToolOutcome("Repository map is disabled for this run.", False)
        handlers = {
            "list_dir": self._list_dir,
            "read_file": self._read_file,
            "grep": self._grep,
            REPO_MAP_TOOL: self._repo_map,
        }
        handler = handlers.get(name)
        if handler is None:
            return ToolOutcome(f"Unknown tool: {name}", False)
        try:
            output = handler(arguments)
        except (OSError, UnicodeError, ValueError) as exc:
            return ToolOutcome(f"{type(exc).__name__}: {exc}", False)
        return ToolOutcome(self._bound(output), True)

    def _require_no_prior_proposal(self, run_id: str | None) -> None:
        assert self.checkpoints is not None
        if run_id and any(item.run_id == run_id for item in self.checkpoints.list()):
            raise ValueError(
                "this activity already has an edit proposal; review it before starting another run"
            )

    @staticmethod
    def _proposal_saved(checkpoint: Checkpoint) -> str:
        return (
            f"Proposal saved as checkpoint {checkpoint.checkpoint_id}. "
            "The workspace file is unchanged. Show the diff with "
            f"`anvil checkpoint show {checkpoint.checkpoint_id}` and wait for user approval."
        )

    def _list_dir(self, arguments: Mapping[str, object]) -> str:
        self._check_keys(arguments, {"path"})
        path = self._workspace_path(arguments.get("path", "."))
        self._reject_sensitive(path)
        if not path.is_dir():
            raise ValueError("path is not a directory")
        entries = []
        for child in sorted(path.iterdir(), key=lambda item: item.name.casefold()):
            if child.name in _IGNORED_DIRECTORIES or self._is_sensitive(child):
                continue
            kind = "dir" if child.is_dir() else "file"
            entries.append(f"{kind}\t{child.name}")
        return "\n".join(entries) if entries else "(empty directory)"

    def _read_file(self, arguments: Mapping[str, object]) -> str:
        self._check_keys(arguments, {"path"})
        path = self._workspace_path(arguments.get("path"))
        self._reject_sensitive(path)
        if not path.is_file():
            raise ValueError("path is not a file")
        if path.stat().st_size > 256_000:
            raise ValueError("file exceeds the 256 KB read limit")
        return path.read_text(encoding="utf-8")

    def _grep(self, arguments: Mapping[str, object]) -> str:
        self._check_keys(arguments, {"query", "path"})
        query = arguments.get("query")
        if not isinstance(query, str) or not query:
            raise ValueError("query must be a non-empty string")
        start = self._workspace_path(arguments.get("path", "."))
        self._reject_sensitive(start)
        candidates = [start] if start.is_file() else self._walk_files(start)
        results: list[str] = []
        inspected = 0
        for path in candidates:
            if self._is_sensitive(path):
                continue
            inspected += 1
            if inspected > 1_000:
                results.append("Search stopped at the 1,000-file limit.")
                break
            try:
                with path.open("r", encoding="utf-8") as stream:
                    for line_number, line in enumerate(stream, start=1):
                        if query in line:
                            relative = path.relative_to(self.root).as_posix()
                            results.append(f"{relative}:{line_number}:{line.rstrip()[:500]}")
                            if len(results) >= 100:
                                results.append("Search stopped at the 100-match limit.")
                                return "\n".join(results)
            except UnicodeError:
                continue  # Binary or non-UTF-8 files are outside this tool's scope.
        return "\n".join(results) if results else "No matches."

    def _repo_map(self, arguments: Mapping[str, object]) -> str:
        self._check_keys(arguments, {"path"})
        raw = arguments.get("path", ".")
        start = self._workspace_path(raw)
        self._reject_sensitive(start)
        skip = lambda p: p.name in _IGNORED_DIRECTORIES or self._is_sensitive(p)
        if any(skip(self.root / part) for part in start.relative_to(self.root).parts[:-1]) or (
            start.is_dir() and start != self.root and skip(start)
        ):
            raise ValueError("path is inside an ignored directory")
        probe = self.root
        for part in Path(raw).parts:  # resolve() hides links in the middle of the path
            probe = probe / part
            if is_link(probe):
                raise ValueError("symlinks and junctions are not followed")
        return build_repo_map(
            start,
            self.root,
            skip_dir=skip,
            skip_file=self._is_sensitive,
            max_chars=self.max_output_chars,
        )

    def _walk_files(self, start: Path) -> list[Path]:
        if not start.is_dir():
            raise ValueError("path is not a file or directory")
        files: list[Path] = []
        for current, directories, names in os.walk(start, followlinks=False):
            directories[:] = sorted(
                name
                for name in directories
                if name not in _IGNORED_DIRECTORIES
                and not (Path(current) / name).is_symlink()
                and not self._is_sensitive(Path(current) / name)
            )
            for name in sorted(names, key=str.casefold):
                path = Path(current) / name
                if path.is_symlink() or self._is_sensitive(path):
                    continue
                files.append(path)
        return files

    def _workspace_path(self, raw_path: object) -> Path:
        if not isinstance(raw_path, str) or not raw_path:
            raise ValueError("path must be a non-empty relative string")
        requested = Path(raw_path)
        if requested.is_absolute():
            raise ValueError("absolute paths are not allowed")
        resolved = (self.root / requested).resolve(strict=False)
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise ValueError("path escapes the workspace") from exc
        return resolved

    @staticmethod
    def _check_keys(arguments: Mapping[str, object], allowed: set[str]) -> None:
        unknown = set(arguments) - allowed
        if unknown:
            raise ValueError(f"unexpected argument(s): {', '.join(sorted(unknown))}")

    @staticmethod
    def _is_sensitive(path: Path) -> bool:
        return WorkspaceTools._is_sensitive_name(path.name)

    @staticmethod
    def _is_sensitive_name(raw_name: str) -> bool:
        name = raw_name.casefold()
        return (
            name == ".env"
            or name.startswith(".env.")
            or name in _SENSITIVE_NAMES
            or "secret" in name
            or "credential" in name
            or Path(name).suffix.casefold() in _SENSITIVE_SUFFIXES
        )

    def _reject_sensitive(self, path: Path) -> None:
        relative = path.relative_to(self.root)
        if any(part.casefold() == ".anvil" for part in relative.parts):
            raise ValueError("access to Anvil's private run and checkpoint data is blocked")
        if any(part.casefold() == ".git" for part in relative.parts):
            raise ValueError("access to git metadata (config may hold credentials) is blocked")
        if any(self._is_sensitive_name(part) for part in relative.parts):
            raise ValueError("access to likely secret files is blocked")

    def _bound(self, output: str) -> str:
        if len(output) <= self.max_output_chars:
            return output
        return output[: self.max_output_chars] + "\n[output truncated]"
