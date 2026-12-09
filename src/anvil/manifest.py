"""Versioned run manifest: safe reproducibility metadata emitted before each run.

The manifest records *identities* (revision, versions, hashes, limits), never content: no task
text, prompt text, file content, patches, or environment variable values are read or stored.
Anything that cannot be determined is recorded as an explicit ``unknown`` state with a short
fixed reason code rather than guessed.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from importlib import metadata
from pathlib import Path

from .models import Model, ToolSpec

MANIFEST_SCHEMA_VERSION = 1
PACKAGE_NAME = "anvil-coding-agent"
# Third-party packages that can influence model/provider behavior or the activity lifecycle.
TRACKED_DEPENDENCIES = (
    "langchain-core",
    "langchain-openai",
    "langchain-anthropic",
    "langchain-openrouter",
    "langgraph",
    "langgraph-checkpoint-sqlite",
)
_GIT_TIMEOUT_SECONDS = 10.0

GitRunner = Callable[[Sequence[str], Path], "subprocess.CompletedProcess[str]"]


def canonical_json(value: object) -> str:
    """Deterministic JSON used for every hash in the manifest."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def tool_schema_fingerprint(specs: Sequence[ToolSpec]) -> str:
    """Hash of the exact tool names, descriptions and JSON schemas, in presented order."""
    return sha256_text(
        canonical_json(
            [
                {"name": s.name, "description": s.description, "parameters": s.parameters}
                for s in specs
            ]
        )
    )


def _run_git(args: Sequence[str], cwd: Path) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(  # noqa: S603 - fixed argv, no shell, no user input
        ["git", *args],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_GIT_TIMEOUT_SECONDS,
        check=False,
    )


def _unknown(reason: str) -> dict[str, object]:
    return {"status": "unknown", "reason": reason}


def collect_source_identity(
    *, source_file: Path | None = None, git: GitRunner = _run_git
) -> dict[str, object]:
    """Identify the Anvil source checkout that is running, or say why it is unknown.

    Raw git output (paths, stderr) is never stored: only the commit hash, a dirty flag, and a
    count of changed paths. Uncommitted changes are *not* captured, only detected.
    """
    here = (source_file or Path(__file__)).resolve()
    try:
        head = git(["rev-parse", "--verify", "HEAD"], here.parent)
        if head.returncode != 0:
            return _unknown("not_a_git_checkout")
        revision = head.stdout.strip()
        if len(revision) not in (40, 64) or any(c not in "0123456789abcdef" for c in revision):
            return _unknown("unexpected_git_output")
        # Guard against a venv/site-packages install nested inside some unrelated repository.
        tracked = git(["ls-files", "--error-unmatch", "--", here.name], here.parent)
        if tracked.returncode != 0:
            return _unknown("source_not_tracked_by_enclosing_repository")
        status = git(["status", "--porcelain", "--untracked-files=normal"], here.parent)
        if status.returncode != 0:
            return _unknown("git_status_failed")
        changed = [line for line in status.stdout.splitlines() if line.strip()]
    except FileNotFoundError:
        return _unknown("git_unavailable")
    except subprocess.TimeoutExpired:
        return _unknown("git_timeout")
    except (OSError, ValueError):
        return _unknown("git_failed")
    return {
        "status": "ok",
        "vcs": "git",
        "revision": revision,
        "dirty": bool(changed),
        "changed_path_count": len(changed),
        "uncommitted_changes_captured": False,
    }


def _distribution_version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return "not_installed"
    except Exception:  # pragma: no cover - corrupt metadata must not break a run
        return "unknown"


def collect_environment() -> dict[str, object]:
    info = sys.version_info
    return {
        "python": f"{info.major}.{info.minor}.{info.micro}",
        "python_implementation": sys.implementation.name,
        "platform": sys.platform,
        "pointer_bits": 64 if sys.maxsize > 2**32 else 32,
        "anvil_package_version": _distribution_version(PACKAGE_NAME),
        "dependencies": {name: _distribution_version(name) for name in TRACKED_DEPENDENCIES},
    }


def build_run_manifest(
    *,
    model: Model,
    prompt_version: str,
    system_prompt: str,
    tool_specs: Sequence[ToolSpec],
    limits: Mapping[str, object],
    history: Mapping[str, object] | None = None,
    source: Mapping[str, object] | None = None,
    environment: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Build the JSON-serializable manifest for one run."""
    adapter = type(model)
    model_identity = {
        "adapter": f"{adapter.__module__}.{adapter.__qualname__}",
        "model_id": model.model_name,
    }
    for key in ("provider", "requested_effort"):  # absent for mock/default OpenAI runs
        if (value := getattr(model, key, None)) is not None:
            model_identity[key] = value
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "source": dict(source) if source is not None else collect_source_identity(),
        "environment": dict(environment) if environment is not None else collect_environment(),
        "model": model_identity,
        "prompt": {
            "version": prompt_version,
            "system_prompt_sha256": sha256_text(system_prompt),
            "system_prompt_chars": len(system_prompt),
        },
        "tools": {
            "names": [spec.name for spec in tool_specs],
            "schema_sha256": tool_schema_fingerprint(tool_specs),
        },
        "limits": dict(limits),
        "history": dict(history) if history is not None else {"strategy": "none"},
    }
