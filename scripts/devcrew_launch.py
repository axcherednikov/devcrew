"""Host launch protocol shared by ordinary and formal routed assignments."""

from __future__ import annotations

import json
import pathlib
import uuid
from contextlib import nullcontext

import devcrew_capacity as capacity
import devcrew_cost as cost
import devcrew_dispatch as formal
import devcrew_fs as fs
import devcrew_ordinary as ordinary
import devcrew_reconcile as reconcile

MAX_ATTEMPTS = 3
NEXT = {
    "PREPARED": "CLAIM",
    "SUPERSEDED": "USE_CURRENT_ROUTE",
    "IN_FLIGHT": "RECONCILE_HOST",
    "MISMATCH": "READ_HOST_CALL",
    "WORKSPACE_CHECK": "RECONCILE_WORKSPACE",
    "VOIDED": "REISSUE_CONTRACT",
    "OBSERVED": "REGISTER",
    "REGISTERED": "WAIT_RESULT",
    "RETRYABLE": "WAIT_FOR_RECOVERY_EVIDENCE",
    "REGISTRATION_BLOCKED": "REPORT_TECHNICAL_BLOCKER",
    "EXHAUSTED": "REPORT_TECHNICAL_BLOCKER",
    "FINISHED": "USE_RESULT",
}


def protocol_version(runtime, history):
    version = runtime.get("dispatch_protocol", 2)
    if type(version) is not int or version not in (1, 2):
        raise ValueError("unsupported dispatch_protocol")
    if version == 1 and any("launch" in row for row in history):
        raise ValueError("DISPATCH_PROTOCOL_REQUIRED: continue with dispatch_protocol=2")
    return version


def new_launch_fields(runtime, prepared, history):
    if protocol_version(runtime, history) == 1:
        return {}
    return {
        "launch": {
            "version": 2,
            "contract_sha256": formal._canonical_digest(prepared),
            "state": "PREPARED",
            "attempts": [],
        }
    }


def require_observed(row, report):
    launch = row.get("launch")
    if launch is not None and (
        launch["state"] != "OBSERVED"
        or launch.get("registration_sha256") != formal._canonical_digest(report)
    ):
        raise ValueError("DISPATCH_OBSERVATION_REQUIRED: use dispatch observe or recover")


def mark_registered(row, receipt, receipt_id):
    if "launch" in row:
        launch = row["launch"]
        receipt["CONTRACT_SHA256"] = launch["contract_sha256"]
        receipt["TRANSPORT_SHA256"] = launch["attempts"][-1]["transport_sha256"]
        launch.update(
            state="REGISTERED",
            receipt_id=receipt_id,
            receipt_sha256=formal._canonical_digest(receipt),
        )


def _route_id(row):
    return row.get("ROUTE_ID") or row["route_id"]


def phase_position(project, task_id, role):
    """Distinguish planner reapproval and review reconsideration on the same SHA."""
    if role == "executor":
        return None
    from devcrew_phase import manifest_path

    path = manifest_path(pathlib.Path(project), task_id)
    if not path.exists():
        return None
    manifest = json.loads(path.read_text(encoding="utf-8"))
    phase = next(
        (p for p in manifest["phases"] if p["phase_id"] == manifest["current_phase_id"]), None
    )
    if phase is None:
        raise ValueError("DISPATCH_STAGE_STALE: current phase is unavailable")
    return [
        phase["phase_id"],
        phase["status"],
        len(phase.get("review_cycles", [])),
        manifest.get("contract_generation", 0),
    ]


def _stage(row):
    if "IDENTITY" in row:
        return (
            row["ROLE"],
            row["IDENTITY"],
            row["WORKTREE_BINDING"].get("contract_generation", 0),
            row.get("launch", {}).get("phase_position"),
        )
    return (row["role"], row["state_binding"])


def _confirmed_failure(attempt, event):
    return (
        isinstance(event, dict)
        and set(event) == {"attempt_id", "kind", "evidence", "error"}
        and event["attempt_id"] == attempt["id"]
        and isinstance(event["evidence"], str)
        and bool(event["evidence"].strip())
        and (event["kind"], event["error"])
        in (
            ("CAPACITY_REJECTED", capacity.CAPACITY_ERROR),
            ("NOT_DELIVERED", "host confirmed no delivery"),
        )
    )


