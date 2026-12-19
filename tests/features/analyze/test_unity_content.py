"""Interface text, pictures and configs of Unity bundles built from a self-made project (tests/fixtures/unity-interface)."""

import io
import json
import shutil
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("UnityPy")

from grea.common import GreaError
from grea.features import unitypy_commands
from grea.features.analyze import analysis, unity_content
from grea.features.analyze.package_reader import Package
from grea.features.analyze.scan import Scan
from grea.recovery.unity import unity_source_formats

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/unity-interface"
VERSION = "6000.7.1f1"
WINDOW = ["每日商店", "首充送豪华礼包", "仅需 6 元"]


def package(folder, *names):
    folder.mkdir()
    for name in names:
        shutil.copy(FIXTURES / f"{name}.bundle", folder)
    return folder.resolve()


def read(folder, revision=VERSION):
    with Package(folder) as opened:
        scan = Scan(opened)
        scan.inventory()
        scan.unity()
        content = unity_content.read(scan, revision)
        content.sizes = {name: picture(opener) for name, opener, _ in content.pictures}
        return content


def picture(opener):
    from PIL import Image

    with Image.open(io.BytesIO(opener())) as image:
        return image.size


def test_text_belongs_to_its_prefab_or_scene(tmp_path):
    prefab = read(package(tmp_path / "a", "typed"))
    assert [(asset, kind, sorted(texts)) for asset, kind, texts, _ in prefab.assets] == [
        ("assets/fixture/shopwindow.prefab", "prefab", sorted(WINDOW))]
    assert sorted(prefab.prefabs) == ["assets/fixture/burst.prefab", "assets/fixture/shopwindow.prefab"]
    scene = read(package(tmp_path / "b", "scene"))
    assert [(asset, kind, sorted(texts)) for asset, kind, texts, _ in scene.assets] == [("Start", "scene", sorted(WINDOW))]


def test_shortened_addresses_and_missing_engine_version(tmp_path):
    folder = package(tmp_path / "a", "stripped")
    content = read(folder)
    assert [asset for asset, *_ in content.assets] == ["stripped/ShopWindow"]
    assert "stripped/gem" in content.sizes
    without = read(folder, revision=None)
    assert not without.assets and list(without.unread.items()) == [("文件没有写引擎版本，也没能从别的文件得知", 1)]


def test_reader_takes_the_engine_version_from_the_environment(monkeypatch):
    raw = (FIXTURES / "stripped.bundle").read_bytes()
    monkeypatch.delenv("GREA_UNITY_VERSION", raising=False)
    with pytest.raises(unity_source_formats.UnsupportedUnitySource, match="GREA_UNITY_VERSION"):
        unity_source_formats.load(raw)
    monkeypatch.setenv("GREA_UNITY_VERSION", VERSION)
    assert unity_source_formats.load(raw).objects
    monkeypatch.setenv("GREA_UNITY_VERSION", "newest")
    with pytest.raises(ValueError, match="newest"):
        unity_source_formats.load(raw)


def test_text_without_type_information(tmp_path):
    alone = read(package(tmp_path / "a", "untyped"))
    assert sorted(alone.assets[0][2]) == sorted(["每日商店", "仅需 6 元"])
    assert alone.unknown == 1  # the game's own text component: its layout is not in the package, and that is reported
    both = read(package(tmp_path / "b", "untyped", "typed"))
    assert both.unknown == 0
    assert [sorted(texts) for _, _, texts, _ in both.assets] == [sorted(WINDOW)]  # read alike, and counted once


def test_pictures_are_the_sprites_of_an_atlas(tmp_path):
    content = read(package(tmp_path / "a", "typed"))
    assert content.sizes == {"assets/fixture/gem.png": (24, 16), "assets/fixture/coin.png": (16, 20), "typed/spark": (8, 8)}
    assert {name: use for name, _, use in content.pictures}["typed/spark"] == "particles"  # and no atlas page, no normal map


def test_configs(tmp_path):
    tables = {table.name: table for table in read(package(tmp_path / "a", "typed")).tables}
    assert set(tables) == {"item", "level", "RechargeTable", "FixtureHero", "wave"}
    assert tables["item"].value == [dict(id="1", name="木剑", count="3"), dict(id="2", name="药水", count="20")]
    assert (tables["wave"].format, tables["wave"].files, tables["wave"].value) == ("binary", 12, None)
    assert tables["FixtureHero"].value["Hero2"] == dict(title="英雄2", star=2, attack=21.0)


def arguments(tmp_path, folder):
    from grea.features.analyze.analysis import scan_package

    scanned, _ = scan_package(SimpleNamespace(source=str(folder), output=str(tmp_path / "scan"), remote=None))
    return SimpleNamespace(source=str(folder), analysis=scanned["analysis"], output=str(tmp_path / "out"), remote=None, screens=None, configs=None)


def document(result):
    return json.loads(Path(result["gameplay"]).read_text(encoding="utf-8"))


def test_the_evidence_holds_products_systems_and_art(tmp_path):
    result, code = analysis.gameplay_evidence(arguments(tmp_path, package(tmp_path / "a", "typed")))
    found = document(result)
    assert (code, found["status"]) == (1, "partial")  # the binary series is named as not covered
    assert found["texts"]["byAsset"][0]["asset"] == "assets/fixture/shopwindow.prefab"
    assert [(row["id"], row["price"], row["name"]) for row in found["products"]["items"]] == [("pack-1", 6, "首充礼包"), ("pack-2", 30, "月卡")]
    assert {"first-charge", "month-card"} <= {row["id"] for row in found["terms"]}
    assert {row["id"]: row["images"] for row in found["art"]["parts"]} == {"ui": 2, "effect": 1}
    assert any("二进制" in row["item"] for row in found["coverage"])
    assert (tmp_path / "out/samples/ui.png").is_file()


