"""The gallery keeps apart what was looked at, what is newer, and what somebody said about which version."""
import http.client
import json
import subprocess
import sys
import threading
import urllib.parse
import urllib.request

import pytest

from grea.development import gallery
from grea.kernel.errors import DevelopmentError


@pytest.fixture
def pond(tmp_path):
    site = tmp_path / "pond"
    site.mkdir()
    (site / "index.html").write_text("<p>pond</p>", encoding="utf-8")
    (site / "water.js").write_text("1", encoding="utf-8")
    return site


def test_the_same_content_is_no_new_version(tmp_path, pond):
    root = tmp_path / "gallery"
    assert gallery.put(root, "pond", source=pond, title="Pond")["version"] == 1
    assert not gallery.put(root, "pond", source=pond, note="again")["newVersion"]
    (pond / "water.js").write_text("2", encoding="utf-8")
    assert gallery.listed(root)["outdated"] == ["pond"]
    assert gallery.put(root, "pond", source=pond)["version"] == 2
    assert gallery.listed(root)["outdated"] == []


def test_a_new_version_of_something_decided_has_to_be_checked_again(tmp_path, pond):
    root = tmp_path / "gallery"
    gallery.put(root, "pond", source=pond, title="Pond", state="final")
    (pond / "water.js").write_text("2", encoding="utf-8")
    assert gallery.put(root, "pond", source=pond)["state"] == "check"


def test_three_versions_stay(tmp_path, pond):
    root = tmp_path / "gallery"
    for turn in range(5):
        (pond / "water.js").write_text(str(turn), encoding="utf-8")
        gallery.put(root, "pond", source=pond, title="Pond")
    assert sorted(path.name for path in (root / "things/pond").iterdir()) == ["3", "4", "5"]


@pytest.mark.parametrize("ident, options, code", [("../x", dict(title="x"), "GALLERY_ID"), ("x", {}, "GALLERY_NEW"), ("x", dict(title="x", page="other.html"), "GALLERY_PAGE")])
def test_what_does_not_fit_is_refused(tmp_path, pond, ident, options, code):
    with pytest.raises(DevelopmentError) as error:
        gallery.put(tmp_path / "gallery", ident, source=pond, **options)
    assert error.value.code == code


def test_a_folder_with_other_things_does_not_become_a_gallery(tmp_path, pond):
    with pytest.raises(DevelopmentError) as error:
        gallery.put(tmp_path, "pond", source=pond, title="Pond")
    assert error.value.code == "GALLERY_FOLDER"


@pytest.fixture
def opened(tmp_path, pond):
    root = tmp_path / "gallery"
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    gallery.put(root, "pond", source=pond, title="<b>Pond</b>", state="look")
    made, address = gallery.server(root)
    thread = threading.Thread(target=made.serve_forever, daemon=True)
    thread.start()
    place = urllib.parse.urlsplit(address)

    def ask(path, method="GET", value=None, base=place.path, **headers):
        line = http.client.HTTPConnection("127.0.0.1", place.port, timeout=10)
        line.request(method, base + path, json.dumps(value) if value is not None else None, {"Content-Type": "application/json", **headers})
        reply = line.getresponse()
        return reply.status, reply.read()

    yield root, ask
    made.shutdown()
    made.server_close()
    thread.join()


def test_the_pages_open_and_titles_are_only_text(opened):
    _, ask = opened
    status, text = ask("")
    assert status == 200 and b"&lt;b&gt;Pond" in text and b"<b>Pond" not in text
    assert ask("see/pond")[0] == 200
    assert ask("thing/pond/1/water.js") == (200, b"1")
    assert ask("thing/pond/1/index.html", Range="bytes=3-6") == (206, b"pond")


@pytest.mark.parametrize("path", ["thing/pond/1/..%2f..%2f..%2f..%2fsecret.txt", "thing/pond/1/../../../remarks.jsonl", "thing/pond/9/index.html", "see/other", "gallery.json"])
def test_nothing_else_is_served(opened, path):
    assert opened[1](path)[0] == 404


def test_without_the_address_there_is_nothing(opened):
    _, ask = opened
    for base in ("/", "/x/"):
        assert ask("", base=base)[0] == 404
        assert ask("say", "POST", dict(id="pond"), base=base)[0] == 404


def test_a_verdict_belongs_to_the_version_that_was_seen(opened, pond):
    root, ask = opened
    said = dict(id="pond", version=1, name="Lin", text="clear water", verdict="accept")
    assert json.loads(ask("say", "POST", said)[1]) == dict(error=None)
    [row] = gallery.listed(root)["items"]
    assert row["verdict"]["isForThisVersion"] and row["verdict"]["text"] == "clear water"
    (pond / "water.js").write_text("2", encoding="utf-8")
    gallery.put(root, "pond", source=pond)
    told = gallery.listed(root)
    assert told["changedAfterVerdict"] == ["pond"] and not told["items"][0]["verdict"]["isForThisVersion"]


def test_the_command_prints_its_address_while_it_runs(tmp_path, pond):
    root = tmp_path / "gallery"
    gallery.put(root, "pond", source=pond, title="Pond")
    run = subprocess.Popen([sys.executable, "-m", "grea.cli", "evidence", "gallery-serve", "--gallery", str(root)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    late = threading.Timer(60, run.kill)
    late.start()
    try:
        address = run.stderr.readline().strip()
        with urllib.request.urlopen(address, timeout=10) as reply:
            assert "Pond" in reply.read().decode()
    finally:
        late.cancel()
        run.terminate()
        run.communicate(timeout=20)


@pytest.mark.parametrize("change", [dict(verdict="return", text=""), dict(name=""), dict(version=7), dict(id="other"), dict(text="x" * 2001), dict(verdict="maybe"), dict(text=5)])
def test_an_incomplete_remark_is_not_kept(opened, change):
    root, ask = opened
    said = dict(id="pond", version=1, name="Lin", text="fine", verdict="") | change
    assert json.loads(ask("say", "POST", said)[1])["error"]
    assert not (root / "remarks.jsonl").exists()