def confirmed_non_delivery(row):
    """Only explicit host rejections can release a previously claimed assignment."""
    launch = row["launch"]
    attempts = launch["attempts"]
    return (
        row.get("consumed") is False
        and bool(attempts)
        and not launch.get("observation")
        and all(
            not any(key in attempt for key in ("native_call", "mismatch_report", "terminal"))
            and _confirmed_failure(attempt, attempt.get("failure"))
            for attempt in attempts
        )
    )


def _compatible_assignment(row, proposed, runtime):
    formal_mode = "IDENTITY" in row
    key = "PREPARED" if formal_mode else "prepared"
    route = row[key]["route"]
    try:
        capacity.validate_saved_route(route)
    except capacity.CapacityError:
        return False
    if not formal_mode and row["role"] == "executor":
        if ordinary._executor_location(row[key]) != ordinary._executor_location(proposed[key]):
            return False
    spawn = row["SPAWN_PAYLOAD"] if formal_mode else row[key]["spawn"]
    if spawn["agent_type"] == "default":
        if runtime.get("generic_available") is not True:
            return False
    else:
        from devcrew_context import _spawn_mode

        mode, _ = _spawn_mode(
            runtime, spawn["agent_type"], spawn["model"], spawn["reasoning_effort"]
        )
        if mode != "typed":
            return False
    # A preference change alone is not proof that a retry must change models.
    role = route["ROLE"]
    snapshot = {**runtime, "preferred_models": {role: route["RESOLVED_MODEL"]}}
    model, _ = cost.resolve_model(
        route["MODEL_CLASS"], route["REASONING_EFFORT"], snapshot, role=role
    )
    return model is not None


def reusable_route(rows, proposed, request, runtime):
    """Supersede only unclaimed packets or incompatible confirmed non-deliveries."""
    launch = proposed.get("launch")
    if launch is None:
        return None
    launch["request_sha256"] = formal._canonical_digest(request)
    for row in reversed(rows):
        other = row.get("launch")
        if not other or _stage(row) != _stage(proposed):
            continue
        if other["state"] == "FINISHED" and other.get("handoff_required"):
            return None
        if other["state"] == "VOIDED":
            return None
        if other["state"] == "SUPERSEDED":
            continue
        if other["state"] not in {"PREPARED", "RETRYABLE"}:
            return row
        if other["state"] == "RETRYABLE" or other["request_sha256"] == launch["request_sha256"]:
            if _compatible_assignment(row, proposed, runtime):
                return row
            if other["state"] == "RETRYABLE" and not confirmed_non_delivery(row):
                raise ValueError("DISPATCH_NON_DELIVERY_REQUIRED")
        if other["state"] == "RETRYABLE" or other.get("recovery_required"):
            launch["recovery_required"] = True
        other.update(state="SUPERSEDED", replacement_route_id=_route_id(proposed))
        return None
    return None


def _status(row):
    launch = row["launch"]
    state = launch["state"]
    reconcile.verified_void(row)
    result = {
        "route_id": _route_id(row),
        "state": state,
        "next_action": NEXT[state],
        "contract_sha256": launch["contract_sha256"],
    }
    if state == "PREPARED" and launch.get("recovery_required"):
        result["next_action"] = NEXT["RETRYABLE"]
    if launch["attempts"]:
        attempt = launch["attempts"][-1]
        result["attempt_id"] = attempt["id"]
        if state in reconcile.PENDING | {"VOIDED"}:
            for field in ("mismatch_report", "native_call", "terminal"):
                if field in attempt:
                    result[field] = attempt[field]
            if state == "MISMATCH" and "native_call" in attempt:
                result["next_action"] = "VERIFY_AGENT_TERMINATION"
            if state == "VOIDED" and "replacement_route_id" in launch:
                result["next_action"] = "USE_CURRENT_ROUTE"
    if state == "FINISHED" and formal._canonical_digest(launch.get("result")) != launch.get(
        "result_sha256"
    ):
        raise ValueError("DISPATCH_RESULT_CORRUPT")
    for field in (
        "receipt_id",
        "result",
        "result_sha256",
        "observation",
        "error",
        "handoff_required",
        "replacement_route_id",
    ):
        if field in launch:
            result[field] = launch[field]
    return result


