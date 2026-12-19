from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from anvil.cli import main
from anvil.sandbox import (
    CONTAINER_ENV,
    DEFAULT_IMAGE,
    ExecResult,
    SandboxError,
    SandboxLimits,
    TEST_COMMAND,
    build_run_command,
    create_snapshot,
    run_tests,
    subprocess_executor,
    validate_image,
)


class FakeExecutor:
    """Records every argv; never starts a process."""

    def __init__(self, *, version="27.0.1\n", image_id="sha256:abc\n", run=None, version_rc=0, image_rc=0):
        self.calls: list[list[str]] = []
        self.version = ExecResult(version_rc, stdout=version.encode(), stderr=b"" if version_rc == 0 else b"daemon down")
        self.image = ExecResult(image_rc, stdout=image_id.encode() if image_rc == 0 else b"")
        self.run = run or ExecResult(0, stdout=b"Ran 1 test\nOK\n")
        self.snapshot_files: list[str] = []

    def __call__(self, argv, *, timeout, max_output_bytes):
        argv = list(argv)
        self.calls.append(argv)
        if argv[:2] == ["docker", "version"]:
            return self.version
        if argv[:3] == ["docker", "image", "inspect"]:
            return self.image
        if argv[:2] == ["docker", "run"]:
            source = next(a for a in argv if a.startswith("type=bind")).split("source=")[1].split(",")[0]
            self.snapshot_files = sorted(
                str(p.relative_to(source)).replace("\\", "/") for p in Path(source).rglob("*") if p.is_file()
            )
            return self.run
        return ExecResult(0)


