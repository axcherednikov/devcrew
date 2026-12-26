"""Reconcile a host-observed bad delivery without granting the child a receipt."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import subprocess

import devcrew_fs as fs
from devcrew_dispatch import _canonical_digest

PENDING = {"MISMATCH", "WORKSPACE_CHECK"}
PARAMETERS = ("model", "reasoning_effort", "agent_type", "fork_turns")


def _reference(value):
    return isinstance(value, str) and 0 < len(value) <= 1024 and bool(value.strip())


def reported_spawn(event):
    return (
        set(event) == {"kind", "agent_id", "attempt_id", "transport_sha256", *PARAMETERS}
        and event["kind"] == "SPAWN_SUCCESS"
        and _reference(event["agent_id"])
        and isinstance(event["transport_sha256"], str)
        and re.fullmatch(r"[a-f0-9]{64}", event["transport_sha256"]) is not None
        and all(_reference(event[k]) for k in PARAMETERS)
    )


def native_call(event, expected):
    """Digest actual host arguments, including unknown, missing and changed fields."""
    required = {"kind", "attempt_id", "agent_id", "call_id", "arguments"}
    if (
        set(event) not in (required, required | {"effective"})
        or not _reference(event["call_id"])
        or not _reference(event["agent_id"])
        or not isinstance(event["arguments"], dict)
    ):
        raise ValueError("DISPATCH_NATIVE_CALL_REQUIRED")
    args = event["arguments"]
    changed = sorted(
        key
        for key in args.keys() | expected.keys()
        if key not in args or key not in expected or args[key] != expected[key]
    )
    call = {
        "agent_id": event["agent_id"],
        "call_id": event["call_id"],
        "transport_sha256": _canonical_digest(args),
        "changed_fields": changed,
    }
    if "effective" in event:
        effective = event["effective"]
        if (
            not isinstance(effective, dict)
            or set(effective) != set(PARAMETERS)
            or not all(_reference(effective[key]) for key in PARAMETERS)
        ):
            raise ValueError("DISPATCH_NATIVE_EFFECTIVE_INVALID")
        changed.extend("effective." + key for key in PARAMETERS if effective[key] != expected[key])
        call["effective"] = effective
    elif not changed:
        raise ValueError("DISPATCH_NATIVE_EFFECTIVE_REQUIRED")
    return call


def _roots(project, row):
    roots = {project}
    if "WORKTREE_BINDING" in row:
        roots.add(pathlib.Path(row["WORKTREE_BINDING"]["task_worktree_root"]))
    return sorted(roots)


def _verified_exports(project, rows):
    from devcrew import _state_paths

    checks = project / _state_paths(project)["checks"]
    exports = {}
    for row in rows:
        for attempt in row.get("launch", {}).get("attempts", []):
            terminal = attempt.get("terminal", {})
            for ref, digest in (
                ("status_record", "status_record_sha256"),
                ("preclaim_ref", "preclaim_record_sha256"),
            ):
                if ref in terminal and digest in attempt:
                    exports[checks / terminal[ref]] = attempt[digest]
    return exports


def workspace_snapshot(project, row, journal, rows):
    """Fingerprint Git workspaces including preexisting dirty files and staged-only changes."""
    from devcrew import ContractError, _entries_fingerprint, _git_root, _tree_entries

    snapshot = {}
    try:
        exports = _verified_exports(project, rows)
        for root in _roots(project, row):
            if _git_root(root) != root:
                raise ValueError("checkout root is unavailable")

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", str(root), *args], stderr=subprocess.DEVNULL
                )

            def identity():
                return (
                    git("rev-parse", "HEAD").decode().strip(),
                    git("rev-parse", "--symbolic-full-name", "HEAD").decode().strip(),
                    hashlib.sha256(git("ls-files", "--stage", "-z")).hexdigest(),
                )

            before = identity()
            entries = _tree_entries(root, checks_relative="")
            # Exempt only the journal and exact verified host exports. Files already
            # under version control, nearby files and altered exports remain visible.
            exempt = {
                name
                for name, kind, value in entries
                if root / name == journal
                or (kind == "file" and exports.get(root / name) == value.partition(":")[2])
            }
            if exempt:
                tracked = git("--literal-pathspecs", "ls-files", "-z", "--", *sorted(exempt))
                exempt.difference_update(os.fsdecode(tracked).split("\0"))
                entries = [e for e in entries if e[0] not in exempt]
            if before != identity() or any(kind == "other" for _, kind, _ in entries):
                raise ValueError("unstable or unsupported checkout")
            snapshot[str(root)] = {
                "head": before[0],
                "branch": before[1],
                "index_sha256": before[2],
                "files_sha256": _entries_fingerprint(entries, True)["digest"],
            }
    except (ContractError, subprocess.SubprocessError, OSError, ValueError) as exc:
        # An unavailable baseline blocks automated replacement. Ordinary valid
        # launches still use all their original registration and acceptance gates.
        return {"error": str(exc)}
    return snapshot


def _host_record(project, name):
    """Read only a bounded host export under its configured checks directory."""
    from devcrew import _state_paths
    from devcrew_phase import _read_regular_bytes

    if not _reference(name):
        raise ValueError("DISPATCH_HOST_EVIDENCE_INVALID")
    relative = pathlib.PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or relative.as_posix() != name:
        raise ValueError("DISPATCH_HOST_EVIDENCE_INVALID")
    if not relative.parts:
        raise ValueError("DISPATCH_HOST_EVIDENCE_INVALID")
    parts = (pathlib.PurePosixPath(_state_paths(project)["checks"]) / relative).parts
    if fs.unsafe_parts(parts):
        raise ValueError("DISPATCH_HOST_EVIDENCE_INVALID")
    if os.name == "nt":
        path = project
        for part in parts:
            path = path / part
            if fs.is_link(path):
                raise ValueError("DISPATCH_HOST_EVIDENCE_INVALID")
        raw, _ = _read_regular_bytes(path, 64 * 1024, "DISPATCH_HOST_EVIDENCE_INVALID")
        return json.loads(raw), hashlib.sha256(raw).hexdigest()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        directory = os.open(project, flags)
        try:
            for part in parts[:-1]:
                child = os.open(part, flags, dir_fd=directory)
                os.close(directory)
                directory = child
            raw, _ = _read_regular_bytes(
                pathlib.Path(parts[-1]),
                64 * 1024,
                "DISPATCH_HOST_EVIDENCE_INVALID",
                dir_fd=directory,
            )
        finally:
            os.close(directory)
    except OSError as exc:
        raise ValueError("DISPATCH_HOST_EVIDENCE_INVALID") from exc
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def accept_terminal(project, attempt, event):
    call = attempt.get("native_call")
    fields = {
        "kind",
        "attempt_id",
        "agent_id",
        "call_id",
        "terminal_ref",
        "status_record",
        "status",
        "source",
    }
    if (
        not call
        or not call["changed_fields"]
        or set(event) not in (fields, fields | {"preclaim_snapshot", "preclaim_ref"})
        or event["call_id"] != call["call_id"]
        or event["agent_id"] != call["agent_id"]
        or event["source"] not in ("list_agents", "wait_agent")
        or event["status"] not in ("completed", "failed", "cancelled", "stopped")
        or not _reference(event["terminal_ref"])
        or event["terminal_ref"] == event["call_id"]
    ):
        raise ValueError("DISPATCH_TERMINATION_UNCONFIRMED")
    if "preclaim_snapshot" in event:
        # An old claim has no local baseline. The trusted coordinator may import
        # a separately retained pre-spawn observation, never one taken after delivery.
        if (
            "workspace_before" in attempt
            or not _reference(event["preclaim_ref"])
            or event["preclaim_ref"] in (event["call_id"], event["terminal_ref"])
        ):
            raise ValueError("DISPATCH_PRECLAIM_EVIDENCE_INVALID")
        before = event["preclaim_snapshot"]
        if (
            not isinstance(before, dict)
            or not before
            or any(
                not isinstance(root, str)
                or not pathlib.Path(root).is_absolute()
                or not isinstance(check, dict)
                or set(check) != {"head", "branch", "index_sha256", "files_sha256"}
                or not _reference(check["branch"])
                or not isinstance(check["head"], str)
                or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", check["head"])
                or any(
                    not isinstance(check[k], str) or not re.fullmatch(r"[a-f0-9]{64}", check[k])
                    for k in ("index_sha256", "files_sha256")
                )
                for root, check in before.items()
            )
        ):
            raise ValueError("DISPATCH_PRECLAIM_EVIDENCE_INVALID")
    previous = attempt.get("terminal")
    if (
        previous
        and previous != event
        and not (
            "preclaim_ref" not in previous
            and "preclaim_ref" in event
            and previous == {k: event[k] for k in fields}
        )
    ):
        raise ValueError("DISPATCH_TERMINATION_CONFLICT")
    if not previous:
        status, digest = _host_record(project, event["status_record"])
        if not isinstance(status, dict) or (
            status.get("tool") != event["source"]
            or status.get("tool_use_id") != event["terminal_ref"]
            or not isinstance(status.get("statuses"), dict)
            or status["statuses"].get(event["agent_id"]) != event["status"]
        ):
            raise ValueError("DISPATCH_TERMINATION_UNCONFIRMED")
        attempt["status_record_sha256"] = digest
    if "preclaim_ref" in event and (not previous or "preclaim_ref" not in previous):
        saved, digest = _host_record(project, event["preclaim_ref"])
        if saved != {"attempt_id": attempt["id"], "workspace": event["preclaim_snapshot"]}:
            raise ValueError("DISPATCH_PRECLAIM_EVIDENCE_INVALID")
        attempt["preclaim_record_sha256"] = digest
    if previous and attempt.get("terminal_sha256") != _canonical_digest([call, previous]):
        raise ValueError("DISPATCH_TERMINATION_EVIDENCE_INCONSISTENT")
    attempt["terminal"] = event
    attempt["terminal_sha256"] = _canonical_digest([call, event])


def check_workspace(attempt, current):
    terminal = attempt["terminal"]
    if attempt.get("terminal_sha256") != _canonical_digest([attempt["native_call"], terminal]):
        raise ValueError("DISPATCH_TERMINATION_EVIDENCE_INCONSISTENT")
    before = attempt.get("workspace_before", terminal.get("preclaim_snapshot"))
    if ("workspace_before" in attempt or "workspace_before_sha256" in attempt) and (
        attempt.get("workspace_before_sha256") != _canonical_digest([attempt["id"], before])
    ):
        raise ValueError("DISPATCH_PRECLAIM_EVIDENCE_INCONSISTENT")
    if not before or "error" in before:
        return "DISPATCH_PRECLAIM_BASELINE_UNAVAILABLE"
    if "error" in current:
        return "DISPATCH_WORKSPACE_UNVERIFIED"
    if current != before:
        return "DISPATCH_WORKSPACE_CONFLICT"
    return None


def reject_quarantined_agent(rows, agent_id):
    for row in rows:
        for attempt in row.get("launch", {}).get("attempts", []):
            call = attempt.get("native_call", {})
            suspect = attempt.get("mismatch_report", {})
            if (call.get("changed_fields") and call["agent_id"] == agent_id) or (
                not call and suspect and suspect["agent_id"] == agent_id
            ):
                raise ValueError("DISPATCH_INVALID_AGENT: result from a mismatched delivery")


def _void_digest(row):
    launch = row["launch"]
    attempt = launch["attempts"][-1]
    return _canonical_digest(
        {
            "route": row.get("ROUTE_ID") or row["route_id"],
            "contract": launch["contract_sha256"],
            "attempt": {
                key: attempt[key] for key in ("id", "transport_sha256", "native_call", "terminal")
            },
            "status_record_sha256": attempt["status_record_sha256"],
            "preclaim_record_sha256": attempt.get("preclaim_record_sha256"),
            "initial_report": attempt.get("mismatch_report"),
            "baseline": attempt.get(
                "workspace_before", attempt["terminal"].get("preclaim_snapshot")
            ),
        }
    )


def verified_void(row):
    launch = row.get("launch", {})
    if launch.get("state") != "VOIDED":
        return False
    if row.get("consumed") is not False or not launch.get("attempts"):
        raise ValueError("DISPATCH_VOID_EVIDENCE_INCONSISTENT")
    try:
        attempt = launch["attempts"][-1]
        valid = (
            launch["void_sha256"] == _void_digest(row)
            and attempt["native_call"]["changed_fields"]
            and attempt["terminal"]["agent_id"] == attempt["native_call"]["agent_id"]
            and attempt["terminal"]["call_id"] == attempt["native_call"]["call_id"]
            and attempt["terminal"]["attempt_id"] == attempt["id"]
            and not check_workspace(attempt, attempt["workspace_check"])
        )
    except (KeyError, TypeError, IndexError):
        valid = False
    if not valid:
        raise ValueError("DISPATCH_VOID_EVIDENCE_INCONSISTENT")
    return True


def reconcile_workspace(row, current):
    launch = row["launch"]
    attempt = launch["attempts"][-1]
    verified_void(row)
    error = check_workspace(attempt, current)
    attempt["workspace_check"] = current
    if error:
        attempt.setdefault("first_workspace_conflict", current)
        launch.update(state="WORKSPACE_CHECK", error=error)
    else:
        launch.pop("error", None)
        launch.update(state="VOIDED", void_sha256=_void_digest(row))
