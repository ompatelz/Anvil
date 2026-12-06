from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from anvil.agent import DEFAULT_SYSTEM_PROMPT, PROMPT_VERSION, Agent
from anvil.manifest import (
    MANIFEST_SCHEMA_VERSION,
    build_run_manifest,
    canonical_json,
    collect_source_identity,
    tool_schema_fingerprint,
)
from anvil.models import MockModel, ModelResponse, ToolSpec
from anvil.tools import WorkspaceTools
from anvil.trace import JsonlTrace

SENTINEL = "sk-test-SENTINEL-do-not-serialize"
SHA = "a" * 40


def _git_result(stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["git"], returncode, stdout=stdout, stderr="")


def _fake_git(*, head=None, tracked=0, status=""):
    def run(args, cwd):
        if args[0] == "rev-parse":
            return head if head is not None else _git_result(SHA + "\n")
        if args[0] == "ls-files":
            return _git_result("", tracked)
        return _git_result(status)

    return run


class SourceIdentityTests(unittest.TestCase):
    def test_clean_and_dirty_checkout(self) -> None:
        clean = collect_source_identity(git=_fake_git())
        self.assertEqual(
            {
                "status": "ok",
                "vcs": "git",
                "revision": SHA,
                "dirty": False,
                "changed_path_count": 0,
                "uncommitted_changes_captured": False,
            },
            clean,
        )
        dirty = collect_source_identity(git=_fake_git(status=" M src/a.py\n?? secret.env\n"))
        self.assertTrue(dirty["dirty"])
        self.assertEqual(2, dirty["changed_path_count"])
        self.assertNotIn("secret.env", json.dumps(dirty))  # paths are counted, never stored

    def test_unknown_states_are_explicit(self) -> None:
        def raises(exc):
            def run(args, cwd):
                raise exc

            return run

        cases = {
            "not_a_git_checkout": _fake_git(head=_git_result("", 128)),
            "unexpected_git_output": _fake_git(head=_git_result("not-a-hash\n")),
            "source_not_tracked_by_enclosing_repository": _fake_git(tracked=1),
            "git_unavailable": raises(FileNotFoundError()),
            "git_timeout": raises(subprocess.TimeoutExpired("git", 1)),
            "git_failed": raises(PermissionError()),
        }
        for reason, git in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(
                    {"status": "unknown", "reason": reason}, collect_source_identity(git=git)
                )

    def test_real_git_call_returns_ok_or_explicit_unknown(self) -> None:
        identity = collect_source_identity()
        self.assertIn(identity["status"], {"ok", "unknown"})
        if identity["status"] == "ok":
            self.assertEqual(40, len(str(identity["revision"])))
        else:
            self.assertIn("reason", identity)


