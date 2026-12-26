"""Framework-independent project commands. Configuration is evidence, never enforcement."""

import hashlib
import json
import os
import pathlib
import re
import shutil
import stat

import devcrew_fs as fs


def executable(root, name):
    """Resolve relative PATH entries against the actual execution directory."""
    if os.path.dirname(name):
        path = root / name
    else:
        search = os.pathsep.join(str(root / part) for part in os.get_exec_path())
        match = shutil.which(name, path=search)
        if not match:
            raise ValueError(f"CHECK_TOOL_UNAVAILABLE: {name}")
        path = pathlib.Path(match)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f"CHECK_TOOL_UNAVAILABLE: {name}")
    # Preserve the invocation path for symlinked tools and multicall binaries.
    return str(path)


def file_identity(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"unsupported input: {path}")
    with path.open("rb") as stream:
        return [
            str(path.resolve()),
            stat.S_IMODE(info.st_mode),
            hashlib.file_digest(stream, "sha256").hexdigest(),
        ]


def input_identity(root, names):
    """Include ignored inputs, creations/deletions and modes. Never follow input links."""
    result = {}

    def add(path):
        name = path.relative_to(root).as_posix()
        if fs.is_link(path) or path.resolve() != path:
            raise ValueError(f"CHECK_INPUT_UNAVAILABLE: symlink in {name}")
        if path.is_dir():
            result[name] = ["directory", stat.S_IMODE(path.stat().st_mode)]
            for child in path.iterdir():
                add(child)
        else:
            result[name] = file_identity(path)

    for name in sorted(set(names)):
        add(root / name)
    return result


def limit_settings(argv, spec, budget):
    flag = spec.get("limit_flag")
    variable = spec.get("limit_env")
    if (flag is None) == (variable is None):
        raise ValueError("CONFIGURED requires exactly one limit_flag or limit_env")
    if variable is not None:
        if not isinstance(variable, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", variable):
            raise ValueError("invalid limit_env")
        return {variable: str(budget)}
    if not isinstance(flag, str) or not re.fullmatch(r"-{0,2}[A-Za-z][\w-]*", flag):
        raise ValueError("invalid limit_flag")
    values = []
    for i, arg in enumerate(argv[1:], 1):
        if arg == flag:
            values.append(argv[i + 1] if i + 1 < len(argv) else None)
        elif arg.startswith(flag + "="):
            values.append(arg[len(flag) + 1 :])
        elif flag.startswith("-") and len(flag) == 2 and arg.startswith(flag):
            values.append(arg[2:])
    if values != [str(budget)]:
        raise ValueError("CHECK_LIMIT_CONFLICT: require one exact worker setting")
    return {}


def project_command(root, argv, spec, workers, inputs):
    """Pin declared influences. The human reviews selector and wrapper semantics."""

    binary = executable(root, argv[0])
    config = spec.get("config", [])
    settings = {}
    if spec["control"] == "CONFIGURED":
        settings = limit_settings(argv, spec, workers)
    paths = [binary, *(executable(root, n) for n in spec.get("tools", []))]
    identity = {
        "files": input_identity(root, [*config, *inputs]),
        "tools": {name: file_identity(pathlib.Path(name)) for name in paths},
    }
    return {
        "backend": "project",
        "effective": [binary, *argv[1:]],
        "scope": spec["scope"].lower(),
        "control": spec["control"],
        "budget": workers,
        "workers": None,
        "settings": settings,
        "definition_sha256": hashlib.sha256(
            json.dumps(identity, sort_keys=True).encode()
        ).hexdigest(),
    }
