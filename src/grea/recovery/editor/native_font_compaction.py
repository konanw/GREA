"""Prepare a lossless static TMP atlas crop in a new, explicitly pinned project.

No font is rasterized, substituted, populated, or written here. The packaged
Editor runner applies the crop through Unity and records independent reopen
evidence. Preparation and native verification are deliberately separate.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import uuid

from PIL import Image, ImageChops

from grea.kernel.io import encoded, load, safe
from grea.kernel.unity_version import UNITY_PROFILE


_SCHEMA = "grea-recovery-font-atlas-compaction/1"
_ROOTS = {"Assets", "Packages", "ProjectSettings"}
_HELPER = "Assets/GreaFontAtlasCompaction/Editor/UnityFontAtlasCompaction.cs"
_HASH = re.compile(r"[0-9a-f]{64}")
_GUID = re.compile(r"[0-9a-f]{32}")
_NAMESPACE = uuid.UUID("a132e789-e684-4e55-8e83-d915bb805425")


class FontAtlasCompactionError(ValueError):
    """An exact, lossless native crop cannot be established from these inputs."""


def _require(condition, message):
    if not condition:
        raise FontAtlasCompactionError(message)


def _sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _pinned(path, digest, label, *, maximum=16 * 1024 * 1024):
    path = safe(path)
    _require(path.is_file() and isinstance(digest, str) and _HASH.fullmatch(digest), f"Invalid {label} pin")
    _require(path.stat().st_size <= maximum and _sha(path) == digest, f"Changed or oversized {label}")
    return path


def _document(path, digest, label):
    path = _pinned(path, digest, label)
    value = load(path.read_bytes())
    _require(isinstance(value, dict), f"{label} must be an object")
    return value


def _relative(value):
    _require(isinstance(value, str) and value and not PurePosixPath(value).is_absolute()
             and not any(c in value for c in "\\:\x00\r\n\t")
             and all(part not in ("", ".", "..") for part in value.split("/")), "Noncanonical relative path")
    return value


def _asset(value, extension):
    _relative(value)
    _require(value.startswith("Assets/") and value.endswith(extension), f"Expected Assets/...{extension}")
    return value


def _fields(value, fields, label):
    _require(isinstance(value, dict) and set(value) == set(fields), f"{label} fields must be exactly {sorted(fields)}")


def _file_rows(project, rows):
    _require(isinstance(rows, list) and 0 < len(rows) <= 100000, "Bounded complete project file inventory required")
    indexed, folded, total = {}, set(), 0
    for row in rows:
        _fields(row, {"path", "sha256", "bytes"}, "File row")
        rel = _relative(row["path"])
        _require(rel.split("/")[0] in _ROOTS and "/" in rel, "Only Assets/Packages/ProjectSettings files can be staged")
        _require(rel.casefold() not in folded, "Duplicate or case-colliding project file")
        _require(type(row["bytes"]) is int and 0 <= row["bytes"] <= 512 * 1024 * 1024, "File size outside stage bound")
        source = _pinned(project / rel, row["sha256"], rel, maximum=512 * 1024 * 1024)
        _require(source.stat().st_size == row["bytes"], f"File size changed: {rel}")
        total += row["bytes"]
        _require(total <= 2 * 1024**3, "Project file bytes exceed 2 GiB stage bound")
        indexed[rel] = deepcopy(row)
        folded.add(rel.casefold())
    actual = set()
    for root in sorted(_ROOTS):
        directory = safe(project / root)
        _require(directory.is_dir(), f"Missing project root: {root}")
        for parent, dirs, files in os.walk(directory, followlinks=False):
            for name in dirs + files:
                node = Path(parent) / name
                _require(not node.is_symlink(), f"Symbolic project member: {node}")
            actual.update((Path(parent) / name).relative_to(project).as_posix() for name in files)
    _require(actual == set(indexed), "Project file inventory is incomplete or has unlisted additions")
    for required in ("Packages/manifest.json", "Packages/packages-lock.json", "ProjectSettings/ProjectVersion.txt"):
        _require(required in indexed, f"Missing required Unity file: {required}")
    _require(not any(p == "Assets/GreaFontAtlasCompaction.meta" or p.startswith("Assets/GreaFontAtlasCompaction/")
                     for p in indexed), "Temporary font helper root is occupied")
    return indexed


def _validate_metrics(metrics, receipt, image, target):
    _require(metrics.get("schema") == "grea-recovery-coretext-static-sdf-glyph-metrics/1", "Unsupported static SDF metrics schema")
    _require(metrics.get("atlasOrigin") == "top-left"
             and metrics.get("textureFormat") == "RGBA32-premultiplied-distance-in-alpha", "Expected original top-left RGBA32 SDF metrics")
    width, height = image.size
    _require((width, height) == (metrics.get("atlasWidth"), metrics.get("atlasHeight")), "Atlas/metrics size mismatch")
    _fields(target, {"width", "height"}, "Target")
    tw, th = target["width"], target["height"]
    _require(all(type(n) is int and 1 <= n <= 4096 and n & (n - 1) == 0 for n in (tw, th)), "Target dimensions must be powers of two in 1..4096")
    _require(tw <= width and th <= height and (tw < width or th < height), "Only an actual top-left crop is supported")
    _require(width <= 4096 and height <= 4096, "Base atlas exceeds native bound")
    _require(metrics.get("fontFileIncluded") is False and metrics.get("fontFileCopiedOrExported") is False
             and receipt.get("fontFileIncluded") is False and receipt.get("fontFileCopiedOrExported") is False,
             "Static system font must not contain exported font bytes")
    _require(isinstance(metrics.get("family"), str) and metrics["family"]
             and isinstance(metrics.get("postScriptName"), str) and metrics["postScriptName"]
             and isinstance(metrics.get("styleName"), str) and metrics["styleName"]
             and _HASH.fullmatch(metrics.get("fontFileSha256", "")), "Exact original face identity is missing")
    rows, codes, indices = metrics.get("glyphs"), set(), set()
    padding = metrics.get("glyphPadding")
    _require(type(padding) is int and padding >= 0 and isinstance(rows, list) and 0 < len(rows) <= 4096, "Invalid bounded glyph table")
    _require(receipt.get("glyphCount") == len(rows) and metrics.get("requiredGlyphCount") == len(rows), "Original glyph count differs")
    for row in rows:
        _require(isinstance(row, dict), "Malformed glyph row")
        code, index = row.get("unicode"), row.get("glyphIndex")
        _require(type(code) is int and 0 <= code <= 0x10ffff and not 0xd800 <= code <= 0xdfff
                 and code not in codes and type(index) is int and index > 0 and index not in indices,
                 "Duplicate or invalid Unicode/glyph identity")
        _require(row.get("character") == chr(code), "Glyph character/Unicode identity differs")
        codes.add(code); indices.add(index)
        rect = row.get("rect")
        _fields(rect, {"x", "y", "width", "height"}, "Glyph rectangle")
        _require(all(type(n) is int for n in rect.values()), "Integer glyph rectangles required")
        x, y, w, h = (rect[k] for k in ("x", "y", "width", "height"))
        _require(x >= 0 and y >= 0 and w > 2 * padding and h > 2 * padding
                 and x + w <= tw and y + h <= th, "Crop would remove a glyph or its full SDF padding")
    # Compare every channel, including transparent RGB: no shader interpretation
    # or alpha-only assumption can silently discard authored information.
    if tw < width:
        _require(all(pair == (0, 0) for pair in image.crop((tw, 0, width, height)).getextrema()), "Right crop contains nonzero RGBA pixels")
    if th < height:
        _require(all(pair == (0, 0) for pair in image.crop((0, th, tw, height)).getextrema()), "Bottom crop contains nonzero RGBA pixels")


def _copy(source, target, digest):
    target.parent.mkdir(parents=True, exist_ok=True)
    _require(not target.exists(), "Output collision")
    with source.open("rb") as src, target.open("xb") as dst:
        while block := src.read(1024 * 1024):
            dst.write(block)
    _require(_sha(source) == digest and _sha(target) == digest, "Input changed during stage copy")


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    return hashlib.sha256(data).hexdigest()


def _meta(kind, seed):
    guid = uuid.uuid5(_NAMESPACE, seed).hex
    raw = f"fileFormatVersion: 2\nguid: {guid}\n"
    raw += "folderAsset: yes\nDefaultImporter:\n  externalObjects: {}\n" if kind == "folder" else "MonoImporter:\n  serializedVersion: 2\n  defaultReferences: []\n  executionOrder: 0\n"
    return raw.encode()


def prepare(request_path, expected_request, out):
    """Emit a fresh native stage; Unity is never launched by this function."""
    request = _document(request_path, expected_request, "compaction request")
    _require(isinstance(request, dict), "Request must be an object")
    request = deepcopy(request)
    request.setdefault("renderComparison", {"maxChannelDelta": 0, "maxDifferentPixels": 0})
    _fields(request, {"schema", "projectRoot", "files", "font", "generationReceipt", "target", "prefabs", "renderSize", "renderComparison"}, "Request")
    _require(request["schema"] == _SCHEMA, "Unsupported compaction request schema")
    project = safe(request["projectRoot"])
    _require(project.is_dir(), "Source Unity project is missing")
    files = _file_rows(project, request["files"])
    font = request["font"]
    _fields(font, {"assetPath", "guid"}, "Font")
    font_path = _asset(font["assetPath"], ".asset")
    _require(font_path in files and font_path + ".meta" in files and _GUID.fullmatch(font["guid"]), "Font and exact metadata must be inventoried")
    meta = (project / (font_path + ".meta")).read_text()
    _require(re.findall(r"^guid: ([0-9a-f]{32})\s*$", meta, re.M) == [font["guid"]], "Font metadata GUID mismatch")
    generation_pin = request["generationReceipt"]
    _fields(generation_pin, {"path", "sha256"}, "Generation receipt pin")
    generation = _document(generation_pin["path"], generation_pin["sha256"], "generation receipt")
    _require(generation.get("schema") == "grea-recovery-coretext-static-sdf-generation-receipt/1"
             and generation.get("status") == "generated", "Expected original generated static SDF receipt")
    atlas_path = _pinned(generation.get("atlasPath"), generation.get("atlasSha256"), "original atlas", maximum=128 * 1024 * 1024)
    metrics_path = _pinned(generation.get("metricsPath"), generation.get("metricsSha256"), "original metrics")
    metrics = _document(metrics_path, generation["metricsSha256"], "original metrics")
    for key in ("generatorSourceSha256", "resolutionReceiptSha256", "staticPlanSha256"):
        receipt_key = "planSha256" if key == "staticPlanSha256" else key
        _require(isinstance(metrics.get(key), str) and _HASH.fullmatch(metrics[key])
                 and metrics[key] == generation.get(receipt_key), f"Original generation provenance differs: {key}")
    with Image.open(atlas_path) as original:
        _require(original.format == "PNG" and original.mode == "RGBA" and getattr(original, "n_frames", 1) == 1,
                 "Original atlas must be a single RGBA PNG")
        _require(original.width * original.height <= 4096**2, "Atlas pixel scope exceeded")
        original.load()
        _validate_metrics(metrics, generation, original, request["target"])
        crop = original.crop((0, 0, request["target"]["width"], request["target"]["height"]))
        pixels_sha = hashlib.sha256(crop.tobytes()).hexdigest()
    prefabs = request["prefabs"]
    _require(isinstance(prefabs, list) and 1 <= len(prefabs) <= 16 and len(set(prefabs)) == len(prefabs), "One to sixteen exact native Prefab probes required")
    for value in prefabs:
        _asset(value, ".prefab")
        _require(value in files and value + ".meta" in files, "Probe Prefab and metadata must be inventoried")
    render_size = request["renderSize"]
    _fields(render_size, {"width", "height"}, "Render size")
    _require(all(type(v) is int and 64 <= v <= 4096 for v in render_size.values())
             and render_size["width"] * render_size["height"] <= 8_000_000, "Explicit render size must be 64..4096 per axis and <=8 MP")
    render_policy = request["renderComparison"]
    _fields(render_policy, {"maxChannelDelta", "maxDifferentPixels"}, "Render comparison")
    _require(type(render_policy["maxChannelDelta"]) is int and 0 <= render_policy["maxChannelDelta"] <= 3
             and type(render_policy["maxDifferentPixels"]) is int
             and 0 <= render_policy["maxDifferentPixels"] <= render_size["width"] * render_size["height"] // 10000,
             "Render quantization is bounded to delta 0..3 and at most 0.01% of the fixed viewport")
    output = safe(out)
    inputs = [project, safe(request_path), atlas_path, metrics_path, safe(generation_pin["path"])]
    _require(not output.exists() and all(not output.is_relative_to(p) and not p.is_relative_to(output) for p in inputs), "Output must be fresh and disjoint from all inputs")
    output.mkdir(parents=True)
    staged = output / "UnityProject"
    for relative, row in sorted(files.items()):
        _copy(project / relative, staged / relative, row["sha256"])
    # Outside Assets, so Unity cannot import evidence as runtime resources.
    for name, path, digest in (("generation-receipt.json", safe(generation_pin["path"]), generation_pin["sha256"]),
                               ("original-metrics.json", metrics_path, generation["metricsSha256"]),
                               ("original-atlas.png", atlas_path, generation["atlasSha256"])):
        _copy(path, output / "Inputs" / name, digest)
    cropped_path = output / "Inputs/cropped-atlas.png"
    crop.save(cropped_path, format="PNG", compress_level=9)
    with Image.open(cropped_path) as decoded:
        _require(decoded.mode == "RGBA" and hashlib.sha256(decoded.tobytes()).hexdigest() == pixels_sha, "PNG encoding changed retained pixels")
    helper = Path(__file__).parents[1] / "targets/UnityFontAtlasCompaction.cs"
    helper_bytes = helper.read_bytes()
    emitted = {_HELPER: helper_bytes, _HELPER + ".meta": _meta("script", _HELPER)}
    for directory in ("Assets/GreaFontAtlasCompaction", "Assets/GreaFontAtlasCompaction/Editor"):
        emitted[directory + ".meta"] = _meta("folder", directory)
    for relative, raw in emitted.items():
        _write(staged / relative, raw)
    native = {
        "schema": _SCHEMA, "status": "prepared", "projectRoot": str(staged),
        "requestSha256": expected_request, "fontPath": font_path, "fontGuid": font["guid"],
        "fontSha256Before": files[font_path]["sha256"], "files": list(files.values()),
        "generationReceiptSha256": generation_pin["sha256"],
        "metricsPath": str(output / "Inputs/original-metrics.json"), "metricsSha256": generation["metricsSha256"],
        "originalAtlasPath": str(output / "Inputs/original-atlas.png"), "originalAtlasSha256": generation["atlasSha256"],
        "croppedAtlasPath": str(cropped_path), "croppedAtlasSha256": _sha(cropped_path),
        "retainedPixelsSha256": pixels_sha, "width": crop.width, "height": crop.height, "prefabs": prefabs,
        "renderWidth": render_size["width"], "renderHeight": render_size["height"],
        "renderComparison": render_policy,
        "helperFiles": [{"path": rel, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
                        for rel, raw in sorted(emitted.items())],
        "readbackPath": str(output / "native-readback.json"), "baselinePath": str(output / "native-baseline.json"),
    }
    native_sha = _write(output / "native-request.json", encoded(native))
    stage = {
        "schema": _SCHEMA, "status": "prepared", "sourceProject": str(project),
        "requestSha256": expected_request, "nativeRequestSha256": native_sha,
        "helperSha256": hashlib.sha256(helper_bytes).hexdigest(), "sourceFiles": list(files.values()),
        "fontPath": font_path, "fontGuid": font["guid"], "target": request["target"],
        "glyphCount": len(metrics["glyphs"]), "renderComparison": render_policy,
        "nativeImport": "not_run", "independentReopen": "not_run",
        "sourceCandidateModified": False, "newGlyphs": [], "removedGlyphs": [],
        "glyphPixelsResampled": False, "faceChanged": False,
    }
    stage_sha = _write(output / "stage.json", encoded(stage))
    # Recheck the full read set after preparation; never claim immutable inputs
    # solely because each individual copy matched a moment earlier.
    _file_rows(project, request["files"])
    _pinned(request_path, expected_request, "compaction request")
    return dict(stage, output=str(output), projectRoot=str(staged), stageSha256=stage_sha,
                nativeRequestPath=str(output / "native-request.json"), nativeRequestSha256=native_sha,
                executeMethod="Grea.NativeEditor.UnityFontAtlasCompaction.Run",
                nativePhases=["apply", "verify"], nativeReadback="not_run")


def finish(stage_dir, expected_stage, readback_path, expected_readback, out):
    """Freeze a new candidate only after native apply and independent reopen."""
    root = safe(stage_dir)
    stage = _document(root / "stage.json", expected_stage, "font stage")
    _require(stage.get("schema") == _SCHEMA and stage.get("status") == "prepared", "Unsupported font stage")
    native = _document(root / "native-request.json", stage.get("nativeRequestSha256"), "native request")
    readback = _document(readback_path, expected_readback, "native readback")
    _require(safe(readback_path) == root / "native-readback.json", "Readback must belong to this stage")
    _require(readback.get("schema") == _SCHEMA and readback.get("status") == "verified"
             and readback.get("phase") == "independent_reopen"
             and readback.get("nativeRequestSha256") == stage["nativeRequestSha256"], "Independent native reopen has not passed")
    required_truth = ("glyphPixelsPreserved", "glyphMetricsPreserved", "nativeUvTransformVerified", "fontIdentityPreserved",
                      "fontPropertiesPreserved", "materialPropertiesPreserved", "prefabBytesPreserved", "renderComparisonPassed")
    _require(all(readback.get(key) is True for key in required_truth), "Native font preservation checks are incomplete")
    _require(type(readback.get("exactPixels")) is bool
             and readback.get("sameFramePixelsPreserved") is readback["exactPixels"], "Exact image equality must be reported honestly")
    _require(readback.get("glyphCount") == stage["glyphCount"] and readback.get("width") == stage["target"]["width"]
             and readback.get("height") == stage["target"]["height"], "Native glyph count or atlas geometry differs")
    _require(readback.get("fontPath") == stage["fontPath"] and readback.get("fontGuid") == stage["fontGuid"], "Native font identity differs")
    baseline = _document(root / "native-baseline.json", readback.get("baselineSha256"), "native baseline")
    _require(baseline.get("nativeRequestSha256") == stage["nativeRequestSha256"]
             and baseline.get("status") == "applied_pending_reopen", "Native baseline does not bind this applied crop")
    _require(type(baseline.get("editorProcessId")) is int and baseline["editorProcessId"] > 0
             and type(readback.get("editorProcessId")) is int and readback["editorProcessId"] > 0
             and baseline["editorProcessId"] != readback["editorProcessId"], "An independent Editor process is required")
    _verify_render_comparison(root, native, readback)
    project = root / "UnityProject"
    allowed = {r["path"] for r in stage["sourceFiles"] + native["helperFiles"]}
    actual = set()
    for directory in _ROOTS:
        for parent, dirs, names in os.walk(project / directory, followlinks=False):
            _require(all(not (Path(parent) / name).is_symlink() for name in dirs + names), "Symbolic member in native stage")
            actual.update((Path(parent) / name).relative_to(project).as_posix() for name in names)
    _require(actual == allowed, "Native stage contains undeclared project additions or removals")
    for row in native["helperFiles"]:
        _pinned(project / row["path"], row["sha256"], "native helper")
    inventory = []
    for row in stage["sourceFiles"]:
        path = project / row["path"]
        digest = readback.get("fontSha256After") if row["path"] == stage["fontPath"] else row["sha256"]
        _pinned(path, digest, row["path"], maximum=512 * 1024 * 1024)
        inventory.append({"path": row["path"], "sha256": digest, "bytes": path.stat().st_size, "owner": "generated"})
    # Newly imported folders/metas or evidence cannot silently enter the result.
    output = safe(out)
    _require(not output.exists() and not output.is_relative_to(root) and not root.is_relative_to(output), "Final output must be new and outside its native stage")
    output.mkdir(parents=True)
    for row in inventory:
        _copy(project / row["path"], output / row["path"], row["sha256"])
    report = dict(stage, status="verified_lossless_atlas_compaction", sourceStageSha256=expected_stage,
                  nativeReadbackSha256=expected_readback, nativeImport="verified", independentReopen="verified",
                  exactPixels=readback["exactPixels"], renderComparisonPassed=True,
                  renderDifferences=readback["renderDifferences"],
                  targetPlayer="not_run", fullGameAcceptance="not_run", files=inventory)
    report_sha = _write(output / "font-atlas-compaction.json", encoded(report))
    # The declaration remains a candidate inventory, not whole-game acceptance.
    evidence_path = output / "font-atlas-compaction.json"
    manifest_files = inventory + [{"path": "font-atlas-compaction.json", "sha256": report_sha,
                                   "bytes": evidence_path.stat().st_size, "owner": "generated"}]
    manifest = {"schemaVersion": 1, "targetProfile": UNITY_PROFILE,
                "namespace": "font-atlas-compaction/" + stage["requestSha256"], "files": manifest_files,
                "nativeFontAtlasCompaction": {"receipt": "font-atlas-compaction.json", "sha256": report_sha,
                                               "nativeReadbackSha256": expected_readback}}
    manifest_sha = _write(output / "manifest.json", encoded(manifest))
    return {"status": report["status"], "output": str(output), "manifestSha256": manifest_sha,
            "receiptSha256": report_sha, "fontAssetSha256": readback["fontSha256After"],
            "exactPixels": readback["exactPixels"], "renderComparisonPassed": True,
            "nativeImport": "verified", "independentReopen": "verified", "targetPlayer": "not_run"}


def _verify_render_comparison(root, native, readback):
    rows = readback.get("renderDifferences")
    names = ["glyphs", *native["prefabs"]]
    _require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
             and [row.get("name") for row in rows] == names, "Every fixed native render probe is required")
    exact = True
    for row in rows:
        leaf = hashlib.sha256(row["name"].encode()).hexdigest()[:16] + ".png"
        paths = [root / "renders" / phase / leaf for phase in ("before", "reopen")]
        _require(all(safe(p).is_file() and p.stat().st_size <= 64 * 1024 * 1024 for p in paths), "Native render PNG is absent or oversized")
        with Image.open(paths[0]) as before, Image.open(paths[1]) as after:
            size = (native["renderWidth"], native["renderHeight"])
            _require(before.format == after.format == "PNG" and before.mode == after.mode == "RGBA"
                     and before.size == after.size == size, "Native probe format or fixed viewport differs")
            _require(hashlib.sha256(before.tobytes()).hexdigest() == row.get("beforePixelsSha256")
                     and hashlib.sha256(after.tobytes()).hexdigest() == row.get("afterPixelsSha256"), "Native render pixel hash differs")
            difference = ImageChops.difference(before, after)
            maximum = max(pair[1] for pair in difference.getextrema())
            bands = difference.split(); mask = bands[0]
            for band in bands[1:]:
                mask = ImageChops.lighter(mask, band)
            count = size[0] * size[1] - mask.histogram()[0]
            policy = native["renderComparison"]
            _require(row.get("differentPixels") == count and row.get("maxChannelDelta") == maximum
                     and row.get("pixelCount") == size[0] * size[1]
                     and row.get("maxAllowedDifferentPixels") == policy["maxDifferentPixels"]
                     and row.get("maxAllowedChannelDelta") == policy["maxChannelDelta"], "Native render difference observation differs")
            _require(row.get("renderComparisonPassed") is True and row.get("exactPixels") is (count == 0)
                     and count <= policy["maxDifferentPixels"] and count <= size[0] * size[1] // 10000
                     and maximum <= policy["maxChannelDelta"], "Native raster differences exceed the explicit quantization policy")
            exact = exact and count == 0
    _require(readback["exactPixels"] is exact, "Overall exact image equality differs from actual PNG pixels")
