"""Plan and execute ordered, count/byte-bounded Unity conversion batches."""
import os
import re
import subprocess
import sys
from pathlib import Path

from grea.contracts.conversion_batches import PLAN, RUN, validate
from grea.kernel.conversion_inputs import document, identity, local_path, manifest, pinned_file, rows
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json
from grea.recovery.unity.unity_texture_selection import cache_parts

MAX_FILES = 2000
MAX_BYTES = 1024**3
MAX_BUNDLE_BYTES = 128 * 1024**2
BATCH_ID = re.compile(r"batch-[0-9]{2,6}")
EXIT = re.compile(rb"(?:^|\n)exit=([0-9]{1,3})\s*\Z")


def _limit(spec, name, maximum):
    value = spec.get(name, maximum)
    if type(value) is not int or not 0 < value <= maximum:
        fail("CONVERSION_BATCH_LIMIT", name, f"Expected an integer in 1..{maximum}")
    return value


def _closure(root, graph):
    pending, found = [root], set()
    while pending:
        bundle = pending.pop()
        if bundle not in found:
            found.add(bundle)
            pending.extend(graph[bundle])
    return found


def _partition(roots, graph, sizes, max_files, max_bytes):
    selected, files, size = [], set(), 0
    for root in roots:
        closure = _closure(root, graph)
        added = closure - files
        added_size = sum(sizes[key] for key in added)
        if len(files) + len(added) > max_files or size + added_size > max_bytes:
            size = sum(sizes[key] for key in closure)
            if len(closure) > max_files or size > max_bytes:
                fail("CONVERSION_CLOSURE_LIMIT", root, "One dependency closure exceeds a batch limit")
            yield selected, files, sum(sizes[key] for key in files)
            selected, files = [root], closure
        else:
            selected.append(root)
            files.update(added)
            size += added_size
    if selected:
        yield selected, files, size


def plan(manifest_path, expected, output):
    path, spec = manifest(manifest_path, expected)
    validate(spec, PLAN)
    limits = dict(maxFiles=_limit(spec, "maxFiles", MAX_FILES), maxBytes=_limit(spec, "maxBytes", MAX_BYTES))
    bundles, graph, seen_paths = {}, {}, set()
    for row in rows(spec, "bundles"):
        key = row["id"]
        deps = row.get("dependencies", [])
        if key in bundles:
            fail("CONVERSION_BUNDLE_ID", key, "Expected a unique bundle ID")
        if type(row.get("bytes")) is not int or not 0 < row["bytes"] <= MAX_BUNDLE_BYTES:
            fail("CONVERSION_BUNDLE_LIMIT", key, "Expected a nonempty bundle of at most 128 MiB")
        file = pinned_file(path.parent, row)
        if file in seen_paths:
            fail("CONVERSION_BUNDLE_PATH", file, "Bundle paths must be unique")
        seen_paths.add(file)
        bundles[key] = dict(path=str(file), bytes=row["bytes"], sha256=row["sha256"])
        graph[key] = deps
    roots = rows(spec, "roots")
    if not all(key in bundles for key in roots) or len(set(roots)) != len(roots):
        fail("CONVERSION_BATCH_ROOTS", path, "Expected unique ordered bundle IDs from the inventory")
    for key, deps in graph.items():
        if unknown := sorted(set(deps) - bundles.keys()):
            fail("CONVERSION_DEPENDENCY_MISSING", key, ", ".join(unknown))

    batches = list(_partition(roots, graph, {key: row["bytes"] for key, row in bundles.items()},
                              limits["maxFiles"], limits["maxBytes"]))
    out = new_output(output, [path, *seen_paths])
    records = []
    for index, (selected, files, size) in enumerate(batches, 1):
        name = f"batch-{index:02d}"
        bundle_path = out / name / "bundles.json"
        write_json(bundle_path, dict(schemaVersion=1, files=[
            dict(bundles[key], path=os.path.relpath(bundles[key]["path"], bundle_path.parent))
            for key in sorted(files)
        ]))
        records.append(dict(id=name, roots=selected, fileCount=len(files), totalBytes=size,
                            bundles=dict(identity(bundle_path), path=f"{name}/bundles.json")))
    report = out / "manifest.json"
    write_json(report, dict(schemaVersion=1, kind="unity-conversion-plan", inputSha256=expected,
                            limits=limits, rootCount=len(roots), batches=records))
    return dict(status="planned", roots=len(roots), batches=len(records), report=str(report),
                manifestSha256=identity(report)["sha256"])


