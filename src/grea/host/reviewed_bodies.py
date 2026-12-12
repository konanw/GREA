"""Run Roslyn over explicit sources and reviewed text without executing either."""
import json
import re
import subprocess
from importlib.resources import files

from .roslyn import resolve_toolchain, build_helper

FIELD_ROW = re.compile(r"^\s*\|[^|`]*`((?:\[|public\s|private\s|protected\s|internal\s|static\s|readonly\s)[^`]+)`", re.M)


def field_declarations(pins, evidence):
    """Extract C# field declarations from the first column of Markdown evidence."""
    return list(dict.fromkeys(
        match[1] for pin, data in zip(pins, evidence)
        if pin["path"].lower().endswith(".md")
        for match in FIELD_ROW.finditer(data.decode("utf-8-sig")) if "=" in match[1]))


def edit_sources(mode, sources):
    if not sources:
        return []
    name = "GreaReviewedBodies.cs"
    tool = files("grea.host").joinpath(name).read_text(encoding="utf-8")
    temp, assembly, identity = build_helper(resolve_toolchain(), tool, name)
    with temp:
        try:
            result = subprocess.run([identity["dotnet"], str(assembly)], cwd=temp.name,
                                    input=json.dumps(dict(mode=mode, sources=sources)),
                                    capture_output=True, text=True, encoding="utf-8", timeout=120)
        except subprocess.TimeoutExpired as error:
            raise ValueError("Reviewed C# syntax inspection timed out") from error
        if result.returncode:
            raise ValueError(result.stderr.strip()[:4096] or "Reviewed C# syntax inspection failed")
        return json.loads(result.stdout)
