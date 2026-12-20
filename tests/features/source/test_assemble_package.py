"""A game in parts: the main package, subpackages and downloaded bundles become one source directory."""

import json
from pathlib import Path

import pytest

from grea.features.source.assemble_package import assemble, current
from grea.kernel.errors import DevelopmentError

from recovery.test_package import wxpackage

SERVER = "https://cdn.example.org/game/"
KEY = "c0000000-0000-4000-8000-000000000000"
SETTINGS = ('window._CCSettings={platform:"wechatgame",remoteBundles:["shop","later"],server:"%s",hasResourcesBundle:!0,'
            'bundleVers:{shop:"aaaaa"},jsList:[]};' % SERVER)


def config(name, version):
    return json.dumps({"name": name, "importBase": "import", "nativeBase": "native", "uuids": [KEY], "deps": [], "redirect": [],
                       "paths": {"0": ["ui/shop", 0]}, "types": ["cc.Prefab"], "scenes": {}, "packs": {}, "debug": False,
                       "versions": {"import": [0, version], "native": [0, version]}})


def cache(folder, files):
    folder.mkdir()
    entries = {}
    for index, (url, text) in enumerate(files.items()):
        (folder / f"{index}.bin").write_text(text)
        entries[SERVER + url] = {"url": f"wxfile://usr/gamecaches/{index}.bin"}
    (folder / "cacheList.json").write_text(json.dumps({"files": entries}))
    return folder


@pytest.fixture
def game(tmp_path):
    packages = tmp_path / "packages"
    packages.mkdir()
    (packages / "main.wxapkg").write_bytes(wxpackage({"/game.js": b'cc.ENGINE_VERSION="2.4.11";' + SETTINGS.encode(), "/game.json": b"{}"}))
    (packages / "sub.wxapkg").write_bytes(wxpackage({"/subpackages/hall/game.js": b"hall()", "/game.json": b'{"other":1}'}))
    downloads = cache(tmp_path / "gamecaches", {
        "remote/shop/config.aaaaa.json": config("shop", "11111"), "remote/shop/config.00000.json": config("shop", "22222"),
        f"remote/shop/import/c0/{KEY}.11111.json": "[1]", f"remote/shop/import/c0/{KEY}.22222.json": "[2]",
        f"remote/shop/native/c0/{KEY}.11111.png": "picture", f"remote/shop/native/c0/{KEY}.11111/menu.ttf": "font"})
    return packages, downloads


def test_packages_and_the_named_build_of_a_downloaded_bundle(game, tmp_path):
    packages, downloads = game
    report = assemble(packages, [downloads], tmp_path / "out")
    root = Path(report["output"])
    assert sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()) == [
        "game.js", "game.json", "remote/shop/config.aaaaa.json", f"remote/shop/import/c0/{KEY}.11111.json",
        f"remote/shop/native/c0/{KEY}.11111.png", f"remote/shop/native/c0/{KEY}.11111/menu.ttf", "subpackages/hall/game.js"]
    assert (root / "game.json").read_text() == "{}"  # the first package of the folder
    assert (report["missingBundles"], report["conflicts"]) == (["later"], ["game.json"])
    row, = report["remoteBundles"]
    assert (row["name"], row["files"], row["otherBuilds"]) == ("shop", 3, 1)


def test_without_downloads_the_packages_alone_are_put_together(game, tmp_path):
    report = assemble(game[0], [], tmp_path / "out")
    assert (report["files"], report["remoteBundles"], report["missingBundles"]) == (3, [], [])


def test_unreadable_inputs_stop(game, tmp_path):
    packages, downloads = game
    with pytest.raises(DevelopmentError) as stop:
        assemble(packages, [tmp_path / "absent"], tmp_path / "out")
    assert stop.value.code == "REMOTE_UNREADABLE"
    with pytest.raises(DevelopmentError):
        assemble(packages, [downloads], downloads / "out")
    (packages / "locked.wxapkg").write_bytes(b"V1MMWX" + bytes(64))
    with pytest.raises(DevelopmentError) as stop:
        assemble(packages, [], tmp_path / "other")
    assert stop.value.code == "SOURCE_ENCRYPTED"


def test_files_without_a_version_belong_to_every_build():
    named = {"import": {"11111"}, "native": set()}
    assert current("import/c0/a.11111.json", named) and not current("import/c0/a.22222.json", named)
    assert current("import/c0/a.json", named) and current("native/c0/a.22222.png", named) and current("index.js", named)