def _legacy_status(store, row, mode):
    route_id = _route_id(row)
    result = {"route_id": route_id, "state": "LEGACY", "next_action": "RECONCILE_LEGACY"}
    receipts = store["receipts"] if mode == "formal" else store.get("spawn_receipts", [])
    saved = [receipt for receipt in receipts if receipt.get("ROUTE_ID") == route_id]
    if len(saved) != int(row.get("consumed") is True):
        raise ValueError("DISPATCH_RECEIPT_INCONSISTENT")
    if saved:
        receipt = saved[0]
        reconcile.reject_quarantined_agent(
            store["issued_routes" if mode == "formal" else "issued_dispatches"], receipt["AGENT_ID"]
        )
        result.update(
            receipt_id=receipt["SPAWN_RECEIPT_ID" if mode == "formal" else "id"],
            agent_id=receipt["AGENT_ID"],
        )
    return result


def _native_report(row, prepared, spawn, observation):
    route_id = _route_id(row)
    if "IDENTITY" not in row:
        return {
            "ROLE": row["role"],
            "ROUTE_ID": route_id,
            "AGENT_ID": observation["agent_id"],
            "MODEL": observation["model"],
            "REASONING_EFFORT": observation["reasoning_effort"],
            "FORK_TURNS": observation["fork_turns"],
            "SPAWN_PAYLOAD_SHA256": observation["transport_sha256"],
        }
    return {
        **row["IDENTITY"],
        "STATUS": "SPAWN_SUCCESS",
        "REQUESTED_ROLE": row["ROLE"],
        "PREPARED": row["PREPARED"],
        "SPAWN_PAYLOAD": spawn,
        "SPAWN_PAYLOAD_SHA256": observation["transport_sha256"],
        "AGENT_ID": observation["agent_id"],
        "FORK_TURNS": observation["fork_turns"],
        "SPAWN_MODEL": observation["model"],
        "SPAWN_REASONING_EFFORT": observation["reasoning_effort"],
        "SPAWN_MODE": prepared["dispatch"]["SPAWN_MODE"],
    }


