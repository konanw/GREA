"""The suite only tests the server it has started itself."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from grea.development import qa_server_identity as identity

pytestmark = pytest.mark.skipif(os.name != "posix" or not Path(identity.LSOF).is_file(), reason="needs lsof, as macOS has it")

LISTEN = """
import socket, sys, time
server = socket.create_server((sys.argv[1], int(sys.argv[2])))
print(server.getsockname()[1], flush=True)
time.sleep(60)
"""


@pytest.fixture
def listen():
    started = []

    def start(host="127.0.0.1", port=0):
        process = subprocess.Popen([sys.executable, "-c", LISTEN, host, str(port)], stdout=subprocess.PIPE, text=True, start_new_session=True)
        started.append(process)
        return process.pid, int(process.stdout.readline())

    yield start
    for process in started:
        process.kill()
        process.wait()
        process.stdout.close()


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as probe:
        return probe.getsockname()[1]


@pytest.mark.parametrize("value, port", [("http://127.0.0.1:8080/x", 8080), ("ws://localhost", 80), ("127.0.0.1:9", 9), ("[::1]:77", 77),
                                         (5000, 5000), ("5000", 5000), ("http://example.com:80", None), (True, None), ("a:b", None), (70000, None)])
def test_only_addresses_of_this_computer_are_looked_at(value, port):
    assert identity.local_port(value) == port


def test_the_started_server_is_recognised(listen):
    group, port = listen()
    for ready in ({"url": f"http://127.0.0.1:{port}"}, {"port": port}, {"listen": f"127.0.0.1:{port}"}):
        assert identity.verify(ready, group) == dict(status="own", ports=[port])
    assert identity.verify({"game": {"ws": f"ws://localhost:{port}/play"}}, group, ["game.ws"])["status"] == "own"


def test_another_server_on_the_port_is_refused(listen):
    own, _ = listen()
    other, port = listen()
    with pytest.raises(identity.ForeignServer, match=f"Port {port} is used by another process .PID {other}"):
        identity.verify({"url": f"http://127.0.0.1:{port}"}, own)


def test_an_address_that_cannot_be_judged_is_not_called_checked(monkeypatch):
    monkeypatch.setattr(identity, "LISTEN_SECONDS", 0)
    assert identity.verify({"data": "/somewhere"}, 1)["status"] == "not_checked"
    port = free_port()
    assert identity.verify({"port": port}, 1)["status"] == "not_checked"
    with pytest.raises(identity.ForeignServer, match="does not listen"):  # The project said that this is the address.
        identity.verify({"port": port}, 1, ["port"])
    with pytest.raises(identity.ForeignServer, match="no local address at game.url"):
        identity.verify({"port": port}, 1, ["game.url"])
    monkeypatch.setattr(identity, "LSOF", "/nowhere/lsof")
    assert identity.verify({"port": port}, 1)["status"] == "not_checked"


def test_a_hidden_listener_that_answers_is_refused(listen, monkeypatch):
    own, _ = listen()
    _, port = listen()
    monkeypatch.setattr(identity, "LISTEN_SECONDS", 0)
    monkeypatch.setattr(identity, "listeners", lambda port: [])
    with pytest.raises(identity.ForeignServer, match="did not start"):
        identity.verify({"port": port}, own)


def test_a_report_of_a_taken_port_is_found_in_the_log(tmp_path):
    log = tmp_path / "server.log"
    assert not identity.taken(log)
    log.write_text("listen tcp 127.0.0.1:8080: bind: address already in use\n")
    assert identity.taken(log)
    log.write_text(json.dumps({"ready": True}))
    assert not identity.taken(log)
