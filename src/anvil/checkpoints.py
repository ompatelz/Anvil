"""Durable, approval-gated checkpoints for single-file edits and additions."""

from __future__ import annotations

import base64
import difflib
import hashlib
import json
import os
import stat
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from .unified_diff import apply_unified_diff


CheckpointStatus = Literal["pending", "approved", "applied", "rejected", "stale", "undone"]
_MAX_FILE_BYTES = 256_000
_WINDOWS_DEVICE_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10)),
}


class CheckpointError(ValueError):
    """A checkpoint cannot safely be read or applied."""


@dataclass(frozen=True)
class Checkpoint:
    checkpoint_id: str
    run_id: str | None
    path: str
    base_exists: bool
    base_sha256: str
    proposed_sha256: str
    base_content: bytes
    proposed_content: bytes
    status: CheckpointStatus
    created_at: str
    history: tuple[tuple[CheckpointStatus, str], ...]


class CheckpointStore:
    """Persist proposals outside the model's tool surface and apply after approval."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace.resolve(strict=True)
        if not self.workspace.is_dir():
            raise ValueError("workspace is not a directory")
        self.directory = self.workspace / ".anvil" / "checkpoints"

    def stage(self, path: str, proposed_text: str, *, run_id: str | None = None) -> Checkpoint:
        if not isinstance(proposed_text, str):
            raise CheckpointError("proposed content must be text")
        target = self._target(path, allow_missing=True)
        base_exists = target.exists()
        before = self._read_bounded(target) if base_exists else b""
        return self._stage_bytes(target, base_exists, before, proposed_text, run_id)

    def stage_replacement(
        self, path: str, old: str, new: str, *, run_id: str | None = None
    ) -> Checkpoint:
        """Stage one exact, unique text replacement in an existing file.

        The file is read once; the same bytes become the checkpoint's base, so the
        stored base hash matches the content the replacement was computed from.
        Error messages never echo ``old`` or ``new``.
        """
        if not isinstance(old, str) or not isinstance(new, str):
            raise CheckpointError("old and new must be text")
        if not old:
            raise CheckpointError("old text must not be empty")
        target, before, text = self._read_lf_text(path)
        old = old.replace("\r\n", "\n").replace("\r", "\n")
        new = new.replace("\r\n", "\n").replace("\r", "\n")
        if old == new:
            raise CheckpointError("replacement is a no-op: old and new text are identical")
        first = text.find(old)
        if first < 0:
            raise CheckpointError("old text was not found in the file")
        if text.find(old, first + 1) >= 0:  # also catches overlapping occurrences
            raise CheckpointError(
                "old text occurs more than once; include more surrounding context to make it unique"
            )
        proposed = text[:first] + new + text[first + len(old) :]
        return self._stage_bytes(target, True, before, proposed, run_id)

    def stage_unified_diff(
        self, path: str, diff: str, *, run_id: str | None = None
    ) -> Checkpoint:
        """Stage a strict bounded unified diff (parsed as data) against an existing file."""
        if not isinstance(diff, str):
            raise CheckpointError("diff must be text")
        target, before, text = self._read_lf_text(path)
        try:
            proposed = apply_unified_diff(text, diff)
        except ValueError as exc:  # messages never contain diff or file text
            raise CheckpointError(f"invalid diff: {exc}") from None
        return self._stage_bytes(target, True, before, proposed, run_id)

    def _read_lf_text(self, path: str) -> tuple[Path, bytes, str]:
        target = self._target(path)  # existing regular file only
        before = self._read_bounded(target)
        text = self._decode_bounded(before)
        crlf_count = before.count(b"\r\n")
        lf_count = before.count(b"\n") - crlf_count
        if before.count(b"\r") != crlf_count or (crlf_count and lf_count):
            raise CheckpointError(
                "this edit format needs a file with consistent LF or CRLF line endings"
            )
        return target, before, text.replace("\r\n", "\n")

    def _stage_bytes(
        self,
        target: Path,
        base_exists: bool,
        before: bytes,
        proposed_text: str,
        run_id: str | None,
    ) -> Checkpoint:
        self._decode_bounded(before)
        normalized_proposal = proposed_text.replace("\r\n", "\n").replace("\r", "\n")
        crlf_count = before.count(b"\r\n")
        lf_count = before.count(b"\n") - crlf_count
        if crlf_count > lf_count:
            normalized_proposal = normalized_proposal.replace("\n", "\r\n")
        after = normalized_proposal.encode("utf-8")
        if len(after) > _MAX_FILE_BYTES:
            raise CheckpointError("proposed content exceeds the 256 KB checkpoint limit")
        if before == after:
            raise CheckpointError("proposed content is identical to the current file")

        created_at = datetime.now(timezone.utc).isoformat()
        checkpoint = Checkpoint(
            checkpoint_id=str(uuid.uuid4()),
            run_id=run_id,
            path=target.relative_to(self.workspace).as_posix(),
            base_exists=base_exists,
            base_sha256=self._sha256(before),
            proposed_sha256=self._sha256(after),
            base_content=before,
            proposed_content=after,
            status="pending",
            created_at=created_at,
            history=(("pending", created_at),),
        )
        self._save(checkpoint)
        return checkpoint

    def get(self, checkpoint_id: str) -> Checkpoint:
        path = self._checkpoint_path(checkpoint_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            checkpoint = Checkpoint(
                checkpoint_id=data["checkpoint_id"],
                run_id=data.get("run_id"),
                path=data["path"],
                base_exists=data.get("base_exists", True),
                base_sha256=data["base_sha256"],
                proposed_sha256=data["proposed_sha256"],
                base_content=base64.b64decode(data["base_content"], validate=True),
                proposed_content=base64.b64decode(data["proposed_content"], validate=True),
                status=data["status"],
                created_at=data["created_at"],
                history=tuple(
                    (event["status"], event["at"])
                    for event in data["history"]
                ),
            )
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise CheckpointError(f"checkpoint is missing or invalid: {checkpoint_id}") from exc
        if (
            checkpoint.checkpoint_id != checkpoint_id
            or self._sha256(checkpoint.base_content) != checkpoint.base_sha256
            or self._sha256(checkpoint.proposed_content) != checkpoint.proposed_sha256
            or data.get("schema_version") not in {1, 2}
            or not isinstance(checkpoint.base_exists, bool)
            or not isinstance(checkpoint.status, str)
            or checkpoint.status not in {"pending", "approved", "applied", "rejected", "stale", "undone"}
            or not checkpoint.history
            or checkpoint.history[0][0] != "pending"
            or checkpoint.history[-1][0] != checkpoint.status
            or any(
                not isinstance(status, str)
                or status not in {"pending", "approved", "applied", "rejected", "stale", "undone"}
                or not isinstance(timestamp, str)
                for status, timestamp in checkpoint.history
            )
        ):
            raise CheckpointError("checkpoint integrity validation failed")
        return checkpoint

    def list(self) -> list[Checkpoint]:
        self._ensure_directory()
        checkpoints = [self.get(path.stem) for path in self.directory.glob("*.json")]
        return sorted(checkpoints, key=lambda item: item.created_at)

    def diff(self, checkpoint_id: str) -> str:
        checkpoint = self.get(checkpoint_id)
        before = checkpoint.base_content.decode("utf-8").replace("\r\n", "\n").splitlines(True)
        after = checkpoint.proposed_content.decode("utf-8").replace("\r\n", "\n").splitlines(True)
        diff_lines = list(
            difflib.unified_diff(
                before,
                after,
                fromfile=f"a/{checkpoint.path}" if checkpoint.base_exists else "/dev/null",
                tofile=f"b/{checkpoint.path}",
                lineterm="\n",
            )
        )
        if not diff_lines:
            return "(empty diff)\n"
        # Only a side's final line can lack its newline; mark it as git does.
        return "".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            for line in diff_lines
        )

    def approve_and_apply(self, checkpoint_id: str, *, confirmed: bool) -> Checkpoint:
        checkpoint = self.get(checkpoint_id)
        if checkpoint.status == "applied":
            target = self._target(checkpoint.path)
            if self._sha256(target.read_bytes()) == checkpoint.proposed_sha256:
                return checkpoint
            stale = self._with_status(checkpoint, "stale")
            self._save(stale)
            raise CheckpointError("applied file changed; refusing to replay this checkpoint")
        if checkpoint.status == "pending":
            if not confirmed:
                raise CheckpointError("explicit approval is required before applying a checkpoint")
            checkpoint = self._with_status(checkpoint, "approved")
            self._save(checkpoint)
        elif checkpoint.status != "approved":
            raise CheckpointError(f"checkpoint is {checkpoint.status}; only pending or approved checkpoints can apply")

        target = self._target(checkpoint.path, allow_missing=True)
        current_exists = target.exists()
        current = target.read_bytes() if current_exists else b""
        already_applied = current_exists and self._sha256(current) == checkpoint.proposed_sha256
        if current_exists != checkpoint.base_exists and not already_applied:
            stale = self._with_status(checkpoint, "stale")
            self._save(stale)
            raise CheckpointError("target existence changed after checkpoint creation; refusing to overwrite it")
        if already_applied:
            applied = self._with_status(checkpoint, "applied")
            self._save(applied)
            return applied
        if self._sha256(current) != checkpoint.base_sha256:
            stale = self._with_status(checkpoint, "stale")
            self._save(stale)
            raise CheckpointError("file changed after checkpoint creation; refusing to overwrite it")

        if not checkpoint.base_exists:
            self._create_new_file(target, checkpoint.proposed_content)
            applied = self._with_status(checkpoint, "applied")
            self._save(applied)
            return applied

        temp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=target.parent, prefix=f".{target.name}.anvil-", delete=False
            ) as stream:
                temp_name = stream.name
                stream.write(checkpoint.proposed_content)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temp_name, stat.S_IMODE(target.stat().st_mode))
            if self._sha256(target.read_bytes()) != checkpoint.base_sha256:
                stale = self._with_status(checkpoint, "stale")
                self._save(stale)
                raise CheckpointError("file changed during approval; refusing to overwrite it")
            os.replace(temp_name, target)
            temp_name = None
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass

        applied = self._with_status(checkpoint, "applied")
        self._save(applied)
        return applied

    def reject(self, checkpoint_id: str) -> Checkpoint:
        checkpoint = self.get(checkpoint_id)
        if checkpoint.status == "rejected":
            return checkpoint
        if checkpoint.status not in {"pending", "approved"}:
            raise CheckpointError(f"checkpoint is {checkpoint.status}; it cannot be rejected")
        rejected = self._with_status(checkpoint, "rejected")
        self._save(rejected)
        return rejected

    def undo(self, checkpoint_id: str) -> Checkpoint:
        checkpoint = self.get(checkpoint_id)
        if checkpoint.status != "applied":
            raise CheckpointError("only an applied checkpoint can be undone")
        target = self._target(checkpoint.path)
        current = target.read_bytes()
        if self._sha256(current) == checkpoint.base_sha256:
            undone = self._with_status(checkpoint, "undone")
            self._save(undone)
            return undone
        if self._sha256(current) != checkpoint.proposed_sha256:
            stale = self._with_status(checkpoint, "stale")
            self._save(stale)
            raise CheckpointError("file changed after apply; refusing to overwrite it during undo")
        if not checkpoint.base_exists:
            target.unlink()
            undone = self._with_status(checkpoint, "undone")
            self._save(undone)
            return undone
        try:
            self._atomic_replace(
                target,
                checkpoint.base_content,
                expected_sha256=checkpoint.proposed_sha256,
            )
        except CheckpointError:
            stale = self._with_status(checkpoint, "stale")
            self._save(stale)
            raise
        undone = self._with_status(checkpoint, "undone")
        self._save(undone)
        return undone

    @staticmethod
    def _read_bounded(target: Path) -> bytes:
        """Read at most the limit plus a one-byte sentinel from the open descriptor."""
        with target.open("rb") as stream:
            data = stream.read(_MAX_FILE_BYTES + 1)
        if len(data) > _MAX_FILE_BYTES:
            raise CheckpointError("file exceeds the 256 KB checkpoint limit")
        return data

    @staticmethod
    def _decode_bounded(content: bytes) -> str:
        if len(content) > _MAX_FILE_BYTES:
            raise CheckpointError("file exceeds the 256 KB checkpoint limit")
        try:
            return content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CheckpointError("only UTF-8 text files can be edited") from exc

    def _target(self, raw_path: str, *, allow_missing: bool = False) -> Path:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise CheckpointError("path must be a non-empty relative string")
        relative = Path(raw_path)
        if relative.is_absolute() or any(part in {"..", "."} for part in relative.parts):
            raise CheckpointError("path must stay beneath the workspace")
        if any(":" in part or part != part.rstrip(". ") for part in relative.parts):
            raise CheckpointError("path components may not contain ':' or end in '.' or a space")
        if os.name == "nt" and any(
            part.split(".")[0].casefold() in _WINDOWS_DEVICE_NAMES for part in relative.parts
        ):
            raise CheckpointError("reserved device names are blocked")
        self._check_parts(relative.parts)
        target = self.workspace / relative
        try:
            resolved = target.resolve(strict=not allow_missing)
            resolved_parts = resolved.relative_to(self.workspace).parts
        except (OSError, ValueError) as exc:
            raise CheckpointError("path escapes the workspace or its parent is missing") from exc
        # The OS may alias names (8.3 short names, case folding), so check the real path too.
        self._check_parts(resolved_parts)
        current = self.workspace
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise CheckpointError("editing paths that contain symlinks is blocked")
        if target.exists() and not target.is_file():
            raise CheckpointError("target is not a regular file")
        if not allow_missing and not target.is_file():
            raise CheckpointError("only existing regular files can be edited")
        if allow_missing and not target.parent.is_dir():
            raise CheckpointError("parent directory must already exist")
        return target

    def _check_parts(self, parts: tuple[str, ...]) -> None:
        if any(part.casefold() in {".anvil", ".git", ".venv", "node_modules"} for part in parts):
            raise CheckpointError("editing Anvil metadata or generated directories is blocked")
        if any(self._is_sensitive_name(part) for part in parts):
            raise CheckpointError("editing likely secret files is blocked")

    def _checkpoint_path(self, checkpoint_id: str) -> Path:
        try:
            normalized = str(uuid.UUID(checkpoint_id))
        except (ValueError, AttributeError) as exc:
            raise CheckpointError("invalid checkpoint ID") from exc
        if normalized != checkpoint_id:
            raise CheckpointError("invalid checkpoint ID")
        self._ensure_directory()
        return self.directory / f"{normalized}.json"

    def _ensure_directory(self) -> None:
        anvil_dir = self.workspace / ".anvil"
        if anvil_dir.is_symlink():
            raise CheckpointError(".anvil cannot be a symlink")
        anvil_dir.mkdir(exist_ok=True)
        if self.directory.is_symlink():
            raise CheckpointError("checkpoint directory cannot be a symlink")
        self.directory.mkdir(exist_ok=True)

    def _save(self, checkpoint: Checkpoint) -> None:
        self._ensure_directory()
        payload = {
            "schema_version": 2,
            "checkpoint_id": checkpoint.checkpoint_id,
            "run_id": checkpoint.run_id,
            "path": checkpoint.path,
            "base_exists": checkpoint.base_exists,
            "base_sha256": checkpoint.base_sha256,
            "proposed_sha256": checkpoint.proposed_sha256,
            "base_content": base64.b64encode(checkpoint.base_content).decode("ascii"),
            "proposed_content": base64.b64encode(checkpoint.proposed_content).decode("ascii"),
            "status": checkpoint.status,
            "created_at": checkpoint.created_at,
            "history": [
                {"status": status, "at": timestamp}
                for status, timestamp in checkpoint.history
            ],
        }
        destination = self.directory / f"{checkpoint.checkpoint_id}.json"
        temp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.directory, prefix=".checkpoint-", delete=False
            ) as stream:
                temp_name = stream.name
                json.dump(payload, stream, ensure_ascii=False, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, destination)
        finally:
            if temp_name is not None and os.path.exists(temp_name):
                os.unlink(temp_name)

    @staticmethod
    def _with_status(checkpoint: Checkpoint, status: CheckpointStatus) -> Checkpoint:
        history = checkpoint.history
        if status != checkpoint.status:
            history += ((status, datetime.now(timezone.utc).isoformat()),)
        return Checkpoint(
            checkpoint_id=checkpoint.checkpoint_id,
            run_id=checkpoint.run_id,
            path=checkpoint.path,
            base_exists=checkpoint.base_exists,
            base_sha256=checkpoint.base_sha256,
            proposed_sha256=checkpoint.proposed_sha256,
            base_content=checkpoint.base_content,
            proposed_content=checkpoint.proposed_content,
            status=status,
            created_at=checkpoint.created_at,
            history=history,
        )

    @staticmethod
    def _create_new_file(path: Path, content: bytes) -> None:
        temp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as stream:
                temp_name = stream.name
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temp_name, path)
            except FileExistsError as exc:
                raise CheckpointError("target was created while approval was pending") from exc
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass

    @staticmethod
    def _atomic_replace(path: Path, content: bytes, *, expected_sha256: str) -> None:
        temp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as stream:
                temp_name = stream.name
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temp_name, stat.S_IMODE(path.stat().st_mode))
            if CheckpointStore._sha256(path.read_bytes()) != expected_sha256:
                raise CheckpointError("file changed during undo; refusing to overwrite it")
            os.replace(temp_name, path)
            temp_name = None
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass

    @staticmethod
    def _sha256(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    @staticmethod
    def _is_sensitive_name(raw_name: str) -> bool:
        name = raw_name.casefold()
        return (
            name == ".env"
            or name.startswith(".env.")
            or name in {".netrc", "id_rsa", "id_ed25519"}
            or any(marker in name for marker in ("secret", "credential"))
            or Path(name).suffix in {".pem", ".key", ".p12", ".pfx", ".keystore"}
        )
