"""Stage source-identified partitions of a compiled Creator registration class."""

from importlib.resources import files
import subprocess

from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, new_output, read, safe, sha, write_json
from grea.kernel.output_limits import digest_file

from .csharp import IDENTIFIER, MAX_CSHARP_SOURCE_TOTAL_BYTES, _build_helper, _resolve_toolchain


def _source_snapshot(root, source_type):
    main = root / (source_type + ".cs")
    paths = [main, *sorted(root.glob(source_type + ".Initializers_*.cs"))]
    if len(paths) < 2 or any(not safe(path).is_file() for path in paths):
        fail("CREATOR_LAYOUT_SOURCE", str(root), "Expected one translated class and its initializer parts")
    if sum(path.stat().st_size for path in paths) > MAX_CSHARP_SOURCE_TOTAL_BYTES:
        fail("CREATOR_LAYOUT_BUDGET", str(root), "The registration source exceeds the C# staging budget")
    return {path.name: digest_file(path) for path in paths}


def stage(source, source_type, output_type, families, output, toolchain=None):
    if any(not IDENTIFIER.fullmatch(name) for name in (source_type, output_type)) or source_type == output_type:
        fail("CREATOR_LAYOUT_TYPE", "source-type", "Use two distinct simple C# type names")
    root, families_path = safe(source), safe(families)
    rules = load(read(families_path, max_bytes=1024 * 1024))
    if not isinstance(rules, list) or any(
        not isinstance(rule, dict) or set(rule) != {"Prefix", "Directory"}
        or not all(isinstance(value, str) and value for value in rule.values()) for rule in rules
    ):
        fail("CREATOR_LAYOUT_FAMILIES", str(families_path), "Expected Prefix and Directory strings")
    if len({rule["Prefix"] for rule in rules}) != len(rules):
        fail("CREATOR_LAYOUT_FAMILIES", str(families_path), "Each prefix must be unique")

    before = _source_snapshot(root, source_type)
    project = next((parent for parent in root.parents
                    if (parent / "ProjectSettings/ProjectVersion.txt").is_file()), None)
    inputs = [root, families_path]
    if project:
        inputs.extend(project / directory for directory in ("Assets", "Packages", "ProjectSettings"))
    out = new_output(output, inputs)
    candidate = out / "candidate"
    rules_file = out / "families.json"
    write_json(rules_file, rules)
    selected = _resolve_toolchain(toolchain)
    name = "GreaCreatorRegistrationLayout.cs"
    helper = files("grea.development").joinpath("targets", name).read_text(encoding="utf-8")
    temporary, executable, identity = _build_helper(selected, source=helper, name=name)
    try:
        completed = subprocess.run(
            [selected["dotnet"], str(executable), str(root), source_type, output_type, str(rules_file), str(candidate)],
            cwd=temporary.name, capture_output=True, text=True, timeout=600,
        )
    except (OSError, subprocess.SubprocessError) as error:
        fail("CREATOR_LAYOUT_HELPER", str(root), str(error))
    finally:
        temporary.cleanup()
    if completed.returncode:
        message = (completed.stderr or completed.stdout).splitlines()[0:3]
        fail("CREATOR_LAYOUT_INVALID", str(root), "\n".join(message)[:1600])
    if _source_snapshot(root, source_type) != before:
        fail("CREATOR_LAYOUT_SOURCE_CHANGED", str(root), "The registration source changed during staging")

    layout = candidate / "registration-layout.json"
    manifest = load(read(layout))
    report = dict(
        contract="grea-creator-registration-layout/1", status="staged", source=str(root),
        sourceSha256=sha(encoded(before)), sourceFiles=before, compiler=identity,
        candidate=str(candidate), layout=str(layout), layoutSha256=digest_file(layout),
        initializerCount=len(manifest["Methods"]), identifiedInitializerCount=manifest["Identified"],
        partitionCount=manifest["Partitions"], unityCompilation="not_run", playerVerification="not_run",
    )
    write_json(out / "report.json", report)
    return report
