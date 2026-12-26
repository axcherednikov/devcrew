"""Isolated local check adapters. Start only with Python -I -S -B."""

import ast
import importlib
import inspect
import json
import os
import pathlib
import subprocess
import sys
import unittest


def restrict_processes():
    """Probe the effective kernel limit before importing any project module."""
    if os.name == "nt":
        # Isolated mode omits the script directory. Load the packaged helper
        # before adding the project to the module search path.
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        try:
            import devcrew_winprocess

            devcrew_winprocess.restrict_current_process()
        finally:
            sys.path.pop(0)
        return
    import errno
    import resource

    if os.geteuid() == 0:
        raise RuntimeError("root cannot enforce a per-user process limit")
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
    if resource.getrlimit(resource.RLIMIT_NPROC) != (0, 0):
        raise RuntimeError("no hard process limit")
    try:
        pid = os.fork()
    except OSError as exc:
        if exc.errno == errno.EAGAIN:
            return
        raise
    if not pid:
        os._exit(0)
    os.waitpid(pid, 0)
    raise RuntimeError("kernel allowed a worker fork")


def inventory(source, module):
    """Only plain unittest classes have a statically checkable method inventory."""
    try:
        body = ast.parse(source.read_bytes(), str(source)).body
    except SyntaxError as exc:
        raise ValueError("UNVERIFIED_COMMAND: cannot inspect unittest module") from exc
    methods = set()
    classes = set()
    for cls in body:
        if getattr(cls, "name", None) == "load_tests":
            raise ValueError("UNVERIFIED_COMMAND: custom discovery hook")
        if not isinstance(cls, ast.ClassDef):
            continue
        if cls.name in classes:
            raise ValueError("UNVERIFIED_COMMAND: duplicate class")
        classes.add(cls.name)
        if not any(getattr(m, "name", "").startswith("test") for m in cls.body):
            continue
        if (
            cls.decorator_list
            or len(cls.bases) != 1
            or cls.keywords
            or ast.unparse(cls.bases[0]) not in ("TestCase", "unittest.TestCase")
        ):
            raise ValueError("UNVERIFIED_COMMAND: expected literal TestCase methods")
        for method in cls.body:
            if not getattr(method, "name", "").startswith("test"):
                continue
            key = f"{module}.{cls.name}.{method.name}"
            if not isinstance(method, ast.FunctionDef) or method.decorator_list or key in methods:
                raise ValueError("UNVERIFIED_COMMAND: ambiguous test method")
            methods.add(key)
    return methods


def test_ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_ids(test)
        else:
            yield test.id()


def run_unit(selector, directory=None):
    try:
        restrict_processes()
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError) as exc:
        print(f"LOCAL_BUDGET_UNAVAILABLE: {exc}", file=sys.stderr)
        return 2
    sys.path.append(os.getcwd())
    if selector == "discover":
        start = pathlib.Path(directory)
        expected = set()
        for path in start.rglob("test*.py"):
            module = ".".join(path.relative_to(start).with_suffix("").parts)
            expected.update(inventory(path, module))
        suite = unittest.TestLoader().discover(directory)
        if not expected or sorted(test_ids(suite)) != sorted(expected):
            raise ValueError("incomplete or unexpected discovery inventory")
    else:
        module, name, method = selector.rsplit(".", 2)
        path = pathlib.Path(module.replace(".", "/") + ".py").resolve()
        expected = inventory(path, module)
        source = importlib.import_module(module)
        if pathlib.Path(source.__file__).resolve() != path or "load_tests" in vars(source):
            raise ValueError("unexpected test module origin or loader")
        actual = set()
        for cls in vars(source).values():
            if (
                isinstance(cls, type)
                and issubclass(cls, unittest.TestCase)
                and cls.__module__ == module
            ):
                for key in unittest.TestLoader().getTestCaseNames(cls):
                    actual.add(f"{module}.{cls.__name__}.{key}")
        if expected != actual:
            raise ValueError("test inventory changed at import")
        cls = vars(source).get(name)
        if (
            not isinstance(cls, type)
            or not issubclass(cls, unittest.TestCase)
            or not inspect.isfunction(vars(cls).get(method))
        ):
            raise ValueError("not a literal TestCase method")
        test = cls(method)
        if test.id() != selector:
            raise ValueError("unexpected test identity")
        suite = unittest.TestSuite([test])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.testsRun != (len(expected) if selector == "discover" else 1) or result.skipped:
        raise ValueError("missing or skipped test outcomes")
    if not result.wasSuccessful():
        return 1
    # A test module can call os._exit(0) before the runner has any result.
    # Require a positive witness per worker even if the group exits cleanly.
    print(f"\nDEVCREW_UNIT_COMPLETED {selector}", flush=True)
    return 0


def main():
    mode, *args = sys.argv[1:]
    if mode == "unit":
        return run_unit(*args)
    if mode == "batch":
        workers = int(args.pop(0))
        result = 0
        for offset in range(0, len(args), workers):
            group = [
                subprocess.Popen([sys.executable, "-I", "-S", "-B", __file__, "unit", selector])
                for selector in args[offset : offset + workers]
            ]
            for child in group:
                if child.wait():
                    result = 1
        return result
    if mode != "syntax":
        raise ValueError("invalid check adapter")
    for filename in args:
        file = pathlib.Path(filename)
        if file.suffix == ".py":
            ast.parse(file.read_bytes(), filename)
        elif file.suffix == ".json":
            json.loads(file.read_bytes())
        else:
            raise ValueError("unsupported syntax")
        print(f"checked {filename}")
    return 0


if __name__ == "__main__":
    try:
        outcome = main()
    except SystemExit as exc:
        raise RuntimeError("project exited before test completion") from exc
    raise SystemExit(outcome)
