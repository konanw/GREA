"""Run the commands that read Unity files with UnityPy in an environment that has it.

The installed plugin keeps UnityPy apart from its own environment. The managed UnityPy environment holds the same locked
GREA dependencies, so one of these commands runs there unchanged: same arguments, receipt and exit code."""
import importlib.util
import json
import os
import subprocess
from pathlib import Path

COMMANDS = frozenset({
    ("asset", "extract-fmod-banks"),
    ("asset", "extract-unity-audio"),
    ("asset", "extract-unity-text"),
    ("asset", "prepare-curve-data"),
    ("asset", "prepare-unity-mixer"),
    ("asset", "prepare-unity-scenes"),
    ("asset", "rebuild-serialized-shaders"),
    ("asset", "repair-unity-visuals"),
    ("build", "release-art"),
    ("config", "decode-unity-data"),
    ("config", "export-config-tables"),
    ("prefab", "prepare-hosts"),
    ("source", "decode-mono-layouts"),
    ("source", "export-unity-animation"),
    ("source", "export-unity-assets"),
})


MANAGED = "GREA_UNITYPY_PROCESS"  # set in the managed run, so a damaged environment cannot delegate to itself
# The same operations under `grea recover`, which keeps its own output format.
STAGE_ROUTES = (("prepare-unity-runtime-hosts",), ("repair-unity-visuals",), ("tool", "export_config_tables"))


def _runs_here():
    return bool(importlib.util.find_spec("UnityPy") or os.environ.get(MANAGED))


def _managed(arguments):
    """(argv, environment) of one GREA invocation in the managed UnityPy environment."""
    import grea
    from grea.providers import provider_path

    # provider_path installs the locked UnityPy on first use; GREA_OFFLINE and a failed download keep their own errors.
    python = provider_path("unitypy")
    source = str(Path(grea.__file__).resolve().parents[1])
    path = os.pathsep.join(filter(None, (source, os.environ.get("PYTHONPATH"))))
    return ([python, "-B", "-m", "grea.cli", *arguments],
            dict(os.environ, PYTHONPATH=path, **{MANAGED: "1"}, PYTHONNOUSERSITE="1", PYTHONUTF8="1"))


def delegate(module, name, raw):
    """CommandResult of the managed run, or None when the command runs in this process."""
    return run_managed(module, name, raw) if (module, name) in COMMANDS else None


def run_managed(module, name, raw):
    """As ``delegate``, for a command that needs UnityPy only for some inputs and finds that out itself."""
    if _runs_here():
        return None
    from grea.contracts.command import CommandResult

    argv, env = _managed([module, name, *raw])
    process = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", env=env)
    try:
        receipt = json.loads(process.stdout)
        return CommandResult(receipt["result"], receipt["exit_code"], receipt["diagnostics"], receipt.get("error"))
    except (ValueError, KeyError, TypeError) as error:
        raise RuntimeError(f"The UnityPy environment stopped with exit code {process.returncode}: "
                           + process.stderr[-2000:].strip()) from error


def delegate_stage(raw):
    """Exit code of the managed run of a `grea recover` invocation, or None when it runs in this process."""
    if (not any(tuple(raw[:len(route)]) == route for route in STAGE_ROUTES) or {"-h", "--help"} & set(raw)
            or _runs_here()):
        return None
    argv, env = _managed(["recover", *raw])
    return subprocess.call(argv, env=env)