def _pool(path, limit, *, textures=False, verify=False):
    files, seen = [], set()
    for row in rows(document(path), "files"):
        file = pinned_file(path.parent, row, verify=verify)
        key = row["logicalPath"] if textures else file
        if textures:
            cache_parts(key)
        if not 0 < row["bytes"] <= MAX_BUNDLE_BYTES or key in seen:
            fail("CONVERSION_POOL_ENTRY", path, "Duplicate or out-of-bounds pool entry")
        seen.add(key)
        files.append(dict(row, path=str(file)))
    if len(files) > limit or (not textures and sum(row["bytes"] for row in files) > MAX_BYTES):
        fail("CONVERSION_POOL_LIMIT", path, "Pool exceeds conversion limits")
    return files


def _texture_index(roots):
    found = {}
    for root in roots:
        if not root.is_dir():
            fail("CONVERSION_TEXTURE_ROOT", root, "Expected a local texture cache directory")
        for family in ("astc", "dds"):
            for path in sorted(root.glob(f"{family}/*/*.txt")):
                path = local_path(root, path.relative_to(root).as_posix())
                key = "Assets/Textures/" + path.relative_to(root).as_posix()
                cache_parts(key)
                found.setdefault(path.name, {}).setdefault(key, path)
    return found


def _terminal(log, *, required=True):
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - 4096))
        match = EXIT.search(stream.read())
    if not match or int(match[1]) > 255:
        if required:
            fail("CONVERSION_EXIT_MARKER", log, "Expected a terminal exit=<code> line")
        return None
    return int(match[1])


def _prepare_textures(directory, bundle_rows, base, index, python, budget):
    from grea.recovery.unity.conversion_texture_scan import scan_with_provider

    tokens, errors = scan_with_provider(bundle_rows, directory, python, budget)
    files = {row["logicalPath"]: row for row in base}
    wanted = {}
    for key, family in tokens:
        wanted.setdefault(key, set()).add(family)
    base_keys = {(cache_parts(path)[2], cache_parts(path)[4]) for path in files}
    missing, not_downloaded = [], []
    for key, families in sorted(wanted.items()):
        match = next(((logical, file) for logical, file in index.get(key, {}).items()
                      if cache_parts(logical)[2] in families), None)
        if match:
            logical, file = match
            if logical not in files:
                files[logical] = dict(identity(file), logicalPath=logical)
        else:
            not_downloaded.append(key)
            if not any((family, key) in base_keys for family in families):
                missing.append(key)
    if not files or len(files) > 16384:
        fail("CONVERSION_TEXTURE_LIMIT", directory, "Expected 1..16384 texture cache entries")
    output = directory / "textures.json"
    write_json(output, dict(schemaVersion=1, files=[
        dict(row, path=os.path.relpath(row["path"], output.parent)) for row in files.values()
    ]))
    write_json(directory / "texture-report.json", dict(schemaVersion=1, referenced=len(wanted),
               entries=len(files), missing=missing, notDownloaded=not_downloaded, scanErrors=errors, textures=identity(output)))
    return output, bool(missing or errors)


