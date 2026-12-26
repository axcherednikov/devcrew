import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
AUTOPILOT = ROOT / "skills" / "devcrew-autopilot" / "SKILL.md"


class AutopilotContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = AUTOPILOT.read_text()

    def test_requires_real_subagent_execution_and_a_hard_stop_without_it(self):
        self.assertIn("REAL SUBAGENT EXECUTION NOT AVAILABLE", self.text)
        self.assertIn("spawn_agent", self.text)
        self.assertIn("Do not simulate delegation", self.text)

    def test_executor_and_reviewer_are_separate_fresh_agent_contexts(self):
        self.assertIn("executor-agent", self.text)
        self.assertIn("separate fresh agent context", self.text)
        self.assertIn("must not review its own work", self.text)

    def test_defines_bounded_executor_and_reviewer_payloads(self):
        for field in (
            "TASK ID",
            "GOAL",
            "IN SCOPE",
            "OUT OF SCOPE",
            "ACCEPTANCE",
            "DEPENDENCIES",
            "RELEVANT FILES",
            "VERIFICATION STRATEGY",
            "FILES_CHANGED",
            "ACCEPTANCE_RESULTS",
            "DIFF_SUMMARY",
            "BLOCKING_FINDINGS",
            "NON_BLOCKING_FINDINGS",
        ):
            with self.subTest(field=field):
                self.assertIn(field, self.text)

    def test_progressive_context_and_cost_routing_are_explicit(self):
        for level in ("Level 1", "Level 2", "Level 3", "Level 4"):
            with self.subTest(level=level):
                self.assertIn(level, self.text)
        self.assertIn("capability/cost class", self.text)
        self.assertIn("Do not hardcode model names", self.text)

    def test_dynamic_routing_records_independent_axes_and_explicit_spawn(self):
        for field in (
            "COORDINATION_COMPLEXITY",
            "DECISION_COMPLEXITY",
            "IMPLEMENTATION_COMPLEXITY",
            "REVIEW_COMPLEXITY",
            "RISK",
            "RESOLVED_MODEL",
            "REASONING_EFFORT",
            "SELECTION_REASON",
        ):
            self.assertIn(field, self.text)
        self.assertIn("explicit `model` and `reasoning_effort`", self.text)
        self.assertIn("exact role contract", self.text)
        self.assertIn(
            "Risk and retries alone never promote the executor",
            self.text,
        )
        self.assertIn(
            "standard/medium for ordinary implementation and strong/high for complex work",
            self.text,
        )
        self.assertIn("SYSTEMIC_REPLAN routes back to planner", self.text)
        self.assertNotIn("preserve role defaults and report the limitation", self.text)

    def test_economy_path_keeps_independent_review_and_no_llm_verifier(self):
        self.assertIn("Economy is the autopilot default", self.text)
        self.assertIn('fork_turns: "none"', self.text)
        self.assertIn("Do not dispatch a reasoning model merely to wait", self.text)
        self.assertIn("send only the blocking findings", self.text)
        self.assertIn(
            "If the corrected candidate fails again, assess evidence, the bounded next action and cost",
            self.text,
        )
        self.assertIn(
            "Stop repeated actions without discriminating evidence or oscillation", self.text
        )
        self.assertIn(
            "A PASS on the unchanged captured HEAD and fingerprint remains valid", self.text
        )

    def test_phase_coverage_runs_after_freeze_and_before_ready_selection(self):
        freeze = self.text.index("## Freeze the run boundary")
        coverage = self.text.index("phase-coverage --input FILE")
        ready = self.text.index("## Compute READY and choose one task")
        self.assertLess(freeze, coverage)
        self.assertLess(coverage, ready)
        self.assertIn("On `BLOCKED`", self.text[coverage:ready])
        runtime_contract = (ROOT / "docs" / "runtime-contract.md").read_text()
        self.assertIn("the coordinator must run the public,", runtime_contract)

    def test_phase_acceptance_follows_the_selected_scenario_across_interfaces(self):
        def normalized(path):
            return " ".join(path.read_text().split())

        close = self.text.index("### User-visible phase acceptance")
        final_gate = self.text.index("Prepare task/card/index completion updates", close)
        autopilot = " ".join(self.text[close:final_gate].split())
        qa = normalized(ROOT / "skills" / "devcrew-qa" / "SKILL.md")
        web_qa = normalized(ROOT / "skills" / "devcrew-qa" / "references" / "exploratory-run.md")
        runtime = normalized(ROOT / "docs" / "runtime-contract.md")
        acceptance = runtime[runtime.index("## User-visible phase close evidence") :]
        acceptance = acceptance[: acceptance.index("## Autopilot phase coverage")]

        for contract, requirements in (
            (
                autopilot,
                (
                    "confirmed brief",
                    "carry out only the recorded actions through the real product interface",
                    "saved API or web QA report appropriate to the interface",
                    "Report `PASS` when observations meet the expectation",
                    "FAIL` with the exact failing step, expected result, and observation",
                    "Include a process restart and any post-restart navigation only when they are explicit",
                    "link each QA report to the environment lifecycle it observes",
                    "report `unverified` with the concrete limitation",
                    "unverified",
                    "synthetic DraftBox demonstration",
                    "two separate attempts",
                ),
            ),
            (
                qa,
                (
                    "follow only the selected criterion's actions through the real product interface",
                    "saved API or web QA report that matches the interface under test",
                    "does not require POST, an object ID, or a full-text comparison in every scenario",
                    "Report `PASS` when the observation meets the expectation",
                    "FAIL` with the exact failing step, expected result, and actual observation",
                    "Include a process restart and any post-restart navigation only when the selected criterion calls for them",
                    "synthetic DraftBox demonstration",
                    "real POST saves of unique text",
                    "compare the complete text",
                ),
            ),
            (
                web_qa,
                (
                    "perform only the selected criterion's actions through the product UI",
                    "Preserve the saved web report",
                    "normal web e2e readback contract still applies",
                    "any object identifier the selected scenario expects",
                    "Do not require a separate API report, POST, full-text check, or restart or reopening when they are absent from the criterion",
                    "preserve the first attempt's observations with `web-record` while its environment is `READY`",
                    "web-record` while its environment is `READY`",
                    "source web run ID, environment run ID, and confirmed cleanup result",
                    "use it with the source web run ID and new environment run ID",
                    "Include both web run IDs and both environment run IDs as evidence",
                    "A stopped source report is historical and cannot prove behavior on the new process",
                    "replay must satisfy its existing `e2e` readback and cleanup contract",
                    "flow cannot be linked across the environments",
                    "unverified",
                    "broken/fixed pair with same-ID full-text comparison is specific to the synthetic DraftBox demonstration",
                ),
            ),
            (
                acceptance,
                (
                    "one end-to-end criterion from the confirmed brief",
                    "performs only those actions through the real product interface",
                    "saved API or web QA report appropriate to that interface",
                    "Report `PASS` when observed results meet the expectation",
                    "FAIL` with the exact failing step, expected result, and observation",
                    "Do not add a write method, object identifier, persistence check",
                    "Only include a process restart and restored-state check when they are explicit",
                    "require post-restart navigation only if it is also specified",
                    "link each QA report to the environment lifecycle it observes",
                    "report `unverified` with the concrete limitation",
                    "synthetic DraftBox demonstration",
                    "two separate run IDs",
                ),
            ),
        ):
            for requirement in requirements:
                with self.subTest(requirement=requirement):
                    self.assertIn(requirement, contract)


if __name__ == "__main__":
    unittest.main()