def make_repo(root: Path) -> Path:
    (root / "src" / "anvil").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pyproject.toml").write_text('[project]\nname = "anvil-coding-agent"\n', encoding="utf-8")
    (root / "src" / "anvil" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "anvil" / "__pycache__").mkdir()
    (root / "src" / "anvil" / "__pycache__" / "x.pyc").write_bytes(b"x")
    (root / "tests" / "test_a.py").write_text("", encoding="utf-8")
    # Things that must never reach the container.
    (root / ".env").write_text("OPENAI_API_KEY=secret\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("token", encoding="utf-8")
    (root / ".anvil").mkdir()
    (root / ".anvil" / "activities.sqlite").write_text("state", encoding="utf-8")
    return root


class SandboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = make_repo(Path(self.temp.name))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_command_applies_every_isolation_control(self) -> None:
        fake = FakeExecutor()
        result = run_tests(self.root, executor=fake)
        run_cmd = next(c for c in fake.calls if c[:2] == ["docker", "run"])
        joined = " ".join(run_cmd)
        for expected in (
            "--rm", "--pull=never", "--network none", "--read-only", "--user 65534:65534",
            "--cap-drop ALL", "--security-opt no-new-privileges", "--pids-limit 256",
            "--memory 1g", "--memory-swap 1g", "--cpus 2", "--tmpfs /tmp:rw,noexec,nosuid,nodev",
        ):
            self.assertIn(expected, joined)
        mount = next(a for a in run_cmd if a.startswith("type=bind"))
        self.assertTrue(mount.endswith("target=/workspace,readonly"))
        self.assertNotIn("--privileged", run_cmd)
        self.assertNotIn("--volume", run_cmd)
        self.assertNotIn("-v", run_cmd)
        self.assertEqual(list(TEST_COMMAND), run_cmd[-len(TEST_COMMAND):])
        self.assertEqual(DEFAULT_IMAGE, run_cmd[-len(TEST_COMMAND) - 1])
        self.assertEqual("passed", result.status)
        self.assertEqual("sha256:abc", result.image_id)

    def test_no_host_environment_or_secrets_are_passed(self) -> None:
        fake = FakeExecutor()
        run_tests(self.root, executor=fake)
        run_cmd = next(c for c in fake.calls if c[:2] == ["docker", "run"])
        env_values = [run_cmd[i + 1] for i, a in enumerate(run_cmd) if a == "--env"]
        self.assertEqual(
            {"PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED", "HOME"},
            {v.split("=")[0] for v in env_values},
        )
        self.assertNotIn("--env-file", run_cmd)
        self.assertNotIn("-e", run_cmd)

    def test_snapshot_excludes_secrets_git_state_and_bytecode(self) -> None:
        fake = FakeExecutor()
        run_tests(self.root, executor=fake)
        self.assertEqual(
            ["pyproject.toml", "src/anvil/__init__.py", "tests/test_a.py"], fake.snapshot_files
        )

    @unittest.skipUnless(os.name == "posix", "POSIX permission bits only")
    def test_snapshot_is_readable_by_a_different_container_user(self) -> None:
        # Regression: mkdtemp creates 0700 dirs, so uid 65534 in the container could not see
        # /workspace/tests on Linux hosts (found by the manual Docker CI job).
        with tempfile.TemporaryDirectory() as dest:
            create_snapshot(self.root, Path(dest), SandboxLimits())
            for path in [Path(dest), *Path(dest).rglob("*")]:
                mode = path.stat().st_mode & 0o777
                self.assertEqual(0o755 if path.is_dir() else 0o644, mode, path)

    def test_snapshot_refuses_symlinks(self) -> None:
        link = self.root / "tests" / "link.py"
        try:
            link.symlink_to(self.root / ".env")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        with tempfile.TemporaryDirectory() as dest, self.assertRaises(SandboxError):
            create_snapshot(self.root, Path(dest), SandboxLimits())

    def test_snapshot_enforces_size_limit(self) -> None:
        with tempfile.TemporaryDirectory() as dest, self.assertRaises(SandboxError):
            create_snapshot(self.root, Path(dest), SandboxLimits(max_snapshot_bytes=1))

    def test_docker_unavailable_fails_closed_without_running_anything(self) -> None:
        fake = FakeExecutor(version_rc=1)
        with self.assertRaisesRegex(SandboxError, "never falls back to the host"):
            run_tests(self.root, executor=fake)
        self.assertFalse(any(c[:2] == ["docker", "run"] for c in fake.calls))

    def test_missing_image_fails_closed_with_build_instructions(self) -> None:
        fake = FakeExecutor(image_rc=1)
        with self.assertRaisesRegex(SandboxError, "docker build"):
            run_tests(self.root, executor=fake)
        self.assertFalse(any(c[:2] == ["docker", "run"] for c in fake.calls))

    def test_missing_docker_binary_fails_closed(self) -> None:
        with self.assertRaisesRegex(SandboxError, "could not start"):
            subprocess_executor(["anvil-no-such-binary-xyz"], timeout=5, max_output_bytes=100)

    def test_result_mapping_and_cleanup(self) -> None:
        cases = {
            "failed": ExecResult(1, stdout=b"FAILED\n"),
            "timeout": ExecResult(None, timed_out=True),
            "output_limit": ExecResult(-9, stdout=b"x" * 10, output_truncated=True),
        }
        for status, run in cases.items():
            with self.subTest(status):
                fake = FakeExecutor(run=run)
                result = run_tests(self.root, executor=fake)
                self.assertEqual(status, result.status)
                self.assertEqual(
                    ["docker", "rm", "--force", result.container_name], fake.calls[-1]
                )

    def test_output_control_characters_are_neutralized(self) -> None:
        fake = FakeExecutor(run=ExecResult(0, stdout=b"ok\x1b[2J\x07\n"))
        self.assertNotIn("\x1b", run_tests(self.root, executor=fake).output)

    def test_rejects_non_anvil_workspace_and_bad_images(self) -> None:
        with tempfile.TemporaryDirectory() as other, self.assertRaises(SandboxError):
            run_tests(Path(other), executor=FakeExecutor())
        for bad in ("--privileged", "img@sha256:" + "a" * 64, "Bad Name", "a;b", ""):
            with self.subTest(bad), self.assertRaises(SandboxError):
                validate_image(bad)

    def test_unsafe_mount_path_is_rejected(self) -> None:
        with self.assertRaises(SandboxError):
            build_run_command(
                snapshot_dir=Path("/tmp/a,b"), image=DEFAULT_IMAGE, container_name="n",
                limits=SandboxLimits(),
            )

    def test_real_executor_bounds_time_and_output(self) -> None:
        import sys

        slow = subprocess_executor(
            [sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5, max_output_bytes=100
        )
        self.assertTrue(slow.timed_out)
        noisy = subprocess_executor(
            [sys.executable, "-c", "print('x' * 100000)"], timeout=20, max_output_bytes=1000
        )
        self.assertTrue(noisy.output_truncated)
        self.assertLessEqual(len(noisy.stdout) + len(noisy.stderr), 1000)

    def test_snapshot_skips_nested_secret_files(self) -> None:
        for name in (".env", ".env.local", "id_rsa", "server.PEM"):
            (self.root / "tests" / name).write_text("secret", encoding="utf-8")
        with tempfile.TemporaryDirectory() as dest:
            create_snapshot(self.root, Path(dest), SandboxLimits())
            copied = sorted(p.name for p in Path(dest).rglob("*") if p.is_file())
        self.assertEqual(["__init__.py", "pyproject.toml", "test_a.py"], copied)

    def test_container_gets_only_the_fixed_environment(self) -> None:
        with patch.dict("os.environ", {"OPENAI_API_KEY": "sk-host-secret"}):
            command = build_run_command(
                snapshot_dir=self.root, image="anvil-test-runner:py312",
                container_name="c", limits=SandboxLimits(),
            )
        self.assertNotIn("--env-file", command)
        self.assertNotIn("sk-host-secret", " ".join(command))
        passed = [command[i + 1] for i, a in enumerate(command) if a == "--env"]
        self.assertEqual([f"{k}={v}" for k, v in CONTAINER_ENV], passed)

    def test_real_executor_output_at_the_limit_is_not_truncated(self) -> None:
        import sys

        exact = subprocess_executor(
            [sys.executable, "-c", "import sys; sys.stdout.write('x' * 100); sys.exit(3)"],
            timeout=20,
            max_output_bytes=100,
        )
        self.assertFalse(exact.output_truncated)
        self.assertFalse(exact.timed_out)
        self.assertEqual((3, 100), (exact.returncode, len(exact.stdout)))


class TestCommandCliTests(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main(argv)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_rejects_arbitrary_command_or_arguments(self) -> None:
        for argv in (["test", "pytest"], ["test", "--", "sh", "-c", "id"], ["test", "--command", "id"]):
            with self.subTest(argv):
                code, _, _ = self.run_cli(argv)
                self.assertEqual(2, code)

    def test_unavailable_docker_exits_2_with_clear_message(self) -> None:
        from unittest.mock import patch

        with patch(
            "anvil.cli.run_tests",
            side_effect=SandboxError("Docker is unavailable, so no tests were run"),
        ):
            code, _, err = self.run_cli(["test"])
        self.assertEqual(2, code)
        self.assertIn("Docker is unavailable", err)


if __name__ == "__main__":
    unittest.main()