def transition(project, task_id, mode, route_id, action, event=None, memory_relative="memory"):
    """A claim is the only response which authorizes one host spawn."""
    project = pathlib.Path(project).resolve()
    if mode == "formal":
        path = capacity.dispatch_receipt_path(project, task_id)
        read, write, rows_key = formal._read, formal._write, "issued_routes"
    elif mode == "ordinary":
        path = ordinary._task_path(project, task_id)
        read, write, rows_key = ordinary._read, ordinary._write, "issued_dispatches"
    else:
        raise ValueError("unknown dispatch lifecycle")
    if not path.is_file() or fs.is_link(path):
        raise ValueError("dispatch registry unavailable")
    # Phase reapproval locks the manifest before the dispatch registry. A
    # formal writer claim also updates its checkout receipt under that manifest.
    from devcrew_phase import _manifest_lock, manifest_path

    phase_lock = (
        _manifest_lock(manifest_path(project, task_id)) if mode == "formal" else nullcontext()
    )
    with phase_lock, ordinary._task_lock(path):
        store = read(path)
        rows = store[rows_key]
        matches = [row for row in rows if _route_id(row) == route_id]
        if len(matches) != 1:
            raise ValueError("dispatch route missing or ambiguous")
        row = matches[0]
        launch = row.get("launch")
        if "launch" not in row:
            if action in {"recover", "claim"} and event is None:
                return _legacy_status(store, row, mode)
            raise ValueError("LEGACY_DISPATCH: use the original registration protocol")
        if not isinstance(launch, dict) or launch.get("version") != 2:
            raise ValueError("unsupported launch journal")
        if mode == "formal":
            prepared = {**row["PREPARED"], "spawn": row["SPAWN_PAYLOAD"]}
            spawn = formal._issued_spawn_payload(row, path)
        else:
            prepared = row["prepared"]
            spawn = prepared["spawn"]
        if formal._canonical_digest(prepared) != launch["contract_sha256"]:
            raise ValueError("DISPATCH_CONTRACT_CHANGED")
        if mode == "formal" and formal._canonical_digest(prepared["spawn"]) != row.get(
            "SPAWN_PAYLOAD_SHA256"
        ):
            raise ValueError("DISPATCH_CONTRACT_CHANGED")
        if row.get("consumed") is not (launch["state"] in {"REGISTERED", "FINISHED"}):
            raise ValueError("DISPATCH_RECEIPT_INCONSISTENT")
        if row.get("consumed"):
            reconcile.reject_quarantined_agent(rows, launch["observation"]["agent_id"])
            receipts = store["receipts" if mode == "formal" else "spawn_receipts"]
            saved = [r for r in receipts if r.get("ROUTE_ID") == route_id]
            if len(saved) != 1 or formal._canonical_digest(saved[0]) != launch.get(
                "receipt_sha256"
            ):
                raise ValueError("DISPATCH_RECEIPT_INCONSISTENT")
        digest = formal._canonical_digest(spawn)
        state = launch["state"]

        def save():
            write(path, store)

        def reload_status():
            saved = next(r for r in read(path)[rows_key] if _route_id(r) == route_id)
            return _status(saved)

        if action == "claim":
            return _claim(
                project,
                task_id,
                mode,
                store,
                rows,
                row,
                prepared,
                spawn,
                event,
                memory_relative,
                save,
                path,
            )
        if action == "recover" and event is not None:
            raise ValueError("recover takes no observation")
        if action == "recover" and state == "WORKSPACE_CHECK":
            reconcile.reconcile_workspace(
                row, reconcile.workspace_snapshot(project, row, path, rows)
            )
            save()
        if action == "recover" and state != "OBSERVED":
            return _status(row)
        if action not in {"recover", "observe", "finish"}:
            raise ValueError("unknown dispatch operation")
        if action == "recover":
            event = launch["observation"]
        if not isinstance(event, dict) or not launch["attempts"]:
            raise ValueError("dispatch requires an actual host observation")
        attempt = launch["attempts"][-1]
        if event.get("attempt_id") != attempt["id"] or attempt["transport_sha256"] != digest:
            raise ValueError("DISPATCH_ATTEMPT_MISMATCH")
        if action == "finish":
            return _finish(row, event, save)
        kind = event.get("kind")
        if kind == "AGENT_TERMINATED":
            if state not in {"MISMATCH", "WORKSPACE_CHECK", "VOIDED"}:
                raise ValueError("DISPATCH_TERMINATION_UNEXPECTED")
            reconcile.accept_terminal(project, attempt, event)
            if state != "VOIDED":
                # Keep the terminal proof even if the process dies during inspection.
                launch["state"] = "WORKSPACE_CHECK"
                save()
                reconcile.reconcile_workspace(
                    row, reconcile.workspace_snapshot(project, row, path, rows)
                )
                save()
            return _status(row)
        if kind == "NATIVE_SPAWN":
            call = reconcile.native_call(event, spawn)
            if (
                attempt.get("native_call", call) != call
                or attempt.get("mismatch_report", {"agent_id": call["agent_id"]})["agent_id"]
                != call["agent_id"]
            ):
                raise ValueError("DISPATCH_NATIVE_CALL_CONFLICT")
            if state not in {"IN_FLIGHT", "MISMATCH"} and attempt.get("native_call") != call:
                raise ValueError("unexpected native call for this attempt")
            if any(
                other is not attempt
                and (
                    other.get("native_call", {}).get("call_id") == call["call_id"]
                    or other.get("native_call", {}).get("agent_id") == call["agent_id"]
                )
                for peer in rows
                for other in peer.get("launch", {}).get("attempts", [])
            ):
                raise ValueError("DISPATCH_NATIVE_CALL_CONFLICT")
            attempt["native_call"] = call
            if call["changed_fields"]:
                if state == "IN_FLIGHT":
                    launch["state"] = "MISMATCH"
                save()
                return _status(row)
            # Actual complete call resolves a reporting/transcription error.
            if state == "MISMATCH":
                launch["state"] = "IN_FLIGHT"
            event = {
                "kind": "SPAWN_SUCCESS",
                "attempt_id": attempt["id"],
                "agent_id": call["agent_id"],
                "transport_sha256": call["transport_sha256"],
                **call["effective"],
            }
        elif state in reconcile.PENDING | {"VOIDED"}:
            if event == attempt.get("mismatch_report"):
                return _status(row)
            raise ValueError("DISPATCH_QUARANTINED: reconcile native evidence")
        if (
            state == "IN_FLIGHT"
            and reconcile.reported_spawn(event)
            and (
                event["transport_sha256"] != digest
                or any(event[k] != spawn[k] for k in reconcile.PARAMETERS)
            )
        ):
            attempt["mismatch_report"] = event
            launch["state"] = "MISMATCH"
            save()
            return _status(row)
        if event.get("kind") == "SPAWN_SUCCESS":
            reconcile.reject_quarantined_agent(rows, event.get("agent_id"))
        if event.get("kind") in {"CAPACITY_REJECTED", "NOT_DELIVERED"}:
            return _reject(row, attempt, event, save, rows)
        return _observe(
            project,
            task_id,
            mode,
            row,
            prepared,
            spawn,
            event,
            memory_relative,
            save,
            reload_status,
        )


