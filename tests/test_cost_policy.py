import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

from devcrew_test_helpers import fixture_cli

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import devcrew_context as context
import devcrew_cost as cost
import devcrew_phase
import test_phase_review_lifecycle as phase_review


class CostPolicy(unittest.TestCase):
    def runtime(self, deep=True):
        models = [
            {"id": "tiny", "capabilities": ["economy"], "efforts": ["low", "medium"]},
            {"id": "work-model", "capabilities": ["standard"], "efforts": ["low", "medium"]},
            {
                "id": "review-model",
                "capabilities": ["strong"],
                "efforts": ["low", "medium", "high"],
            },
        ]
        if deep:
            models.append(
                {"id": "design-model", "capabilities": ["strong", "deep"], "efforts": ["high"]}
            )
        return {"models": models}

    def selected(self, role, **kwargs):
        result = cost.route(role, runtime=self.runtime(), **kwargs)
        return result["RESOLVED_MODEL"], result["REASONING_EFFORT"]

    def test_coordinator_choice_and_cost_order_are_version_independent(self):
        runtime = self.runtime()
        runtime["models"][1]["cost_rank"] = 2
        runtime["models"].extend(
            [
                {
                    "id": "future-model",
                    "capabilities": ["standard", "strong"],
                    "efforts": ["medium", "high", "persistent"],
                    "cost_rank": 1,
                },
                {
                    "id": "expensive",
                    "capabilities": ["standard"],
                    "efforts": ["medium"],
                    "cost_rank": 4,
                    "priority": 50,
                },
            ]
        )
        self.assertEqual(cost.route("executor", runtime=runtime)["model"], "future-model")
        runtime["preferred_models"] = {"executor": "expensive", "reviewer": "future-model"}
        self.assertEqual(cost.route("executor", runtime=runtime)["model"], "expensive")
        self.assertEqual(cost.route("reviewer", runtime=runtime)["model"], "future-model")
        for model in ("missing", "tiny", "design-model"):
            runtime["preferred_models"]["executor"] = model
            self.assertEqual(
                cost.route("executor", runtime=runtime)["RESOLUTION_STATUS"], "BLOCKED"
            )

    def test_unranked_candidates_and_priority_ties_follow_inventory(self):
        models = [
            {"id": name, "capabilities": ["standard"], "efforts": ["medium"]}
            for name in ("third", "second", "first")
        ]
        runtime = {"models": models}
        self.assertEqual(cost.route("executor", runtime=runtime)["model"], "third")
        models[1]["priority"] = 3
        self.assertEqual(cost.route("executor", runtime=runtime)["model"], "second")
        models[2]["cost_rank"] = 1
        self.assertEqual(cost.route("executor", runtime=runtime)["model"], "first")
        for bad in (-1, True, "unknown"):
            models[2]["cost_rank"] = bad
            with self.assertRaisesRegex(ValueError, "cost_rank"):
                cost.route("executor", runtime=runtime)

    def test_luna_is_trivial_only_even_with_conflicting_capability_labels(self):
        for model in ("gpt-6-luna", "future-Luna-v2"):
            runtime = {
                "models": [
                    {
                        "id": model,
                        "capabilities": ["bounded", "standard", "strong", "deep"],
                        "efforts": ["low", "medium", "high"],
                    }
                ]
            }
            for role, options in [
                ("executor", {}),
                ("executor", {"implementation_complexity": "COMPLEX"}),
                ("executor", {"implementation_complexity": "MECHANICAL", "risk": "medium"}),
                ("research", {}),
                ("research", {"decision_complexity": "ROUTINE", "risk": "high"}),
                ("planner", {"decision_complexity": "DEEP"}),
                ("coordinator", {}),
                ("reviewer", {}),
            ]:
                runtime["preferred_models"] = {role: model}
                self.assertIsNone(cost.route(role, runtime=runtime, **options)["model"])
            runtime["models"][0]["capabilities"] = ["bounded"]
            for role, options in [
                ("executor", {"implementation_complexity": "MECHANICAL"}),
                ("research", {"decision_complexity": "ROUTINE"}),
            ]:
                runtime["preferred_models"] = {role: model}
                result = cost.route(role, runtime=runtime, **options)
                self.assertEqual((result["model"], result["effort"]), (model, "low"))

    def test_fallbacks_preserve_cost_boundaries_and_supported_effort(self):
        runtime = {
            "models": [
                {
                    "id": "strong-only",
                    "capabilities": ["strong"],
                    "efforts": ["low", "medium", "high"],
                }
            ]
        }
        self.assertIsNone(
            cost.route("executor", runtime=runtime, implementation_complexity="MECHANICAL")["model"]
        )
        self.assertEqual(cost.route("executor", runtime=runtime)["RESOLUTION_STATUS"], "FALLBACK")
        runtime["models"].append(
            {"id": "general", "capabilities": ["standard"], "efforts": ["low", "medium"]}
        )
        self.assertEqual(
            cost.route("executor", runtime=runtime, implementation_complexity="MECHANICAL")[
                "model"
            ],
            "general",
        )
        runtime["models"].append(
            {
                "id": "premium",
                "capabilities": ["strong", "deep"],
                "efforts": ["low", "medium", "high"],
            }
        )
        runtime["preferred_models"] = {"executor": "premium"}
        self.assertIsNone(cost.route("executor", runtime=runtime)["model"])
        self.assertEqual(
            cost.route("executor", runtime=runtime, implementation_complexity="COMPLEX")["model"],
            "premium",
        )

    def test_four_independent_dimensions_and_risk(self):
        cases = [
            ("coordinator", {}, ("review-model", "low")),
            ("coordinator", {"coordination_complexity": "COMPLEX"}, ("review-model", "medium")),
            ("planner", {"decision_complexity": "ROUTINE"}, ("review-model", "low")),
            ("planner", {"decision_complexity": "NORMAL"}, ("review-model", "medium")),
            ("planner", {"decision_complexity": "HARD"}, ("review-model", "high")),
            ("planner", {"decision_complexity": "DEEP"}, ("design-model", "high")),
            ("executor", {}, ("work-model", "medium")),
            ("executor", {"risk": "high"}, ("work-model", "medium")),
            ("executor", {"implementation_complexity": "MECHANICAL"}, ("tiny", "low")),
            ("reviewer", {"review_complexity": "ROUTINE"}, ("review-model", "medium")),
            ("reviewer", {}, ("review-model", "high")),
            (
                "reviewer",
                {"risk": "high", "review_complexity": "ROUTINE"},
                ("review-model", "high"),
            ),
            ("research", {"decision_complexity": "ROUTINE"}, ("tiny", "low")),
            ("research", {}, ("work-model", "medium")),
            ("executor", {"implementation_complexity": "COMPLEX"}, ("review-model", "high")),
        ]
        for role, options, expected in cases:
            with self.subTest(role=role, options=options):
                self.assertEqual(self.selected(role, **options), expected)
        for risk in cost.RISKS:
            self.assertEqual(
                self.selected("planner", risk=risk, decision_complexity="NORMAL"),
                ("review-model", "medium"),
            )
            self.assertEqual(
                self.selected("executor", risk=risk, decision_complexity="DEEP"),
                ("work-model", "medium"),
            )
            self.assertEqual(
                self.selected("coordinator", risk=risk, decision_complexity="DEEP"),
                ("review-model", "low"),
            )
        result = cost.route("executor", runtime=self.runtime(), decision_complexity="DEEP")
        self.assertIsNone(result["DECISION_COMPLEXITY"])
        self.assertIsNone(result["REVIEW_COMPLEXITY"])

    def test_deep_fallback_uses_only_confirmed_capabilities(self):
        result = cost.route("planner", decision_complexity="DEEP", runtime=self.runtime(deep=False))
        self.assertEqual(result["RESOLVED_MODEL"], "review-model")
        self.assertEqual(result["RESOLUTION_STATUS"], "FALLBACK")
        other = {"models": [{"id": "other-deep", "capabilities": ["deep"], "efforts": ["high"]}]}
        self.assertEqual(
            cost.route("planner", decision_complexity="DEEP", runtime=other)["model"], "other-deep"
        )
        unavailable = cost.route("planner", decision_complexity="DEEP", runtime={"models": []})
        self.assertIsNone(unavailable["model"])
        self.assertEqual(unavailable["RESOLUTION_STATUS"], "BLOCKED")
        self.assertIsNone(cost.route("executor")["RESOLVED_MODEL"])

    def test_request_escalation_is_consistent_across_inputs_and_payload_validation(self):
        for complexity, reason, model in (
            ("NORMAL", "implementation_difficulty", "review-model"),
            ("COMPLEX", "complex_algorithm", "design-model"),
        ):
            runtime = self.runtime()
            options = {"implementation_complexity": complexity}
            requested = cost.route("executor", runtime=runtime, escalation_reason=reason, **options)
            self.assertEqual((requested["model"], requested["effort"]), (model, "high"))
            self.assertEqual(
                context._spawn_selection("executor", runtime, requested, {}), requested
            )
            self.assertEqual(
                cost.route("executor", runtime=runtime, **context._route_options(requested)),
                requested,
            )
            runtime["executor_escalation"] = reason
            self.assertEqual(cost.route("executor", runtime=runtime, **options)["model"], model)
            with self.assertRaisesRegex(ValueError, "conflict"):
                cost.route(
                    "executor",
                    runtime=runtime,
                    escalation_reason="heavy_legacy_refactor",
                    **options,
                )
        self.assertEqual(
            cost.route("executor", escalation_reason="implementation_difficulty")["MODEL_CLASS"],
            "strong",
        )

    def test_executor_reassessment_requires_technical_reason(self):
        runtime = self.runtime()
        for options in (
            {"retry_stage": 3, "escalation_reason": "repeated_failure"},
            {"risk": "high"},
            {"task_class": "LOCAL_FIX"},
        ):
            self.assertEqual(
                cost.route("executor", runtime=runtime, **options)["MODEL_CLASS"], "standard"
            )
        runtime["executor_escalation"] = "implementation_difficulty"
        self.assertEqual(cost.route("executor", runtime=runtime)["MODEL_CLASS"], "strong")
        runtime["executor_escalation"] = "complex_algorithm"
        with self.assertRaises(ValueError):
            cost.route("executor", runtime=runtime)
        result = cost.route("executor", implementation_complexity="COMPLEX", runtime=runtime)
        self.assertEqual((result["model"], result["reason"]), ("design-model", "complex_algorithm"))
        runtime["executor_escalation"] = "repeated_failure"
        with self.assertRaises(ValueError):
            cost.route("executor", runtime=runtime)

    def test_executor_requires_sufficient_capability_and_effort(self):
        for capabilities, efforts in (
            (["bounded"], ["medium"]),
            (["standard"], ["low"]),
            (["deep", "strong"], ["medium"]),
        ):
            runtime = {
                "models": [{"id": "other", "capabilities": capabilities, "efforts": efforts}]
            }
            self.assertEqual(
                cost.route("executor", runtime=runtime)["RESOLUTION_STATUS"], "BLOCKED"
            )

    def test_systemic_replan_targets_decision_and_keeps_compact_reason(self):
        result = cost.route("executor", task_class="SYSTEMIC_REPLAN", runtime=self.runtime())
        self.assertEqual(result["ROLE"], "planner")
        self.assertEqual(result["DECISION_COMPLEXITY"], "HARD")
        self.assertIsNone(result["IMPLEMENTATION_COMPLEXITY"])
        self.assertEqual(result["SELECTION_REASON"], "systemic_replan")
        with self.assertRaises(ValueError):
            cost.route("executor", escalation_reason="Here is my long private reasoning")
        self.assertEqual(self.selected("executor"), ("work-model", "medium"))

    def test_replan_classes_preserve_independent_executor_choice(self):
        for task_class in ("REPLAN_REQUEST", "SYSTEMIC_REPLAN"):
            result = cost.route("executor", task_class=task_class, runtime=self.runtime())
            self.assertEqual(result["ROLE"], "planner")
            self.assertEqual(result["MODEL_CLASS"], "strong")
        # A DEEP planner decision is routed to the deep model; the next
        # separately dispatched executor uses standard effort.
        planner = cost.route("planner", decision_complexity="DEEP", runtime=self.runtime())
        executor = cost.route("executor", decision_complexity="DEEP", runtime=self.runtime())
        self.assertEqual(planner["RESOLVED_MODEL"], "design-model")
        self.assertEqual(
            (executor["RESOLVED_MODEL"], executor["REASONING_EFFORT"]), ("work-model", "medium")
        )

    def test_cost_modes_do_not_mix_risk_and_implementation(self):
        self.assertEqual(cost.policy(), {"cost_mode": "economy"})
        for mode in cost.MODES:
            self.assertEqual(
                self.selected("executor", cost_mode=mode, risk="high"), ("work-model", "medium")
            )

    def test_reviewer_requires_strong_class_across_modes_risks_and_retries(self):
        runtime = self.runtime()
        for model in runtime["models"]:
            if model["id"] != "review-model":
                model["priority"] = 100
        for role in ("reviewer", "reviewer-agent"):
            for mode in cost.MODES:
                for risk in cost.RISKS:
                    for complexity, effort in (
                        ("ROUTINE", "medium"),
                        ("NORMAL", "high"),
                        ("COMPLEX", "high"),
                    ):
                        with self.subTest(role=role, mode=mode, risk=risk, complexity=complexity):
                            selected = cost.route(
                                role,
                                runtime=runtime,
                                cost_mode=mode,
                                risk=risk,
                                review_complexity=complexity,
                            )
                            self.assertEqual(selected["model"], "review-model")
                            self.assertEqual(
                                selected["effort"], "high" if risk == "high" else effort
                            )
                            retried = cost.route(
                                role,
                                runtime=runtime,
                                cost_mode=mode,
                                risk=risk,
                                review_complexity=complexity,
                                retry_stage=3,
                                escalation_reason="repeated_failure",
                            )
                            self.assertEqual(
                                (retried["model"], retried["effort"]), ("review-model", "high")
                            )

    def test_reviewer_blocks_without_strong_capability_or_effort(self):
        for runtime in (
            {
                "models": [
                    model for model in self.runtime()["models"] if model["id"] != "review-model"
                ]
            },
            {"models": [{"id": "review-model", "capabilities": ["bounded"], "efforts": ["high"]}]},
            {"models": [{"id": "review-model", "capabilities": ["strong"], "efforts": ["low"]}]},
        ):
            with self.subTest(runtime=runtime):
                selected = cost.route("reviewer", runtime=runtime)
                self.assertIsNone(selected["model"])
                self.assertEqual(selected["RESOLUTION_STATUS"], "BLOCKED")
        self.assertEqual(cost.route("reviewer")["RESOLUTION_STATUS"], "RUNTIME_REQUIRED")

    def test_runtime_quality_effort_and_suitability_are_explicit(self):
        runtime = self.runtime()
        runtime["models"][-1]["capabilities"] = ["strong"]
        self.assertEqual(
            cost.route("planner", decision_complexity="DEEP", runtime=runtime)["model"],
            "review-model",
        )
        runtime["models"].append(
            {"id": "best-deep", "capabilities": ["deep"], "efforts": ["high"], "priority": 5}
        )
        self.assertEqual(
            cost.route("planner", decision_complexity="DEEP", runtime=runtime)["model"], "best-deep"
        )
        only_economy = {"models": [self.runtime()["models"][0]]}
        self.assertEqual(
            cost.route("reviewer", runtime=only_economy)["RESOLUTION_STATUS"], "BLOCKED"
        )
        no_high = {
            "models": [{"id": "review-model", "capabilities": ["strong"], "efforts": ["medium"]}]
        }
        self.assertIsNone(cost.route("reviewer", runtime=no_high)["model"])
        for invalid in (
            {"models": "all"},
            {"models": [{"id": "unknown"}]},
            {"models": self.runtime()["models"] * 2},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                cost.route("executor", runtime=invalid)

    def test_read_only_cli_routes_five_scenarios(self):
        scenarios = [
            (
                "healthcheck",
                "SIMPLE",
                "ROUTINE",
                "ROUTINE",
                "medium",
                ["low", "low", "medium", "medium"],
            ),
            (
                "feature",
                "SIMPLE",
                "NORMAL",
                "NORMAL",
                "medium",
                ["low", "medium", "medium", "high"],
            ),
            (
                "payment_local",
                "SIMPLE",
                "NORMAL",
                "NORMAL",
                "high",
                ["low", "medium", "medium", "high"],
            ),
            (
                "payment_state",
                "SIMPLE",
                "HARD",
                "COMPLEX",
                "high",
                ["low", "high", "medium", "high"],
            ),
            ("bonus", "COMPLEX", "DEEP", "COMPLEX", "high", ["medium", "high", "medium", "high"]),
        ]
        requests = []
        for name, coord, decision, review, risk, efforts in scenarios:
            requests.extend(
                {
                    "role": role,
                    "task_class": name,
                    "risk": risk,
                    "coordination_complexity": coord,
                    "decision_complexity": decision,
                    "review_complexity": review,
                }
                for role in ("coordinator", "planner", "executor", "reviewer")
            )
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            runtime_file, request_file = root / "runtime.json", root / "request.json"
            runtime_file.write_text(json.dumps(self.runtime()))
            request_file.write_text(json.dumps(requests))
            before = {path.name: path.read_bytes() for path in root.iterdir()}
            command = [
                sys.executable,
                str(ROOT / "scripts/devcrew_cost.py"),
                "--runtime",
                str(runtime_file),
                "--request",
                str(request_file),
            ]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            routes = json.loads(result.stdout)
            self.assertEqual(len(routes), 20)
            for index, scenario in enumerate(scenarios):
                rows = routes[index * 4 : index * 4 + 4]
                self.assertEqual([row["effort"] for row in rows], scenario[-1])
                self.assertEqual(
                    [row["model"] for row in rows],
                    [
                        "review-model",
                        "design-model" if scenario[0] == "bonus" else "review-model",
                        "work-model",
                        "review-model",
                    ],
                )
                self.assertTrue(all(row["ROUTE_APPLIED"] is False for row in rows))
            self.assertEqual(before, {path.name: path.read_bytes() for path in root.iterdir()})
            runtime_file.write_text('{"models": []}')
            blocked = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(blocked.returncode, 2)
            self.assertTrue(
                all(row["RESOLUTION_STATUS"] == "BLOCKED" for row in json.loads(blocked.stdout))
            )

    def test_review_pass_and_failure_bound(self):
        self.assertEqual(cost.review_action(pass_state="digest", current_state="digest"), "commit")
        self.assertEqual(cost.review_action(pass_state="old", current_state="new"), "review")
        self.assertEqual(cost.review_action(failed_cycles=1), "review")
        self.assertEqual(cost.review_action(failed_cycles=2), "blocked")
        self.assertEqual(cost.review_action(failed_cycles=2, new_evidence=False), "blocked")

    def test_repeat_fail_can_continue_with_concrete_assessment_but_not_a_boolean(self):
        progress = {
            "reason": "A targeted test disproves the reviewer assumption",
            "next_action": "Recheck only that finding",
            "expected_result": "Resolve the conflict",
            "cost_rationale": "One bounded check reuses the existing candidate",
            "evidence_records": ["checks/proof.json"],
        }
        self.assertEqual(cost.review_action(failed_cycles=2, continuation=progress), "review")
        for missing in progress:
            with self.subTest(missing=missing):
                incomplete = {key: value for key, value in progress.items() if key != missing}
                self.assertEqual(
                    cost.review_action(failed_cycles=2, continuation=incomplete), "blocked"
                )
        self.assertEqual(
            cost.review_action(failed_cycles=2, continuation=progress, new_evidence=False),
            "blocked",
        )
        self.assertEqual(
            cost.review_action(pass_state="same", current_state="same", loop_detected=True),
            "blocked",
        )
        self.assertEqual(
            cost.review_action(continuation=progress, owner_decision_required=True), "blocked"
        )

    def test_full_suite_reuse_needs_matching_verified_tree_and_command(self):
        state = {"git_head": "abc", "worktree_fingerprint": {"digest": "same"}}
        record = {
            "status": "passed",
            "exit_code": 0,
            "command": ["pytest"],
            "git_head": "abc",
            "git_head_before": "abc",
            "worktree_fingerprint_before": state["worktree_fingerprint"],
            "worktree_fingerprint_after": state["worktree_fingerprint"],
        }
        self.assertTrue(cost.reusable_check(record, state, ["pytest"]))
        self.assertFalse(cost.reusable_check(record, state | {"git_head": "def"}, ["pytest"]))
        self.assertFalse(cost.reusable_check(record, state, ["pytest", "-q"]))
        self.assertFalse(cost.reusable_check(record | {"status": "failed"}, state, ["pytest"]))
        self.assertFalse(
            cost.reusable_check(
                record | {"worktree_fingerprint_before": {"digest": "old"}}, state, ["pytest"]
            )
        )

    def test_reuse_requires_matching_execution_root_for_split_receipts(self):
        state = {"git_head": "abc", "worktree_fingerprint": {"digest": "same"}, "cwd": "/task/A"}
        record = {
            "status": "passed",
            "exit_code": 0,
            "command": ["pytest"],
            "git_head": "abc",
            "git_head_before": "abc",
            "worktree_fingerprint_before": state["worktree_fingerprint"],
            "worktree_fingerprint_after": state["worktree_fingerprint"],
            "execution_root": "/task/A",
        }
        self.assertTrue(cost.reusable_check(record, state, ["pytest"]))
        self.assertFalse(cost.reusable_check(record, state | {"cwd": "/task/B"}, ["pytest"]))
        self.assertFalse(
            cost.reusable_check(record | {"execution_root": "/task/B"}, state, ["pytest"])
        )

    def test_compact_handoff_and_unknown_telemetry(self):
        with tempfile.TemporaryDirectory() as directory:
            project = pathlib.Path(directory) / "repo"
            project.mkdir()

            def git(*args):
                return subprocess.run(
                    ["git", "-C", str(project), *args], check=True, capture_output=True, text=True
                )

            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.com")
            (project / "app.py").write_text("base\n")
            git("add", "app.py")
            git("commit", "-qm", "base")
            base_sha = git("rev-parse", "HEAD").stdout.strip()
            created = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts/devcrew.py"),
                    "task-worktree",
                    "create",
                    "--worktree-request",
                    "Use a worktree for this task",
                    "--project",
                    str(project),
                    "--task-id",
                    "T1",
                    "--base-sha",
                    base_sha,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(created.returncode, 0, created.stderr)
            task_worktree = json.loads(created.stdout)["task_worktree_root"]
            receipt = context.devcrew_worktree.resolve(project, "T1")
            planner = phase_review.issue_planner_receipt(
                project, "T1", base_sha, "planner payload", "planner-T1"
            )
            manifest = {
                "schema_version": 1,
                "task_id": "T1",
                "task_mode": "SINGLE_PHASE",
                "semantic_contract": {"capabilities": ["ship app behavior"]},
                "worktree": {
                    "repository_id": receipt["repository_id"],
                    "task_worktree_root": receipt["task_worktree_root"],
                    "branch": receipt["branch"],
                    "base_sha": receipt["expected_head"],
                },
                "current_phase_id": "APP",
                "phases": [
                    {
                        "phase_id": "APP",
                        "goal": "Implement app behavior",
                        "depends_on": [],
                        "owned_scope": ["app.py"],
                        "acceptance": ["app behavior works"],
                        "verification": ["app tests pass"],
                        "commit_boundary": "App behavior capability",
                        "commit_subject": "type(T1): implement app behavior",
                        "status": "PLANNED",
                    }
                ],
            }
            manifest["planner_dispatch"] = {
                "spawn_receipt_id": planner["SPAWN_RECEIPT_ID"],
                "route_id": planner["ROUTE_ID"],
                "agent_id": planner["AGENT_ID"],
                "model": planner["RESOLVED_MODEL"],
                "effort": planner["REASONING_EFFORT"],
                "spawn_mode": planner["SPAWN_MODE"],
            }
            devcrew_phase.save_manifest(
                devcrew_phase.manifest_path(project, "T1"), manifest, receipt
            )
            handoff = context.prepare_handoff(
                {
                    "task_id": "T1",
                    "role": "executor",
                    "runtime": self.runtime()
                    | {
                        "explicit_model_effort": True,
                        "roles": {
                            "executor-agent": {"available": True, "supports_overrides": True}
                        },
                    },
                },
                {
                    "GOAL": "ship",
                    "RELEVANT_FILES": ["app.py"],
                    "PROJECT_ROOT": str(project),
                    "TASK_WORKTREE_ROOT": task_worktree,
                    "BASE_SHA": base_sha,
                    "OWNED_SCOPE": ["app.py"],
                    "ACCEPTANCE": ["ship works"],
                    "VERIFICATION": ["run app tests"],
                },
                {
                    "DONE": "RED",
                    "TESTS": "one test",
                    "NEXT_ACTION": "GREEN",
                    "CURRENT_STATE": "old verbose state",
                },
                "next-agent",
            )
        self.assertEqual(handoff["spawn"]["fork_turns"], "none")
        self.assertEqual(set(handoff["handoff"]), set(context.HANDOFF_FIELDS))
        self.assertNotIn("old verbose state", handoff["spawn"]["message"])
        report = cost.task_report(
            "T1",
            risk="low",
            executor_routes=[cost.route("executor", runtime=self.runtime())],
            reviewer_routes=[cost.route("reviewer", runtime=self.runtime())],
            targeted_test_runs=2,
            full_suite_runs=1,
        )
        self.assertEqual(report["token_telemetry"], "unavailable")
        self.assertEqual(report["strong_model_escalations"], 0)

    def test_log_summary_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / "check.log").write_text("\n".join(str(n) for n in range(100)))
            record = root / "check.json"
            record.write_text(
                json.dumps(
                    {"command": ["test"], "exit_code": 1, "status": "failed", "log": "check.log"}
                )
            )
            summary = cost.check_summary(record, tail_lines=3)
            self.assertEqual(summary["failures"], ["97", "98", "99"])
            self.assertEqual(summary["summary"], "99")
            self.assertNotIn("0", summary["failures"])

    def test_cli_reads_project_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            project = pathlib.Path(directory)
            (project / ".codex").mkdir()
            (project / ".codex/devcrew.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "paths": {
                            "context": "docs/context.md",
                            "tasks": "docs/tasks",
                            "sessions": "docs/sessions",
                            "memory": "memory",
                            "checks": ".codex/checks",
                        },
                        "cost": {"cost_mode": "balanced"},
                    }
                )
            )
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts/devcrew.py"),
                    "cost-route",
                    "--project",
                    str(project),
                    "--role",
                    "reviewer",
                    "--risk",
                    "medium",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["cost_mode"], "balanced")
            self.assertEqual(json.loads(result.stdout)["effort"], "high")

    def test_reuse_check_validates_current_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            project = pathlib.Path(directory)
            source = project / "tracked.txt"
            source.write_text("initial\n")
            command = [sys.executable, "-c", "print('ok')"]
            run = subprocess.run(
                [
                    sys.executable,
                    *fixture_cli(),
                    "run-check",
                    "--project",
                    str(project),
                    "--name",
                    "suite",
                    "--",
                    *command,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            record = run.stdout.splitlines()[0]
            reuse = [
                sys.executable,
                str(ROOT / "scripts/devcrew.py"),
                "reuse-check",
                "--record",
                record,
                "--",
                *command,
            ]
            self.assertEqual(subprocess.run(reuse, capture_output=True).returncode, 0)
            source.write_text("changed\n")
            self.assertNotEqual(subprocess.run(reuse, capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
