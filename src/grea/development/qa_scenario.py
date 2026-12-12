"""Bounded UI scenarios over an explicit input/observation adapter.

This layer does not launch processes, inject inputs, mutate game state or invent
business assertions. Consumers retain qa_runtime and qa_virtual_pointer ownership.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import sys
import time

from PIL import Image, ImageStat, ImageChops
from grea.kernel.io import load

IDENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")


def _number(value, minimum, maximum):
    return type(value) in (int, float) and math.isfinite(value) and minimum <= value <= maximum


def _predicate(row):
    return (isinstance(row.get("condition"), str) and bool(row["condition"])
            and type(row.get("equals")) in (int, bool, str, float)
            and (type(row["equals"]) != float or math.isfinite(row["equals"])))


def _matches(values, rule):
    actual = values[rule["condition"]]
    return type(actual) is type(rule["equals"]) and actual == rule["equals"]


def validate(doc):
    if (not isinstance(doc, dict) or set(doc) - {"viewport"} != {"schemaVersion", "id", "steps"}
            or type(doc["schemaVersion"]) is not int or doc["schemaVersion"] != 1):
        raise ValueError("Expected closed version-1 scenario")
    if "viewport" in doc:
        viewport = doc["viewport"]
        if (not isinstance(viewport, dict) or set(viewport) != {"width", "height"}
                or not all(type(edge) is int and edge > 0 for edge in viewport.values())
                or viewport["width"] * viewport["height"] > 40_000_000):
            raise ValueError("Expected bounded integer viewport width and height")
    if not isinstance(doc["id"], str) or not IDENT.fullmatch(doc["id"]):
        raise ValueError("Invalid scenario identity")
    if not isinstance(doc["steps"], list) or not 1 <= len(doc["steps"]) <= 100:
        raise ValueError("Expected 1..100 scenario steps")
    ids, captures = set(), set()
    held = False
    for row in doc["steps"]:
        if not isinstance(row, dict) or not {"id", "action", "timeoutSeconds"} <= set(row):
            raise ValueError("Step identity, action and timeout required")
        name, action = row["id"], row["action"]
        if not isinstance(name, str) or not IDENT.fullmatch(name) or name in ids:
            raise ValueError("Step identities must be safe and unique")
        ids.add(name)
        if not _number(row["timeoutSeconds"], .01, 120):
            raise ValueError("Step timeout must be finite and in [.01,120]")
        fields = {"id", "action", "timeoutSeconds"}
        if action in ("wait", "assert"):
            fields |= {"condition", "equals"}
            if not isinstance(row.get("condition"), str) or not row["condition"] or "equals" not in row or type(row["equals"]) not in (str, bool, int, float):
                raise ValueError("Explicit observation and scalar expectation required")
            if isinstance(row["equals"], float) and not math.isfinite(row["equals"]):
                raise ValueError("Expectation must be finite")
            if action == "wait":
                fields.add("stableSeconds")
                if not _number(row.get("stableSeconds", 0), 0, 10) or row.get("stableSeconds", 0) >= row["timeoutSeconds"]:
                    raise ValueError("Stable wait must fit inside its deadline")
        elif action == "hold-until":
            fields |= {"condition", "equals", "target", "retargetPixels", "maxInputs", "modal"}
            if held or not _predicate(row) or not isinstance(row.get("target"), str) or not row["target"]:
                raise ValueError("A hold-until step starts released and needs an observation and a target")
            if type(row.get("maxInputs")) != int or not 1 <= row["maxInputs"] <= 500 or not _number(row.get("retargetPixels"), 1, 1000):
                raise ValueError("Expected bounded input count and screen-pixel retarget distance")
            modal = row.get("modal")
            if not isinstance(modal, dict) or (set(modal) - {"stallSeconds"}) != {"condition", "equals", "identity", "targets"} or not _predicate(modal):
                raise ValueError("Expected an explicit modal condition, identity and ordered targets")
            if "stallSeconds" in modal and not _number(modal["stallSeconds"], .05, row["timeoutSeconds"]):
                raise ValueError("Modal stall timeout must fit within the step deadline")
            targets = modal["targets"]
            if (not isinstance(modal["identity"], str) or not modal["identity"] or not isinstance(targets, list)
                    or not 1 <= len(targets) <= 16 or not all(isinstance(k, str) and k for k in targets) or len(set(targets)) != len(targets)):
                raise ValueError("Invalid modal identity or target list")
        elif action == "ugui-edit":
            fields |= {"target", "actions"}
            if held or not isinstance(row.get("target"), str) or not row["target"]:
                raise ValueError("uGUI key events require a released pointer and an explicit visible field target")
            from .legacy_ui_text import build_legacy_ui_text_request
            try:
                build_legacy_ui_text_request("0000000000000001", row.get("actions"))
            except Exception as error:
                raise ValueError("Invalid bounded uGUI key-event actions") from error
        elif action in ("click", "drag", "press"):
            if held:
                raise ValueError("Release the held pointer before another input gesture")
            if action == "press":
                held = True
            fields.add("target")
            if not isinstance(row.get("target"), str) or not row["target"]:
                raise ValueError("Input target required")
            if action == "drag":
                fields.add("destination")
                if not isinstance(row.get("destination"), str) or not row["destination"]:
                    raise ValueError("Drag destination required")
        elif action == "invoke":
            fields |= {"target", "args"}
            args = row.get("args", [])
            if (not isinstance(row.get("target"), str) or not re.fullmatch(r"[A-Za-z_][\w.]*\.[A-Za-z_]\w*", row["target"])
                    or not isinstance(args, list) or len(args) > 8 or not all(isinstance(v, str) and len(v) <= 4096 for v in args)):
                raise ValueError("Invoke needs a Namespace.Type.Method target and at most 8 string arguments")
        elif action == "release":
            if not held:
                raise ValueError("Release requires a preceding press")
            held = False
        elif action == "capture":
            captures.add(name)
        elif action == "capture-sequence":
            fields |= {"frames", "fps", "crop", "target", "startPath", "startFrames", "track", "members", "images", "timeScale",
                       "pace", "unscaledClock", "invoke", "invokeArgs"}
            if held:
                raise ValueError("Release the held pointer before a frame sequence")
            if type(row.get("frames")) is not int or not 1 <= row["frames"] <= 3600 or type(row.get("fps", 60)) is not int or not 1 <= row.get("fps", 60) <= 240:
                raise ValueError("Frame sequence needs 1..3600 integer frames at 1..240 integer fps")
            crop = row.get("crop")
            if crop is not None and (not isinstance(crop, list) or len(crop) != 4 or not all(_number(v, 0, 100000) for v in crop)
                                     or crop[0] >= crop[2] or crop[1] >= crop[3]):
                raise ValueError("Sequence crop must be [xMin, yMin, xMax, yMax] in screen pixels")
            for key in ("target", "startPath"):
                if key in row and (not isinstance(row[key], str) or not row[key]):
                    raise ValueError("Sequence target and startPath name hierarchy paths")
            if "startFrames" in row and (type(row["startFrames"]) is not int or not 1 <= row["startFrames"] <= 3600):
                raise ValueError("startFrames must be 1..3600")
            for key in ("track", "members"):
                if key in row and (not isinstance(row[key], list) or not row[key] or not all(isinstance(v, str) and v for v in row[key])):
                    raise ValueError("Sequence track and members are non-empty lists of strings")
            if row.get("images", True) is not True and (row.get("images") is not False or "track" not in row):
                raise ValueError("A sequence without images needs track paths")
            if "timeScale" in row and not _number(row["timeScale"], 0.0001, 100):
                raise ValueError("Sequence timeScale must be in (0, 100]")
            if "invoke" in row and (not isinstance(row["invoke"], str) or "target" in row
                                    or not all(isinstance(v, str) for v in row.get("invokeArgs", []))):
                raise ValueError("Sequence invoke names a QA hook, takes string invokeArgs and excludes target")
            if "pace" in row and not isinstance(row["pace"], bool) or row.get("unscaledClock", "dotween") != "dotween":
                raise ValueError("Sequence pace is a boolean and unscaledClock is 'dotween'")
        elif action == "assert-image":
            fields |= {"capture", "region", "minNonBlackFraction", "minStddev"}
            if row.get("capture") not in captures:
                raise ValueError("Image assertion must reference an earlier capture")
            region = row.get("region")
            if not isinstance(region, list) or len(region) != 4 or not all(_number(v, 0, 1) for v in region) or region[0] >= region[2] or region[1] >= region[3]:
                raise ValueError("Image region must be a nonempty normalized rectangle")
            if not _number(row.get("minNonBlackFraction"), 0, 1) or not _number(row.get("minStddev"), 0, 255):
                raise ValueError("Explicit finite image thresholds required")
        else:
            raise ValueError("Unsupported scenario action")
        if set(row) - fields:
            raise ValueError("Unknown step fields")
    if held:
        raise ValueError("Scenario must release its held pointer")
    if sum(row["timeoutSeconds"] for row in doc["steps"]) > 1800:
        raise ValueError("Scenario budget exceeds 1800 seconds")
    return doc


def read_scenario(path, expected_sha256):
    with Path(path).open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024 or hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("Scenario size or pinned SHA-256 mismatch")
    return validate(load(raw, max_nodes=10000))


def image_metrics(path, region):
    path = Path(path)
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("Capture exceeds image byte budget")
    with Image.open(path) as source:
        if source.format != "PNG" or source.width * source.height > 40_000_000:
            raise ValueError("Expected bounded PNG capture")
        width, height = source.size
        box = tuple(int(v * (width if i % 2 == 0 else height)) for i, v in enumerate(region))
        if box[0] == box[2] or box[1] == box[3]:
            raise ValueError("Image region has no pixels")
        sample = source.convert("RGB").crop(box)
        r, g, b = sample.split()
        histogram = ImageChops.lighter(ImageChops.lighter(r, g), b).histogram()
        return {"width": width, "height": height, "region": region,
                "nonBlackFraction": sum(histogram[9:]) / (sample.width * sample.height),
                "stddev": max(ImageStat.Stat(sample).stddev),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _hold_until(step, adapter, observe, deadline, row, clock, sleep):
    """Follow the named visible target. Answer each observed modal instance at most once."""
    events = row["inputs"] = []
    holding = False
    answered = set()
    last_modal = None
    modal_since = 0
    position = None
    modal = step["modal"]

    def send(operation, target=None, identity=None):
        nonlocal holding
        if len(events) >= step["maxInputs"]:
            raise RuntimeError("Hold-until input budget exhausted")
        if operation == "press":
            holding = True  # A failed admission may already have reached the input device.
        event = {"operation": operation, "target": target}
        if identity is not None:
            event["modalId"] = identity
        events.append(event)
        if operation == "release":
            event["receipt"] = adapter.release(deadline)
            holding = False
        else:
            event["receipt"] = getattr(adapter, operation)(target, deadline)

    try:
        while clock() < deadline:
            state = observe(deadline, row)
            if clock() >= deadline:
                break
            values = state["values"]
            if _matches(values, step):
                if holding:
                    send("release")
                return state
            targets = {t["id"]: t for t in state["targets"]}
            if len(targets) != len(state["targets"]):
                raise ValueError("Ambiguous input target identity")
            if _matches(values, modal):
                if holding:
                    send("release")
                    continue  # Re-observe modal identity and hit targets after releasing.
                identity = values[modal["identity"]]
                if type(identity) not in (str, int) or identity == "":
                    raise ValueError("Missing modal instance identity")
                if identity != last_modal:
                    last_modal, modal_since = identity, clock()
                if "stallSeconds" in modal and clock() - modal_since >= modal["stallSeconds"]:
                    reason = "remained open after accepted input" if identity in answered else "has no ready top-hit target"
                    raise TimeoutError(f"Modal {identity!r} {reason}")
                if identity not in answered:
                    for target in modal["targets"]:
                        hit = targets[target]
                        if hit["ready"] and hit["topHit"]:
                            answered.add(identity)
                            send("click", target, identity)
                            modal_since = clock()
                            break
            else:
                last_modal = None
                target = step["target"]
                hit = targets[target]
                if hit["ready"] and hit["topHit"]:
                    point = (hit["x"], hit["y"])
                    if not all(type(x) in (int, float) and math.isfinite(x) for x in point):
                        raise ValueError("Invalid observed screen point")
                    if not holding or math.dist(point, position) >= step["retargetPixels"]:
                        send("move" if holding else "press", target)
                        position = point
                elif holding:
                    send("release")
            sleep(min(.05, max(0, deadline - clock())))
        raise TimeoutError("Hold-until goal was not observed before deadline")
    finally:
        if holding:
            primary_error = sys.exc_info()[1]
            try:
                row["pointerRelease"] = adapter.release(clock() + 5)
            except Exception as err:
                row["pointerReleaseError"] = f"{type(err).__name__}: {err}"
                if primary_error is None:
                    raise


def run_scenario(doc, adapter, output, *, clock=time.monotonic, sleep=time.sleep):
    """Adapter supplies observe/click/drag/capture; inputs must honor the deadline.

    observe(deadline) returns a fresh identity-bound snapshot containing a `values` map.
    If the scenario pins a viewport, snapshots also supply actual `width` and `height`.
    capture(name, deadline) returns a PNG path; copying it into output belongs here.
    No automatic retries, state setters or alternative input backends are used.
    """
    import shutil

    validate(doc)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    result = {"schemaVersion": 1, "scenarioId": doc["id"], "status": "running",
              "inputBoundary": adapter.input_boundary, "nativeDesktopInput": False,
              "visualBoundary": "Image metrics detect bounded rendering failures; human visual review remains separate",
              "steps": []}
    captures = {}
    viewport = doc.get("viewport")
    if viewport is not None:
        result["viewport"] = viewport

    def write():
        temporary = output / "result.json.tmp"
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", newline="\n")
        temporary.replace(output / "result.json")

    def observe(deadline, row):
        observation = adapter.observe(deadline)
        if viewport is not None:
            actual = {key: observation.get(key) for key in viewport}
            if not all(type(value) is int for value in actual.values()) or actual != viewport:
                row["viewportMismatch"] = {"expected": viewport, "observed": actual}
                row["observation"] = observation
                raise ValueError("Player viewport differs from the scenario viewport")
        return observation

    def capture(name, deadline, row, *, check_viewport=True):
        source = Path(adapter.capture(name, deadline))
        target = output / (name + ".png")
        if source.resolve() != target.resolve():
            shutil.copyfile(source, target)
        if viewport is not None and check_viewport:
            with Image.open(target) as image:
                dimensions = {"width": image.width, "height": image.height}
                if image.format != "PNG" or dimensions != viewport:
                    row["screenshot"] = target.name
                    row["captureMismatch"] = {"expected": viewport, "observed": dimensions, "format": image.format}
                    raise ValueError("Captured frame is not a PNG matching the scenario viewport")
        return target

    held = False
    for step in doc["steps"]:
        started = clock(); deadline = started + step["timeoutSeconds"]
        row = {"id": step["id"], "action": step["action"], "status": "running"}
        result["steps"].append(row); write()
        try:
            action = step["action"]
            observation = None
            if viewport is not None and action not in ("wait", "assert", "hold-until"):
                observe(deadline, row)
                if clock() >= deadline:
                    raise TimeoutError("Viewport preflight exceeded the step deadline")
            if action in ("wait", "assert"):
                stable = None
                while True:
                    observation = observe(deadline, row)
                    actual = observation["values"][step["condition"]]
                    equal = type(actual) is type(step["equals"]) and actual == step["equals"]
                    if equal:
                        stable = clock() if stable is None else stable
                        if clock() - stable >= step.get("stableSeconds", 0):
                            break
                    else:
                        stable = None
                    if action == "assert":
                        raise AssertionError(f"{step['condition']}: expected {step['equals']!r}, observed {actual!r}")
                    if clock() >= deadline:
                        raise TimeoutError("Observation deadline exceeded")
                    sleep(min(.05, max(0, deadline - clock())))
            elif action == "hold-until":
                observation = _hold_until(step, adapter, observe, deadline, row, clock, sleep)
            elif action == "click":
                row["input"] = adapter.click(step["target"], deadline)
            elif action == "ugui-edit":
                method = getattr(adapter, "ugui_edit", None)
                if not callable(method):
                    raise NotImplementedError("Consumer adapter does not support explicitly declared uGUI key events")
                row["input"] = method(step["target"], step["actions"], deadline)
            elif action == "press":
                held = True  # Admission can be ambiguous; failure cleanup still releases.
                row["input"] = adapter.press(step["target"], deadline)
            elif action == "invoke":
                method = getattr(adapter, "invoke", None)
                if not callable(method):
                    raise NotImplementedError("Consumer adapter does not support project QA hooks")
                row["result"] = method(step["target"], step.get("args", []), deadline)
            elif action == "release":
                row["input"] = adapter.release(deadline)
                held = False
            elif action == "drag":
                row["input"] = adapter.drag(step["target"], step["destination"], deadline)
            elif action == "capture-sequence":
                method = getattr(adapter, "capture_sequence", None)
                if not callable(method):
                    raise NotImplementedError("Consumer adapter does not support frame sequences")
                sequence = method(step["id"], step, deadline)
                row["sequence"] = {k: sequence.get(k) for k in ("name", "fps", "requestedFrames", "click", "start", "waitedFrames",
                                                                 "firstFrame", "realSeconds", "intervals", "folder", "track",
                                                                 "stateNodes", "images", "pace", "timeScale", "unscaledClock",
                                                                 "invoke", "invokeCompleted", "invokeResult")}
                row["sequence"]["frames"] = len(sequence.get("frames", []))
                if row["sequence"]["frames"] != step["frames"]:
                    raise RuntimeError("Frame sequence ended early")
            elif action == "capture":
                captures[step["id"]] = capture(step["id"], deadline, row)
                row["screenshot"] = captures[step["id"]].name
            elif action == "assert-image":
                metrics = image_metrics(captures[step["capture"]], step["region"])
                row["imageMetrics"] = metrics
                if metrics["nonBlackFraction"] < step["minNonBlackFraction"] or metrics["stddev"] < step["minStddev"]:
                    raise AssertionError("Captured region failed the explicit image thresholds")
            if clock() > deadline:
                raise TimeoutError("Action exceeded its step deadline")
            row["observation"] = observation if observation is not None else observe(deadline, row)
            row["status"] = "passed"
        except Exception as error:
            row.update(status="failed", error=f"{type(error).__name__}: {error}")
            result["status"] = "failed"
            if held:
                try:
                    row["pointerRelease"] = adapter.release(clock() + 5)
                except Exception as release_error:
                    row["pointerReleaseError"] = f"{type(release_error).__name__}: {release_error}"
            if "observation" not in row:
                try:
                    row["observation"] = adapter.observe(clock() + 1)
                except Exception as evidence_error:
                    row["observationError"] = type(evidence_error).__name__
            try:
                row["failureScreenshot"] = capture("failure", clock() + 5, row, check_viewport=False).name
            except Exception as evidence_error:
                row["captureError"] = type(evidence_error).__name__
            row["seconds"] = clock() - started; write()
            return result
        row["seconds"] = clock() - started; write()
    result["status"] = "passed"; write()
    return result