def _claim(
    project, task_id, mode, store, rows, row, prepared, spawn, event, memory_relative, save, path
):
    launch = row["launch"]
    state = launch["state"]
    digest = formal._canonical_digest(spawn)
    if state not in {"PREPARED", "RETRYABLE"}:
        return _status(row)
    capacity.validate_saved_route(prepared["route"])
    for peer in rows:
        if peer.get("launch", {}).get("state") in reconcile.PENDING:
            return _status(peer)
    # A different issuance for the same assignment cannot erase the
    # attempt history or authorize another writer.
    if mode == "formal":
        if phase_position(project, task_id, row["ROLE"]) != launch.get("phase_position"):
            raise ValueError("DISPATCH_STAGE_STALE: resolve the current phase")
        formal._validate_authority(
            project,
            task_id,
            row["ROLE"],
            row["IDENTITY"],
            prepared["spawn"],
            row["WORKTREE_BINDING"],
            already_issued=True,
        )
    else:
        ordinary._validate_current_requirements(project, store, memory_relative)
        ordinary._validate_issued_dispatch(project, store, row, memory_relative)
        if row["role"] == "executor" and ordinary._executor_location(
            prepared
        ) != ordinary._executor_checkout(project, store):
            raise ValueError(
                "TASK_WORKTREE_INVALID: ordinary executor requires current checkout roots"
            )
    peers = [
        r
        for r in rows
        if _stage(r) == _stage(row)
        or ("launch" not in r and mode == "formal" and _stage(r)[:-1] == _stage(row)[:-1])
    ]
    for peer in rows:
        other = peer.get("launch", {})
        if (
            peer is not row
            and row.get("ROLE", row.get("role")) == "executor"
            and peer.get("ROLE", peer.get("role")) == "executor"
            and other.get("state")
            in {"IN_FLIGHT", "OBSERVED", "REGISTERED", "REGISTRATION_BLOCKED"}
        ):
            return _status(peer)
    for peer in peers:
        if peer is row:
            continue
        other = peer.get("launch")
        if other is None:
            return _legacy_status(store, peer, mode)
        if other["state"] == "FINISHED" and other.get("handoff_required"):
            continue
        if other["state"] not in {"PREPARED", "SUPERSEDED", "VOIDED"}:
            return _status(peer)
    if sum(len(r["launch"]["attempts"]) for r in peers) >= MAX_ATTEMPTS:
        launch["state"] = "EXHAUSTED"
        save()
        return _status(row)
    if state == "RETRYABLE" or launch.get("recovery_required"):
        if not isinstance(event, dict) or set(event) != {"recovery_evidence"}:
            return _status(row)
        evidence = event["recovery_evidence"]
        if (
            not isinstance(evidence, str)
            or not evidence.strip()
            or any(
                a.get("recovery_evidence") == evidence
                for r in peers
                for a in r["launch"]["attempts"]
            )
        ):
            raise ValueError("fresh host recovery evidence required")
    elif event is not None:
        raise ValueError("initial claim takes no recovery evidence")
    voided = [
        p
        for p in peers
        if p.get("launch", {}).get("state") == "VOIDED"
        and "replacement_route_id" not in p["launch"]
    ]
    for peer in voided:
        reconcile.reconcile_workspace(peer, reconcile.workspace_snapshot(project, peer, path, rows))
        if peer["launch"]["state"] != "VOIDED":
            save()
            return _status(peer)
    if mode == "formal" and row["ROLE"] == "executor":
        from devcrew_context import _validate_task_worktree
        from devcrew_worktree import resolve

        receipt = resolve(project, task_id, read_only=True)
        _validate_task_worktree(
            project,
            task_id,
            receipt["task_worktree_root"],
            row["IDENTITY"]["BASE_SHA"],
            receipt,
        )
    attempt = {"id": uuid.uuid4().hex, "transport_sha256": digest}
    attempt["workspace_before"] = reconcile.workspace_snapshot(project, row, path, rows)
    attempt["workspace_before_sha256"] = formal._canonical_digest(
        [attempt["id"], attempt["workspace_before"]]
    )
    for peer in voided:
        reconcile.reconcile_workspace(peer, attempt["workspace_before"])
        if peer["launch"]["state"] != "VOIDED":
            save()
            return _status(peer)
        peer["launch"]["replacement_route_id"] = _route_id(row)
    if event:
        attempt.update(event)
    launch["attempts"].append(attempt)
    launch["state"] = "IN_FLIGHT"
    save()
    return {
        **_status(row),
        "next_action": "SPAWN_ONCE",
        "transport_sha256": digest,
        "spawn": spawn,
    }


