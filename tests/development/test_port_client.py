"""A client that answers questions on a test port is played like the original in the browser.

The self-made web page stands behind the port here, so the same steps have to give the same run."""
import base64
import json
import tempfile
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from grea.development.port import client, compare, original
from grea.host.browser import Browser, find_browser
from grea.kernel.errors import DevelopmentError

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/port"
SCENARIO = ROOT / "tools/unity/fixtures/step-runner/scenarios/record.json"


class Port(BaseHTTPRequestHandler):
    browser = None

    def do_POST(self):
        line = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
        name, _, rest = line.partition(" ")
        answer = b"ok"
        if name == "js":
            value = self.browser.call("Runtime.evaluate", expression=rest, returnByValue=True)["result"].get("value")
            answer = str("" if value is None else value).encode("utf-8")
        elif name == "touch":
            kind, x, y = rest.split(" ")
            self.browser.call("Input.dispatchTouchEvent", type="touch" + kind.capitalize(), touchPoints=[] if kind == "end" else [dict(x=float(x), y=float(y))])
        elif name == "shot":
            answer = base64.b64decode(self.browser.call("Page.captureScreenshot", format="png")["data"])
        elif name == "problems":
            answer = "2x a warning of the client".encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *_):
        pass


@pytest.mark.skipif(not find_browser(), reason="No Chrome, Edge or Chromium is installed")
def test_the_same_steps_through_a_test_port(tmp_path):
    quiet = type("Quiet", (SimpleHTTPRequestHandler,), {"log_message": lambda *_: None})
    site = ThreadingHTTPServer(("127.0.0.1", 0), partial(quiet, directory=FIXTURE))
    threading.Thread(target=site.serve_forever, daemon=True).start()
    url, adapter = f"http://127.0.0.1:{site.server_address[1]}/", [FIXTURE / "adapter.js"]
    assert original.play(url, SCENARIO, tmp_path / "old", start="empty", adapters=adapter, first_seconds=30)["status"] == "passed"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile, Browser(find_browser(), profile, (375, 667), lambda *_: None) as browser:
        browser.call("Emulation.setDeviceMetricsOverride", width=375, height=667, deviceScaleFactor=2, mobile=False)
        browser.call("Emulation.setTouchEmulationEnabled", enabled=True)
        browser.call("Page.navigate", url=url)
        browser.wait(1)
        port = HTTPServer(("127.0.0.1", 0), type("Bound", (Port,), {"browser": browser}))
        threading.Thread(target=port.serve_forever, daemon=True).start()
        # Text of the page that is no message of the game may hold any characters.
        result = client.play(f"http://127.0.0.1:{port.server_address[1]}/", SCENARIO, tmp_path / "new", start="empty", build="1", adapters=adapter, first_seconds=30)
        port.shutdown()
        port.server_close()
    site.shutdown()
    site.server_close()
    assert result["status"] == "passed", result
    run = json.loads((tmp_path / "new/run.json").read_text(encoding="utf-8"))
    assert run["client"] == "new" and run["viewport"] == [750, 1334] and run["problems"] == ["2x a warning of the client"]
    compared = compare.compare(tmp_path / "old", tmp_path / "new", tmp_path / "out")
    assert compared["status"] == "passed" and compared["messagesCompared"] == 1 and compared["gaps"] == [] and compared["picturesToLookAt"] == 0


def test_a_client_that_is_not_there(tmp_path):
    for address, code in (("http://example.com/", "PORT_ADDRESS"), ("http://127.0.0.1:9/", "PORT_CLIENT")):
        with pytest.raises(DevelopmentError) as error:
            client.play(address, SCENARIO, tmp_path / code, start="empty", build="1", first_seconds=0.1)
        assert error.value.code == code
