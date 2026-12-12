"""Read and verify the recorded order of a completed local HTTP fixture run."""

from collections import Counter
import re

from grea.kernel.io import load, read, sha


CONTRACT = "grea-local-http-fixture/1"
STEP_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
LOCAL_ORIGIN = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})")
REJECTIONS = {
    "unexpected_request": (409, True),
    "invalid_request_json": (400, True),
    "request_mismatch": (409, True),
    "request_read_failed": (400, False),
    "request_too_large": (413, False),
    "steps_complete": (409, False),
}


def manifest_steps(raw):
    """Read the manifest fields the trace can independently corroborate."""
    document = load(raw)
    if not isinstance(document, dict) or type(document.get("schemaVersion")) is not int or document["schemaVersion"] != 1:
        raise ValueError("Expected a version 1 HTTP fixture manifest")
    steps = document.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 256:
        raise ValueError("Expected 1 to 256 HTTP fixture steps")
    expected = {}
    for step in steps:
        identity = step.get("id") if isinstance(step, dict) else None
        if not isinstance(identity, str) or not STEP_ID.fullmatch(identity) or identity in expected:
            raise ValueError("HTTP fixture steps must have unique IDs")
        reply = step.get("response")
        status = reply.get("status") if isinstance(reply, dict) else None
        if type(status) is not int or not 200 <= status <= 599:
            raise ValueError(f"HTTP fixture step {identity} has an invalid response status")
        expected[identity] = status
    return list(expected.items())


def trace_events(raw):
    for line_number, line in enumerate(raw.splitlines(), 1):
        try:
            row = load(line, max_nodes=80, max_depth=3)
        except ValueError as error:
            raise ValueError(f"Invalid fixture trace JSON on line {line_number}") from error
        if not isinstance(row, dict):
            raise ValueError(f"Expected an event object on fixture trace line {line_number}")
        yield line_number, row


def event_is(row, event, fields):
    return row.keys() == {"event", *fields} and row["event"] == event


def verify(manifest, trace):
    manifest_raw = read(manifest, 1 << 20)
    expected = manifest_steps(manifest_raw)
    manifest_sha256 = sha(manifest_raw)
    trace_raw = read(trace, 8 << 20)
    events = iter(trace_events(trace_raw))
    _, ready = next(events, (1, {}))
    if not event_is(ready, "ready", ("contract", "schemaVersion", "origin", "manifestSha256", "steps")):
        raise ValueError("Fixture trace must begin with one ready event")
    match = LOCAL_ORIGIN.fullmatch(ready["origin"]) if isinstance(ready["origin"], str) else None
    if not match or int(match[1]) > 65535:
        raise ValueError("Fixture trace origin must be an IPv4 loopback endpoint")
    if (ready["contract"] != CONTRACT or type(ready["schemaVersion"]) is not int or ready["schemaVersion"] != 1
            or ready["manifestSha256"] != manifest_sha256 or type(ready["steps"]) is not int
            or ready["steps"] != len(expected)):
        raise ValueError("Fixture ready event differs from the supplied manifest or contract")

    served = []
    rejected = Counter()
    for line_number, row in events:
        index = len(served)
        if row.get("event") == "stopped":
            if (not event_is(row, "stopped", ("consumed", "steps")) or type(row["consumed"]) is not int
                    or type(row["steps"]) is not int or row["consumed"] != index or row["steps"] != len(expected)):
                raise ValueError("Fixture stopped event does not match the request trace")
            if next(events, None) is not None:
                raise ValueError("Fixture trace contains events after shutdown")
            if index != len(expected):
                raise ValueError(f"Fixture stopped after {index} of {len(expected)} configured steps")
            return dict(schemaVersion=1, status="verified", contract=CONTRACT, origin=ready["origin"],
                        manifestSha256=manifest_sha256, traceSha256=sha(trace_raw), served=served,
                        rejected=dict(sorted(rejected.items())))

        identity, status = expected[index] if index < len(expected) else (None, None)
        fields = {"outcome", "status"}
        if "stepId" in row:
            fields.add("stepId")
        if not event_is(row, "request", fields) or type(row["status"]) is not int or not isinstance(row["outcome"], str):
            raise ValueError(f"Invalid fixture request event on line {line_number}")
        outcome = row["outcome"]
        if outcome == "served":
            if identity is None or row.get("stepId") != identity or row["status"] != status:
                raise ValueError(f"Fixture response disagrees with the configured step on line {line_number}")
            served.append(dict(stepId=identity, status=status))
            continue

        rule = REJECTIONS.get(outcome)
        if rule is None:
            raise ValueError(f"Unknown fixture request outcome on line {line_number}")
        expected_status, wants_id = rule
        valid_identity = identity is not None and row.get("stepId") == identity if wants_id else "stepId" not in row
        if (not valid_identity or row["status"] != expected_status
                or outcome == "steps_complete" and index < len(expected)):
            raise ValueError(f"Invalid fixture rejection event on line {line_number}")
        rejected[outcome] += 1

    raise ValueError("Fixture trace has no stopped event")