def _finish(row, event, save):
    launch = row["launch"]
    state = launch["state"]
    if (
        state not in {"REGISTERED", "FINISHED"}
        or set(event)
        not in (
            {"agent_id", "attempt_id", "result"},
            {"agent_id", "attempt_id", "result", "handoff_required"},
        )
        or type(event.get("handoff_required", False)) is not bool
        or event["agent_id"] != launch["observation"]["agent_id"]
        or not event["result"]
    ):
        raise ValueError("terminal result requires the registered agent and attempt")
    result_digest = formal._canonical_digest(event["result"])
    if len(ordinary._canonical(event["result"])) > 65536:
        raise ValueError("terminal result exceeds 64 KiB; supply bounded evidence references")
    handoff = event.get("handoff_required", False)
    if state == "FINISHED" and (
        result_digest != launch["result_sha256"] or handoff != launch["handoff_required"]
    ):
        raise ValueError("DISPATCH_RESULT_CONFLICT")
    launch.update(
        state="FINISHED",
        result=event["result"],
        result_sha256=result_digest,
        handoff_required=handoff,
    )
    save()
    return _status(row)


def _reject(row, attempt, event, save, rows):
    launch = row["launch"]
    state = launch["state"]
    if attempt.get("failure") == event:
        return _status(row)
    if state != "IN_FLIGHT" or not _confirmed_failure(attempt, event):
        raise ValueError("confirmed host non-delivery evidence required")
    attempt["failure"] = event
    attempts = sum(
        len(r.get("launch", {}).get("attempts", [])) for r in rows if _stage(r) == _stage(row)
    )
    launch["state"] = "RETRYABLE" if attempts < MAX_ATTEMPTS else "EXHAUSTED"
    save()
    return _status(row)


def _observe(
    project, task_id, mode, row, prepared, spawn, event, memory_relative, save, reload_status
):
    launch = row["launch"]
    state = launch["state"]
    digest = formal._canonical_digest(spawn)
    if (
        set(event)
        != {
            "kind",
            "attempt_id",
            "agent_id",
            "transport_sha256",
            "model",
            "reasoning_effort",
            "fork_turns",
            "agent_type",
        }
        or event["kind"] != "SPAWN_SUCCESS"
        or not isinstance(event["agent_id"], str)
        or not event["agent_id"].strip()
        or event["transport_sha256"] != digest
        or any(
            event[k] != spawn[k] for k in ("model", "reasoning_effort", "fork_turns", "agent_type")
        )
    ):
        raise ValueError("DISPATCH_OBSERVATION_MISMATCH: verify observed call arguments")
    if state in {"REGISTERED", "FINISHED", "OBSERVED"} and event != launch["observation"]:
        raise ValueError("DISPATCH_OBSERVATION_CONFLICT")
    if state in {"REGISTERED", "FINISHED"}:
        return _status(row)
    if state not in {"OBSERVED", "IN_FLIGHT"}:
        raise ValueError("unexpected spawn success for this attempt")
    report = _native_report(row, prepared, spawn, event)
    if state == "IN_FLIGHT":
        launch.update(
            state="OBSERVED",
            observation=event,
            registration_sha256=formal._canonical_digest(report),
        )
        save()
    # Registration commits both the receipt and REGISTERED in the same store.
    # A crash before that write leaves OBSERVED and recover repeats only registration.
    tries = launch.get("registration_attempts", 0)
    if tries >= MAX_ATTEMPTS:
        launch.update(state="REGISTRATION_BLOCKED", error="registration retry budget exhausted")
        save()
        return _status(row)
    launch["registration_attempts"] = tries + 1
    save()
    try:
        if mode == "formal":
            if phase_position(project, task_id, row["ROLE"]) != launch.get("phase_position"):
                raise ValueError(
                    "DISPATCH_STAGE_STALE: observed launch belongs to a prior phase position"
                )
            formal.record_spawn(project, report)
        else:
            ordinary.record_spawn(project, task_id, report, memory_relative)
    except ValueError as exc:
        launch.update(state="REGISTRATION_BLOCKED", error=str(exc))
        save()
        return _status(row)
    return reload_status()