def test_the_report_takes_the_text_count_from_the_evidence(tmp_path):
    args = arguments(tmp_path, package(tmp_path / "a", "typed"))
    result, _ = analysis.gameplay_evidence(args)
    written, code = analysis.report(SimpleNamespace(analysis=args.analysis, gameplay=result["gameplay"], evidence=None, captures=None,
                                                    judgments=None, animations=None, output=str(tmp_path / "report")))
    merged = json.loads(Path(written["analysis"]).read_text(encoding="utf-8"))
    text = next(row for row in merged["scale"] if row["id"] == "text")
    assert (code, text["count"], text["basis"]) == (0, 3, "exact")
    assert "文本条数" not in [row["item"] for row in merged["coverage"]]


def test_without_unitypy_the_managed_environment_reads_the_objects(tmp_path, monkeypatch):
    args = arguments(tmp_path, package(tmp_path / "a", "typed"))
    monkeypatch.setattr(unitypy_commands, "_runs_here", lambda: False)
    monkeypatch.setattr("grea.providers.provider_path", lambda *_: sys.executable)
    result, code = analysis.gameplay_evidence(args)
    assert code == 1 and document(result)["texts"]["total"] == 3


def test_without_any_unitypy_the_gap_is_named(tmp_path, monkeypatch):
    args = arguments(tmp_path, package(tmp_path / "a", "typed"))
    monkeypatch.setattr(unitypy_commands, "_runs_here", lambda: False)

    def offline(*_):
        raise GreaError("PROVIDER_OFFLINE", "offline")

    monkeypatch.setattr("grea.providers.provider_path", offline)
    result, _ = analysis.gameplay_evidence(args)
    assert any("PROVIDER_OFFLINE" in row["reason"] for row in document(result)["coverage"])


# -- formats without a fixture ----------------------------------------------------------------------------------------


def packed(text):
    raw = text.encode()
    return struct.pack("<i", len(raw)) + raw + b"\0" * (-len(raw) % 4)


@pytest.mark.parametrize("padding, tail", [(16, b""), (0, b""), (20, bytes(8))])
def test_standard_text_layouts(padding, tail):
    """Unity since 2020.1, older versions, and Tuanjie with its additional fields."""
    graphic = bytes(28) + packed("") + bytes(12 + 16 + 4 + padding) + struct.pack("<i", 1) + bytes(4)
    label = graphic + bytes(12) + struct.pack("<11i", 28, 0, 0, 10, 40, 4, 0, 1, 0, 0, 0x3F800000) + packed("确定") + tail
    assert unity_content.standard_text(label, False) == "确定"
    assert unity_content.standard_text(label + b"\1\0\0\0", False) is None
    assert unity_content.standard_text(label[:60], False) is None


@pytest.mark.parametrize("text, rows", [
    ("id,name\n1,a\n2,b\n", [{"id": "1", "name": "a"}, {"id": "2", "name": "b"}]),
    ("编号\t名称\nid\tname\nint\tstring\n7\t剑\n", [{"id": "7", "name": "剑"}]),
    ('#id,desc\n1,"一,二"\n', [{"id": "1", "desc": "一,二"}]),
    ("第一句话,很长。\n第二句话。\n第三句,结束。\n", None),
    ("plain text\nwithout columns\n", None)])
def test_csv_tables(text, rows):
    assert unity_content.csv_rows(text) == rows


def test_what_is_no_config():
    table = unity_content.text_table
    assert table("hero", b'{"skeleton": {}, "bones": []}') is None
    assert table("catalog", b'{"m_LocatorId": "x", "m_InternalIds": []}') is None
    assert table("main.lua", b"return 1") is None
    assert table("hero", b"\x1chash-of-the-skeleton-data-xx\x084.1.24\0\0") is None
    assert table("skills", b"\xff\0\x01") == ("binary", None)
    assert unity_content.is_media("hero_AnimData") and not unity_content.is_media("SkillTable")


def test_localization_tables():
    assert unity_content.localized_texts({"m_TableData": [{"m_Id": 1, "m_Localized": "开始"}]}) == ["开始"]
    assert unity_content.localized_texts({"mSource": {"mTerms": [{"Term": "a", "Languages": ["开始", "Start"]}]}}) == ["开始", "Start"]
    assert unity_content.localized_texts({"rows": [1]}) is None


def test_player_files_outside_bundles(tmp_path):
    """Player data of an app lies in loose files, with the pixels in a .resS file beside them."""
    from grea.features.analyze import unity_files

    raw = (FIXTURES / "typed.bundle").read_bytes()
    container = unity_files.bundle(lambda offset, size: raw[offset:offset + size])
    data = tmp_path / "app/assets/bin/Data"
    data.mkdir(parents=True)
    for node in container.nodes:
        name = node.path if node.path.endswith(".resS") else "sharedassets0.assets"
        (data / name).write_bytes(container.node_bytes(node, node.size))
    content = read((tmp_path / "app").resolve())
    assert sorted(content.assets[0][2]) == sorted(WINDOW)
    assert content.sizes["assets/fixture/gem.png"] == (24, 16)
