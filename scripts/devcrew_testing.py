"""Admission, coverage and current-state identity for local verification."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import select
import subprocess
import sys

import devcrew_fs as fs
from devcrew_local_runner import inventory
from devcrew_project_checks import input_identity, project_command

RUNNER = pathlib.Path(__file__).with_name("devcrew_local_runner.py").resolve()
DEFAULT_WORKERS = 2


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def _paths(paths):
    if not isinstance(paths, list) or any(
        not _text(p)
        or p == "."
        or "\\" in p
        or pathlib.PurePosixPath(p).is_absolute()
        or fs.unsafe_parts(pathlib.PurePosixPath(p).parts)
        or ".." in pathlib.PurePosixPath(p).parts
        or pathlib.PurePosixPath(p).as_posix() != p
        for p in paths
    ):
        raise ValueError("CHECK_COVERAGE_REQUIRED: use repository-relative paths")
    return set(paths)


def _file(root, name):
    _paths([name])
    path = root / name
    if fs.is_link(path) or not path.is_file() or path.resolve() != path:
        raise ValueError(f"CHECK_INPUT_UNAVAILABLE: need a regular file: {name}")
    return path


def _execution(item):
    spec = item.get("execution")
    if "execution" not in item:
        return
    if (
        not isinstance(spec, dict)
        or set(spec)
        - {"scope", "control", "basis", "config", "selector", "limit_flag", "limit_env", "tools"}
        or spec.get("scope") not in ("TARGETED", "FULL", "UNKNOWN")
        or spec.get("control") not in ("CONFIGURED", "UNKNOWN")
        or not _text(spec.get("basis"))
    ):
        raise ValueError("invalid project execution contract")
    files = _paths(spec.get("config", []))
    tools = spec.get("tools", [])
    if not isinstance(tools, list) or not all(_text(name) for name in tools):
        raise ValueError("invalid command tool list")
    if spec["scope"] == "TARGETED":
        selector = spec.get("selector")
        if not _text(selector) or selector not in item["argv"][1:]:
            raise ValueError("targeted project check requires a concrete selector")
    if spec["control"] == "CONFIGURED" and not files:
        raise ValueError("CONFIGURED requires the command definition files")
    if spec["control"] == "UNKNOWN" and ("limit_flag" in spec or "limit_env" in spec):
        raise ValueError("unverified worker parameters cannot be declared as configured")


def coverage(plan, *, owned=(), mandatory=None):
    """The host checks completeness against declared scope. Reviewers verify its truth."""
    if (
        not isinstance(plan, dict)
        or set(plan) != {"impact", "dependencies", "rationale", "inputs", "checks"}
        or not _text(plan["rationale"])
    ):
        raise ValueError("CHECK_COVERAGE_REQUIRED: impact, dependencies, rationale, inputs, checks")
    impact = _paths(plan["impact"])
    deps = _paths(plan["dependencies"])
    _paths(plan["inputs"])
    checks = plan["checks"]
    if not impact or not set(owned) <= impact or not isinstance(checks, list) or not checks:
        raise ValueError("CHECK_COVERAGE_REQUIRED: missing owned impact or checks")
    covered = set()
    required = []
    commands = set()
    for item in checks:
        if (
            not isinstance(item, dict)
            or set(item) - {"argv", "paths", "expected", "kind", "execution", "inputs_complete"}
            or not {"argv", "paths", "expected", "kind"} <= set(item)
            or type(item.get("inputs_complete", False)) is not bool
            or (
                not _text(item["expected"])
                or item["kind"] not in ("required", "additional")
                or not isinstance(item["argv"], list)
                or not item["argv"]
                or not all(_text(v) for v in item["argv"])
            )
        ):
            raise ValueError("CHECK_COVERAGE_REQUIRED: invalid check")
        _execution(item)
        argv = item["argv"]
        if "run-check" in argv and any(arg.endswith("devcrew.py") for arg in argv):
            raise ValueError("CHECK_COVERAGE_REQUIRED: freeze only the nested leaf command")
        paths = _paths(item["paths"])
        key = tuple(item["argv"])
        if not paths or not paths <= impact | deps or key in commands:
            raise ValueError("CHECK_COVERAGE_REQUIRED: uncovered path or duplicate command")
        commands.add(key)
        covered.update(paths)
        if item["kind"] == "required":
            required.append(item["argv"])
    if (
        not required
        or covered != impact | deps
        or (mandatory is not None and mandatory != required)
    ):
        raise ValueError("CHECK_COVERAGE_REQUIRED: unmapped dependencies or mandatory commands")
    return plan


def selected(plan, changed=None, failed=()):
    """A missing or unclassified repair delta conservatively selects the whole targeted plan."""
    checks = coverage(plan)["checks"]

    def hit(paths, name):
        return any(name == path or name.startswith(path + "/") for path in paths)

    known = plan["impact"] + plan["dependencies"]
    if not changed or any(not hit(known, name) for name in changed):
        return checks
    return [
        item
        for item in checks
        if item["kind"] == "required"
        or item["argv"] in failed
        or any(hit(item["paths"], name) for name in changed)
    ]


def require_evidence(plan, records, changed, project, root, task_id):
    commands = [r["command"] for r in records if r.get("local_check", {}).get("coverage") == plan]
    missing = [
        item["paths"]
        for item in repair_requirements(plan, changed, project, root, task_id)
        if item["argv"] not in commands
    ]
    if missing:
        raise ValueError(
            f"CHECK_COVERAGE_MISSING: missing targeted or dependency evidence for {missing}"
        )


def _methods(root, names):
    """Prove a strict subset without importing a test factory or running discovery."""
    methods = set()
    for module in {name.rsplit(".", 2)[0] for name in names}:
        source = _file(root, module.replace(".", "/") + ".py")
        methods.update(inventory(source, module))
    if not set(names) <= methods:
        raise ValueError("UNVERIFIED_COMMAND: expected literal TestCase methods")
    return methods


def _discovery_files(root, directory):
    if directory != ".":
        _paths([directory])
    start = root / directory
    if not start.is_dir() or start.resolve() != start:
        raise ValueError("UNVERIFIED_COMMAND: invalid discovery root")
    files = set()
    for path in start.rglob("test*.py"):
        if not path.stem.isidentifier():
            raise ValueError("UNVERIFIED_COMMAND: ambiguous discovery filename")
        for parent in path.relative_to(start).parents:
            if parent != pathlib.Path(".") and not (start / parent / "__init__.py").is_file():
                raise ValueError(
                    "UNVERIFIED_COMMAND: non-package test directory, specify discover -s DIR"
                )
            init = start / parent / "__init__.py"
            if init.is_file():
                files.add(init.relative_to(root).as_posix())
        files.add(path.relative_to(root).as_posix())
    if not files:
        raise ValueError("UNVERIFIED_COMMAND: no discoverable test modules")
    for file in files:
        module = ".".join((root / file).relative_to(start).with_suffix("").parts)
        inventory(_file(root, file), module)
    return sorted(files)


def known_inputs(root, command):
    if command[0] == "syntax":
        return command[1:]
    names = command[4:]
    if names[0] == "discover":
        return _discovery_files(root, names[-1] if len(names) > 1 else ".")
    result = []
    for name in names:
        path = pathlib.Path(*name.split(".")[:-2]).with_suffix(".py")
        result.append(path.as_posix())
        for parent in path.parents:
            init = parent / "__init__.py"
            if (root / init).is_file():
                result.append(init.as_posix())
    return result


def adapter(command, root, workers):
    """No executable-name guesses, shell expansion, project launchers or inherited config."""
    if type(workers) is not int or workers < 1:
        raise ValueError("invalid local worker budget")
    prefix = [sys.executable, "-I", "-S", "-B", str(RUNNER)]
    if command[0] == "syntax" and len(command) > 1:
        for name in command[1:]:
            if _file(root, name).suffix not in (".py", ".json"):
                raise ValueError("UNVERIFIED_COMMAND: syntax supports Python and JSON")
        return "syntax", [*prefix, *command], 1
    if command[0] in ("python3", sys.executable) and command[1:4] == ["-B", "-m", "unittest"]:
        names = command[4:]
        if names == ["discover"] or (len(names) == 3 and names[:2] == ["discover", "-s"]):
            return "full", [*prefix, "unit", "discover", names[2] if len(names) == 3 else "."], 1
        if (
            names
            and len(set(names)) == len(names)
            and all(re.fullmatch(r"(?:[a-zA-Z_]\w*\.){2,}test\w*", name) for name in names)
        ):
            scope = "targeted" if _methods(root, names) - set(names) else "full"
            if len(names) == 1:
                return scope, [*prefix, "unit", *names], 1
            count = min(len(names), workers)
            return scope, [*prefix, "batch", str(count), *names], count
    return None


def snapshot(root, plan, executable, command=None):
    names = set(plan["inputs"])
    if command is not None:
        names.update(known_inputs(root, command))
    paths = {name: file_digest(_file(root, name)) for name in names}
    return digest(
        {
            "inputs": paths,
            "adapter": file_digest(RUNNER),
            "executable": file_digest(pathlib.Path(executable).resolve()),
            "runtime": sys.version,
        }
    )


def _project_scope(root, command, declared):
    """A project launch cannot downgrade a scope the built-in inventory recognizes."""
    if declared != "targeted":
        return declared
    for i, arg in enumerate(command):
        if arg == "-munittest":
            names = command[i + 1 :]
        elif arg == "-m" and command[i + 1 : i + 2] == ["unittest"]:
            names = command[i + 2 :]
        else:
            continue
        if not names or "discover" in names:
            return "full"
        if not all(re.fullmatch(r"(?:[a-zA-Z_]\w*\.){2,}test\w*", x) for x in names):
            return "unknown"
        try:
            return "targeted" if _methods(root, names) - set(names) else "full"
        except (OSError, ValueError):
            return "unknown"
    return declared


def _generic(root, command, item, plan, workers):
    spec = item.get("execution") or {"scope": "UNKNOWN", "control": "UNKNOWN"}
    result = project_command(root, command, spec, workers, plan["inputs"] if plan else [])
    result["scope"] = _project_scope(root, command, result["scope"])
    return result


def contract(root, command, plan, workers):
    if type(workers) is not int or workers < 1:
        raise ValueError("invalid local worker budget")
    if plan is not None:
        checks = coverage(plan)["checks"]
        item = next((c for c in checks if c["argv"] == command), None)
        if item is None:
            raise ValueError("CHECK_COVERAGE_REQUIRED: command not in coverage")
    else:
        item = {}
    builtin = None if item.get("execution") else adapter(command, root, workers)
    if builtin is None:
        local = _generic(root, command, item, plan, workers)
    else:
        scope, effective, count = builtin
        if plan is None:
            raise ValueError("CHECK_COVERAGE_REQUIRED: missing coverage")
        local = {
            "scope": scope,
            "effective": effective,
            "budget": workers,
            "workers": count,
            "control": "ENFORCED",
            "backend": "builtin",
            "inputs_sha256": snapshot(root, plan, effective[0], command),
        }
    local["coverage"] = plan
    if (
        item.get("inputs_complete")
        and local["scope"] in ("targeted", "syntax")
        and local["control"] != "UNKNOWN"
    ):
        try:
            local["impact_sha256"] = digest(input_identity(root, item["paths"]))
        except (OSError, ValueError, RuntimeError):
            # A missing or ambiguous scope precludes cross-tree reuse.
            pass
    return local


def unwrap(command, root, project, task_id):
    """Flatten transparent sequential composition. Never grant a reentrant lease."""
    if command[0] not in ("python3", sys.executable):
        return command
    args = command[1:]
    if args[:1] == ["-B"]:
        args = args[1:]
    cli = RUNNER.with_name("devcrew.py")
    if len(args) < 2 or (root / args[0]).resolve() != cli or args[1] != "run-check":
        return command
    flags = args[2:]
    if "--" not in flags:
        raise ValueError("invalid nested check")
    end = flags.index("--")
    options = dict(zip(flags[:end:2], flags[1:end:2]))
    if (
        end != len(options) * 2
        or set(options) - {"--project", "--execution-root", "--name", "--task-id"}
        or not options.get("--name")
        or not options.get("--project")
        or (root / options["--project"]).resolve() != project
        or (root / options.get("--execution-root", options["--project"])).resolve() != root
        or options.get("--task-id") != task_id
        or not flags[end + 1 :]
    ):
        raise ValueError("invalid nested check identity or options")
    return flags[end + 1 :]


def start(directory, effective, kwargs):
    """Wait for atomic process-group registration before reporting check_started."""
    read, write = os.pipe()
    process = None
    try:
        # The new session leader owns the lease fd from birth. Publish its pgid
        # before exec even if the outer caller dies before check_started.
        bootstrap = (
            "import os,sys,pathlib,tempfile; "
            "d=pathlib.Path(sys.argv[1]); fd=int(sys.argv[2]); "
            "os.set_inheritable(fd,False); "
            "f=tempfile.NamedTemporaryFile(dir=d,delete=False); "
            "f.write(str(os.getpgrp()).encode()); f.close(); "
            "os.replace(f.name,d/'group'); os.write(fd,b'1'); "
            "os.execvp(sys.argv[3],sys.argv[3:])"
        )
        kwargs["pass_fds"] += (write,)
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                bootstrap,
                str(directory),
                str(write),
                *effective,
            ],
            **kwargs,
        )
        os.close(write)
        write = None
        if not select.select([read], [], [], 5)[0] or os.read(read, 1) != b"1":
            raise OSError("check process group registration failed")
        if not os.access(effective[0], os.X_OK):
            raise FileNotFoundError(effective[0])
        return process
    except BaseException:
        if process is not None:
            from devcrew import _terminate_process

            _terminate_process(process)
        raise
    finally:
        os.close(read)
        if write is not None:
            os.close(write)


def completed_units(log, command):
    names = command[4:]
    expected = {"discover"} if names[0] == "discover" else set(names)
    seen = set()
    with log.open("rb") as stream:
        for line in stream:
            if line.startswith(b"DEVCREW_UNIT_COMPLETED "):
                seen.add(line.strip().split(b" ", 1)[-1].decode("utf-8", errors="replace"))
    return seen == expected


def validate_current(data, root):
    local = data.get("local_check")
    if not isinstance(local, dict):
        raise ValueError("LOCAL_EVIDENCE_REQUIRED: no launch contract")
    plan = local.get("coverage")
    if local.get("backend") == "project" or local.get("scope") in ("syntax", "full", "targeted"):
        if local != contract(root, data["command"], plan, local["budget"]):
            raise ValueError("STALE_LOCAL_EVIDENCE: admission or inputs changed")
    elif local.get("inputs_sha256") != snapshot(root, plan, local["effective"][0]):
        raise ValueError("STALE_LOCAL_EVIDENCE: tool or declared inputs changed")


def scoped_record(data):
    """Call only after validating the current execution contract or its sealed history."""
    return (
        bool(data.get("local_check", {}).get("impact_sha256"))
        and data.get("worktree_fingerprint_before") == data.get("worktree_fingerprint_after")
        and data.get("candidate_tree_before") == data.get("candidate_tree_after")
    )


def last_attempt(checks, root, task_id, command):
    key = digest([str(root), task_id, command])
    return checks / f"last-{key}.ref"


def require_latest(record, data, root):
    latest = last_attempt(record.parent, root, data.get("task_id"), data["command"])
    if (
        fs.is_link(latest)
        or not latest.is_file()
        or json.loads(latest.read_text()) != {"record": record.name, "digest": file_digest(record)}
    ):
        raise ValueError("CHECK_SUPERSEDED: evidence is not the latest successful attempt")


def repair_requirements(plan, delta, project, root, task_id):
    """Only proven unaffected supplements can be omitted. Never certify a new SHA with old evidence."""
    from devcrew import _safe_check_root
    from devcrew_phase import environment_digest

    changed, baseline = delta
    if not changed:
        return selected(plan)
    project, root = project.resolve(), root.resolve()
    checks = _safe_check_root(project)
    failed = []
    for item in plan["checks"]:
        if item["kind"] == "required":
            continue
        command = item["argv"]
        attempt = last_attempt(checks, root, task_id, command)
        try:
            if fs.is_link(attempt):
                raise ValueError("unsafe prior check")
            entry = json.loads(attempt.read_text())
            record = checks / entry["record"]
            if (
                entry["digest"] not in baseline
                or record.parent != checks
                or fs.is_link(record)
                or file_digest(record) != entry["digest"]
            ):
                raise ValueError("changed prior check")
            data = json.loads(record.read_text())
            log = checks / data["log"]
            if (
                data["status"] != "passed"
                or data["command"] != command
                or data.get("task_id") != task_id
                or data["execution_root"] != str(root)
                or data["host_project_root"] != str(project)
                or data["environment_sha256"] != environment_digest()
                or data["local_check"]["coverage"] != plan
                or log.parent != checks
                or fs.is_link(log)
                or file_digest(log) != data["log_sha256"]
            ):
                raise ValueError("inapplicable prior check")
            validate_current(data, root)
        except (OSError, KeyError, TypeError, ValueError):
            failed.append(command)
    return selected(plan, changed, failed)
