#!/usr/bin/env python3
"""Exercise DraftBox persistence across a real managed-process restart.

``--run-both`` runs the same save/restart/reopen flow against a deliberately
broken restoration path and a corrected one, recording the readback with the
DevCrew QA API runner. All data and QA state live in a temporary project.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler

from loopback_http import ThreadingLoopbackHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "devcrew.py"
INSTANCE_ID = uuid.uuid4().hex


class Store:
    def __init__(self, path: pathlib.Path):
        self.path = path
        self.lock = threading.Lock()

    def all(self) -> dict[str, dict[str, str]]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def save(self, draft: dict[str, str]) -> None:
        with self.lock:
            drafts = self.all()
            drafts[draft["id"]] = draft
            self.path.write_text(json.dumps(drafts), encoding="utf-8")

    def get(self, identifier: str) -> dict[str, str] | None:
        with self.lock:
            return self.all().get(identifier)


class DraftBoxHandler(BaseHTTPRequestHandler):
    store: Store
    broken_restore = False

    def _send(self, status: int, value: dict[str, str]) -> None:
        body = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ready", "instance_id": INSTANCE_ID})
            return
        if self.path.startswith("/drafts/"):
            identifier = self.path.removeprefix("/drafts/")
            draft = self.store.get(identifier)
            if draft is None:
                self._send(404, {"error": "draft not found"})
            else:
                if self.broken_restore:
                    draft = {"id": draft["id"], "text": ""}
                self._send(200, draft)
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/drafts":
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        draft = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(draft, dict) or not all(k in draft for k in ("id", "text")):
            self._send(400, {"error": "id and text required"})
            return
        self.store.save({"id": draft["id"], "text": draft["text"]})
        self._send(201, {"id": draft["id"], "saved": "true"})

    def log_message(self, *_args):
        pass


def serve(args: argparse.Namespace) -> None:
    DraftBoxHandler.store = Store(pathlib.Path(args.store))
    DraftBoxHandler.broken_restore = args.broken
    server = ThreadingLoopbackHTTPServer(("127.0.0.1", args.port), DraftBoxHandler)
    server.serve_forever()


def command(*args: str) -> dict | str:
    result = subprocess.run(
        [sys.executable, "-B", str(CLI), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        if args[:2] == ("qa", "environment-start"):
            for output in (result.stdout, result.stderr):
                try:
                    failed_start = json.loads(output)
                except json.JSONDecodeError:
                    continue
                run_id = failed_start.get("run_id") if isinstance(failed_start, dict) else None
                if run_id:
                    subprocess.run(
                        [
                            sys.executable,
                            "-B",
                            str(CLI),
                            "qa",
                            "environment-stop",
                            "--project",
                            args[args.index("--project") + 1],
                            "--run-id",
                            run_id,
                        ],
                        cwd=ROOT,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    break
        raise RuntimeError(
            f"command failed ({result.returncode}): {result.stderr}\n{result.stdout}"
        )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return result.stdout


def post_draft(base_url: str, draft_id: str, text: str) -> dict:
    request = urllib.request.Request(
        f"{base_url}/drafts",
        data=json.dumps({"id": draft_id, "text": text}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=3) as response:
        return {"status": response.status, **json.loads(response.read())}


def get_health(base_url: str) -> dict[str, str]:
    with urllib.request.urlopen(f"{base_url}/health", timeout=3) as response:
        return json.loads(response.read())


def saved_process_identity(project: pathlib.Path, run_id: str) -> dict:
    state = project / ".codex" / "checks" / "qa-environments" / "runs" / run_id / "state.json"
    saved = json.loads(state.read_text(encoding="utf-8"))
    service = next(item for item in saved["services"] if item["id"] == "draftbox")
    return {"pid": service["pid"], "identity": service["identity"]}


def run_attempt(project: pathlib.Path, attempt: str, broken: bool) -> dict:
    import socket

    def free_port() -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    token = uuid.uuid4().hex
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    store = project / f"{attempt}-store.json"
    expected = f"DraftBox {attempt}: persistent text / {token}"
    draft_id = f"draft-{attempt}-{token}"
    profile = project / f"{attempt}-environment.json"
    scenario = project / f"{attempt}-readback.json"

    def write_profile(current_port: int) -> None:
        current_base_url = f"http://127.0.0.1:{current_port}"
        service_command = [
            sys.executable,
            str(pathlib.Path(__file__).resolve()),
            "--serve",
            "--port",
            str(current_port),
            "--store",
            str(store),
        ] + (["--broken"] if broken else [])
        profile.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": f"draftbox-{attempt}-{current_port}",
                    "resources": [f"draftbox-{current_port}"],
                    "environment": [],
                    "prepare": [],
                    "services": [
                        {
                            "id": "draftbox",
                            "command": service_command,
                            "depends_on": [],
                            "readiness": {
                                "url": f"{current_base_url}/health",
                                "status": 200,
                                "timeout_seconds": 10,
                            },
                        }
                    ],
                }
            )
        )

    command("init", "--project", str(project))
    active_env = None
    try:
        write_profile(port)
        started = command(
            "qa", "environment-start", "--project", str(project), "--profile", str(profile)
        )
        first_env = started["run_id"]
        active_env = first_env
        first_status = command(
            "qa", "environment-status", "--project", str(project), "--run-id", first_env
        )
        first_instance = get_health(base_url)
        first_identity = saved_process_identity(project, first_env)
        save = post_draft(base_url, draft_id, expected)
        stored_before = store.exists() and draft_id in json.loads(store.read_text(encoding="utf-8"))
        stopped = command(
            "qa", "environment-stop", "--project", str(project), "--run-id", first_env
        )
        if stopped.get("cleanup") != "COMPLETE":
            raise RuntimeError(f"application stop was not confirmed: {stopped}")
        active_env = None

        # A different port prevents TIME_WAIT from masking the fresh process;
        # the persistent store path and object ID remain unchanged.
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        write_profile(port)
        restarted = command(
            "qa", "environment-start", "--project", str(project), "--profile", str(profile)
        )
        restart_env = restarted["run_id"]
        active_env = restart_env
        restart_status = command(
            "qa", "environment-status", "--project", str(project), "--run-id", restart_env
        )
        restart_instance = get_health(base_url)
        restart_identity = saved_process_identity(project, restart_env)
        scenario.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "profile": {"base_url": base_url, "timeout_seconds": 3},
                    "scenarios": [
                        {
                            "id": "reopen-same-draft",
                            "path": f"/drafts/{draft_id}",
                            "expected_status": 200,
                            "expect_json": {"id": draft_id, "text": expected},
                        },
                        {
                            "id": "missing-draft-negative-control",
                            "path": f"/drafts/{draft_id}-missing",
                            "expected_status": 404,
                            "expect_json": {"error": "draft not found"},
                        },
                    ],
                }
            )
        )
        qa = command("qa", "run-api", "--project", str(project), "--scenario", str(scenario))
        report = command("qa", "report", "--project", str(project), "--run-id", qa["run_id"])
        cleanup = command(
            "qa", "environment-stop", "--project", str(project), "--run-id", restart_env
        )
        active_env = None
    finally:
        if active_env is not None:
            command("qa", "environment-stop", "--project", str(project), "--run-id", active_env)

    expected_status = "FAIL" if broken else "PASS"
    if qa["status"] != expected_status:
        raise AssertionError(
            f"{attempt} readback should be {expected_status}, got {qa['status']}: {qa}"
        )
    if not stored_before or save.get("status") != 201 or stopped.get("cleanup") != "COMPLETE":
        raise AssertionError(f"{attempt} save/restart evidence is incomplete")
    if cleanup.get("cleanup") != "COMPLETE":
        raise AssertionError(f"{attempt} environment cleanup failed: {cleanup}")
    if (
        first_status.get("status") != "READY"
        or not first_status.get("services", [{}])[0].get("owned_process_alive")
        or restart_status.get("status") != "READY"
        or not restart_status.get("services", [{}])[0].get("owned_process_alive")
        or first_env == restart_env
        or first_identity["identity"] == restart_identity["identity"]
        or first_instance["instance_id"] == restart_instance["instance_id"]
    ):
        raise AssertionError("restart did not create a distinct observed app process")
    observations = report["evidence"]["observations"]
    reopened = next(item for item in observations if item["scenario_id"] == "reopen-same-draft")
    if reopened["status_code"] != 200 or not next(
        check["matched"] for check in reopened["field_checks"] if check["field"] == "id"
    ):
        raise AssertionError(f"reopen did not return the same saved object ID: {reopened}")
    text_match = next(
        check["matched"] for check in reopened["field_checks"] if check["field"] == "text"
    )
    if text_match != (not broken):
        raise AssertionError(f"unexpected complete-text comparison: {reopened}")
    return {
        "attempt": attempt,
        "expected_text": expected,
        "draft_id": draft_id,
        "save_observation": save,
        "stored_before_restart": stored_before,
        "first_environment_run_id": first_env,
        "first_environment_status": first_status,
        "first_process_identity": first_identity,
        "first_http_instance": first_instance,
        "first_environment_stop": stopped,
        "restart_environment_run_id": restart_env,
        "restart_environment_status": restart_status,
        "restart_process_identity": restart_identity,
        "restart_http_instance": restart_instance,
        "qa_run_id": qa["run_id"],
        "qa_status": qa["status"],
        "qa_expected_status": expected_status,
        "qa_report": report,
        "cleanup": cleanup,
    }


def run_both() -> None:
    project = pathlib.Path(tempfile.mkdtemp(prefix="devcrew-draftbox-")) / "project"
    project.mkdir()
    print(f"QA_PROJECT={project.resolve()}", flush=True)
    results = [
        run_attempt(project, "broken", True),
        run_attempt(project, "fixed", False),
    ]
    print(
        json.dumps(
            {"qa_project": str(project.resolve()), "results": results},
            indent=2,
            ensure_ascii=False,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int)
    parser.add_argument("--store")
    parser.add_argument("--broken", action="store_true")
    parser.add_argument("--run-both", action="store_true")
    args = parser.parse_args()
    if args.serve:
        serve(args)
    elif args.run_both:
        run_both()
    else:
        parser.error("choose --serve or --run-both")


if __name__ == "__main__":
    main()
