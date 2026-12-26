"""Black-box regressions for local verification. All trees are synthetic."""

import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from devcrew_test_helpers import reserve_controller

ROOT = pathlib.Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-B", str(ROOT / "scripts/devcrew.py")]
UNIT = [sys.executable, "-B", "-m", "unittest"]
METHOD = "test_sample.Tests.test_one"


class LocalPolicy(unittest.TestCase):
    setUpClass = classmethod(reserve_controller)

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = pathlib.Path(td.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()
        self.env = dict(os.environ, PLUGIN_DATA=str(self.base / "data"), CODEX_THREAD_ID="session")
        self.module = self.project / "test_sample.py"
        self.module.write_text(
            "import unittest\nclass Tests(unittest.TestCase):\n"
            " def test_one(self): print('one')\n def test_two(self): print('two')\n"
        )

    def cmd(self, *command, options=(), project=None):
        return [
            *CLI,
            "run-check",
            "--project",
            str(project or self.project),
            "--name",
            "probe",
            *options,
            "--",
            *command,
        ]

    def run_cli(self, *args, **kwargs):
        return subprocess.run(
            self.cmd(*args, **kwargs), env=self.env, text=True, capture_output=True, timeout=10
        )

    def test_unplanned_discovery_never_imports_project_code(self):
        self.module.write_text("raise RuntimeError('discovery started')\n")
        result = self.run_cli(*UNIT, "discover")
        self.assertEqual(result.returncode, 2, result)
        self.assertIn("CHECK_COVERAGE_REQUIRED", result.stderr)
        self.assertNotIn("check_started", result.stderr)

    def test_unverified_wrappers_cannot_override_workers_or_selection(self):
        (self.project / "Makefile").write_text("override JOBS := 8\ntest:\n\t@echo $(JOBS)\n")
        for argv in (
            ["make", "test", "JOBS=2", "TESTS=api"],
            [*UNIT, "discover", "-p", "*.py"],
            ["sh", "-c", "echo 8"],
        ):
            result = self.run_cli(*argv)
            self.assertEqual(result.returncode, 2, result)
            self.assertNotIn("check_started", result.stderr)

    def options(self, *command, inputs=()):
        path = self.base / "coverage.json"
        path.write_text(
            json.dumps(
                {
                    "impact": ["test_sample.py"],
                    "dependencies": [],
                    "inputs": list(inputs),
                    "rationale": "Isolated module, no consumers. Discovery needed to verify suite setup.",
                    "checks": [
                        {
                            "argv": list(command),
                            "paths": ["test_sample.py"],
                            "expected": "fixture runs",
                            "kind": "required",
                        }
                    ],
                }
            )
        )
        return ["--coverage", str(path)]

    def successful(self, result):
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return pathlib.Path(result.stdout.splitlines()[0])

    def test_exact_target_overrides_config_and_blocks_nested_pool(self):
        self.module.write_text(
            "import unittest, subprocess, sys\nclass Tests(unittest.TestCase):\n"
            " @classmethod\n def setUpClass(cls):\n"
            "  try: subprocess.Popen([sys.executable,'-c','pass'])\n"
            "  except BlockingIOError: print('pool denied')\n"
            "  else: raise AssertionError('escaped worker limit')\n"
            " def test_one(self): pass\n def test_two(self): self.fail()\n"
        )
        self.env["JOBS"] = "8"
        command = [*UNIT, METHOD]
        result = self.run_cli(*command, options=self.options(*command))
        if os.geteuid() == 0:
            self.assertEqual(result.returncode, 1)
            return
        path = self.successful(result)
        data = json.loads(path.read_text())
        self.assertEqual(data["local_check"]["workers"], 1)
        log = (path.parent / data["log"]).read_text()
        self.assertIn("pool denied", log)
        self.assertIn("Ran 1 test", log)

    def test_serial_nested_cli_and_wrong_identity(self):
        command = ["syntax", "test_sample.py"]
        nested = self.cmd(*command)
        opts = self.options(*command)
        path = self.successful(self.run_cli(*nested, options=opts))
        self.assertEqual(json.loads(path.read_text())["command"], command)
        wrong = self.cmd(*command, project=self.base)
        self.assertEqual(self.run_cli(*wrong, options=opts).returncode, 2)
        self.assertEqual(self.run_cli(*self.cmd("make", "test"), options=opts).returncode, 2)

    def test_reuse_observes_tree_environment_ignored_inputs_and_tampering(self):
        subprocess.run(["git", "init", "-q", self.project], check=True)
        (self.project / ".gitignore").write_text(".codex/\nconfig.local\nlib.lock\n")
        for name in ("config.local", "lib.lock"):
            (self.project / name).write_text("before")
        command = ["syntax", "test_sample.py"]
        opts = self.options(*command, inputs=["config.local", "lib.lock"])

        def run():
            return self.successful(self.run_cli(*command, options=opts))

        first = run()
        self.assertEqual(run(), first)
        for name in ("config.local", "lib.lock", "test_sample.py"):
            (self.project / name).write_text("after")
            another = run()
            self.assertNotEqual(first, another)
            first = another
        self.env["CHANGED_ENVIRONMENT"] = "1"
        current = run()
        self.assertNotEqual(first, current)
        data = json.loads(current.read_text())
        (current.parent / data["log"]).write_text("replaced")
        self.assertIn("log digest", self.run_cli(*command, options=opts).stderr)

    def test_explicit_worker_budget_and_invalid_limits(self):
        command = ["syntax", "test_sample.py"]
        opts = self.options(*command) + ["--workers"]
        path = self.successful(self.run_cli(*command, options=opts + ["3"]))
        self.assertEqual(json.loads(path.read_text())["local_check"]["budget"], 3)
        for value in ("0", "-1"):
            result = self.run_cli(*command, options=opts + [value])
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("check_started", result.stderr)

    def test_global_slot_across_hosts_and_orphaned_grandchild(self):
        from devcrew_test_helpers import fixture_cli

        other = self.base / "other"
        other.mkdir()
        (other / "test_sample.py").write_text("pass")
        started, done = self.base / "started", self.base / "done"
        child = (
            "from pathlib import Path; import time; "
            f"Path({str(started)!r}).touch(); time.sleep(2); Path({str(done)!r}).touch()"
        )
        wrapper = (
            "from pathlib import Path; import subprocess,sys,time,os\n"
            f"subprocess.Popen([sys.executable,'-c',{child!r}])\n"
            f"while not Path({str(started)!r}).exists(): time.sleep(.01)\n"
            "os._exit(7)"
        )
        crash = subprocess.run(
            [
                sys.executable,
                *fixture_cli(shared_slot=True),
                *self.cmd(sys.executable, "-c", wrapper)[3:],
            ],
            text=True,
            capture_output=True,
            timeout=6,
        )
        self.assertEqual(crash.returncode, 1, crash.stderr)
        self.assertTrue(started.exists())
        self.assertFalse(done.exists())
        command = ["syntax", "test_sample.py"]
        opts = self.options(*command)
        try:
            for host in (self.project, other):
                second = self.run_cli(*command, options=opts, project=host)
                self.assertEqual(second.returncode, 2, second)
                self.assertIn("is busy", second.stderr)
        finally:
            for _ in range(80):
                if done.exists():
                    break
                time.sleep(0.05)
        self.assertTrue(done.exists())
        self.successful(self.run_cli(*command, options=opts, project=other))

    def test_sibling_nested_commands_cannot_claim_active_session(self):
        from devcrew_test_helpers import fixture_cli

        command = ["syntax", "test_sample.py"]
        opts = self.options(*command)
        child = subprocess.Popen(
            [
                sys.executable,
                *fixture_cli(shared_slot=True),
                *self.cmd(sys.executable, "-c", "import time;time.sleep(10)")[3:],
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            event = json.loads(child.stderr.readline())
            self.assertEqual(event["event"], "check_started")
            blocked = self.run_cli(*self.cmd(*command), options=opts)
            self.assertIn("is busy", blocked.stderr)
            other = self.base / "second-host"
            other.mkdir()
            (other / "test_sample.py").write_text("pass")
            self.assertIn("is busy", self.run_cli(*command, options=opts, project=other).stderr)
            child.kill()
            child.communicate(timeout=4)
            self.assertIn("is busy", self.run_cli(*command, options=opts).stderr)
        finally:
            if child.poll() is None:
                child.terminate()
                child.communicate(timeout=4)
            else:
                os.kill(event["pid"], signal.SIGKILL)
        self.successful(self.run_cli(*command, options=opts))

    def test_ordinary_gate_rejects_missing_consumer_and_reviewer_receives_evidence(self):
        from test_ordinary_lifecycle import OrdinaryLifecycleTests

        case = OrdinaryLifecycleTests()
        td, project = case.project()
        self.addCleanup(td.cleanup)
        task = case.init(project)
        planner = case.spawn(project, task, "planner", "planner")
        state = json.loads((project / ".codex/tasks" / f"{task}.ordinary.json").read_text())
        checks = project / ".codex/checks"
        report = checks / "plan.json"
        args = ["--project", project, "--task-id", task]
        provider = ["syntax", "tracked.py"]
        consumer = [*UNIT, "test_api.Reader.test_api"]
        (project / "tracked.py").write_text("def read():return {'uid':7}\n")
        (project / "api.py").write_text("from tracked import read\ndef api():return read()['id']\n")
        (project / "test_api.py").write_text(
            "import api,unittest,pathlib\nclass Reader(unittest.TestCase):\n"
            " def test_api(self):\n  self.assertEqual(api.api(),7)\n"
            "  self.assertFalse(pathlib.Path('.codex/checks/outage').exists())\n"
            " def test_other(self):pass\n"
        )
        coverage = {
            "impact": ["tracked.py"],
            "dependencies": ["api.py"],
            "inputs": [],
            "rationale": "api consumes the field returned by read",
            "checks": [
                {
                    "argv": provider,
                    "paths": ["tracked.py"],
                    "kind": "required",
                    "expected": "syntax valid",
                }
            ],
        }
        plan = {
            "TASK_ID": task,
            "SPAWN_RECEIPT_ID": planner["id"],
            "REQUIREMENT_IDS": ["R1", "R2"],
            "STEPS": ["change helper"],
            "OWNED_SCOPE": ["tracked.py"],
            "VERIFICATION": ["check callers"],
            "ROUTING": state["routing"],
            "COVERAGE": coverage,
        }

        def submit():
            report.write_text(json.dumps(plan))
            return case.run_cli("ordinary", "plan-report", *args, "--report", report)

        self.assertIn("unmapped dependencies", submit().stderr)
        coverage["checks"].append(
            {
                "argv": consumer,
                "paths": ["api.py"],
                "kind": "additional",
                "expected": "caller reads id=7",
            }
        )
        planned = submit()
        self.assertEqual(planned.returncode, 0, planned.stderr)
        accepted = case.run_cli(
            "ordinary",
            "plan-accept",
            *args,
            "--plan-sha256",
            json.loads(planned.stdout)["plan"]["sha256"],
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        executor = case.spawn(project, task, "executor", "writer")
        file = checks / "coverage.json"
        file.write_text(json.dumps(coverage))

        def execute(cmd):
            return self.successful(
                subprocess.run(
                    [*CLI, "run-check", *args, "--coverage", file, "--name", "test", "--", *cmd],
                    text=True,
                    capture_output=True,
                )
            )

        first = execute(provider)
        base = [
            "ordinary",
            "candidate",
            *args,
            "--executor-receipt-id",
            executor["id"],
            "--evidence-record",
            first,
        ]
        self.assertIn("CHECK_COVERAGE_MISSING", case.run_cli(*base).stderr)
        broken = subprocess.run(
            [*CLI, "run-check", *args, "--coverage", file, "--name", "test", "--", *consumer],
            capture_output=True,
            text=True,
        )
        self.assertEqual(broken.returncode, 1, broken)
        path = pathlib.Path(broken.stdout.splitlines()[0])
        output = (path.parent / json.loads(path.read_text())["log"]).read_text()
        if os.geteuid() == 0:
            self.assertIn("LOCAL_BUDGET_UNAVAILABLE", output)
            return
        self.assertIn("KeyError: 'id'", output)
        self.assertNotEqual(case.run_cli(*base, "--evidence-record", path).returncode, 0)
        (project / "tracked.py").write_text("def read():return {'id':7}\n")
        base[-1] = execute(provider)
        second = execute(consumer)
        outage = checks / "outage"
        outage.touch()
        retry = [
            *CLI,
            "run-check",
            *args,
            "--coverage",
            file,
            "--name",
            "test",
            "--rerun-reason",
            "verify service outage",
            "--",
            *consumer,
        ]
        self.assertEqual(subprocess.run(retry, capture_output=True).returncode, 1)
        self.assertIn("CHECK_SUPERSEDED", case.run_cli(*base, "--evidence-record", second).stderr)
        outage.unlink()
        retry[retry.index("verify service outage")] = "verify service recovery"
        second = self.successful(subprocess.run(retry, capture_output=True, text=True))
        candidate = case.run_cli(*base, "--evidence-record", second)
        self.assertEqual(candidate.returncode, 0, candidate.stderr)
        active = json.loads(candidate.stdout)["candidate"]
        before = sorted(checks.glob("*.log"))
        view = case.run_cli("ordinary", "review-start", *args)
        self.assertEqual(json.loads(view.stdout)["VERIFICATION_EVIDENCE"], active["evidence"])
        case.spawn(project, task, "reviewer", "independent", typed=False)
        saved = json.loads((project / ".codex/tasks" / f"{task}.ordinary.json").read_text())
        message = saved["issued_dispatches"][-1]["prepared"]["spawn"]["message"]
        for snapshot in active["evidence"]:
            self.assertIn(snapshot["sha256"], message)
            self.assertIn(snapshot["record"], message)
        self.assertEqual(before, sorted(checks.glob("*.log")))

    def test_explicit_whole_inventory_and_incomplete_discovery_are_not_targeted(self):
        for command in ([*UNIT, METHOD, "test_sample.Tests.test_two"], [*UNIT, "discover"]):
            result = self.run_cli(*command, options=self.options(*command))
            self.assertIn("check_started", result.stderr)
            record = json.loads(pathlib.Path(result.stdout.splitlines()[0]).read_text())
            self.assertEqual(record["local_check"]["scope"], "full")
        tests = self.project / "tests"
        tests.mkdir()
        (tests / "test_api.py").write_text("raise RuntimeError('must not execute')")
        command = [*UNIT, "discover"]
        self.assertIn(
            "non-package test directory",
            self.run_cli(*command, options=self.options(*command)).stderr,
        )
        explicit = [*command, "-s", "tests"]
        result = self.run_cli(*explicit, options=self.options(*explicit))
        self.assertEqual(result.returncode, 1)
        self.assertIn("check_started", result.stderr)

    def test_callable_factory_is_never_invoked(self):
        self.module.write_text(
            "from pathlib import Path\nclass Tests:\n"
            " @staticmethod\n def test_one(): Path('ran').touch()\n"
        )
        command = [*UNIT, METHOD]
        result = self.run_cli(*command, options=self.options(*command))
        self.assertEqual(result.returncode, 2)
        self.assertIn("UNVERIFIED_COMMAND", result.stderr)
        self.assertFalse((self.project / "ran").exists())

    def test_implicit_ignored_syntax_input_cannot_reuse_success(self):
        subprocess.run(["git", "init", "-q", self.project], check=True)
        (self.project / ".gitignore").write_text(".codex/\nconfig.local.json\n")
        file = self.project / "config.local.json"
        file.write_text("{}")
        command = ["syntax", file.name]
        opts = self.options(*command)
        first = self.successful(self.run_cli(*command, options=opts))
        file.write_text("{")
        failed = self.run_cli(*command, options=opts)
        self.assertEqual(failed.returncode, 1)
        self.assertNotEqual(first, pathlib.Path(failed.stdout.splitlines()[0]))
        reuse = subprocess.run(
            [*CLI, "reuse-check", "--record", first, "--", *command], capture_output=True, text=True
        )
        self.assertNotEqual(reuse.returncode, 0)

    def test_nested_wrapper_cannot_be_frozen_as_leaf(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        from devcrew_testing import coverage

        command = self.cmd("syntax", "test_sample.py")
        plan = json.loads(pathlib.Path(self.options(*command)[1]).read_text())
        with self.assertRaisesRegex(ValueError, "leaf"):
            coverage(plan)

    def test_autonomous_discovery_uses_selected_fixture_root(self):
        tests = self.project / "tests"
        tests.mkdir()
        (tests / "test_api.py").write_text(
            "import unittest\nclass Caller(unittest.TestCase):\n"
            " def test_api(self):print('fixture root verified')\n"
        )
        command = [*UNIT, "discover", "-s", "tests"]
        opts = self.options(*command) + ["--rerun-reason", "verify isolated discovery selection"]
        result = self.run_cli(*command, options=opts)
        path = pathlib.Path(result.stdout.splitlines()[0])
        data = json.loads(path.read_text())
        self.assertNotIn("approval_source_id", data)
        output = (path.parent / data["log"]).read_text()
        if os.geteuid() == 0:
            self.assertIn("LOCAL_BUDGET_UNAVAILABLE", output)
        else:
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("fixture root verified", output)
            self.assertNotIn("test_sample.", output)
        self.assertIn("check_started", self.run_cli(*command, options=opts).stderr)

    def test_later_failure_blocks_reuse_and_unjustified_repeats(self):
        if os.geteuid() == 0:
            self.skipTest("requires isolated unittest execution")
        # Intentionally volatile fixture to model a second failing observation.
        flag = self.base / "outage"
        self.module.write_text(
            "import pathlib,unittest\nclass Tests(unittest.TestCase):\n"
            f" def test_one(self): self.assertFalse(pathlib.Path({str(flag)!r}).exists())\n"
            " def test_two(self):pass\n"
        )
        cmd = [*UNIT, METHOD]
        opts = self.options(*cmd)
        first = self.successful(self.run_cli(*cmd, options=opts))
        flag.touch()
        retry = self.run_cli(*cmd, options=opts + ["--rerun-reason", "reproduce reported outage"])
        self.assertEqual(retry.returncode, 1, retry)
        reuse = subprocess.run(
            [*CLI, "reuse-check", "--record", first, "--", *cmd],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(reuse.returncode, 0)
        self.assertIn("CHECK_REPEAT_REASON_REQUIRED", self.run_cli(*cmd, options=opts).stderr)

    def test_inventory_rejects_duplicate_classes_and_discovery_hooks(self):
        for suffix, command, error in (
            (
                "class Tests(unittest.TestCase):\n def test_one(self): pass\n",
                [*UNIT, METHOD],
                "duplicate class",
            ),
            (
                "def load_tests(loader, tests, pattern):\n return unittest.TestSuite([Tests('test_one')])\n",
                [*UNIT, "discover"],
                "custom discovery hook",
            ),
        ):
            self.module.write_text(
                "import unittest\nclass Tests(unittest.TestCase):\n"
                " def test_one(self):pass\n def test_two(self):self.fail()\n" + suffix
            )
            rejected = self.run_cli(*command, options=self.options(*command))
            self.assertIn(error, rejected.stderr)
            self.assertNotIn("check_started", rejected.stderr)

    def test_zero_exit_during_import_does_not_certify_an_unexecuted_test(self):
        self.module.write_text("import os; os._exit(0)\n" + self.module.read_text())
        cmd = [*UNIT, METHOD]
        result = self.run_cli(*cmd, options=self.options(*cmd))
        self.assertEqual(result.returncode, 1)
        if os.geteuid() != 0:
            data = json.loads(pathlib.Path(result.stdout.splitlines()[0]).read_text())
            self.assertEqual(data["status"], "error")
            self.assertIn("without a completed result", data["error"])

    def test_batch_selects_exact_subset_with_bounded_workers(self):
        self.module.write_text(self.module.read_text() + " def test_excluded(self):self.fail()\n")
        cmd = [*UNIT, METHOD, "test_sample.Tests.test_two"]
        result = self.run_cli(*cmd, options=self.options(*cmd))
        if os.geteuid() == 0:
            self.assertEqual(result.returncode, 1)
            return
        path = self.successful(result)
        data = json.loads(path.read_text())
        self.assertEqual(data["local_check"]["workers"], 2)
        log = (path.parent / data["log"]).read_text()
        self.assertEqual(log.count("DEVCREW_UNIT_COMPLETED "), 2)
        self.assertNotIn("test_excluded", log)
