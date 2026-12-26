"""Deterministic, read-only coverage checks for one requested task phase."""

from __future__ import annotations

from typing import Any


def _identifier(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _items(value: Any, field: str, diagnostics: list[str]) -> list[dict]:
    if not isinstance(value, list):
        diagnostics.append(f"MISSING_DATA: {field} must be an array")
        return []
    result = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, dict) or not _identifier(item.get("id")):
            diagnostics.append(f"MISSING_ID: {field}[{index}] has no usable ID")
            continue
        item_id = item["id"].strip()
        if item_id in seen:
            diagnostics.append(f"DUPLICATE_ID: {item_id} appears more than once in {field}")
            continue
        seen.add(item_id)
        result.append(item)
    return result


def _references(task: dict, field: str, task_id: str, diagnostics: list[str]) -> list[str]:
    value = task.get(field)
    if not isinstance(value, list):
        diagnostics.append(f"MISSING_DATA: task {task_id} needs an array for {field}")
        return []
    references = []
    for index, item in enumerate(value):
        if not _identifier(item):
            diagnostics.append(
                f"MALFORMED_REFERENCE: task {task_id} field {field}[{index}] must be a non-empty string ID"
            )
            continue
        references.append(item.strip())
    return sorted(set(references))


def check_phase_coverage(payload: Any) -> dict[str, Any]:
    """Check links in the selected phase without reading or changing a project graph.

    The coordinator supplies a phase-scoped snapshot collected from its
    authoritative sources. Other phase bodies are intentionally not validated.
    """
    diagnostics: list[str] = []
    if not isinstance(payload, dict):
        return {
            "status": "BLOCKED",
            "phase_id": None,
            "diagnostics": ["MISSING_SOURCE_CONTEXT: input must be an object"],
        }

    phase_id = payload.get("requested_phase_id")
    if not _identifier(phase_id):
        return {
            "status": "BLOCKED",
            "phase_id": None,
            "diagnostics": ["MISSING_SOURCE_CONTEXT: requested_phase_id is required"],
        }
    phases = payload.get("phases")
    if not isinstance(phases, list):
        return {
            "status": "BLOCKED",
            "phase_id": phase_id,
            "diagnostics": ["MISSING_SOURCE_CONTEXT: phases must be an array"],
        }
    selected = [
        phase for phase in phases if isinstance(phase, dict) and phase.get("id") == phase_id
    ]
    if not selected:
        return {
            "status": "BLOCKED",
            "phase_id": phase_id,
            "diagnostics": [f"MISSING_PHASE: no phase data supplied for {phase_id}"],
        }
    if len(selected) > 1:
        return {
            "status": "BLOCKED",
            "phase_id": phase_id,
            "diagnostics": [f"DUPLICATE_PHASE_ID: {phase_id} appears more than once"],
        }

    phase = selected[0]
    sources = phase.get("sources")
    if (
        not isinstance(sources, list)
        or not sources
        or any(not _identifier(item) for item in sources)
    ):
        diagnostics.append(
            f"MISSING_SOURCE_CONTEXT: phase {phase_id} needs at least one authoritative source reference"
        )

    requirements = _items(phase.get("requirements"), "requirements", diagnostics)
    decisions = _items(phase.get("decisions"), "decisions", diagnostics)
    tasks = _items(phase.get("tasks"), "tasks", diagnostics)

    requirement_by_id: dict[str, dict] = {}
    for requirement in requirements:
        requirement_id = requirement["id"].strip()
        requirement_by_id[requirement_id] = requirement
        if requirement.get("status") not in ("CONFIRMED", "UNCONFIRMED"):
            diagnostics.append(
                f"MISSING_REQUIREMENT_STATUS: {requirement_id} must be CONFIRMED or UNCONFIRMED"
            )
        if not _identifier(requirement.get("source")):
            diagnostics.append(
                f"MISSING_REQUIREMENT_SOURCE: {requirement_id} has no source reference"
            )

    decision_by_id: dict[str, dict] = {}
    for decision in decisions:
        decision_id = decision["id"].strip()
        if decision_id in decision_by_id:
            diagnostics.append(f"DUPLICATE_ID: {decision_id} appears more than once in decisions")
            continue
        decision_by_id[decision_id] = decision
        if decision.get("status") not in ("ACCEPTED", "PROPOSED", "REJECTED"):
            diagnostics.append(
                f"MISSING_DECISION_STATUS: {decision_id} must be ACCEPTED, PROPOSED, or REJECTED"
            )
        if decision.get("status") == "ACCEPTED" and not _identifier(decision.get("reference")):
            diagnostics.append(
                f"MISSING_DECISION_REFERENCE: accepted decision {decision_id} has no citation"
            )

    covered_requirements: set[str] = set()
    for task in tasks:
        task_id = task["id"].strip()
        requirement_refs = _references(task, "requirement_ids", task_id, diagnostics)
        decision_refs = _references(task, "decision_ids", task_id, diagnostics)
        has_basis = False
        insufficient_refs: list[str] = []

        for reference in requirement_refs:
            requirement = requirement_by_id.get(reference)
            if requirement is None:
                diagnostics.append(
                    f"UNKNOWN_REQUIREMENT_REFERENCE: task {task_id} references {reference}, which is not in phase {phase_id}"
                )
            elif requirement.get("status") != "CONFIRMED":
                status = requirement.get("status")
                insufficient_refs.append(f"{reference} ({status})")
            elif _identifier(requirement.get("source")):
                has_basis = True
                covered_requirements.add(reference)

        for reference in decision_refs:
            decision = decision_by_id.get(reference)
            if decision is None:
                diagnostics.append(
                    f"UNKNOWN_DECISION_REFERENCE: task {task_id} references {reference}, which is not in phase {phase_id}"
                )
            elif decision.get("status") != "ACCEPTED":
                insufficient_refs.append(f"{reference} ({decision.get('status')})")
            elif _identifier(decision.get("reference")):
                has_basis = True

        if not has_basis:
            details = (
                "; references without authority: " + ", ".join(sorted(insufficient_refs))
                if insufficient_refs
                else ""
            )
            diagnostics.append(
                f"TASK_WITHOUT_BASIS: {task_id} needs a confirmed requirement or accepted, cited decision in phase {phase_id}{details}"
            )

    for requirement_id, requirement in requirement_by_id.items():
        if requirement.get("status") == "CONFIRMED" and _identifier(requirement.get("source")):
            if requirement_id not in covered_requirements:
                diagnostics.append(
                    f"UNCOVERED_REQUIREMENT: {requirement_id} has no task link in phase {phase_id}"
                )

    diagnostics = sorted(set(diagnostics))
    return {
        "status": "BLOCKED" if diagnostics else "PASS",
        "phase_id": phase_id,
        "diagnostics": diagnostics,
    }
