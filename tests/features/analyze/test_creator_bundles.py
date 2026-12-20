"""Creator bundles in every index form, their remote files, and the configs, pictures and code they hold."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jsonschema import Draft202012Validator

from grea.contracts.analysis import DOCUMENT
from grea.contracts.analysis_gameplay import EVIDENCE_DOCUMENT
from grea.features.analyze import cocos_files, js_values, texture_files
from grea.features.analyze.gameplay import extract
from grea.features.analyze.remote import RemoteFiles
from grea.features.analyze.scan import analyse

from . import samples

SERVER = "https://cdn.example.org/game/"
UUIDS = [f"c{index}000000-0000-4000-8000-000000000000" for index in range(6)]


def metric(document, id):
    return next(row for row in document["scale"] if row["id"] == id)


def codes(document):
    return {row["code"]: row for row in document["followUps"]}


def write(root, files):
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data.encode() if isinstance(data, str) else data)
    return root


class Folder(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()

    def tearDown(self):
        self.temporary.cleanup()

    def scan(self, source, *remote):
        document = analyse(source, remote=remote)
        Draft202012Validator(DOCUMENT).validate(document)
        return document

    def gameplay(self, source, *remote):
        analysis = self.scan(source, *remote)
        document = extract(source, analysis, remote=remote)
        document["source"]["analysisSha256"] = "0" * 64
        Draft202012Validator(EVIDENCE_DOCUMENT).validate(document)
        return document


class CreatorBundles(Folder):
    def config(self, name, *, types=("cc.Prefab",), paths=None, **fields):
        return json.dumps({"name": name, "importBase": "import", "nativeBase": "native", "uuids": UUIDS, "deps": [], "redirect": [],
                           "paths": paths or {"0": ["ui/shop", 0]}, "types": list(types), "scenes": {}, "packs": {}, "debug": False,
                           "versions": {"import": [], "native": []}, **fields})

    def settings(self, **fields):
        value = dict(platform="wechatgame", remoteBundles=["shop"], server=SERVER, **fields)
        rows = ",".join(f"{key}:{json.dumps(item)}" for key, item in value.items())
        return f'define("src/settings.js",function(){{window._CCSettings={{{rows},hasResourcesBundle:!0,jsList:[]}};}});'

    def cache(self, files):
        folder, entries = self.root / "gamecaches", {}
        for index, (url, data) in enumerate(files.items()):
            write(folder, {f"{index}.bin": data})
            os.utime(folder / f"{index}.bin", (1000 + index, 1000 + index))
            entries[url] = {"url": f"wxfile://usr/gamecaches/{index}.bin"}
        write(folder, {"cacheList.json": json.dumps({"files": entries})})
        return folder

    def package(self, **fields):
        return write(self.root / "package", {"game.json": "{}", "game.js": 'cc.ENGINE_VERSION="2.4.11";' + self.settings(**fields),
                                             "subContext.js": 'window._CCSettings={platform:"wechatgame-subcontext",remoteBundles:[]};'})

    def test_creator_2_settings_name_the_remote_bundles(self):
        document = self.scan(self.package(bundleVers={"shop": "aaaaa"}))
        self.assertEqual(codes(document)["REMOTE_BUNDLES_NOT_COUNTED"]["details"], dict(bundles=["shop"], server=SERVER))
        remote = self.cache({SERVER + "remote/shop/config.aaaaa.json": self.config("shop"),
                             SERVER + f"remote/shop/import/c0/{UUIDS[0]}.11111.json": samples._label_prefab("首充礼包")})
        document = self.scan(self.root / "package", remote)
        self.assertEqual((metric(document, "prefab")["count"], metric(document, "text")["count"]), (1, 1))
        self.assertNotIn("REMOTE_BUNDLE_OTHER_VERSION", codes(document))

    def test_nothing_found_in_a_part_of_the_bundles_is_not_zero(self):
        source = self.package(bundleVers={"shop": "aaaaa"})
        write(source, {"assets/main/config.json": self.config("main")})
        document = self.scan(source)
        self.assertEqual((metric(document, "prefab")["count"], metric(document, "prefab")["basis"]), (1, "estimate"))
        for id in ("audio", "scene"):
            row = metric(document, id)
            self.assertEqual((row["count"], row["reason"]["code"]), (None, "COCOS_BUNDLES_NOT_COVERED"))

    def test_texts_of_a_part_of_the_bundles(self):
        source = self.package(bundleVers={"shop": "aaaaa"})
        write(source, {"assets/main/config.json": self.config("main"),
                       f"assets/main/import/c0/{UUIDS[0]}.json": samples._label_prefab()})
        # The packs of two builds of a bundle whose config was not kept say nothing about its number of texts.
        remote = self.cache({SERVER + f"remote/shop/import/0{index}/0{index}a{index}.1111{index}.json": samples._label_prefab("月卡")
                             for index in range(2)})
        self.assertEqual(metric(self.scan(source, remote), "text")["reason"]["code"], "COCOS_BUNDLES_NOT_COVERED")
        write(source, {f"assets/main/import/c0/{UUIDS[0]}.json": samples._label_prefab("首充礼包")})
        text = metric(self.scan(source, remote), "text")
        self.assertEqual((text["count"], text["basis"]), (1, "estimate"))

    def test_another_version_stands_in_and_is_named(self):
        remote = self.cache({SERVER + "remote/shop/config.bbbbb.json": self.config("shop", paths={"0": ["a", 0], "1": ["b", 0]}),
                             SERVER + "remote/shop/config.ccccc.json": self.config("shop")})
        document = self.scan(self.package(bundleVers={"shop": "aaaaa"}), remote)
        self.assertEqual(metric(document, "prefab")["count"], 1)  # the newest of the two
        self.assertEqual(codes(document)["REMOTE_BUNDLE_OTHER_VERSION"]["details"], dict(bundles=["shop"]))

    def test_a_server_set_at_run_time_is_taken_from_the_cache(self):
        source = write(self.root / "package", {"game.json": "{}", "game.js": 'cc.ENGINE_VERSION="2.4.15";window._CCSettings = {\n'
                                               '  platform: "wechatgame", // of the build\n  remoteBundles: [\'shop\'],\n};'})
        remote = self.cache({SERVER + "remote/shop/config.aaaaa.json": self.config("shop")})
        self.assertEqual(metric(self.scan(source, remote), "prefab")["count"], 1)

    def test_a_mirror_folder_is_read_like_a_cache(self):
        mirror = write(self.root / "mirror", {"remote/shop/config.aaaaa.json": self.config("shop"),
                                              f"remote/shop/import/c0/{UUIDS[0]}.11111.json": samples._label_prefab("月卡"),
                                              # A bundle the settings do not name.
                                              "assets/extra/config.ddddd.json": self.config("extra")})
        document = self.scan(self.package(), mirror)
        self.assertEqual({row["name"]: row["where"] for row in document["bundles"]}, {"shop": "remote", "extra": "remote"})
        self.assertEqual((metric(document, "prefab")["count"], metric(document, "text")["count"]), (2, 1))
        rows = RemoteFiles([mirror]).under(SERVER + "remote/shop/import/")
        self.assertEqual([url for url, _, _ in rows], [SERVER + f"remote/shop/import/c0/{UUIDS[0]}.11111.json"])

    def test_index_forms_the_converter_refuses(self):
        short = ["a0" + "AB" * 10, "b1" + "CD" * 10]  # identities in the short spelling
        forms = {"members as strings": self.config("main", packs={"0123456aa": ["0", "1"]}),
                 "an asset in two packs": self.config("main", packs={"0123456aa": [0, 1], "0123456bb": [1, 2]}),
                 "a debug index": json.dumps({"name": "main", "uuids": short, "paths": {short[0]: ["ui/shop", "cc.Prefab"]}, "debug": True,
                                              "packs": {"0123456aa": short}}),
                 "an unknown identity": json.dumps(dict(json.loads(self.config("main")), uuids=[UUIDS[0], UUIDS[1] + "@" + "x" * 40]))}
        for name, raw in forms.items():
            with self.subTest(name):
                tables = cocos_files.config_tables(raw, "2.4.11" if "debug" in name or "two" in name else "3.8.6")
                self.assertEqual(tables.get("types"), {"cc.Prefab": 1}, tables)
        bundle, _ = cocos_files.open_bundle(forms["members as strings"], "3.8.6")
        self.assertEqual(bundle.config["packs"], {"0123456aa": [0, 1]})
        own = cocos_files.config_tables(json.dumps(dict(json.loads(forms["an asset in two packs"]), uuids=["x" * 200])), "3.8.6")
        self.assertIn("format of its own", own["error"])

    def test_textures_of_one_pack(self):
        rows, packed = cocos_files.import_rows(b'{"type":"cc.Texture2D","data":"0,9729|0,9729|0,9729"}', True)
        self.assertEqual(([kind for kind, _ in rows], packed), (["cc.Texture2D"] * 3, 3))

    def test_configs_pictures_and_code_of_a_bundle(self):
        from PIL import Image

        out = io.BytesIO()
        Image.new("RGB", (40, 30), (200, 40, 40)).save(out, "PNG")
        table = [{"__type__": "cc.JsonAsset", "_name": "item", "json": {"1": {"name": "木剑", "price": 6}, "2": {"name": "药水", "price": 30}}}]
        text = [{"__type__": "cc.TextAsset", "_name": "shop", "text": "id,name\n1,首充礼包\n2,月卡\n"}]
        files = {"game.json": "{}", "game.js": 'cc.ENGINE_VERSION="2.4.11";', "src/project.js": 'var t="点击开始游戏";',
                 "assets/main/config.json": self.config("main", types=("cc.JsonAsset", "cc.TextAsset"), paths={"0": ["data/item", 0], "1": ["data/shop", 1]}),
                 f"assets/main/import/c0/{UUIDS[0]}.json": json.dumps(table), f"assets/main/import/c1/{UUIDS[1]}.json": json.dumps(text),
                 f"assets/main/native/c2/{UUIDS[2]}.png": out.getvalue()}
        document = self.gameplay(write(self.root / "package", files))
        tables = {row["name"]: row for row in document["configs"]["tables"]}
        self.assertEqual({name: (row["format"], row["rows"], row["fields"]) for name, row in tables.items()},
                         {"item": ("json", 2, ["name", "price"]), "shop": ("csv", 2, ["id", "name"])})
        # A picture that only a Prefab uses has no path; the game's code is read although it registers no classes.
        self.assertEqual([(row["id"], row["images"]) for row in document["art"]["parts"]], [("other", 1)])
        self.assertIn("点击开始游戏", document["texts"]["codeStrings"])


class Values(unittest.TestCase):
    def test_plain_javascript_literals(self):
        text = "x = {a: !0, 'b c': [1, -2.5, .5, void 0, null], \"d\": 'it\\'s \"ok\"', /* note */ e: {}, f: [],}"
        self.assertEqual(js_values.literal(text, 4), {"a": True, "b c": [1, -2.5, 0.5, None, None], "d": 'it\'s "ok"', "e": {}, "f": []})
        for wrong in ("{a: call()}", "{a: 1", "[1 2]", "name", "{[a]: 1}", "[" * 100):
            with self.subTest(wrong), self.assertRaises(ValueError):
                js_values.literal(wrong)


class Textures(Folder):
    def test_missing_decoder_is_said_and_does_not_stop_the_run(self):
        ktx = b"\x13\xab\xa1\x5c\x08\x08\x01" + b"\x10\0\0" * 2 + b"\x01\0\0" + bytes(64)
        source = write(self.root / "package", {"game.json": "{}", "game.js": "Laya.init(1,1);", "res/hero.ktx": ktx})
        with mock.patch.dict("sys.modules", texture2ddecoder=None), mock.patch.object(texture_files, "available", return_value=False):
            document = self.gameplay(source)
        self.assertIn("包内图片（1 张压缩贴图）", [row["item"] for row in document["coverage"]])


if __name__ == "__main__":
    unittest.main()
