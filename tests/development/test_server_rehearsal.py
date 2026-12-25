"""The parts of a rehearsal that need no Docker. The whole of it runs with examples/firefly-ferry/acceptance_release.py."""

import http.server
import threading
import time

import pytest
from jsonschema import Draft202012Validator

from grea.contracts.server_release import REHEARSAL, REHEARSAL_DOCUMENT
from grea.development import server_rehearsal as rehearsal


def test_changed_tables_include_those_that_only_one_side_has():
    assert rehearsal.changed({"a": "1", "b": "1", "c": "1"}, {"a": "1", "b": "2", "d": "1"}, {"c"}) == ["b", "d"]


def test_down_time_is_measured_from_outside():
    class Answer(http.server.BaseHTTPRequestHandler):
        code = 204

        def do_GET(self):
            self.send_response(self.code)
            self.end_headers()

        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    watch = rehearsal.Watch(f"http://127.0.0.1:{server.server_port}")
    watch.start()
    for Answer.code, seconds in ((204, 0.4), (503, 1.0), (429, 0.4)):  # 429: the server is there
        time.sleep(seconds)
    down = watch.stop()
    server.shutdown()
    assert 0.6 <= down <= 2


def test_the_report_is_valid_and_not_run_is_not_a_pass():
    titles = dict(rehearsal.TITLES)
    report = {"contract": REHEARSAL, "verdict": "incomplete", "createdUtc": "now", "machine": {"system": "Linux", "architecture": "amd64", "docker": "1", "note": "n"},
              "packages": {k: {"version": k, "sha256": "0"} for k in ("old", "new")}, "notes": ["note"],
              "steps": [{"id": "upgrade", "title": titles["upgrade"], "state": "passed", "message": "a|b\nc", "downSeconds": 3.1, "changedTables": ["x.y"]},
                        {"id": "notice", "title": titles["notice"], "state": "not_run", "message": "why"}]}
    Draft202012Validator(REHEARSAL_DOCUMENT).validate(report)
    text = rehearsal.markdown(report)
    assert "没有演练完整" in text and "| 升级 | 通过 | 3.1 秒 | x.y | a/b c |" in text and "| not_run |" in text


def test_a_container_is_not_called_a_server():
    assert "容器" in rehearsal.place("Linux", True) and "容器" not in rehearsal.place("Linux", False) and "Darwin" in rehearsal.place("Darwin", False)


def test_a_package_that_is_none_is_refused(tmp_path):
    import tarfile

    (tmp_path / "x").mkdir()
    with tarfile.open(tmp_path / "x.tar", "w") as archive:
        archive.add(tmp_path / "x", "x")
    with pytest.raises(ValueError, match="release-pack"):
        rehearsal.unpack(tmp_path / "x.tar", tmp_path / "out")
