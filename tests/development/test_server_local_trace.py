import hashlib
import json

import pytest

from grea.development.server_local_trace import CONTRACT, verify


def fixture_events(tmp_path):
    manifest = tmp_path / "scenario.json"
    manifest.write_text(json.dumps(dict(schemaVersion=1, steps=[
        dict(id="retry", method="GET", path="/version", response=dict(status=503)),
        dict(id="ready", method="GET", path="/version", response=dict(status=200)),
    ])))
    rows = [
        dict(event="ready", contract=CONTRACT, schemaVersion=1, origin="http://127.0.0.1:53120",
             manifestSha256=hashlib.sha256(manifest.read_bytes()).hexdigest(), steps=2),
        dict(event="request", stepId="retry", outcome="request_mismatch", status=409),
        dict(event="request", stepId="retry", outcome="served", status=503),
        dict(event="request", stepId="ready", outcome="served", status=200),
        dict(event="stopped", consumed=2, steps=2),
    ]
    return manifest, rows


def write_trace(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def test_complete_trace_counts_expected_failures_as_served(tmp_path):
    manifest, rows = fixture_events(tmp_path)
    trace = write_trace(tmp_path / "requests.jsonl", rows)
    result = verify(manifest, trace)
    assert result["traceSha256"] == hashlib.sha256(trace.read_bytes()).hexdigest()
    assert result["served"] == [dict(stepId="retry", status=503), dict(stepId="ready", status=200)]
    assert result["rejected"] == {"request_mismatch": 1}


@pytest.mark.parametrize(("change", "message"), [
    ("remote", "loopback"),
    ("digest", "supplied manifest"),
    ("order", "configured step"),
    ("status", "configured step"),
    ("rejection", "rejection event"),
    ("counter", "stopped event"),
    ("partial", "1 of 2"),
    ("trailing", "after shutdown"),
    ("missing", "no stopped event"),
])
def test_inconsistent_receipts_fail(change, message, tmp_path):
    manifest, rows = fixture_events(tmp_path)
    if change == "remote":
        rows[0]["origin"] = "http://example.invalid:53120"
    elif change == "digest":
        manifest.write_bytes(manifest.read_bytes() + b"\n")
    elif change == "order":
        rows[2], rows[3] = rows[3], rows[2]
    elif change == "status":
        rows[2]["status"] = 200
    elif change == "rejection":
        rows[1]["stepId"] = "ready"
    elif change == "counter":
        rows[-1]["consumed"] = 1
    elif change == "partial":
        del rows[3]
        rows[-1]["consumed"] = 1
    elif change == "trailing":
        rows.append(rows[2])
    elif change == "missing":
        rows.pop()
    with pytest.raises(ValueError, match=message):
        verify(manifest, write_trace(tmp_path / "requests.jsonl", rows))
