import concurrent.futures
import json
import os
import pathlib
import sys
import unittest
from contextlib import contextmanager
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import devcrew_capacity
import devcrew_context
import devcrew_cost
import devcrew_dispatch
import devcrew_launch
import devcrew_ordinary
import devcrew_phase
import test_agent_context
import test_ordinary_lifecycle
import test_phase_review_lifecycle


def observed(claim, agent_id):
    return {
        "attempt_id": claim["attempt_id"],
        "kind": "SPAWN_SUCCESS",
        "agent_id": agent_id,
        "transport_sha256": devcrew_dispatch._canonical_digest(claim["spawn"]),
        **{
            key: claim["spawn"][key]
            for key in ("model", "reasoning_effort", "agent_type", "fork_turns")
        },
    }


class LaunchProtocol(unittest.TestCase):
    def setUp(self):
        self.fixture = test_agent_context.AgentContext()
        self.addCleanup(self.fixture.doCleanups)
        self.runtime = self.fixture.runtime()
        del self.runtime["dispatch_protocol"]

    def formal(self):
        self.mode = "formal"
        self.task = "T_LAUNCH"
        root, worktree, base, contract = self.fixture.task_checkout(self.task)
        self.project = root.resolve()

        def issue():
            return devcrew_context.routed_task_spawn(
                "writer",
                "task-wide narrative",
                devcrew_cost.route("executor", runtime=self.runtime),
                self.runtime,
                task_id=self.task,
                project_root=self.project,
                task_worktree_root=worktree,
                base_sha=base.upper(),
                owned_scope=contract["OWNED_SCOPE"],
                acceptance=contract["ACCEPTANCE"],
                verification=contract["VERIFICATION"],
                receipt=contract["TASK_WORKTREE_RECEIPT"],
                role_contract="Only the current phase.",
            )

        self.issue = issue
        self.checkout_receipt = __import__("devcrew_worktree").location(root, self.task)[-1]
        return self.issue()

    def ordinary(self):
        self.mode = "ordinary"
        fixtures = test_ordinary_lifecycle.OrdinaryLifecycleTests()
        td, project = fixtures.project()
        self.addCleanup(td.cleanup)
        self.project = project.resolve()
        self.task = fixtures.init(self.project)
        self.issue = lambda: devcrew_ordinary.issue_dispatch(
            self.project, self.task, "planner", self.runtime
        )
        return self.issue()

    def call(self, route, op, event=None):
        return devcrew_launch.transition(self.project, self.task, self.mode, route, op, event)

    def ordinary_executor(self):
        planner = self.ordinary()
        route = planner["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        receipt = self.call(route, "observe", observed(claim, "planner"))
        self.call(
            route,
            "finish",
            {
                "attempt_id": claim["attempt_id"],
                "agent_id": "planner",
                "result": {"status": "PLAN_READY"},
            },
        )
        state = json.loads(devcrew_ordinary._task_path(self.project, self.task).read_text())
        plan = devcrew_ordinary.submit_plan(
            self.project,
            self.task,
            {
                "TASK_ID": self.task,
                "SPAWN_RECEIPT_ID": receipt["receipt_id"],
                "REQUIREMENT_IDS": [item["id"] for item in state["source"]["requirements"]],
                "STEPS": ["Implement"],
                "OWNED_SCOPE": ["tracked.txt"],
                "VERIFICATION": ["Check"],
                "COVERAGE": test_ordinary_lifecycle.fixture_coverage(
                    ["tracked.txt"], [sys.executable, "-c", "print('ok')"]
                ),
                "ROUTING": state["routing"],
            },
        )
        devcrew_ordinary.accept_plan(self.project, self.task, plan["sha256"])
        self.issue = lambda: devcrew_ordinary.issue_dispatch(
            self.project, self.task, "executor", self.runtime
        )
        return self.issue()

    def test_ordinary_executor_checkout_in_generic_and_typed_payloads(self):
        typed = self.ordinary_executor()
        self.runtime["roles"] = {}
        generic = self.issue()
        for packet, mode in ((typed, "typed"), (generic, "generic")):
            self.assertEqual(packet["dispatch"]["SPAWN_MODE"], mode)
            line = next(
                line
                for line in packet["spawn"]["message"].splitlines()
                if line.startswith("ORDINARY_CURRENT_CHAT: ")
            )
            assignment = json.loads(line.partition(": ")[2])
            for key in ("PROJECT_ROOT", "TASK_WORKTREE_ROOT"):
                self.assertEqual(assignment[key], str(self.project))
        path = devcrew_ordinary._task_path(self.project, self.task)
        state = json.loads(path.read_text())
        state["checkout_identity"]["root"] = str(self.project.parent)
        path.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "TASK_WORKTREE_INVALID"):
            self.call(generic["route"]["ROUTE_ID"], "claim")
        with self.assertRaisesRegex(ValueError, "TASK_WORKTREE_INVALID"):
            self.issue()

    def test_ordinary_cli_routes_escalation_and_rejects_conflict(self):
        old = self.ordinary_executor()
        fixture = test_ordinary_lifecycle.OrdinaryLifecycleTests()
        runtime = self.project / ".codex" / "runtime.json"
        runtime.write_text(json.dumps(self.runtime))
        args = (
            "ordinary",
            "issue-dispatch",
            "--project",
            self.project,
            "--task-id",
            self.task,
            "--role",
            "executor",
            "--runtime",
            runtime,
            "--escalation-reason",
            "implementation_difficulty",
        )
        issued = fixture.run_cli(*args)
        self.assertEqual(issued.returncode, 0, issued.stderr)
        packet = json.loads(issued.stdout)
        self.assertEqual(packet["route"]["MODEL_CLASS"], "strong")
        self.assertEqual(packet["spawn"]["reasoning_effort"], "high")
        self.assertEqual(self.call(old["route"]["ROUTE_ID"], "claim")["state"], "SUPERSEDED")
        runtime.write_text(json.dumps(self.runtime | {"executor_escalation": "complex_algorithm"}))
        invalid = fixture.run_cli(*args)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("conflicting executor escalation", invalid.stderr)

    def test_rejected_role_lost_after_restart_uses_available_transport(self):
        old = self.ordinary_executor()
        route = old["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        self.call(
            route,
            "observe",
            {
                "kind": "NOT_DELIVERED",
                "error": "host confirmed no delivery",
                "attempt_id": claim["attempt_id"],
                "evidence": "host/rejected",
            },
        )
        self.assertEqual(self.issue()["route"]["ROUTE_ID"], route)
        self.runtime["roles"] = {}
        new = self.issue()
        self.assertEqual(new["spawn"]["agent_type"], "default")
        self.assertEqual(new["spawn"]["model"], old["spawn"]["model"])
        self.assertIn("TASK_WORKTREE_INVALID", new["spawn"]["message"])
        self.assertEqual(
            self.call(new["route"]["ROUTE_ID"], "claim")["next_action"],
            "WAIT_FOR_RECOVERY_EVIDENCE",
        )

    def test_retired_model_can_change_only_after_proven_non_delivery(self):
        old = self.ordinary_executor()["route"]["ROUTE_ID"]
        claim = self.call(old, "claim")
        self.runtime["models"][0]["id"] = "new-standard"
        self.assertEqual(self.issue()["route"]["ROUTE_ID"], old)
        self.call(
            old,
            "observe",
            {
                "kind": "NOT_DELIVERED",
                "error": "host confirmed no delivery",
                "attempt_id": claim["attempt_id"],
                "evidence": "host/1",
            },
        )
        packet = self.issue()
        self.assertEqual(packet["spawn"]["model"], "new-standard")
        self.runtime["roles"] = {}
        route = self.issue()["route"]["ROUTE_ID"]
        self.assertEqual(self.call(route, "claim")["next_action"], "WAIT_FOR_RECOVERY_EVIDENCE")
        delivered = self.call(route, "claim", {"recovery_evidence": "cleared"})
        self.assertEqual(
            self.call(route, "observe", observed(delivered, "writer"))["state"], "REGISTERED"
        )

    def test_already_delivered_ordinary_assignment_can_register_after_upgrade(self):
        with (
            mock.patch.object(devcrew_ordinary, "_executor_checkout", return_value={}),
            mock.patch.object(devcrew_ordinary, "_executor_location", return_value={}),
        ):
            old = self.ordinary_executor()["route"]["ROUTE_ID"]
            claim = self.call(old, "claim")
        self.assertEqual(
            self.call(old, "observe", observed(claim, "existing"))["state"], "REGISTERED"
        )

    def test_confirmed_legacy_non_delivery_can_replace_route_without_resetting_budget(self):
        for setup, kind, error in (
            (self.ordinary_executor, "CAPACITY_REJECTED", devcrew_capacity.CAPACITY_ERROR),
            (self.formal, "NOT_DELIVERED", "host confirmed no delivery"),
        ):
            with self.subTest(lifecycle=setup.__name__):
                self.runtime = self.fixture.runtime()
                del self.runtime["dispatch_protocol"]
                self.runtime["models"].append(
                    {"id": "gpt-6-luna", "capabilities": ["bounded"], "efforts": ["low", "medium"]}
                )
                # Simulate the former mandatory economy executor on a NORMAL task.
                with mock.patch.object(
                    devcrew_cost,
                    "executor_profile",
                    return_value=("economy", "low", "mechanical_implementation"),
                ):
                    packet = setup()
                    old = packet["route"]["ROUTE_ID"]
                    self.assertEqual(packet["spawn"]["model"], "gpt-6-luna")
                    claim = self.call(old, "claim")
                    self.assertEqual(self.issue()["route"]["ROUTE_ID"], old)
                    for i in range(2):
                        if i:
                            claim = self.call(old, "claim", {"recovery_evidence": "slot1"})
                        status = self.call(
                            old,
                            "observe",
                            {
                                "kind": kind,
                                "error": error,
                                "attempt_id": claim["attempt_id"],
                                "evidence": f"reject{i}",
                            },
                        )
                        self.assertEqual(status["state"], "RETRYABLE")
                new = self.issue()
                current = new["route"]["ROUTE_ID"]
                self.assertNotEqual(old, current)
                self.assertEqual(new["spawn"]["model"], "work-model")
                self.assertEqual(self.call(old, "claim")["replacement_route_id"], current)
                self.assertEqual(
                    self.call(current, "claim")["next_action"], "WAIT_FOR_RECOVERY_EVIDENCE"
                )
                with self.assertRaisesRegex(ValueError, "fresh host"):
                    self.call(current, "claim", {"recovery_evidence": "slot1"})
                claim = self.call(current, "claim", {"recovery_evidence": "slot2"})
                self.assertEqual(claim["next_action"], "SPAWN_ONCE")
                self.call(
                    current,
                    "observe",
                    {
                        "kind": kind,
                        "error": error,
                        "attempt_id": claim["attempt_id"],
                        "evidence": "reject2",
                    },
                )
                self.assertEqual(self.call(current, "claim")["state"], "EXHAUSTED")
                if self.mode == "ordinary":
                    rows = json.loads(
                        devcrew_ordinary._task_path(self.project, self.task).read_text()
                    )["issued_dispatches"]
                    previous = next(row for row in rows if row["route_id"] == old)
                    self.assertTrue(devcrew_ordinary.settled_without_receipt(previous))
                    previous["launch"]["attempts"][-1].pop("failure")
                    self.assertFalse(devcrew_ordinary.settled_without_receipt(previous))

    def test_formal_uppercase_sha_and_writer_claim(self):
        prepared = self.formal()
        self.assertFalse(
            json.loads(self.checkout_receipt.read_text())["writer_dispatched_since_snapshot"]
        )
        route = prepared["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        self.assertTrue(
            json.loads(self.checkout_receipt.read_text())["writer_dispatched_since_snapshot"]
        )
        self.assertEqual(claim["next_action"], "SPAWN_ONCE")
        self.assertEqual(self.call(route, "claim")["next_action"], "RECONCILE_HOST")
        other = self.issue()["route"]["ROUTE_ID"]
        self.assertEqual(self.call(other, "claim")["route_id"], route)
        event = observed(claim, "writer-1")
        registered = self.call(route, "observe", event)
        self.assertEqual(registered["state"], "REGISTERED")
        self.assertEqual(self.call(route, "observe", event), registered)
        with self.assertRaisesRegex(ValueError, "CONFLICT"):
            self.call(route, "observe", dict(event, agent_id="another"))
        result = {
            "agent_id": "writer-1",
            "attempt_id": claim["attempt_id"],
            "result": {"status": "DONE"},
        }
        finished = self.call(route, "finish", result)
        self.assertEqual(self.call(route, "finish", result), finished)
        self.assertEqual(self.call(other, "claim"), finished)
        self.assertEqual(self.call(route, "recover")["result"], result["result"])

    def test_rejected_formal_downgrade_preserves_unclaimed_checkout(self):
        package = self.formal()
        before = self.checkout_receipt.read_bytes()
        for version, error in [
            (1, "DISPATCH_PROTOCOL_REQUIRED"),
            (True, "unsupported dispatch_protocol"),
        ]:
            with self.subTest(version=repr(version)):
                self.runtime["dispatch_protocol"] = version
                with self.assertRaisesRegex(ValueError, error):
                    self.issue()
                self.assertEqual(self.checkout_receipt.read_bytes(), before)
        self.assertEqual(self.call(package["route"]["ROUTE_ID"], "recover")["state"], "PREPARED")

    def test_writer_claim_uses_the_same_lock_order_as_phase_reapproval(self):
        route = self.formal()["route"]["ROUTE_ID"]
        registry_lock = devcrew_ordinary._task_lock
        phase_path = devcrew_phase.manifest_path(self.project, self.task)

        @contextmanager
        def checked_registry_lock(path):
            self.assertIn(
                (os.getpid(), str(phase_path.resolve())), devcrew_phase._held_manifest_locks.get()
            )
            with registry_lock(path):
                yield

        with mock.patch.object(devcrew_ordinary, "_task_lock", checked_registry_lock):
            self.assertEqual(self.call(route, "claim")["next_action"], "SPAWN_ONCE")

    def test_formal_file_delivery_freezes_transport_and_verifies_actual_hash(self):
        package = self.formal()
        route = package["route"]["ROUTE_ID"]
        before = self.call(route, "recover")
        delivery = devcrew_dispatch.prepare_executor_delivery(self.project, self.task, route)
        claim = self.call(route, "claim")
        self.assertEqual(claim["contract_sha256"], before["contract_sha256"])
        self.assertEqual(claim["transport_sha256"], delivery["spawn_payload_sha256"])
        with self.assertRaisesRegex(ValueError, "FROZEN"):
            devcrew_dispatch.prepare_executor_delivery(self.project, self.task, route)
        event = observed(claim, "writer")
        mismatch = dict(event, transport_sha256=package["issued_route"]["SPAWN_PAYLOAD_SHA256"])
        self.assertEqual(self.call(route, "observe", mismatch)["next_action"], "READ_HOST_CALL")
        with self.assertRaisesRegex(ValueError, "QUARANTINED"):
            self.call(route, "observe", event)
        native = self.native(claim, "writer")
        self.assertEqual(self.call(route, "observe", native)["state"], "REGISTERED")

    @staticmethod
    def native(claim, agent="wrong", **changes):
        return {
            "kind": "NATIVE_SPAWN",
            "attempt_id": claim["attempt_id"],
            "agent_id": agent,
            "call_id": "call-" + claim["attempt_id"],
            "arguments": dict(claim["spawn"], **changes),
            "effective": {
                k: claim["spawn"][k]
                for k in ("model", "reasoning_effort", "agent_type", "fork_turns")
            },
        }

    def host_record(self, name, data):
        from devcrew import _state_paths

        path = self.project / _state_paths(self.project)["checks"] / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return name

    def terminal(self, call):
        ref = "status-" + call["call_id"]
        name = self.host_record(
            ref + ".json",
            {
                "tool": "list_agents",
                "tool_use_id": ref,
                "statuses": {call["agent_id"]: "completed"},
            },
        )
        return {
            "status_record": name,
            "kind": "AGENT_TERMINATED",
            "attempt_id": call["attempt_id"],
            "agent_id": call["agent_id"],
            "call_id": call["call_id"],
            "terminal_ref": "status-" + call["call_id"],
            "status": "completed",
            "source": "list_agents",
        }

    def test_mismatch_void_replan_both_lifecycles(self):
        for setup in (self.ordinary, self.formal):
            with self.subTest(lifecycle=setup.__name__):
                route = setup()["route"]["ROUTE_ID"]
                claim = self.call(route, "claim")
                native = self.native(claim, message="unrelated assignment")
                mismatch = self.call(route, "observe", native)
                self.assertEqual(mismatch["next_action"], "VERIFY_AGENT_TERMINATION")
                self.assertEqual(mismatch["native_call"]["changed_fields"], ["message"])
                self.assertEqual(self.call(route, "recover"), mismatch)
                self.assertEqual(self.call(route, "claim"), mismatch)
                self.assertEqual(self.issue()["route"]["ROUTE_ID"], route)
                terminal = self.terminal(native)
                for bad in (
                    dict(terminal, agent_id="another"),
                    dict(terminal, call_id="other"),
                    dict(terminal, status="running"),
                    dict(terminal, source="agent_message"),
                    dict(terminal, terminal_ref=""),
                    dict(terminal, result={"VERDICT": "PASS"}),
                ):
                    with self.assertRaises(ValueError):
                        self.call(route, "observe", bad)
                with self.assertRaises(ValueError):
                    self.call(
                        route,
                        "finish",
                        {"attempt_id": claim["attempt_id"], "agent_id": "wrong", "result": "PASS"},
                    )
                void = self.call(route, "observe", terminal)
                self.assertEqual(void["next_action"], "REISSUE_CONTRACT", void)
                self.assertEqual(self.call(route, "observe", terminal), void)
                self.assertNotIn("receipt_id", void)
                replacement = self.issue()["route"]["ROUTE_ID"]
                self.assertNotEqual(replacement, route)
                with concurrent.futures.ThreadPoolExecutor(2) as pool:
                    responses = list(pool.map(lambda _: self.call(replacement, "claim"), range(2)))
                self.assertCountEqual(
                    [r["next_action"] for r in responses], ["SPAWN_ONCE", "RECONCILE_HOST"]
                )
                new = next(r for r in responses if "spawn" in r)
                self.assertNotIn("unrelated assignment", new["spawn"]["message"])
                with self.assertRaisesRegex(ValueError, "INVALID_AGENT"):
                    self.call(replacement, "observe", observed(new, "wrong"))
                self.assertEqual(
                    self.call(replacement, "observe", observed(new, "fresh"))["state"], "REGISTERED"
                )
                self.assertEqual(self.call(route, "recover")["replacement_route_id"], replacement)

    def test_conflict_checked_at_termination_and_again_at_replacement(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        tracked = self.project / "tracked.txt"
        tracked.write_text("preexisting dirty content")
        claim = self.call(route, "claim")
        native = self.native(claim, message="bad")
        self.call(route, "observe", native)
        tracked.write_text("foreign edit")
        self.assertEqual(
            self.call(route, "observe", self.terminal(native))["error"],
            "DISPATCH_WORKSPACE_CONFLICT",
        )
        self.assertEqual(self.call(route, "recover")["next_action"], "RECONCILE_WORKSPACE")
        self.assertEqual(tracked.read_text(), "foreign edit")
        tracked.write_text("preexisting dirty content")
        self.assertEqual(self.call(route, "recover")["state"], "VOIDED")
        replacement = self.issue()["route"]["ROUTE_ID"]
        import subprocess

        subprocess.run(["git", "-C", str(self.project), "add", "--", "tracked.txt"], check=True)
        self.assertEqual(self.call(replacement, "claim")["state"], "WORKSPACE_CHECK")
        subprocess.run(
            ["git", "-C", str(self.project), "restore", "--staged", "tracked.txt"], check=True
        )
        self.assertEqual(self.call(route, "recover")["state"], "VOIDED")
        self.assertEqual(self.call(replacement, "claim")["next_action"], "SPAWN_ONCE")

    def test_legacy_inflight_needs_preexisting_evidence_and_budget_survives_voids(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        for number in range(devcrew_launch.MAX_ATTEMPTS):
            claim = self.call(route, "claim")
            native = self.native(claim, agent=f"wrong-{number}", message="bad")
            terminal = self.terminal(native)
            if number == 0:
                path = devcrew_ordinary._task_path(self.project, self.task)
                saved = json.loads(path.read_text())
                baseline = saved["issued_dispatches"][0]["launch"]["attempts"][0].pop(
                    "workspace_before"
                )
                saved["issued_dispatches"][0]["launch"]["attempts"][0].pop(
                    "workspace_before_sha256"
                )
                path.write_text(json.dumps(saved))
                proof = self.host_record(
                    "preflight.json", {"attempt_id": claim["attempt_id"], "workspace": baseline}
                )
            self.call(route, "observe", native)
            if number == 0:
                self.assertEqual(
                    self.call(route, "observe", terminal)["error"],
                    "DISPATCH_PRECLAIM_BASELINE_UNAVAILABLE",
                )
                terminal.update(preclaim_snapshot=baseline, preclaim_ref=proof)
            self.assertEqual(self.call(route, "observe", terminal)["state"], "VOIDED")
            route = self.issue()["route"]["ROUTE_ID"]
        self.assertEqual(self.call(route, "claim")["state"], "EXHAUSTED")

    def test_unclaimed_reviewer_is_reissued_after_effort_upgrade(self):
        fixture = test_ordinary_lifecycle.OrdinaryLifecycleTests()
        td, project = fixture.project()
        self.addCleanup(td.cleanup)
        self.project, self.task, self.mode = project.resolve(), fixture.init(project), "ordinary"
        fixture.candidate(project, self.task)

        def issue():
            return devcrew_ordinary.issue_dispatch(
                self.project, self.task, "reviewer", self.runtime
            )["route"]["ROUTE_ID"]

        with mock.patch.object(devcrew_cost, "reviewer_effort", return_value="medium"):
            old = issue()
        with self.assertRaisesRegex(ValueError, "saved reviewer effort"):
            self.call(old, "claim")
        current = issue()
        self.assertNotEqual(old, current)
        self.assertEqual(issue(), current)
        self.assertEqual(self.call(old, "claim")["state"], "SUPERSEDED")
        self.assertEqual(self.call(current, "claim")["spawn"]["reasoning_effort"], "high")

    def test_late_mismatch_quarantines_receipts_for_the_same_child(self):
        f = test_ordinary_lifecycle.OrdinaryLifecycleTests()
        td, project = f.project()
        self.addCleanup(td.cleanup)
        self.project, self.task, self.mode = project.resolve(), f.init(project), "ordinary"
        candidate = f.candidate(project, self.task)
        package = devcrew_ordinary.issue_dispatch(self.project, self.task, "reviewer", self.runtime)
        route = package["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        path = devcrew_ordinary._task_path(project, self.task)
        receipt_id = candidate["executor_receipt_id"]
        executor = devcrew_ordinary._receipt(json.loads(path.read_text()), receipt_id, "executor")[
            "AGENT_ID"
        ]
        suspect = dict(observed(claim, executor), transport_sha256="0" * 64)
        self.call(route, "observe", suspect)
        with self.assertRaisesRegex(ValueError, "INVALID_AGENT"):
            devcrew_ordinary._receipt(json.loads(path.read_text()), receipt_id, "executor")
        native = self.native(claim, executor, message="wrong")
        self.call(route, "observe", native)
        self.call(route, "observe", self.terminal(native))
        with self.assertRaisesRegex(ValueError, "INVALID_AGENT"):
            devcrew_ordinary._receipt(json.loads(path.read_text()), receipt_id, "executor")

    def test_terminal_confirmation_requires_matching_native_status_export(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        native = self.native(claim, message="incorrect")
        self.call(route, "observe", native)
        terminal = self.terminal(native)
        for record in (
            {
                "tool": "list_agents",
                "tool_use_id": terminal["terminal_ref"],
                "statuses": {"wrong": "running"},
            },
            {
                "tool": "list_agents",
                "tool_use_id": terminal["terminal_ref"],
                "statuses": {"other": "completed"},
            },
            {"tool": "list_agents", "tool_use_id": "foreign", "statuses": {"wrong": "completed"}},
        ):
            self.host_record("contradiction.json", record)
            with self.assertRaisesRegex(ValueError, "TERMINATION_UNCONFIRMED"):
                self.call(route, "observe", dict(terminal, status_record="contradiction.json"))
        for ref in ("missing.json", "../elsewhere.json"):
            with self.assertRaisesRegex(ValueError, "HOST_EVIDENCE_INVALID"):
                self.call(route, "observe", dict(terminal, status_record=ref))
        self.assertEqual(self.call(route, "recover")["next_action"], "VERIFY_AGENT_TERMINATION")
        self.assertEqual(self.call(route, "observe", terminal)["state"], "VOIDED")

    def test_nonignored_checks_exempt_only_the_verified_untracked_export(self):
        import subprocess

        from devcrew import DEFAULT_STATE_PATHS, STATE_FILE

        for tracked in (False, True):
            with self.subTest(tracked=tracked):
                route = self.ordinary()["route"]["ROUTE_ID"]
                (self.project / STATE_FILE).write_text(
                    json.dumps(
                        {"schema_version": 1, "paths": dict(DEFAULT_STATE_PATHS, checks="proofs")}
                    )
                )
                checks = self.project / "proofs"
                checks.mkdir()
                if tracked:
                    (checks / "tracked.json").write_text("original")
                    subprocess.run(
                        ["git", "-C", str(self.project), "add", "proofs/tracked.json"], check=True
                    )
                claim = self.call(route, "claim")
                native = self.native(claim, message="bad")
                self.call(route, "observe", native)
                terminal = self.terminal(native)
                proof = checks / terminal["status_record"]
                if tracked:
                    proof.replace(checks / "tracked.json")
                    terminal["status_record"] = "tracked.json"
                    self.assertEqual(
                        self.call(route, "observe", terminal)["error"],
                        "DISPATCH_WORKSPACE_CONFLICT",
                    )
                    continue
                unrelated = checks / "other.json"
                unrelated.write_text("external work")
                self.assertEqual(
                    self.call(route, "observe", terminal)["error"], "DISPATCH_WORKSPACE_CONFLICT"
                )
                unrelated.unlink()
                self.assertEqual(self.call(route, "recover")["state"], "VOIDED")
                replacement = self.issue()["route"]["ROUTE_ID"]
                saved = proof.read_bytes()
                proof.write_text("changed")
                self.assertEqual(
                    self.call(replacement, "claim")["error"], "DISPATCH_WORKSPACE_CONFLICT"
                )
                proof.write_bytes(saved)
                self.assertEqual(self.call(route, "recover")["state"], "VOIDED")
                self.assertEqual(self.call(replacement, "claim")["next_action"], "SPAWN_ONCE")

    def test_host_evidence_read_pins_parent_before_opening_leaf(self):
        from devcrew import _state_paths
        from devcrew_reconcile import _host_record

        self.ordinary()
        name = self.host_record("native/status.json", {"identity": "original"})
        checks = self.project / _state_paths(self.project)["checks"]
        other = self.project / "foreign"
        other.mkdir()
        (other / "status.json").write_text('{"identity":"different"}')
        read = devcrew_phase._read_regular_bytes

        def swap(*args, **kwargs):
            (checks / "native").rename(checks / "original")
            (checks / "native").symlink_to(other, target_is_directory=True)
            return read(*args, **kwargs)

        with mock.patch.object(devcrew_phase, "_read_regular_bytes", side_effect=swap):
            self.assertEqual(_host_record(self.project, name)[0], {"identity": "original"})
        with self.assertRaisesRegex(ValueError, "HOST_EVIDENCE_INVALID"):
            _host_record(self.project, name)

    def test_void_proof_required_for_source_handoff_and_replacement(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        native = self.native(claim, message="wrong packet")
        del native["effective"]
        self.call(route, "observe", native)
        path = devcrew_ordinary._task_path(self.project, self.task)

        def row():
            return json.loads(path.read_text())["issued_dispatches"][0]

        self.assertFalse(devcrew_ordinary.settled_without_receipt(row()))
        self.call(route, "observe", self.terminal(native))
        state = json.loads(path.read_text())
        self.assertTrue(devcrew_ordinary.settled_without_receipt(row()))
        devcrew_ordinary._validate_writer_statuses(
            state, {"writer_statuses": {"wrong": "completed"}}
        )
        with self.assertRaisesRegex(ValueError, "terminal status"):
            devcrew_ordinary._validate_writer_statuses(state, {"writer_statuses": {}})
        archived_only = {"cycles": [{"issued_dispatches": [row()]}]}
        devcrew_ordinary._validate_writer_statuses(
            archived_only, {"writer_statuses": {"wrong": "completed"}}
        )
        with self.assertRaisesRegex(ValueError, "terminal status"):
            devcrew_ordinary._validate_writer_statuses(archived_only, {"writer_statuses": {}})
        state["issued_dispatches"][0]["launch"]["attempts"][-1]["terminal"]["terminal_ref"] = (
            "altered"
        )
        path.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "VOID_EVIDENCE_INCONSISTENT"):
            self.call(route, "recover")
        with self.assertRaisesRegex(ValueError, "VOID_EVIDENCE_INCONSISTENT"):
            devcrew_ordinary.settled_without_receipt(row())

    def test_unavailable_effective_configuration_cannot_register_a_matching_call(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        native = self.native(claim)
        del native["effective"]
        with self.assertRaisesRegex(ValueError, "EFFECTIVE_REQUIRED"):
            self.call(route, "observe", native)
        native = self.native(claim)
        native["effective"]["model"] = "different"
        self.assertEqual(
            self.call(route, "observe", native)["native_call"]["changed_fields"],
            ["effective.model"],
        )

    def test_final_replacement_snapshot_detects_a_change_after_first_check(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        native = self.native(claim, message="wrong packet")
        self.call(route, "observe", native)
        self.call(route, "observe", self.terminal(native))
        replacement = self.issue()["route"]["ROUTE_ID"]
        from devcrew_reconcile import workspace_snapshot

        changed = self.project / "foreign.txt"

        def between(*args):
            snapshot = workspace_snapshot(*args)
            changed.write_text("external work")
            return snapshot

        with mock.patch("devcrew_reconcile.workspace_snapshot", side_effect=between):
            blocked = self.call(replacement, "claim")
        self.assertEqual(blocked["error"], "DISPATCH_WORKSPACE_CONFLICT")
        self.assertEqual(self.call(replacement, "recover")["state"], "PREPARED")
        self.assertEqual(changed.read_text(), "external work")

    def test_concurrent_claim_and_crash_before_ack(self):
        package = self.ordinary()
        route = package["route"]["ROUTE_ID"]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: self.call(route, "claim"), range(2)))
        self.assertCountEqual(
            [r["next_action"] for r in responses], ["SPAWN_ONCE", "RECONCILE_HOST"]
        )
        claim = next(r for r in responses if "spawn" in r)
        with mock.patch.object(devcrew_ordinary, "record_spawn", side_effect=OSError("lost write")):
            with self.assertRaisesRegex(OSError, "lost write"):
                self.call(route, "observe", observed(claim, "planner"))
        recovered = self.call(route, "recover")
        self.assertEqual(recovered["state"], "REGISTERED")
        self.assertEqual(self.call(route, "recover"), recovered)
        path = devcrew_ordinary._task_path(self.project, self.task)
        self.assertEqual(len(json.loads(path.read_text())["spawn_receipts"]), 1)

    def test_registration_blocker_is_terminal_without_retrying_spawn(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        with mock.patch.object(
            devcrew_ordinary, "record_spawn", side_effect=ValueError("stale plan")
        ) as register:
            self.assertEqual(
                self.call(route, "observe", observed(claim, "planner"))["state"],
                "REGISTRATION_BLOCKED",
            )
            self.assertEqual(self.call(route, "recover")["error"], "stale plan")
            register.assert_called_once()

    def test_capacity_needs_evidence_and_reissue_cannot_reset_budget(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        for idx in range(devcrew_launch.MAX_ATTEMPTS):
            failure = {
                "kind": "CAPACITY_REJECTED",
                "attempt_id": claim["attempt_id"],
                "error": devcrew_capacity.CAPACITY_ERROR,
                "evidence": f"host/{idx}",
            }
            status = self.call(route, "observe", failure)
            self.assertEqual(self.call(route, "observe", failure), status)
            if idx + 1 < devcrew_launch.MAX_ATTEMPTS:
                self.assertEqual(self.call(route, "claim")["state"], "RETRYABLE")
                claim = self.call(route, "claim", {"recovery_evidence": f"slot/{idx}"})
                self.assertEqual(claim["next_action"], "SPAWN_ONCE")
        other = self.issue()["route"]["ROUTE_ID"]
        self.assertEqual(self.call(other, "claim")["state"], "EXHAUSTED")

    def test_historical_wire_cannot_consume_claimed_route(self):
        package = self.ordinary()
        route = package["route"]["ROUTE_ID"]
        claim = self.call(route, "claim")
        event = observed(claim, "planner")
        legacy = {
            "ROLE": "planner",
            "ROUTE_ID": route,
            "MODEL": event["model"],
            "REASONING_EFFORT": event["reasoning_effort"],
            "FORK_TURNS": "none",
            "AGENT_ID": "planner",
            "SPAWN_PAYLOAD_SHA256": devcrew_ordinary._digest(package),
        }
        with self.assertRaisesRegex(ValueError, "OBSERVATION_REQUIRED"):
            devcrew_ordinary.record_spawn(self.project, self.task, legacy)
        with self.assertRaisesRegex(ValueError, "PROTOCOL_REQUIRED"):
            devcrew_ordinary.issue_dispatch(
                self.project, self.task, "planner", {**self.runtime, "dispatch_protocol": 1}
            )
        self.assertEqual(self.call(route, "observe", event)["state"], "REGISTERED")

    def test_ordinary_cli_through_independent_review_and_verified_acceptance(self):
        f = test_ordinary_lifecycle.OrdinaryLifecycleTests()
        td, project = f.project()
        self.addCleanup(td.cleanup)
        self.project, self.task, self.mode = project.resolve(), f.init(project), "ordinary"

        def spawn(project, task, role, agent_id, **kwargs):
            package = devcrew_ordinary.issue_dispatch(
                project,
                task,
                role,
                self.runtime,
                requirements_scope=kwargs.get("requirements_scope"),
            )
            route = package["route"]["ROUTE_ID"]
            args = (
                "--project",
                project,
                "--task-id",
                task,
                "--lifecycle",
                "ordinary",
                "--route-id",
                route,
            )
            claim = f.run_cli("dispatch", "claim", *args)
            self.assertEqual(claim.returncode, 0, claim.stderr)
            claim = json.loads(claim.stdout)
            self.assertEqual(claim["contract_sha256"], devcrew_ordinary._digest(package))
            result = self.call(route, "observe", observed(claim, agent_id))
            self.call(
                route,
                "finish",
                {
                    "attempt_id": claim["attempt_id"],
                    "agent_id": agent_id,
                    "result": {"stage": role},
                },
            )
            return {"id": result["receipt_id"]}

        f.spawn = spawn
        candidate = f.candidate(project, self.task)
        args = ("--project", project, "--task-id", self.task)
        self.assertNotEqual(f.run_cli("ordinary", "accept", *args).returncode, 0)
        review = f.report(project, self.task, candidate)
        response = f.run_cli("ordinary", "review-report", *args, "--report", review)
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertEqual(
            json.loads(f.run_cli("ordinary", "accept", *args).stdout)["status"], "TASK_DONE"
        )

    def formal_phase_with_claimed_agents(self):
        f = test_phase_review_lifecycle.PhaseReviewLifecycleTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.project, self.task, self.mode = f.host, "T01", "formal"

        def complete(package, agent_id):
            route = package["route"]["ROUTE_ID"]
            agent_id = f"{agent_id}-{route}"
            claim = self.call(route, "claim")
            registered = self.call(route, "observe", observed(claim, agent_id))
            self.assertEqual(registered["state"], "REGISTERED", registered)
            self.call(
                route,
                "finish",
                {
                    "attempt_id": claim["attempt_id"],
                    "agent_id": agent_id,
                    "result": {"phase": "P1"},
                },
            )
            return {"SPAWN_RECEIPT_ID": registered["receipt_id"], "AGENT_ID": agent_id}

        def executor(phase_id):
            phase = f.manifest["phases"][0]
            package = devcrew_context.routed_task_spawn(
                "writer",
                "",
                devcrew_cost.route("executor", runtime=self.runtime),
                self.runtime,
                task_id=self.task,
                project_root=f.host,
                task_worktree_root=f.task,
                base_sha=f.base,
                owned_scope=phase["owned_scope"],
                acceptance=phase["acceptance"],
                verification=phase["verification"],
                receipt=f.receipt,
                role_contract="Implement P1 only.",
            )
            return complete(package, "phase-writer")

        def reviewer(target):
            contract = devcrew_phase.review_target(f.manifest, "P1")
            evidence = f.manifest["phases"][0]["candidate_commit"]["evidence"]
            package = devcrew_context.reviewer_spawn(
                self.task,
                runtime=self.runtime,
                selection=devcrew_cost.route("reviewer", runtime=self.runtime),
                project_root=f.host,
                phase_id="P1",
                base_sha=target["BASE_SHA"],
                target_sha=target["TARGET_SHA"],
                review_contract=contract,
                verification_evidence=evidence,
            )
            return complete(package, "phase-reviewer")

        f.routed_executor_fields = executor
        f.routed_reviewer_fields = reviewer
        return f

    def test_formal_phase_accepts_only_with_independent_review_and_fresh_checks(self):
        f = self.formal_phase_with_claimed_agents()
        candidate = f.make_candidate()
        f.submit_pass_review("P1", candidate, "v2-review.json")
        with self.assertRaisesRegex(devcrew_phase.PhaseError, "ACCEPTANCE_EVIDENCE_REQUIRED"):
            devcrew_phase.accept_review(
                f.path, f.manifest, f.receipt, f.host, f.task, "P1", f.verifier
            )
        accepted = devcrew_phase.accept_review(
            f.path,
            f.manifest,
            f.receipt,
            f.host,
            f.task,
            "P1",
            f.verifier,
            [f.run_full_suite_record("accept")],
        )
        self.assertEqual(accepted["accepted_sha"], candidate["sha"])

    def test_reissue_refreshes_an_unclaimed_assignment_and_cannot_replay_stale_transport(self):
        package = self.ordinary()
        initial = package["route"]["ROUTE_ID"]
        self.assertEqual(self.issue(), package)
        self.runtime["roles"] = {}
        renewed = self.issue()["route"]["ROUTE_ID"]
        self.assertNotEqual(initial, renewed)
        stale = self.call(initial, "claim")
        self.assertEqual(
            (stale["next_action"], stale["replacement_route_id"]), ("USE_CURRENT_ROUTE", renewed)
        )
        claim = self.call(renewed, "claim")
        self.assertEqual(claim["next_action"], "SPAWN_ONCE")
        self.assertEqual(self.issue()["route"]["ROUTE_ID"], renewed)

    def test_retry_ordinary_issuance_preserves_original_planner_scope(self):
        f = test_ordinary_lifecycle.OrdinaryLifecycleTests()
        td, project = f.project()
        self.addCleanup(td.cleanup)
        task = f.init(project)

        def issue(scope=None):
            return devcrew_ordinary.issue_dispatch(
                project, task, "planner", self.runtime, requirements_scope=scope
            )

        first = issue(["tracked.txt"])
        self.assertEqual(issue(), first)
        with self.assertRaisesRegex(ValueError, "scope is pinned"):
            issue(["different.py"])

    def test_missing_receipt_after_registration_fails_closed(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        event = observed(self.call(route, "claim"), "planner")
        self.call(route, "observe", event)
        path = devcrew_ordinary._task_path(self.project, self.task)
        store = json.loads(path.read_text())
        store["spawn_receipts"] = []
        path.write_text(json.dumps(store))
        with self.assertRaisesRegex(ValueError, "RECEIPT_INCONSISTENT"):
            self.call(route, "observe", event)

    def test_existing_task_returns_legacy_identity_without_launching_another_agent(self):
        self.runtime["dispatch_protocol"] = 1
        package = self.ordinary()
        route = package["route"]["ROUTE_ID"]
        self.assertEqual(self.call(route, "recover")["next_action"], "RECONCILE_LEGACY")
        receipt = devcrew_ordinary.record_spawn(
            self.project,
            self.task,
            {
                "ROLE": "planner",
                "ROUTE_ID": route,
                "MODEL": package["spawn"]["model"],
                "REASONING_EFFORT": package["spawn"]["reasoning_effort"],
                "FORK_TURNS": "none",
                "AGENT_ID": "old-planner",
                "SPAWN_PAYLOAD_SHA256": devcrew_ordinary._digest(package),
            },
        )
        del self.runtime["dispatch_protocol"]
        newer = self.issue()["route"]["ROUTE_ID"]
        recovered = self.call(newer, "claim")
        self.assertEqual(recovered, self.call(route, "recover"))
        self.assertEqual(
            (recovered["agent_id"], recovered["receipt_id"]), ("old-planner", receipt["id"])
        )

    def test_terminal_handoffs_share_the_attempt_budget(self):
        route = self.ordinary()["route"]["ROUTE_ID"]
        for number in range(devcrew_launch.MAX_ATTEMPTS):
            claim = self.call(route, "claim")
            self.assertEqual(claim["next_action"], "SPAWN_ONCE")
            agent = f"planner-{number}"
            self.call(route, "observe", observed(claim, agent))
            finished = self.call(
                route,
                "finish",
                {
                    "agent_id": agent,
                    "attempt_id": claim["attempt_id"],
                    "result": {"remaining": "complete plan"},
                    "handoff_required": True,
                },
            )
            replacement = self.issue()["route"]["ROUTE_ID"]
            self.assertNotEqual(route, replacement)
            self.assertEqual(self.call(route, "claim"), finished)
            route = replacement
        self.assertEqual(self.call(route, "claim")["state"], "EXHAUSTED")

    def test_formal_repeated_fail_preserves_evidence_at_correction_limit(self):
        f = self.formal_phase_with_claimed_agents()
        with mock.patch.object(devcrew_phase, "MAX_AUTOMATIC_CORRECTIONS", 1):
            f.enter_local_fix_with_history("first-failure")
            f.make_candidate("P1", candidate_text="attempted repair\n")
            f._submit_local_fail("second-failure", existing_candidate=True)
            before = f.local_fix_state_snapshot()
            with self.assertRaisesRegex(devcrew_phase.PhaseError, "LOOP_DETECTED"):
                devcrew_phase.start_local_fix(
                    f.path, f.manifest, f.receipt, f.host, f.task, "P1", f.verifier
                )
            self.assertEqual(before, f.local_fix_state_snapshot())