def _convert(directory, source, schema, bundles, textures, budget, python, ripper):
    from grea import __file__ as package_file

    env = dict(os.environ, PYTHONPATH=str(Path(package_file).parent.parent), PYTHONDONTWRITEBYTECODE="1")
    candidate = directory / "out"
    command = [sys.executable, "-m", "grea.cli", "source", "convert", "--source", str(source),
               "--source-family", "unity", "--target", "unity6", "--unity-export-scope", "all",
               "--unity-dependency-manifest", str(bundles), "--provider-budget-seconds", str(budget),
               "--out", str(candidate)]
    for option, value in (("--unity-schema-manifest", schema), ("--unity-texture-cache", textures),
                          ("--provider-python", python), ("--asset-ripper", ripper)):
        if value:
            command.extend((option, str(value)))
    log = directory / "conversion.log"
    with log.open("xb") as stream:
        code = subprocess.run(command, cwd=directory, env=env, stdout=stream, stderr=subprocess.STDOUT).returncode
        if code >= 0:
            stream.write(f"\nexit={code}\n".encode())
    result = candidate / "conversion-result.json"
    return log, result if result.is_file() else None, code


def _batches(path, spec):
    plan_path = pinned_file(path.parent, spec["plan"]) if "plan" in spec else path
    plan_data = document(plan_path) if "plan" in spec else spec
    if "plan" in spec and plan_data.get("kind") != "unity-conversion-plan":
        fail("CONVERSION_RUN_PLAN", plan_path, "Expected a conversion plan manifest")
    entries = rows(plan_data, "batches")
    batches = {}
    for item in entries:
        name = item["id"]
        if not isinstance(name, str) or not BATCH_ID.fullmatch(name) or name in batches:
            fail("CONVERSION_BATCH_ID", name, "Expected a unique batch-NN ID")
        batches[name] = {
            key: pinned_file(plan_path.parent, item[key])
            for key in ("bundles", "textures", "previousLog", "previousResult") if key in item
        }
        if "bundles" not in batches[name] or ("previousResult" in item and "previousLog" not in item):
            fail("CONVERSION_BATCH_SCHEMA", name, "Bundles and the log of any prior result are required")
    return plan_path, batches


def _previous(path, spec_hash, expected, batches):
    if not path:
        return {}, None
    path, spec = manifest(path, expected)
    if spec.get("kind") != "unity-conversion-run" or spec.get("inputSha256") != spec_hash:
        fail("CONVERSION_RESUME_DRIFT", path, "Prior run must bind the exact same request")
    previous, seen = {}, set()
    for row in rows(spec, "batches", empty=True):
        key = row["id"]
        if key not in batches or key in seen:
            fail("CONVERSION_RESUME_BATCH", key, "Prior run has an unknown or duplicate batch")
        seen.add(key)
        if row.get("exitCode", -1) >= 0 and row.get("log"):
            previous[key] = {k: pinned_file(path.parent, row[k]) for k in ("log", "result") if row.get(k)}
            previous[key]["gaps"] = row.get("textureGaps", False)
        elif row["status"] == "running" and not spec.get("prepareOnly"):
            # Recovery if the child wrote its terminal marker before the
            # parent could publish the final batch record.
            log = local_path(path.parent, f"{key}/conversion.log")
            result = local_path(path.parent, f"{key}/out/conversion-result.json")
            if log.is_file() and _terminal(log, required=False) is not None:
                previous[key] = dict(log=log, result=result if result.is_file() else None,
                                     gaps=row.get("textureGaps", False))
    return previous, path


def _journal(path, data):
    temporary = path.with_suffix(".tmp")
    write_json(temporary, data)
    temporary.replace(path)


def _completion(name, log, result, status, code, *, texture_gaps=False):
    valid = bool(result and load(read(result)).get("completed") is True)
    return dict(id=name, status=status, exitCode=code, candidateProduced=valid,
                log=identity(log), result=identity(result) if result else None, textureGaps=texture_gaps)


