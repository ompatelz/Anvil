"""Operator-invoked Docker test runner for Anvil's own Python tests.

This is a fixed profile, not a general shell runner: the command run inside the container is a
constant and no caller-supplied command or argument reaches it. Docker is required; there is no
host fallback. Docker is a hardening layer, not a complete security boundary (see
docs/THREAT_MODEL.md).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

DEFAULT_IMAGE = "anvil-test-runner:py312"
IMAGE_BUILD_HELP = (
    "docker build -f docker/test-runner.Dockerfile -t anvil-test-runner:py312 docker/"
)

# Fixed test profile. Nothing here is derived from user, model, or repository input.
CONTAINER_WORKDIR = "/workspace"
TEST_COMMAND: tuple[str, ...] = (
    "python",
    "-B",
    "-m",
    "unittest",
    "discover",
    "-s",
    "tests",
)
CONTAINER_ENV: tuple[tuple[str, str], ...] = (
    ("PYTHONPATH", "/workspace/src"),
    ("PYTHONDONTWRITEBYTECODE", "1"),
    ("PYTHONUNBUFFERED", "1"),
    ("HOME", "/tmp"),
)
SNAPSHOT_ENTRIES: tuple[str, ...] = ("pyproject.toml", "src", "tests")
_SNAPSHOT_SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
_SNAPSHOT_SKIP_SUFFIXES = {".pyc", ".pyo", ".pem", ".key", ".p12", ".pfx", ".keystore"}
_SNAPSHOT_SKIP_NAMES = {".netrc", "id_rsa", "id_ed25519"}
_IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,120}(:[A-Za-z0-9._-]{1,128})?$")
_UNSAFE_MOUNT_CHARS = {",", '"', "'", "\n", "\r", "="}
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class SandboxError(RuntimeError):
    """The sandbox cannot run; the tests were not executed anywhere."""


@dataclass(frozen=True)
class SandboxLimits:
    timeout_seconds: float = 300.0
    max_output_bytes: int = 256 * 1024
    memory: str = "1g"
    cpus: str = "2"
    pids: int = 256
    tmpfs_size: str = "256m"
    nofile: int = 1024
    max_snapshot_files: int = 2000
    max_snapshot_bytes: int = 20 * 1024 * 1024


@dataclass(frozen=True)
class ExecResult:
    returncode: int | None
    stdout: bytes = b""
    stderr: bytes = b""
    timed_out: bool = False
    output_truncated: bool = False


class Executor(Protocol):
    def __call__(
        self, argv: Sequence[str], *, timeout: float, max_output_bytes: int
    ) -> ExecResult: ...


@dataclass(frozen=True)
class TestRunResult:
    __test__ = False  # not a unittest/pytest test class

    status: str  # passed | failed | timeout | output_limit
    exit_code: int | None
    output: str
    output_truncated: bool
    duration_seconds: float
    image: str
    image_id: str
    docker_version: str
    container_name: str
    command: tuple[str, ...] = field(default_factory=tuple)


def subprocess_executor(
    argv: Sequence[str], *, timeout: float, max_output_bytes: int
) -> ExecResult:
    """Run ``argv`` without a shell, bounding wall time and captured output."""
    try:
        proc = subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
    except OSError as exc:
        raise SandboxError(f"could not start {argv[0]!r}: {exc}") from exc

    buffers: dict[str, bytearray] = {"out": bytearray(), "err": bytearray()}
    lock = threading.Lock()
    exceeded = threading.Event()

    def pump(stream, key: str) -> None:
        while chunk := stream.read(4096):
            with lock:
                room = max_output_bytes - len(buffers["out"]) - len(buffers["err"])
                if len(chunk) > room:
                    buffers[key].extend(chunk[: max(room, 0)])
                    exceeded.set()
                    return  # stop reading; the caller kills the process
                buffers[key].extend(chunk)

    threads = [
        threading.Thread(target=pump, args=(proc.stdout, "out"), daemon=True),
        threading.Thread(target=pump, args=(proc.stderr, "err"), daemon=True),
    ]
    for thread in threads:
        thread.start()

    deadline = time.monotonic() + timeout
    timed_out = False
    while proc.poll() is None:
        if exceeded.is_set():
            break
        if time.monotonic() >= deadline:
            timed_out = True
            break
        time.sleep(0.05)
    if proc.poll() is None:
        proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover - defensive
        pass
    for thread in threads:
        thread.join(timeout=2)
    for stream in (proc.stdout, proc.stderr):
        try:
            stream.close()
        except OSError:  # pragma: no cover - defensive
            pass
    return ExecResult(
        returncode=proc.returncode,
        stdout=bytes(buffers["out"]),
        stderr=bytes(buffers["err"]),
        timed_out=timed_out,
        output_truncated=exceeded.is_set(),
    )


def validate_image(image: str) -> str:
    if not _IMAGE_RE.match(image) or "@" in image:
        raise SandboxError(
            f"invalid image name {image!r}: use a plain local name[:tag] (lowercase, no digests)"
        )
    return image


def validate_workspace(workspace: Path) -> Path:
    try:
        root = workspace.resolve(strict=True)
    except OSError as exc:
        raise SandboxError(f"workspace not found: {workspace}") from exc
    pyproject = root / "pyproject.toml"
    if not (
        root.is_dir()
        and pyproject.is_file()
        and (root / "src" / "anvil").is_dir()
        and (root / "tests").is_dir()
    ):
        raise SandboxError(
            f"{root} is not an Anvil checkout (expected pyproject.toml, src/anvil, tests). "
            "`anvil test` only runs this repository's own tests."
        )
    if "anvil-coding-agent" not in pyproject.read_text(encoding="utf-8", errors="replace"):
        raise SandboxError(f"{pyproject} does not describe the anvil-coding-agent project")
    return root


def create_snapshot(workspace: Path, destination: Path, limits: SandboxLimits) -> int:
    """Copy only the allowlisted entries; refuse symlinks. Returns the file count.

    Secrets such as ``.env``, ``.git``, and ``.anvil`` checkpoints/traces are never copied, so
    they are never visible to the container.
    """
    files = 0
    total = 0

    def copy_tree(src: Path, dst: Path) -> None:
        nonlocal files, total
        if src.is_symlink():
            raise SandboxError(f"refusing to snapshot symlink: {src}")
        if src.is_dir():
            dst.mkdir()
            for child in sorted(src.iterdir()):
                if (
                    child.name in _SNAPSHOT_SKIP_DIRS
                    or child.suffix.casefold() in _SNAPSHOT_SKIP_SUFFIXES
                    or child.name.casefold() in _SNAPSHOT_SKIP_NAMES
                    or child.name.casefold() == ".env"
                    or child.name.casefold().startswith(".env.")
                ):
                    continue
                copy_tree(child, dst / child.name)
        elif src.is_file():
            files += 1
            total += src.stat().st_size
            if files > limits.max_snapshot_files or total > limits.max_snapshot_bytes:
                raise SandboxError("workspace snapshot exceeds the file-count or size limit")
            shutil.copyfile(src, dst)
        else:
            raise SandboxError(f"refusing to snapshot special file: {src}")

    for name in SNAPSHOT_ENTRIES:
        copy_tree(workspace / name, destination / name)
    _make_world_readable(destination)
    return files


def _make_world_readable(root: Path) -> None:
    """Let the container's non-root user read the snapshot (mkdtemp creates it as 0700).

    The mount is read-only, so read/traverse bits for everyone are all that is needed; nothing
    here grants write or execute-on-files. No-op where POSIX modes do not apply (Windows).
    """
    if os.name != "posix":
        return
    root.chmod(0o755)
    for path in root.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)


def build_run_command(
    *, snapshot_dir: Path, image: str, container_name: str, limits: SandboxLimits
) -> list[str]:
    """Build the exact ``docker run`` argv. Pure; the only variable inputs are validated."""
    source = str(snapshot_dir)
    if any(ch in source for ch in _UNSAFE_MOUNT_CHARS):
        raise SandboxError(f"snapshot path contains characters unsafe for --mount: {source!r}")
    command = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--name",
        container_name,
        "--label",
        "anvil.test-runner=1",
        "--network",
        "none",
        "--read-only",
        "--user",
        "65534:65534",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        str(limits.pids),
        "--memory",
        limits.memory,
        "--memory-swap",
        limits.memory,
        "--cpus",
        limits.cpus,
        "--ulimit",
        f"nofile={limits.nofile}:{limits.nofile}",
        "--tmpfs",
        f"/tmp:rw,noexec,nosuid,nodev,size={limits.tmpfs_size}",
        "--mount",
        f"type=bind,source={source},target={CONTAINER_WORKDIR},readonly",
        "--workdir",
        CONTAINER_WORKDIR,
    ]
    for key, value in CONTAINER_ENV:
        command += ["--env", f"{key}={value}"]
    command.append(image)
    command.extend(TEST_COMMAND)
    return command


def _decode(raw: bytes) -> str:
    return _CONTROL_RE.sub("?", raw.decode("utf-8", errors="replace").replace("\r\n", "\n"))


def run_tests(
    workspace: Path,
    *,
    image: str = DEFAULT_IMAGE,
    limits: SandboxLimits | None = None,
    executor: Executor = subprocess_executor,
    snapshot_root: Path | None = None,
    on_status: Callable[[str], None] | None = None,
) -> TestRunResult:
    """Run the fixed test profile in Docker. Raises SandboxError (fail closed) if unavailable."""
    limits = limits or SandboxLimits()
    image = validate_image(image)
    root = validate_workspace(workspace)
    say = on_status or (lambda _message: None)

    version = executor(
        ["docker", "version", "--format", "{{.Server.Version}}"], timeout=30, max_output_bytes=4096
    )
    docker_version = _decode(version.stdout).strip()
    if version.returncode != 0 or not docker_version:
        detail = _decode(version.stderr).strip()[:500]
        raise SandboxError(
            "Docker is unavailable, so no tests were run (Anvil never falls back to the host). "
            "Install/start Docker and retry."
            + (f"\nDocker said: {detail}" if detail else "")
        )

    inspect = executor(
        ["docker", "image", "inspect", "--format", "{{.Id}}", image],
        timeout=30,
        max_output_bytes=4096,
    )
    image_id = _decode(inspect.stdout).strip()
    if inspect.returncode != 0 or not image_id:
        raise SandboxError(
            f"Docker image {image!r} is not available locally, so no tests were run. "
            f"Build it once (this step uses the network and is not part of test execution):\n"
            f"  {IMAGE_BUILD_HELP}"
        )

    container_name = f"anvil-test-{uuid.uuid4().hex[:12]}"
    parent = snapshot_root
    with tempfile.TemporaryDirectory(prefix="anvil-snapshot-", dir=parent) as tmp:
        snapshot = Path(tmp).resolve()
        count = create_snapshot(root, snapshot, limits)
        say(f"snapshot: {count} files (pyproject.toml, src/, tests/) -> read-only mount")
        command = build_run_command(
            snapshot_dir=snapshot, image=image, container_name=container_name, limits=limits
        )
        started = time.monotonic()
        try:
            result = executor(
                command, timeout=limits.timeout_seconds, max_output_bytes=limits.max_output_bytes
            )
        finally:
            # Best effort: the client may have been killed while the container keeps running.
            executor(
                ["docker", "rm", "--force", container_name], timeout=30, max_output_bytes=4096
            )
        duration = time.monotonic() - started

    output = _decode(result.stdout) + _decode(result.stderr)
    if result.timed_out:
        status = "timeout"
    elif result.output_truncated:
        status = "output_limit"
    elif result.returncode == 0:
        status = "passed"
    else:
        status = "failed"
    return TestRunResult(
        status=status,
        exit_code=result.returncode,
        output=output,
        output_truncated=result.output_truncated,
        duration_seconds=duration,
        image=image,
        image_id=image_id,
        docker_version=docker_version,
        container_name=container_name,
        command=tuple(command),
    )