class ToolFingerprintTests(unittest.TestCase):
    def _specs(self, **overrides):
        base = dict(
            name="read_file",
            description="Read.",
            parameters={"type": "object", "properties": {"b": {}, "a": {}}},
        )
        return (ToolSpec(**{**base, **overrides}),)

    def test_stable_and_key_order_independent(self) -> None:
        reordered = self._specs(parameters={"properties": {"a": {}, "b": {}}, "type": "object"})
        self.assertEqual(tool_schema_fingerprint(self._specs()), tool_schema_fingerprint(reordered))
        self.assertEqual(
            canonical_json({"b": 1, "a": [1, 2]}), canonical_json({"a": [1, 2], "b": 1})
        )

    def test_changes_when_schema_description_or_order_changes(self) -> None:
        base = tool_schema_fingerprint(self._specs())
        self.assertNotEqual(base, tool_schema_fingerprint(self._specs(description="Other.")))
        self.assertNotEqual(base, tool_schema_fingerprint(self._specs(name="grep")))
        two = self._specs() + self._specs(name="grep")
        self.assertNotEqual(
            tool_schema_fingerprint(two), tool_schema_fingerprint(tuple(reversed(two)))
        )

    def test_canonicalization_is_pinned(self) -> None:
        # A change here means every previously recorded tool_schema_sha256 became incomparable;
        # bump MANIFEST_SCHEMA_VERSION if the hashing method is changed on purpose.
        spec = ToolSpec(
            "read_file", "Read.", {"type": "object", "properties": {"path": {"type": "string"}}}
        )
        self.assertEqual(
            "5b9f33f62a3dba8b41fb6271dd0cdaecd01c031881b342001ee920a88dfc441c",
            tool_schema_fingerprint((spec,)),
        )

    def test_default_tools_have_stable_fingerprint_across_instances(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            first = tool_schema_fingerprint(WorkspaceTools(Path(temp_dir)).specs)
            second = tool_schema_fingerprint(WorkspaceTools(Path(temp_dir)).specs)
            edits = tool_schema_fingerprint(
                WorkspaceTools(Path(temp_dir), enable_edit_proposals=True).specs
            )
        self.assertEqual(first, second)
        self.assertNotEqual(first, edits)


class AgentManifestTests(unittest.IsolatedAsyncioTestCase):
    async def test_manifest_is_first_event_once_with_effective_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            trace_path = root / "trace.jsonl"
            tools = WorkspaceTools(root, max_output_chars=1234)
            await Agent(
                model=MockModel(responses=(ModelResponse(content="done"),)),
                tools=tools,
                trace=JsonlTrace(trace_path),
                max_turns=5,
                max_tool_calls=7,
                max_repeated_tool_calls=2,
                model_timeout_seconds=9.5,
            ).run("secret task text")
            events = [json.loads(l) for l in trace_path.read_text(encoding="utf-8").splitlines()]

        manifests = [e for e in events if e["type"] == "run_manifest"]
        self.assertEqual(1, len(manifests))
        self.assertEqual(1, events[0]["seq"])
        self.assertEqual("run_manifest", events[0]["type"])
        data = manifests[0]["data"]
        self.assertEqual(MANIFEST_SCHEMA_VERSION, data["schema_version"])
        self.assertEqual("anvil.models.MockModel", data["model"]["adapter"])
        self.assertEqual("mock/scripted-v1", data["model"]["model_id"])
        self.assertEqual(PROMPT_VERSION, data["prompt"]["version"])
        self.assertEqual(len(DEFAULT_SYSTEM_PROMPT), data["prompt"]["system_prompt_chars"])
        self.assertEqual(["list_dir", "read_file", "grep"], data["tools"]["names"])
        self.assertEqual(tool_schema_fingerprint(tools.specs), data["tools"]["schema_sha256"])
        self.assertEqual(
            {
                "max_turns": 5,
                "max_tool_calls": 7,
                "max_repeated_tool_calls": 2,
                "model_timeout_seconds": 9.5,
                "tool_max_output_chars": 1234,
                "edit_proposals_enabled": False,
            },
            data["limits"],
        )
        self.assertIn(data["source"]["status"], {"ok", "unknown"})
        self.assertRegex(data["environment"]["python"], r"^\d+\.\d+\.\d+$")
        self.assertIn("langgraph", data["environment"]["dependencies"])
        # Existing run_started/run_finished behavior is preserved.
        self.assertEqual("run_started", events[1]["type"])
        self.assertIn("tokens", events[-1]["data"]["summary"])
        self.assertIsNone(events[-1]["data"]["summary"]["cost_usd"])

    async def test_manifest_never_serializes_credentials_or_content(self) -> None:
        class KeyedChatModel:
            model_name = "gpt-test"
            api_key = SENTINEL

        from anvil.langchain_model import LangChainModel

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / ".env").write_text(f"OPENAI_API_KEY={SENTINEL}\n", encoding="utf-8")
            (root / "notes.txt").write_text("FILE-CONTENT-MARKER", encoding="utf-8")
            model = LangChainModel(KeyedChatModel(), model_name="openai/gpt-test")
            agent = Agent(model=model, tools=WorkspaceTools(root), trace=JsonlTrace(root / "t.jsonl"))
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": SENTINEL, "ANVIL_X": SENTINEL}):
                manifest = agent._run_manifest()
                blob = json.dumps(manifest)
        self.assertNotIn(SENTINEL, blob)
        self.assertNotIn("FILE-CONTENT-MARKER", blob)
        self.assertNotIn(DEFAULT_SYSTEM_PROMPT[:40], blob)  # prompt text is hashed, not stored
        self.assertEqual("openai/gpt-test", manifest["model"]["model_id"])
        self.assertEqual("anvil.langchain_model.LangChainModel", manifest["model"]["adapter"])
        for forbidden in ("key", "token", "secret", "password", "credential"):
            self.assertNotIn(forbidden, "".join(_all_keys(manifest)).lower())

    def test_deterministic_for_same_inputs(self) -> None:
        model = MockModel(responses=())
        specs = (ToolSpec("t", "d", {"type": "object"}),)
        kwargs = dict(
            model=model,
            prompt_version="p1",
            system_prompt="x",
            tool_specs=specs,
            limits={"max_turns": 1},
            source={"status": "unknown", "reason": "git_unavailable"},
            environment={"python": "3.12.0"},
        )
        first = build_run_manifest(**kwargs)
        self.assertEqual(canonical_json(first), canonical_json(build_run_manifest(**kwargs)))


def _all_keys(value: object):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _all_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _all_keys(item)


if __name__ == "__main__":
    unittest.main()
