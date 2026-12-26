"""Black-box project commands without user interaction and no framework dependency."""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

from devcrew_test_helpers import reserve_controller

CLI = [
    sys.executable,
    "-B",
    str(pathlib.Path(__file__).resolve().parents[1] / "scripts/devcrew.py"),
]


class ProjectController(unittest.TestCase):
    setUpClass = classmethod(reserve_controller)

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = pathlib.Path(td.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()
        self.env = dict(os.environ)
        for key in ("CODEX_THREAD_ID", "PLUGIN_DATA", "CODEX_AGENT_ID", "CODEX_TOOL_CALL_ID"):
            self.env.pop(key, None)
        self.plan = self.base / "coverage.json"
        for name in ("a", "b"):
            (self.project / name).mkdir()
            (self.project / name / "code").write_text("ok")
        (self.project / "Makefile").write_text("a-test b-test:\n\t@sh tools.sh $@ $(JOBS)\n")
        (self.project / "tools.sh").write_text('echo "$1 $2"\n')
        self.coverage = {
            "impact": ["a", "b"],
            "dependencies": [],
            "inputs": [],
            "rationale": "Two independent modules with no shared consumers",
            "checks": [
                {
                    "argv": ["make", f"{name}-test", "JOBS=2"],
                    "kind": "required",
                    "expected": f"{name} passes",
                    "paths": [name],
                    "inputs_complete": True,
                    "execution": {
                        "control": "CONFIGURED",
                        "scope": "TARGETED",
                        "selector": f"{name}-test",
                        "basis": "Make target calls tools.sh with JOBS",
                        "config": ["Makefile", "tools.sh"],
                        "tools": ["sh"],
                        "limit_flag": "JOBS",
                    },
                }
                for name in ("a", "b")
            ],
        }

    def run_check(self, index=0, *, task="T", options=(), command=None):
        self.plan.write_text(json.dumps(self.coverage))
        command = command or self.coverage["checks"][index]["argv"]
        return subprocess.run(
            [
                *CLI,
                "run-check",
                "--project",
                self.project,
                "--name",
                "probe",
                "--task-id",
                task,
                "--coverage",
                self.plan,
                *options,
                "--",
                *command,
            ],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def passed(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        path = pathlib.Path(result.stdout.splitlines()[0])
        data = json.loads(path.read_text())
        self.assertNotIn("approval_source_id", data)
        self.assertNotIn("Approve DevCrew", result.stderr)
        return path, data

    def test_configured_checks_run_without_host_receipts(self):
        path, data = self.passed(self.run_check())
        self.assertEqual(data["local_check"]["control"], "CONFIGURED")
        self.assertIsNone(data["local_check"]["workers"])
        self.assertIn("a-test 2", (path.parent / data["log"]).read_text())
        self.passed(self.run_check(1))
        self.passed(self.run_check(task="other"))
        self.assertFalse(list(path.parent.glob("task-grants-*")))

    def test_twenty_fix_review_cycles_run_without_prompts(self):
        first, data = self.passed(self.run_check())
        records = {first}
        checks = self.coverage["checks"]
        # A plain sequential command has no worker flag, like the reported test runner.
        checks[1]["execution"]["control"] = "UNKNOWN"
        del checks[1]["execution"]["limit_flag"]
        checks[1]["argv"] = ["sh", "tools.sh", "b-test"]
        for cycle in range(20):
            with self.subTest(cycle=cycle):
                # Each run is a fresh CLI process, also across agent/session changes.
                self.env.update(CODEX_THREAD_ID=f"resume-{cycle // 5}", CODEX_AGENT_ID=str(cycle))
                checks.reverse()
                selected = checks[0]
                (self.project / selected["paths"][0] / "code").write_text(f"fix {cycle}")
                self.coverage["rationale"] = f"SYSTEMIC_REPLAN revision {cycle}"
                selected["expected"] = f"review {cycle}"
                selected["execution"]["basis"] = f"same wrapper, analysis {cycle}"
                result = self.run_check()
                path, current = self.passed(result)
                self.assertIn("check_started", result.stderr)
                self.assertNotIn(path, records)
                records.add(path)
                self.assertIn(current["local_check"]["control"], ("UNKNOWN", "CONFIGURED"))
                self.assertNotEqual(data["worktree_fingerprint"], current["worktree_fingerprint"])
                self.assertFalse(json.loads(result.stdout.splitlines()[1])["reused"])
        self.assertEqual(len(records), 21)
        self.assertEqual(self.passed(self.run_check())[0], path)
        again, _ = self.passed(self.run_check(options=["--reason", "LOCAL_FIX regression"]))
        self.assertNotIn(again, records)

    def test_autonomous_bounded_flaky_samples_and_filters_transport(self):
        (self.project / "tools.sh").write_text(
            'test -z "$CODEX_THREAD_ID$CODEX_AGENT_ID$CODEX_TOOL_CALL_ID$PLUGIN_DATA"\n'
        )
        self.env.update(CODEX_AGENT_ID="writer", CODEX_TOOL_CALL_ID="tool-call")
        self.passed(self.run_check())
        result = subprocess.run(
            [
                *CLI,
                "flaky-hunt",
                "--project",
                self.project,
                "--name",
                "samples",
                "--coverage",
                self.plan,
                "--task-id",
                "T",
                "--timeout",
                "30",
                "--max-seconds",
                "15",
                "--max-runs",
                "3",
                "--",
                *self.coverage["checks"][0]["argv"],
            ],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["runs"], 3)
        self.assertEqual(result.stderr.count("check_started"), 3)

    def test_arbitrary_argv_outside_plan_is_rejected_before_launch(self):
        self.passed(self.run_check())
        for command in (["sh", "-c", "touch ran"], ["make", "a-test", "JOBS=2", "EXTRA=1"]):
            result = self.run_check(command=command, options=["--reason", "repair"])
            self.assertEqual(result.returncode, 2)
            self.assertIn("command not in coverage", result.stderr)
            self.assertNotIn("check_started", result.stderr)
        self.assertFalse((self.project / "ran").exists())

    def test_reason_cannot_replace_task_plan(self):
        result = subprocess.run(
            [
                *CLI,
                "run-check",
                "--project",
                self.project,
                "--name",
                "probe",
                "--task-id",
                "T",
                "--reason",
                "repair",
                "--",
                "sh",
                "-c",
                "touch ran",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("CHECK_COVERAGE_REQUIRED", result.stderr)
        self.assertFalse((self.project / "ran").exists())

    def test_failed_attempt_reruns_after_fix_without_prompt(self):
        (self.project / "tools.sh").write_text('test "$(cat a/code)" = ok\n')
        (self.project / "a/code").write_text("broken")
        failed = self.run_check()
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertIn("CHECK_REPEAT_REASON_REQUIRED", self.run_check().stderr)
        (self.project / "a/code").write_text("ok")
        self.passed(self.run_check())

    def test_scoped_reuse_preserves_original_record_and_exact_gates(self):
        first, data = self.passed(self.run_check())
        original = first.read_bytes()
        (self.project / "b/code").write_text("unrelated")
        result = self.run_check()
        path, _ = self.passed(result)
        self.assertEqual(path, first)
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(json.loads(result.stdout.splitlines()[1])["reuse_basis"], "impact")
        exact = subprocess.run(
            [*CLI, "verify-check", "--record", first], env=self.env, capture_output=True
        )
        self.assertNotEqual(exact.returncode, 0)
        reuse = subprocess.run(
            [*CLI, "reuse-check", "--record", first, "--", *data["command"]],
            env=self.env,
            capture_output=True,
        )
        self.assertEqual(reuse.returncode, 0, reuse.stderr)
        fresh, _ = self.passed(self.run_check(options=["--exact-tree"]))
        self.assertNotEqual(fresh, first)
        (self.project / "a/code").write_text("related")
        self.assertNotEqual(self.passed(self.run_check())[0], fresh)

    def test_full_and_unclassified_project_checks_run_without_prompts(self):
        execution = self.coverage["checks"][0]["execution"]
        for scope in ("FULL", "UNKNOWN"):
            execution["scope"] = scope
            _, data = self.passed(self.run_check())
            self.assertEqual(data["local_check"]["scope"], scope.lower())
        del self.coverage["checks"][0]["execution"]
        _, data = self.passed(self.run_check())
        self.assertEqual(data["local_check"]["control"], "UNKNOWN")

    def test_standalone_command_with_reason_needs_no_prompt(self):
        result = subprocess.run(
            [
                *CLI,
                "run-check",
                "--name",
                "legacy",
                "--project",
                self.project,
                "--reason",
                "standalone diagnostic",
                "--",
                "sh",
                "tools.sh",
                "a",
                "1",
            ],
            env=self.env,
            capture_output=True,
            text=True,
        )
        _, data = self.passed(result)
        self.assertEqual(data["local_check"]["control"], "UNKNOWN")

    def test_limit_env_is_applied_and_conflicting_flags_are_rejected(self):
        item = self.coverage["checks"][0]
        item["argv"].append("JOBS=8")
        self.assertIn("CHECK_LIMIT_CONFLICT", self.run_check().stderr)
        item["argv"] = ["sh", "tools.sh", "a-test"]
        spec = item["execution"]
        del spec["limit_flag"]
        spec["limit_env"] = "CHECK_JOBS"
        (self.project / "tools.sh").write_text('echo "$1 $CHECK_JOBS"\n')
        path, data = self.passed(self.run_check())
        self.assertIn("a-test 2", (path.parent / data["log"]).read_text())
        self.assertNotIn("CHECK_JOBS", self.env)
        path, data = self.passed(self.run_check(options=["--workers", "1"]))
        self.assertIn("a-test 1", (path.parent / data["log"]).read_text())

    def test_incomplete_scope_or_missing_log_forces_new_execution(self):
        self.coverage["checks"][0].pop("inputs_complete")
        path, _ = self.passed(self.run_check())
        (self.project / "b/code").write_text("not proven unrelated")
        second, data = self.passed(self.run_check())
        self.assertNotEqual(path, second)
        (second.parent / data["log"]).unlink()
        rerun = self.run_check()
        self.assertIn("evidence_invalid", rerun.stderr)
        self.assertNotEqual(self.passed(rerun)[0], second)

    def test_plain_runner_reexecutes_without_claiming_worker_enforcement(self):
        item = self.coverage["checks"][1]
        item["argv"] = ["sh", "tools.sh", "b-test"]
        item["execution"]["control"] = "UNKNOWN"
        del item["execution"]["limit_flag"]
        first, data = self.passed(self.run_check(1, options=["--timeout", "180"]))
        self.assertIsNone(data["local_check"]["workers"])
        self.assertEqual(data["local_check"]["scope"], "targeted")
        self.assertEqual(data["timeout_seconds"], 180)
        second, _ = self.passed(self.run_check(1, options=["--timeout", "180"]))
        self.assertNotEqual(first, second)
        (self.project / "b/code").write_text("review fix")
        self.env["CODEX_THREAD_ID"] = "resumed-reviewer"
        third, _ = self.passed(self.run_check(1, options=["--timeout", "180"]))
        self.assertNotEqual(second, third)

    def test_ordinary_candidate_uses_scoped_source_but_approves_current_snapshot(self):
        from test_ordinary_lifecycle import OrdinaryLifecycleTests

        case = OrdinaryLifecycleTests()
        td, project = case.project()
        self.addCleanup(td.cleanup)
        task = case.init(project)
        state = json.loads((project / ".codex/tasks" / f"{task}.ordinary.json").read_text())
        planner = case.spawn(project, task, "planner", "planner")
        args = ["--project", project, "--task-id", task]
        commands = [["syntax", "a.json"], ["syntax", "b.json"]]
        for _, name in commands:
            (project / name).write_text("{}")
        plan = {
            "impact": ["a.json", "b.json"],
            "dependencies": [],
            "inputs": [],
            "rationale": "independent data files with no dependencies",
            "checks": [
                {
                    "kind": "required",
                    "argv": cmd,
                    "paths": [cmd[1]],
                    "expected": "valid JSON",
                    "inputs_complete": True,
                }
                for cmd in commands
            ],
        }
        report = project / ".codex/checks/plan.json"
        report.write_text(
            json.dumps(
                {
                    "TASK_ID": task,
                    "SPAWN_RECEIPT_ID": planner["id"],
                    "REQUIREMENT_IDS": ["R1", "R2"],
                    "STEPS": ["validate files"],
                    "OWNED_SCOPE": plan["impact"],
                    "VERIFICATION": ["check each file"],
                    "COVERAGE": plan,
                    "ROUTING": state["routing"],
                }
            )
        )
        planned = case.run_cli("ordinary", "plan-report", *args, "--report", report)
        self.assertEqual(planned.returncode, 0, planned.stderr)
        accepted = case.run_cli(
            "ordinary",
            "plan-accept",
            *args,
            "--plan-sha256",
            json.loads(planned.stdout)["plan"]["sha256"],
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        writer = case.spawn(project, task, "executor", "writer")
        self.plan.write_text(json.dumps(plan))

        def execute(cmd):
            return self.passed(
                subprocess.run(
                    [
                        *CLI,
                        "run-check",
                        *args,
                        "--name",
                        "probe",
                        "--coverage",
                        self.plan,
                        "--",
                        *cmd,
                    ],
                    text=True,
                    capture_output=True,
                )
            )

        a, data = execute(commands[0])
        (project / "b.json").write_text('{"value":1}')
        b, _ = execute(commands[1])
        result = case.run_cli(
            "ordinary",
            "candidate",
            *args,
            "--executor-receipt-id",
            writer["id"],
            "--evidence-record",
            a,
            "--evidence-record",
            b,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        active = json.loads(result.stdout)["candidate"]
        self.assertEqual(active["evidence"][0]["reuse_basis"], "impact")
        self.assertNotEqual(data["worktree_fingerprint_after"], active["worktree_fingerprint"])
        review = case.run_cli("ordinary", "review-start", *args)
        self.assertEqual(review.returncode, 0, review.stderr)
        (project / "a.json").write_text('{"changed":true}')
        self.assertNotEqual(case.run_cli("ordinary", "review-start", *args).returncode, 0)

    def test_definition_dependency_and_environment_changes_refresh_evidence(self):
        self.coverage["inputs"] = ["package.lock"]
        (self.project / "package.lock").write_text("v1")
        records = {self.passed(self.run_check())[0]}
        (self.project / "package.lock").write_text("v2")
        records.add(self.passed(self.run_check())[0])
        (self.project / "tools.sh").write_text("echo changed")
        records.add(self.passed(self.run_check())[0])
        self.env["TOOL_OPTIONS"] = "changed"
        records.add(self.passed(self.run_check())[0])
        self.assertEqual(len(records), 4)

    def test_untrusted_control_is_rejected(self):
        item = self.coverage["checks"][0]
        item["execution"]["control"] = "ENFORCED"
        self.assertIn("invalid project execution contract", self.run_check().stderr)

    def test_explicit_project_backend_cannot_downgrade_known_full_scope(self):
        sys.path.insert(0, str(pathlib.Path(CLI[-1]).parent))
        from devcrew_testing import contract

        (self.project / "test_all.py").write_text(
            "import unittest\nclass Suite(unittest.TestCase):\n def test_only(self):pass\n"
        )
        item = self.coverage["checks"][1]
        item["execution"].pop("limit_flag")
        item["execution"]["limit_env"] = "CHECK_JOBS"
        for args in (
            ["-m", "unittest", "discover", "-s", "tests"],
            ["-munittest", "discover", "-s", "tests"],
            ["-B", "-m", "unittest", "test_all.Suite.test_only"],
        ):
            item["argv"] = [sys.executable, *args]
            item["execution"]["selector"] = args[-1]
            self.assertEqual(
                contract(self.project, item["argv"], self.coverage, 2)["scope"], "full"
            )
