import copy
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class PhaseCoverageCLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.input_path = pathlib.Path(self.temp.name) / "phase.json"
        self.data = {
            "requested_phase_id": "phase-1",
            "phases": [
                {
                    "id": "phase-1",
                    "sources": ["brief.md#phase-1", "tasks.json"],
                    "requirements": [
                        {
                            "id": "REQ-DRAFT-RESTORE",
                            "status": "CONFIRMED",
                            "source": "brief.md#restore-draft",
                        }
                    ],
                    "decisions": [],
                    "tasks": [
                        {
                            "id": "TASK-RESTORE",
                            "requirement_ids": ["REQ-DRAFT-RESTORE"],
                            "decision_ids": [],
                        }
                    ],
                }
            ],
        }

    def run_coverage(self):
        self.input_path.write_text(json.dumps(self.data), encoding="utf-8")
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT / "scripts" / "devcrew.py"),
                "phase-coverage",
                "--input",
                str(self.input_path),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def result(self, process):
        return json.loads(process.stdout)

    def test_removed_draft_restore_link_blocks_with_requirement_id(self):
        self.data["phases"][0]["tasks"][0]["requirement_ids"] = []

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        result = self.result(process)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("REQ-DRAFT-RESTORE", "\n".join(result["diagnostics"]))

    def test_restored_link_passes(self):
        original = json.dumps(self.data).encode()
        process = self.run_coverage()

        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(self.result(process)["status"], "PASS")
        self.assertEqual(self.input_path.read_bytes(), original)

    def test_task_without_a_valid_basis_blocks_with_task_id(self):
        self.data["phases"][0]["tasks"][0]["requirement_ids"] = []

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        self.assertIn("TASK-RESTORE", "\n".join(self.result(process)["diagnostics"]))

    def test_accepted_referenced_decision_can_ground_technical_task(self):
        phase = self.data["phases"][0]
        phase["requirements"] = []
        phase["decisions"] = [
            {"id": "ADR-CACHE", "status": "ACCEPTED", "reference": "adr/cache.md#choice"}
        ]
        phase["tasks"][0]["requirement_ids"] = []
        phase["tasks"][0]["decision_ids"] = ["ADR-CACHE"]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(self.result(process)["status"], "PASS")

    def test_unknown_requirement_reference_is_not_coverage(self):
        self.data["phases"][0]["tasks"][0]["requirement_ids"] = [
            "REQ-DRAFT-RESTORE",
            "REQ-UNKNOWN",
        ]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        diagnostics = self.result(process)["diagnostics"]
        self.assertTrue(any("REQ-UNKNOWN" in item for item in diagnostics))
        self.assertTrue(any("UNKNOWN_REQUIREMENT_REFERENCE" in item for item in diagnostics))
        self.assertFalse(any("UNCOVERED_REQUIREMENT" in item for item in diagnostics))

    def test_unknown_decision_reference_is_not_a_basis(self):
        phase = self.data["phases"][0]
        phase["tasks"][0]["decision_ids"] = ["ADR-UNKNOWN"]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        diagnostics = "\n".join(self.result(process)["diagnostics"])
        self.assertIn("ADR-UNKNOWN", diagnostics)
        self.assertNotIn("TASK_WITHOUT_BASIS", diagnostics)

    def test_missing_authoritative_source_reports_required_phase(self):
        self.data["phases"][0]["sources"] = []

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        diagnostics = "\n".join(self.result(process)["diagnostics"])
        self.assertIn("phase-1", diagnostics)
        self.assertIn("MISSING_SOURCE_CONTEXT", diagnostics)

    def test_neighbor_phase_gaps_do_not_block_requested_phase(self):
        self.data["phases"].append(
            {
                "id": "phase-2",
                "sources": [],
                "requirements": [{"id": "REQ-NEIGHBOR", "status": "CONFIRMED"}],
                "decisions": [],
                "tasks": [],
            }
        )

        process = self.run_coverage()

        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(self.result(process)["status"], "PASS")

    def test_neighbor_requirement_reference_does_not_cover_current_requirement(self):
        phase = self.data["phases"][0]
        phase["tasks"][0]["requirement_ids"] = ["REQ-NEIGHBOR"]
        self.data["phases"].append(
            {
                "id": "phase-2",
                "requirements": [{"id": "REQ-NEIGHBOR", "status": "CONFIRMED"}],
                "decisions": [],
                "tasks": [],
            }
        )

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        diagnostics = self.result(process)["diagnostics"]
        self.assertTrue(any("REQ-NEIGHBOR" in item for item in diagnostics))
        self.assertTrue(any("REQ-DRAFT-RESTORE" in item for item in diagnostics))

    def test_unaccepted_decision_does_not_ground_task(self):
        phase = self.data["phases"][0]
        phase["requirements"] = []
        phase["tasks"][0]["requirement_ids"] = []
        phase["decisions"] = [
            {"id": "ADR-PROPOSED", "status": "PROPOSED", "reference": "proposal.md"}
        ]
        phase["tasks"][0]["decision_ids"] = ["ADR-PROPOSED"]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        diagnostics = "\n".join(self.result(process)["diagnostics"])
        self.assertIn("ADR-PROPOSED", diagnostics)
        self.assertIn("TASK-RESTORE", diagnostics)
        self.assertIn("PROPOSED", diagnostics)

    def test_proposed_decision_is_ignored_when_task_has_other_valid_basis(self):
        phase = self.data["phases"][0]
        phase["decisions"] = [
            {"id": "ADR-PROPOSED", "status": "PROPOSED", "reference": "proposal.md"}
        ]
        phase["tasks"][0]["decision_ids"] = ["ADR-PROPOSED"]
        phase["tasks"].append(
            {"id": "TASK-INDEPENDENT", "requirement_ids": ["REQ-DRAFT-RESTORE"], "decision_ids": []}
        )

        process = self.run_coverage()

        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(self.result(process)["status"], "PASS")

    def test_unconfirmed_requirement_is_ignored_when_task_has_other_valid_basis(self):
        phase = self.data["phases"][0]
        phase["requirements"].append(
            {"id": "REQ-UNCONFIRMED", "status": "UNCONFIRMED", "source": "notes.md#maybe"}
        )
        phase["tasks"][0]["requirement_ids"].append("REQ-UNCONFIRMED")

        process = self.run_coverage()

        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(self.result(process)["status"], "PASS")

    def test_unconfirmed_requirement_only_reference_blocks_with_ids(self):
        phase = self.data["phases"][0]
        phase["requirements"] = [
            {"id": "REQ-UNCONFIRMED", "status": "UNCONFIRMED", "source": "notes.md#maybe"}
        ]
        phase["tasks"][0]["requirement_ids"] = ["REQ-UNCONFIRMED"]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        diagnostics = "\n".join(self.result(process)["diagnostics"])
        self.assertIn("TASK-RESTORE", diagnostics)
        self.assertIn("REQ-UNCONFIRMED", diagnostics)

    def test_non_string_requirement_status_reports_requirement_id(self):
        self.data["phases"][0]["requirements"][0]["status"] = []

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        self.assertIn("REQ-DRAFT-RESTORE", "\n".join(self.result(process)["diagnostics"]))

    def test_non_string_decision_status_reports_decision_id(self):
        phase = self.data["phases"][0]
        phase["requirements"] = []
        phase["decisions"] = [
            {"id": "ADR-BAD-STATUS", "status": [], "reference": "adr.md#decision"}
        ]
        phase["tasks"][0]["requirement_ids"] = []
        phase["tasks"][0]["decision_ids"] = ["ADR-BAD-STATUS"]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        self.assertIn("ADR-BAD-STATUS", "\n".join(self.result(process)["diagnostics"]))

    def test_equal_ids_in_distinct_record_types_are_unambiguous(self):
        phase = self.data["phases"][0]
        phase["requirements"][0]["id"] = "SHARED-ID"
        phase["decisions"] = [
            {"id": "SHARED-ID", "status": "ACCEPTED", "reference": "adr.md#decision"}
        ]
        phase["tasks"][0]["id"] = "SHARED-ID"
        phase["tasks"][0]["requirement_ids"] = ["SHARED-ID"]
        phase["tasks"][0]["decision_ids"] = ["SHARED-ID"]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(self.result(process)["status"], "PASS")

    def test_requested_padded_phase_id_selects_exact_padded_phase(self):
        spaced = self.data["phases"][0]
        spaced["id"] = " P "
        spaced["tasks"][0]["requirement_ids"] = []
        plain = copy.deepcopy(spaced)
        plain["id"] = "P"
        plain["tasks"][0]["requirement_ids"] = ["REQ-DRAFT-RESTORE"]
        self.data["requested_phase_id"] = " P "
        self.data["phases"] = [spaced, plain]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        result = self.result(process)
        self.assertEqual(result["phase_id"], " P ")
        self.assertIn("REQ-DRAFT-RESTORE", "\n".join(result["diagnostics"]))

    def test_unpadded_phase_id_does_not_select_padded_phase(self):
        spaced = self.data["phases"][0]
        spaced["id"] = " P "
        spaced["requirements"][0]["id"] = "REQ-SPACED"
        spaced["tasks"][0]["requirement_ids"] = ["REQ-SPACED"]
        plain = copy.deepcopy(spaced)
        plain["id"] = "P"
        plain["requirements"][0]["id"] = "REQ-PLAIN"
        plain["tasks"][0]["requirement_ids"] = []
        plain["tasks"][0]["id"] = "TASK-PLAIN"
        self.data["requested_phase_id"] = "P"
        self.data["phases"] = [spaced, plain]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        result = self.result(process)
        self.assertEqual(result["phase_id"], "P")
        diagnostics = "\n".join(result["diagnostics"])
        self.assertIn("REQ-PLAIN", diagnostics)
        self.assertNotIn("REQ-SPACED", diagnostics)

    def test_whitespace_only_phase_id_remains_invalid(self):
        self.data["requested_phase_id"] = "   "

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        result = self.result(process)
        self.assertIsNone(result["phase_id"])
        self.assertIn("requested_phase_id is required", "\n".join(result["diagnostics"]))

    def test_malformed_requirement_reference_keeps_valid_coverage(self):
        self.data["phases"][0]["tasks"][0]["requirement_ids"] = ["REQ-DRAFT-RESTORE", None]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        diagnostics = "\n".join(self.result(process)["diagnostics"])
        self.assertIn("TASK-RESTORE", diagnostics)
        self.assertIn("requirement_ids[1]", diagnostics)
        self.assertNotIn("UNCOVERED_REQUIREMENT", diagnostics)
        self.assertNotIn("TASK_WITHOUT_BASIS", diagnostics)

    def test_malformed_decision_reference_keeps_valid_basis(self):
        phase = self.data["phases"][0]
        phase["requirements"] = []
        phase["decisions"] = [
            {"id": "ADR-CACHE", "status": "ACCEPTED", "reference": "adr/cache.md#choice"}
        ]
        phase["tasks"][0]["requirement_ids"] = []
        phase["tasks"][0]["decision_ids"] = ["ADR-CACHE", None]

        process = self.run_coverage()

        self.assertEqual(process.returncode, 1)
        diagnostics = "\n".join(self.result(process)["diagnostics"])
        self.assertIn("TASK-RESTORE", diagnostics)
        self.assertIn("decision_ids[1]", diagnostics)
        self.assertNotIn("TASK_WITHOUT_BASIS", diagnostics)


if __name__ == "__main__":
    unittest.main()
