import concurrent.futures
import importlib.util
import json
import pathlib
import tempfile
import unittest

PROBE = pathlib.Path(__file__).resolve().parents[1] / "evaluation/fixtures/desktop-spawn/probe.py"
spec = importlib.util.spec_from_file_location("desktop_spawn_probe", PROBE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class DesktopSpawnProbe(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = pathlib.Path(directory.name)
        self.args = {"message": "exact\nконтракт", "task_name": "bounded"}
        marker = {"message": "inert", "task_name": "fixture"}
        self.claim = {
            "spawn": self.args,
            "next_action": "SPAWN_ONCE",
            "attempt_id": "original",
            "transport_sha256": probe.digest(self.args),
        }
        self.write("claim.json", self.claim)
        self.write(
            "scope.json",
            {
                "session_id": "session",
                "cwd": "/fixture",
                "marker": marker,
                "attempt_id": "original",
                "transport_sha256": self.claim["transport_sha256"],
            },
        )
        self.event = {
            "session_id": "session",
            "cwd": "/fixture",
            "tool_name": "collaborationspawn_agent",
            "hook_event_name": "PreToolUse",
            "tool_use_id": "first",
            "tool_input": marker,
        }

    def write(self, name, obj):
        (self.directory / name).write_text(json.dumps(obj))

    def test_only_one_concurrent_call_receives_args_and_correlated_postflight(self):
        def run(call):
            return probe.observe(self.directory, dict(self.event, tool_use_id=call))

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            outcomes = [r["hookSpecificOutput"] for r in pool.map(run, ("a", "b"))]
        self.assertCountEqual([r["permissionDecision"] for r in outcomes], ["allow", "deny"])
        self.assertEqual(
            next(r["updatedInput"] for r in outcomes if "updatedInput" in r), self.args
        )
        call = json.loads((self.directory / "used.json").read_text())
        post = dict(self.event, hook_event_name="PostToolUse", tool_input={"message": "actual"})
        probe.observe(self.directory, dict(post, tool_use_id="foreign"))
        self.assertFalse((self.directory / "post.json").exists())
        probe.observe(
            self.directory, dict(post, tool_use_id=call, tool_response={"agent_id": "child"})
        )
        saved = json.loads((self.directory / "post.json").read_text())
        self.assertEqual(saved["arguments"], {"message": "actual"})
        self.assertNotEqual(saved["transport_sha256"], self.claim["transport_sha256"])

    def test_other_sessions_tools_and_markers_are_ignored(self):
        for changes in (
            {"session_id": "other"},
            {"cwd": "/other"},
            {"tool_name": "other"},
            {"tool_input": {"message": "unrelated"}},
            {"tool_use_id": ""},
        ):
            self.assertEqual(probe.observe(self.directory, dict(self.event, **changes)), {})
        self.assertFalse((self.directory / "used.json").exists())

    def test_changed_claim_is_denied_even_with_new_digest(self):
        self.write("claim.json", dict(self.claim, spawn={}, transport_sha256=probe.digest({})))
        result = probe.observe(self.directory, self.event)
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse((self.directory / "used.json").exists())