def run(manifest_path, expected, output, *, provider_python=None, asset_ripper=None,
        resume=None, expected_resume=None, prepare_only=False, resolve_python=None):
    path, spec = manifest(manifest_path, expected)
    validate(spec, RUN)
    provider_python = Path(provider_python).absolute() if provider_python else None
    asset_ripper = Path(asset_ripper).absolute() if asset_ripper else None
    if bool(resume) != bool(expected_resume):
        fail("CONVERSION_RESUME_SCHEMA", path, "Specify both --resume and --expected-resume")
    plan_path, batches = _batches(path, spec)
    previous, prior_path = _previous(resume, expected, expected_resume, batches)
    source = pinned_file(path.parent, spec["source"])
    schema = pinned_file(path.parent, spec["schema"]) if "schema" in spec else None
    base_path = pinned_file(path.parent, spec["baseTextures"]) if "baseTextures" in spec else None
    roots = [local_path(path.parent, value) for value in rows(spec, "textureRoots", empty=True)] if "textureRoots" in spec else []
    budget = spec.get("budgetSeconds", 600)
    if type(budget) is not int or not 30 <= budget <= 7200:
        fail("CONVERSION_RUN_BUDGET", path, "Expected 30..7200 seconds")
    base = _pool(base_path, 16384, textures=True, verify=True) if base_path else []
    cache_index = _texture_index(roots)
    protected = [path, plan_path, source, *roots, *[p for p in (schema, base_path, prior_path) if p]]
    protected.extend(p for batch in batches.values() for p in batch.values())
    protected.extend(p for row in previous.values() for p in (row.get("log"), row.get("result")) if p)
    pool = {}
    for name, item in batches.items():
        pool[name] = _pool(item["bundles"], MAX_FILES)
        if source in {Path(row["path"]) for row in pool[name]}:
            fail("CONVERSION_SOURCE_DUPLICATE", source, "Primary source must not also be a batch bundle")
        protected.extend(row["path"] for row in pool[name])
        if "textures" in item:
            protected.extend(row["path"] for row in _pool(item["textures"], 16384, textures=True))
    protected.extend(row["path"] for row in base)
    skip = {}
    if not prepare_only:
        for name, item in batches.items():
            old = previous.get(name, {})
            log = old.get("log") or item.get("previousLog")
            if log is not None:
                skip[name] = _completion(name, log, old.get("result") or item.get("previousResult"),
                                         "skipped", _terminal(log), texture_gaps=old.get("gaps", False))
    out = new_output(output, protected)
    report = out / "manifest.json"
    records = []
    run_data = dict(schemaVersion=1, kind="unity-conversion-run", inputSha256=expected,
                    native="not_run", prepareOnly=prepare_only, batches=records)
    _journal(report, run_data)
    for name, item in batches.items():
        if name in skip:
            records.append(skip[name])
            _journal(report, run_data)
            continue
        directory = out / name
        directory.mkdir()
        textures = item.get("textures")
        gaps = False
        records.append(dict(id=name, status="running"))
        _journal(report, run_data)
        if not textures and (base or roots):
            scan_python = resolve_python(provider_python) if resolve_python else provider_python
            textures, gaps = _prepare_textures(directory, pool[name], base, cache_index, scan_python, budget)
        if prepare_only:
            records[-1] = dict(id=name, status="prepared", textures=identity(textures) if textures else None,
                               textureGaps=gaps)
        else:
            records[-1]["textureGaps"] = gaps
            _journal(report, run_data)
            log, result, code = _convert(directory, source, schema, item["bundles"], textures, budget,
                                         provider_python, asset_ripper)
            records[-1] = _completion(name, log, result, "exited", code, texture_gaps=gaps)
        _journal(report, run_data)
    partial = any(row.get("textureGaps") or (not prepare_only and
                  (row["exitCode"] or not row["candidateProduced"])) for row in records)
    run_data["status"] = "partial" if partial else ("prepared" if prepare_only else "completed")
    _journal(report, run_data)
    return dict(status=run_data["status"], batches=len(records),
                skipped=sum(row["status"] == "skipped" for row in records),
                candidates=sum(row.get("candidateProduced", False) for row in records),
                native="not_run", report=str(report), manifestSha256=identity(report)["sha256"])
