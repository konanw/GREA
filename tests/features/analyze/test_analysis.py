"""Package analysis on self-made samples: Unity and Cocos APKs, WeChat mini-game packages, LayaAir and Egret folders."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.analysis import DOCUMENT, RULES_DOCUMENT
from grea.features.analyze import android, unity_files
from grea.features.analyze.scan import RULES, analyse

from . import samples

ENV = {"PYTHONPATH": str(samples.ROOT / "src"), "PYTHONUTF8": "1"}


def grea(*argv):
    import os

    process = subprocess.run([sys.executable, "-m", "grea.cli", *map(str, argv)], capture_output=True, text=True,
                             encoding="utf-8", env=dict(os.environ, **ENV))
    return json.loads(process.stdout)


def metric(document, id):
    return next(row for row in document["scale"] if row["id"] == id)


def stack(document):
    return {row["id"]: row for row in document["stack"]}



EXTERNAL = r"""(src|href)=["']?(https?:)?//|url\(\s*["']?(https?:)?//|@import|https?://"""


def check_folder(test, paths):
    """The report folder and its zip: one entry page, every file it references is there, nothing from the network."""
    import zipfile

    folder = Path(paths["folder"])
    html = Path(paths["index"]).read_text(encoding="utf-8")
    # Competitor sources are links the reader may follow; nothing is loaded from them.
    page = re.sub(r'<a class="source" href="https?://[^"]+"', '<a class="source"', html)
    test.assertEqual(Path(paths["index"]), folder / "index.html")
    on_disk = sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())
    test.assertIn("assets/report.css", on_disk)
    test.assertIn("assets/report.js", on_disk)
    with zipfile.ZipFile(paths["zip"]) as bundle:
        names = sorted(bundle.namelist())
        test.assertEqual(names, sorted(f"report/{name}" for name in on_disk))
        for name in names:
            test.assertEqual(bundle.read(name), (folder.parent / name).read_bytes())
        texts = [page if name == "report/index.html" else bundle.read(name).decode("utf-8")
                 for name in names if name.endswith((".html", ".css", ".js"))]
    referenced = set(re.findall(r'(?:src|href)="(?!#|data:)([^"]+)"', page))
    test.assertTrue({"assets/report.css", "assets/report.js"} <= referenced)
    for name in referenced:
        test.assertIn(f"report/{name}", names)
    for text in texts:
        test.assertNotRegex(text, EXTERNAL.replace("|https?://", "") if text is page else EXTERNAL)
    test.assertNotIn("<script>", html)  # behaviour lives in assets/report.js
    return html

class Formats(unittest.TestCase):
    def test_manifest_dex_signature_and_locales(self):
        facts = android.manifest_facts(samples.manifest("org.example.a", permissions=["android.permission.CAMERA"],
                                                        meta=["sample.key"], version=(9, "2.0"), sdk=(21, 33)))
        self.assertEqual((facts["package"], facts["versionCode"], facts["versionName"], facts["minSdk"], facts["targetSdk"]),
                         ("org.example.a", 9, "2.0", 21, 33))
        self.assertEqual(facts["permissions"], ["android.permission.CAMERA"])
        self.assertEqual(facts["metaData"], ["sample.key"])
        self.assertEqual(facts["launcher"], "org.example.MainActivity")
        self.assertEqual(facts["orientations"], ["portrait"])
        data = samples.dex(["org.example.Alpha", "org.example.Beta"])
        self.assertEqual(android.dex_classes(data), ["org.example.Alpha", "org.example.Beta"])
        self.assertEqual(android.dex_defined(data), 2)
        certificate = samples.certificate("seed")
        self.assertEqual(android.pkcs7_certificates(samples.pkcs7(certificate)), [certificate])
        self.assertEqual(android.locales(samples.resource_table(["en", "zh-CN"])), ["en", "zh-CN"])

    def test_lz4_with_a_match_and_literal_only(self):
        # "abcd" as literals, then a match of 8 bytes at offset 4, then "!" as the last literal.
        block = bytes([0x44]) + b"abcd" + bytes([4, 0]) + bytes([0x10]) + b"!"
        self.assertEqual(unity_files.lz4_block(block, 13), b"abcdabcdabcd!")
        self.assertEqual(unity_files.lz4_block(samples.lz4_literals(b"x" * 300), 300), b"x" * 300)
        with self.assertRaises(ValueError):
            unity_files.lz4_block(block, 12)

    def test_serialized_formats_and_objects(self):
        for version, tree in ((22, False), (23, False), (23, True)):
            with self.subTest(version=version, tree=tree):
                data = samples.serialized([(1, 28, b"\1" * 8, -1), (2, 115, samples.mono_script("Hero", "Game"), -1),
                                           (3, 114, b"\0" * 4, 0)], version=version,
                                          type_tree=tree, scripts=[(0, 2)], externals=["sharedassets0.assets"])
                info = unity_files.serialized(data)
                self.assertEqual([row[1] for row in info.objects], [28, 115, 114])
                self.assertEqual(info.externals, ["sharedassets0.assets"])
                start, size = info.objects[1][2:4]
                self.assertEqual(unity_files.mono_script(data[start:start + size]), ("Hero", "Game", "Assembly-CSharp.dll"))
        with self.assertRaises(ValueError):
            unity_files.serialized(samples.serialized([], version=22)[:8] + b"\0\0\0\x30" + bytes(40))

    def test_unity_6000_7_files_have_the_same_objects_as_6000_6(self):
        found = []
        for name in ("6000.6", "6000.7", "6000.7-lzma"):
            raw = (Path(__file__).resolve().parents[2] / f"fixtures/unity-content/unity-{name}.bundle").read_bytes()
            container = unity_files.bundle(lambda offset, size, raw=raw: raw[offset:offset + size])
            node, = [node for node in container.nodes if node.flags & 4]
            data = container.node_bytes(node)
            info = unity_files.serialized(data)
            bundle, = [row for row in info.objects if row[1] == 142]
            paths = sorted(path for path, _, _ in unity_files.asset_bundle_paths(data[bundle[2]:bundle[2] + bundle[3]]))
            found.append((info.unity[:6], sorted(row[1] for row in info.objects), paths))
        self.assertEqual([row[0] for row in found], ["6000.6", "6000.7", "6000.7"])
        self.assertEqual(found[0][1:], found[1][1:])
        self.assertEqual(found[0][1:], found[2][1:])
        self.assertEqual(len(found[0][2]), 8)

    def test_resources_of_unity_packages_are_not_the_games(self):
        from collections import Counter
        from types import SimpleNamespace

        from grea.features.analyze.scan import Scan
        state = dict(classes=Counter({28: 3, 213: 1}), bytes=Counter({28: 600, 213: 50}), resourceSizes={1: 100, 2: 200, 3: 300},
                     files={"resources.assets": {1: 28, 2: 28, 3: 28}},
                     resources=[("com.unity.purchasing/brands/logo", "resources.assets", 1, "x"), ("com.unity.purchasing/brands/logo", "resources.assets", 1, "x"),
                                ("icons/hero", "resources.assets", 2, "x"), ("com.unity.gone/a", "other.assets", 9, "x")])
        Scan.leave_out_unity_packages(SimpleNamespace(unity_state=state))
        self.assertEqual((state["classes"][28], state["bytes"][28], state["classes"][213]), (2, 500, 1))
        self.assertEqual([row[0] for row in state["resources"]], ["icons/hero"])

    def test_metadata_layouts_and_dotnet(self):
        old = unity_files.il2cpp_metadata(samples.metadata_v29(["Game", "LoginReq"]))
        self.assertEqual((old["version"], old["types"], old["methods"], old["stringLiterals"]), (29, 3, 5, 4))
        packed = unity_files.il2cpp_metadata(samples.metadata_v29(["Game"], types=40, methods=90, packed=True))
        self.assertEqual((packed["version"], packed["types"], packed["methods"]), (32, 40, 90))
        self.assertEqual(packed["exact"], dict(types=True, methods=True, stringLiterals=True))
        new = unity_files.il2cpp_metadata(samples.metadata_counted(["Game"]))
        self.assertEqual((new["version"], new["types"], new["methods"], new["stringLiterals"], new["assemblies"]), (108, 7, 11, 2, 2))
        newest = unity_files.il2cpp_metadata(samples.metadata_counted(["Game"], version=112))
        self.assertEqual((newest["version"], newest["types"], newest["methods"], newest["assemblies"]), (112, 7, 11, 2))
        unseen = unity_files.il2cpp_metadata(samples.metadata_counted(["Game"], version=113))
        self.assertEqual((unseen["types"], unseen["methods"], unseen["assemblies"], unseen["stringLiterals"]), (None, None, None, 2))
        with self.assertRaises(ValueError):
            unity_files.il2cpp_metadata(b"\0" * 100)
        self.assertEqual(unity_files.dotnet_tables(samples.dotnet(4, 6, ["Game", "Hero"])), (4, 6, ["Game", "Hero"]))

    def test_rules_follow_their_schema(self):
        document = json.loads(RULES.read_text(encoding="utf-8"))
        Draft202012Validator(RULES_DOCUMENT).validate(document)
        ids = [rule["id"] for rule in document["rules"]]
        self.assertEqual(len(ids), len(set(ids)))
        for rule in document["rules"]:
            for matcher in rule.get("any", []) + rule.get("all", []):
                if "regex" in matcher:
                    re.compile(matcher["regex"])


class Packages(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def scan(self, path, **options):
        document = analyse(path, **options)
        Draft202012Validator(DOCUMENT).validate(document)
        ids = {row["id"] for row in document["evidence"]}
        cited = {i for row in [document["engine"], *document["stack"], *document["scale"], *document["platform"].values()]
                 for i in row["evidence"]}
        self.assertLessEqual(cited, ids)
        return document

    def test_unity_apk(self):
        document = self.scan(samples.unity_apk(self.root / "unity.apk"))
        self.assertEqual(document["status"], "ok")
        self.assertEqual((document["engine"]["name"], document["engine"]["basis"], document["engine"]["coverage"]), ("Unity", "fact", "full"))
        found = stack(document)
        for rule in ("ui.textmeshpro", "animation.dotween", "network.protobuf-csharp", "sdk.ads.admob",
                     "resource-loading.addressables"):
            self.assertIn(rule, found)
        self.assertNotIn("network.mirror", found)
        self.assertIn("IL2CPP", {row["name"] for row in document["stack"] if row["category"] == "scripting-backend"})
        platform = document["platform"]
        self.assertEqual(platform["packageName"]["value"], "org.example.unitysample")
        self.assertEqual(platform["abis"]["value"], ["arm64-v8a"])
        self.assertEqual(platform["signatures"]["value"][0]["sha256"], samples.digest_bytes(samples.certificate("sample")))
        self.assertEqual(platform["languages"]["value"]["androidResources"], ["en", "zh-CN"])
        self.assertEqual(metric(document, "prefab")["count"], 2)  # one in the bundle, one in Resources
        self.assertEqual(metric(document, "scene")["count"], 3)   # level0, level1 and the bundled scene
        self.assertEqual(metric(document, "image")["count"], 2)
        self.assertEqual(metric(document, "image")["bytes"], 164)  # objects plus the bundle's .resS stream
        self.assertEqual((metric(document, "audio")["count"], metric(document, "model")["count"],
                          metric(document, "spine")["count"], metric(document, "effect")["count"]), (1, 1, 1, 1))
        self.assertEqual(metric(document, "shader")["count"], 0)  # the built-in resources are left out
        self.assertEqual(metric(document, "code.il2cpp")["count"], 3)
        protocols = metric(document, "protocols")
        self.assertEqual((protocols["count"], protocols["basis"], protocols["confidence"]), (3, "estimate", "medium"))
        text = metric(document, "text")
        self.assertIsNone(text["count"])
        self.assertEqual(text["reason"]["code"], "UNITY_OBJECT_CONTENT_NOT_READ")
        self.assertEqual(document["media"][0]["kind"], "icon")

    def test_orientations_of_every_kind_are_listed(self):
        facts = android.manifest_facts(samples.manifest("org.example.a", orientations=(3, 5, 99)))
        self.assertEqual(sorted(set(facts["orientations"])), ["99", "behind", "nosensor", "portrait"])

    def test_unity_minigame(self):
        """Player data in a WebGL data file: block info at the end, and the engine's own resources are not the game's."""
        document = self.scan(samples.unity_minigame(self.root / "game"))
        engine = document["engine"]
        self.assertEqual((engine["name"], engine["version"], engine["basis"]), ("Unity", "2022.3.16f1", "fact"))
        self.assertNotIn("UNITY_FILES_UNREAD", [row["code"] for row in document["followUps"]])
        self.assertEqual([(metric(document, id)["count"], metric(document, id)["basis"]) for id in ("scene", "image", "prefab")],
                         [(1, "exact"), (1, "exact"), (1, "exact")])  # the bundle's address "1f" names a GameObject

    def test_tuanjie_minigame(self):
        document = self.scan(samples.unity_minigame(self.root / "game", unity="2022.3.61t9", signature=b"TuanjieWebData1.0\0"))
        self.assertEqual((document["engine"]["name"], document["engine"]["version"]), ("团结引擎（Unity）", "2022.3.61t9"))
        self.assertEqual(metric(document, "scene")["count"], 1)

    def test_counts_with_unread_files_are_a_lower_bound(self):
        document = self.scan(samples.unity_minigame(self.root / "game", damaged=True))
        self.assertIn("UNITY_FILES_UNREAD", [row["code"] for row in document["followUps"]])
        self.assertEqual((document["engine"]["version"], document["engine"]["basis"]), ("2022.3.16f1", "fact"))
        prefab = metric(document, "prefab")
        self.assertEqual((prefab["count"], prefab["basis"], prefab["confidence"]), (1, "estimate", "medium"))
        self.assertIn("没有读出", prefab["method"])
        for id in ("scene", "image", "spine"):  # nothing in the files that were read, which does not mean none
            row = metric(document, id)
            self.assertEqual((row["count"], row["basis"], row["reason"]["code"]), (None, "unknown", "UNITY_FILES_UNREAD"), id)

    def test_loose_files_of_unity_6000_7_are_recognised(self):
        from grea.features.analyze.scan import _serialized_head

        raw = samples.serialized([(1, 1, b"\0" * 8, -1)])
        for version, known in ((22, True), (26, True), (24, False), (27, False)):
            head = raw[:8] + version.to_bytes(4, "big") + raw[12:48]
            self.assertEqual(_serialized_head(head, len(raw)), known, version)

    def test_cocos_apk(self):
        document = self.scan(samples.cocos_apk(self.root / "shop.apk"))
        engine = document["engine"]
        self.assertEqual((engine["value"], engine["version"], engine["basis"]), ("cocos2", "2.4.15", "fact"))
        self.assertEqual(metric(document, "prefab")["count"], 1)
        self.assertEqual((metric(document, "image")["count"], metric(document, "sprite")["count"]), (6, 6))
        self.assertEqual(metric(document, "font")["count"], 1)
        self.assertEqual(metric(document, "text")["count"], 7)
        self.assertEqual(metric(document, "protocols")["basis"], "unknown")
        self.assertIn("sdk.analytics.umeng", stack(document))
        self.assertEqual(document["platform"]["permissions"]["value"], ["android.permission.INTERNET", "android.permission.VIBRATE"])
        self.assertTrue(all(row["count"] is not None for row in document["scale"] if row["basis"] != "unknown"))

    def test_minigames(self):
        document = self.scan(samples.cocos3_minigame(self.root / "game3.wxapkg"))
        self.assertEqual((document["engine"]["value"], document["engine"]["version"]), ("cocos3", "3.8.7"))
        self.assertEqual((metric(document, "prefab")["count"], metric(document, "scene")["count"], metric(document, "text")["count"]), (1, 1, 1))
        self.assertIn("sdk.ads.wechat", stack(document))
        self.assertEqual(document["platform"]["minigame"]["value"]["subpackages"], 1)
        self.assertEqual(document["platform"]["packageName"]["basis"], "unknown")
        self.assertEqual(document["platform"]["languages"]["value"]["gameFiles"], ["en", "zh"])
        document = self.scan(samples.cocos2_minigame(self.root / "game2.wxapkg"))
        self.assertEqual((document["engine"]["value"], document["engine"]["version"]), ("cocos2", "2.4.15"))
        self.assertEqual(document["platform"]["orientation"]["value"], ["landscape"])

    def test_folder_of_packages_with_remote_bundles(self):
        folder = samples.remote_minigame(self.root / "packages")
        document = self.scan(folder)
        engine, platform = document["engine"], document["platform"]
        self.assertEqual((engine["value"], engine["version"], engine["basis"]), ("cocos3", "3.4.1", "fact"))
        self.assertEqual((platform["buildPlatform"]["value"], platform["designResolution"]["value"]), ("wechatgame", "720x1280"))
        self.assertEqual((platform["resourceVersion"]["value"], platform["resourceVersion"]["basis"]), ("1.0.3", "inference"))
        self.assertEqual(platform["orientation"]["value"], ["portrait"])
        codes = {row["code"]: row for row in document["followUps"]}
        self.assertEqual(codes["PACKAGES_ENCRYPTED"]["details"]["packages"], ["_extra_.wxapkg"])
        self.assertEqual(codes["REMOTE_BUNDLES_NOT_COUNTED"]["details"]["bundles"], ["main", "resources"])
        self.assertEqual(metric(document, "prefab")["reason"]["code"], "COCOS_BUNDLES_REMOTE")
        self.assertIn("sdk.ads.wechat", stack(document))
        # Members of readable packages are counted once, not again as the package files; the encrypted one stays a file.
        self.assertEqual([row["files"] for row in document["volumes"] if row["kind"] == "archive"], [1])
        main_only = self.scan(folder / "main.wxapkg")
        self.assertEqual((main_only["status"], main_only["engine"]["value"]), ("partial", "unknown"))
        self.assertEqual({row["code"]: row for row in main_only["followUps"]}["SUBPACKAGES_MISSING"]["details"]["roots"], ["src"])
        locked = self.root / "locked"
        locked.mkdir()
        (locked / "a.wxapkg").write_bytes(b"V1MMWX" + bytes(64))
        (locked / "b.wxapkg").write_bytes(b"V1MMWX" + bytes(64))
        receipt = grea("analyze", "scan-package", "--source", locked, "--output", self.root / "locked-out")
        self.assertEqual((receipt["exit_code"], receipt["result"]["status"], receipt["result"]["reason"]["code"]),
                         (3, "blocked", "SOURCE_ENCRYPTED"))

    def test_remote_bundles_and_game_code(self):
        folder = self.root / "packages"
        folder.mkdir()
        settings = {"CocosEngine": "3.4.1", "platform": "wechatgame", "designResolution": {"width": 720, "height": 1280},
                    "server": "https://cdn.example.org/sample/versions/1.0.3/", "remoteBundles": ["main", "resources"],
                    "bundleVers": {"main": "a1b2c", "resources": "d4e5f"}}
        samples.wxapkg(folder / "main.wxapkg", {"game.json": json.dumps({"deviceOrientation": "portrait"}).encode(),
                                                "game.js": b"require('./src/game.js');\n"})
        samples.wxapkg(folder / "_src_.wxapkg", {"src/settings.json": json.dumps(settings).encode(),
                                                 "src/game.js": samples.creator3_code()})
        cache = samples.remote_cache(self.root / "gamecaches", settings["server"])
        index = samples.config_index(self.root / "configs", settings["server"])
        document = analyse(folder, remote=[cache, index / "url-map.json"])
        Draft202012Validator(DOCUMENT).validate(document)
        bundles = {row["name"]: row for row in document["bundles"]}
        self.assertEqual((bundles["main"]["where"], bundles["resources"]["where"]), ("remote", "missing"))
        self.assertEqual(len(bundles["main"]["history"]), 1)  # the config of an earlier version is not counted
        self.assertEqual((metric(document, "prefab")["count"], metric(document, "spine")["count"], metric(document, "audio")["count"],
                          metric(document, "scene")["count"], metric(document, "image")["count"]), (2, 1, 1, 1, 1))
        self.assertEqual(metric(document, "prefab")["basis"], "estimate")  # one bundle is not covered
        self.assertIn("资源包 resources", [row["item"] for row in document["coverage"]])
        game = document["game"]
        self.assertEqual(game["classes"], len(samples.GAME_CLASSES) + 1)  # and the config table module
        configs = document["configs"]
        self.assertEqual((configs["declared"], configs["obtained"], configs["formats"]), (5, 2, {"json": 1, "encoded": 1}))
        self.assertEqual(configs["templates"], [dict(folder="config/", extension=".bin")])
        self.assertEqual(configs["bundleData"]["protocols"], 1)
        self.assertEqual(configs["bundleData"]["sameAsDeclared"], ["server_cfg"])
        self.assertEqual(configs["protocolFiles"][0]["format"], "encoded")
        self.assertEqual(metric(document, "config")["count"], 6)  # five declared and one JSON asset of a bundle
        self.assertIn("配置共 6 个：配置 5 个由代码声明", metric(document, "config")["method"])
        self.assertIn("运行时配置 3 个", [row["item"] for row in document["coverage"]])
        systems = {row["name"]: row["classes"] for row in game["systems"]}
        self.assertEqual((systems["月卡与特权"], systems["战斗"], systems["招募与抽卡"], systems["装备与养成"]), (1, 1, 1, 1))
        self.assertEqual(systems["界面框架与通用组件"], 1)
        self.assertEqual([row["prefix"] for row in game["unclassified"]], ["cfgconst", "zzqxitem", "zzqxpanel"])
        messages = game["network"]["messages"]
        self.assertEqual((messages["count"], messages["sent"], messages["registered"]), (3, 2, 1))
        self.assertEqual([row["module"] for row in game["network"]["transports"] if row["code"] != "engine"], ["src/assets/libs/netcore.js"])
        self.assertTrue(game["network"]["transports"][0]["binary"])
        self.assertEqual(game["platform"]["apis"]["支付"], ["requestMidasPayment"])
        self.assertIn("登录", game["platform"]["apis"])
        self.assertEqual(metric(document, "protocols")["count"], 3)
        self.assertIn("MD5", [row["name"] for row in game["libraries"]["found"]])
        self.assertIn("WebSocket", " ".join(document["engine"].get("includes", [])))  # the engine's own socket is not a finding
        self.assertTrue(any(line.startswith("游戏代码") for line in document["overview"]))
        self.assertEqual(document["sizes"]["remote"]["covered"], 1)
        from grea.features.analyze.html_report import markdown, write
        paths = write(self.root / "report-out", document)
        html = check_folder(self, paths)
        for word in ("依据", "置信度", 'href="#e'):
            self.assertNotIn(word, html)
        self.assertIn("本次没有覆盖", html)
        # Structure of the page, not its pixels: head, metric cards, navigation, charts, print layout and dark theme.
        self.assertIn('class="hero"', html)
        self.assertEqual(html.count('class="kpis big"'), 1)
        self.assertGreaterEqual(html.count('class="kpi'), 6)
        self.assertIn('<nav class="nav"', html)
        self.assertGreaterEqual(html.count("<svg"), 3)
        for title in ("各资源包的分布", "远程资源体积", "主要系统", "资源构成"):
            self.assertIn(title, html)
        for marker in ('data-search="bundle-table"', 'data-search="system-table"', "th data-sort", "<details"):
            self.assertIn(marker, html)
        self.assertIn('class="callout', html)
        # Without the script the main numbers and tables are in the page itself.
        self.assertIn(f'{document["game"]["classes"]:,}', html)
        self.assertIn('id="bundle-table"', html)
        style = (Path(paths["folder"]) / "assets/report.css").read_text(encoding="utf-8")
        for rule in ("@media print", "prefers-color-scheme", "prefers-reduced-motion", '[data-theme=dark]'):
            self.assertIn(rule, style)
        self.assertNotIn(document["source"]["name"], html)  # the local folder name is not a title
        from grea.features.analyze import report_components as ui
        grid = ui.thumbnails([dict(src="assets/login.png", caption="登录界面", note="录屏 00:12")])
        self.assertIn('class="thumbs"', grid)
        self.assertIn('src="assets/login.png"', grid)
        self.assertIn("录屏 00:12", grid)
        long = ui.data_table(["名称", "数量"], [(f"r{index}", str(index)) for index in range(15)], numeric=(1,), fold=10, table_id="t")
        self.assertIn('data-fold="10"', long)
        self.assertEqual(long.count("<tr"), 16)  # every row is in the page; the script only hides the rest
        # Print shows the start of a very long table and says so; the page itself still holds every row.
        self.assertNotIn("print-note", long)
        huge = ui.data_table(["名称"], [(f"r{index}",) for index in range(ui.LONG_TABLE + 1)], table_id="t")
        self.assertIn(f"打印版只列前 {ui.PRINTED_ROWS} 行，全部 {ui.LONG_TABLE + 1} 行见网页版", huge)
        self.assertEqual(huge.count("<tr"), ui.LONG_TABLE + 2)
        self.assertIn(f"table.data.long tbody tr:nth-child(n+{ui.PRINTED_ROWS + 1}){{display:none}}", style)
        self.assertIn("按资源包分布", markdown(document))

    def test_laya_and_egret_are_identified(self):
        for engine, version in (("laya", "2.13.1"), ("egret", "5.4.1")):
            with self.subTest(engine=engine):
                document = self.scan(samples.engine_folder(self.root / engine, engine))
                self.assertEqual((document["engine"]["value"], document["engine"]["version"], document["engine"]["coverage"]),
                                 (engine, version, "identify"))
                self.assertEqual(metric(document, "prefab")["reason"]["code"], "LAYA_CONTENT_NOT_GIVEN" if engine == "laya" else "ENGINE_IDENTIFY_ONLY")
                self.assertIsNone(metric(document, "prefab")["count"])
                image = metric(document, "image")
                self.assertEqual((image["count"], image["basis"]), (1, "estimate"))

    def test_laya_content_is_counted_with_its_downloads(self):
        from tests.recovery import fairygui_sample, laya_sample

        world = laya_sample.write(self.root / "world")
        folder = samples.engine_folder(self.root / "game", "laya")
        shutil.copytree(world, folder, dirs_exist_ok=True)
        (folder / "main.scene").write_text(json.dumps(dict(type="Scene", props=dict(width=750), compId=2, child=[dict(type="Label", props=dict(text="开始"), child=[])])), encoding="utf-8")
        ui = fairygui_sample.write(self.root / "ui")
        document = self.scan(folder, remote=[ui])
        self.assertEqual((document["engine"]["value"], document["engine"]["coverage"]), ("laya", "full"))
        counts = {row["id"]: row["count"] for row in document["scale"] if row["id"] in ("scene", "material", "model", "animation", "effect", "shader")}
        self.assertEqual(counts, dict(scene=1, material=3, model=2, animation=counts["animation"], effect=1, shader=1))
        prefab = metric(document, "prefab")
        self.assertEqual((prefab["breakdown"]["parts"]["三维 Prefab（.lh）"], prefab["breakdown"]["parts"]["LayaAir 界面"]), (1, 1))
        self.assertGreater(prefab["breakdown"]["parts"]["FairyGUI 组件"], 5)
        self.assertGreater(metric(document, "text")["count"], 1)

    def test_commands_blocked_not_checked_and_report(self):
        encrypted = self.root / "locked.wxapkg"
        encrypted.write_bytes(b"V1MMWX" + bytes(64))
        receipt = grea("analyze", "scan-package", "--source", encrypted, "--output", self.root / "a")
        self.assertEqual((receipt["exit_code"], receipt["result"]["status"]), (3, "blocked"))
        self.assertEqual(receipt["result"]["next"][:3], ["grea", "source", "decrypt-v1mmwx-wxapkg"])
        self.assertFalse((self.root / "a").exists())
        empty = self.root / "empty"
        empty.mkdir()
        (empty / "readme.txt").write_text("nothing here", encoding="utf-8")
        receipt = grea("analyze", "scan-package", "--source", empty, "--output", self.root / "b")
        self.assertEqual((receipt["exit_code"], receipt["result"]["status"]), (3, "not_checked"))
        package = samples.cocos_apk(self.root / "shop.apk")
        receipt = grea("analyze", "scan-package", "--source", package, "--output", self.root / "c")
        self.assertEqual(receipt["exit_code"], 0)
        evidence = self.root / "evidence-input.json"
        source = self.root / "note.txt"
        source.write_text("analyst note", encoding="utf-8")
        evidence.write_text(json.dumps(dict(schema_version=1, game="Sample", sources=[dict(id="n", path="note.txt", sha256=samples.digest(source))],
                                            items=[], protocols=[], judgments=[dict(topic="loop", type="hypothesis", text="Buy and sell", source_ids=["n"])])),
                            encoding="utf-8")
        receipt = grea("analyze", "report", "--analysis", self.root / "c/analysis.json", "--evidence", evidence,
                       "--output", self.root / "d")
        self.assertEqual(receipt["exit_code"], 0)
        result = receipt["result"]
        self.assertEqual((result["report"], result["zip"]), (str(self.root / "d/report/index.html"), str(self.root / "d/report.zip")))
        page = check_folder(self, dict(index=result["report"], folder=str(self.root / "d/report"), zip=result["zip"]))
        self.assertIn("Cocos Creator 2.4.15", page)
        self.assertIn("Buy and sell", page)
        for anchor in re.findall(r'href="#([\w-]+)"', page):
            self.assertIn(f'id="{anchor}"', page)
        self.assertIn("界面截图与录屏对照", page)
        self.assertTrue((self.root / "d/report.md").is_file())
        self.assertFalse((self.root / "d/report.html").exists())

    def test_retired_research_module_still_runs(self):
        package = samples.cocos_apk(self.root / "shop.apk")
        import os

        process = subprocess.run([sys.executable, "-m", "grea.cli", "research", "scan-package", "--source", str(package),
                                  "--output", str(self.root / "old")], capture_output=True, text=True, encoding="utf-8",
                                 env=dict(os.environ, **ENV))
        receipt = json.loads(process.stdout)
        self.assertEqual((receipt["exit_code"], receipt["command"]), (0, "analyze scan-package"))
        self.assertIn("grea analyze scan-package", process.stderr)
        source = self.root / "note.txt"
        source.write_text("analyst note", encoding="utf-8")
        old = self.root / "old-input.json"
        old.write_text(json.dumps(dict(schema_version=1, game="Old", sources=[dict(id="n", path="note.txt", sha256=samples.digest(source))],
                                       items=[], protocols=[])), encoding="utf-8")
        receipt = grea("research", "research-report", "--input", old, "--output", self.root / "old-report")
        self.assertEqual((receipt["exit_code"], receipt["command"]), (0, "analyze evidence-report"))
        self.assertTrue((self.root / "old-report/evidence.json").is_file())
        # A result written under the earlier file name is still accepted by the report.
        (self.root / "old-report/evidence.json").rename(self.root / "old-report/research.json")
        receipt = grea("analyze", "report", "--evidence", self.root / "old-report/research.json", "--output", self.root / "old-html")
        self.assertEqual(receipt["exit_code"], 0)
        listing = subprocess.run([sys.executable, "-m", "grea.cli", "commands"], capture_output=True, text=True,
                                 encoding="utf-8", env=dict(os.environ, **ENV)).stdout
        self.assertNotIn("research", listing)

    def test_workflow_analyze_and_resume(self):
        package = samples.unity_apk(self.root / "unity.apk")
        plan = grea("workflow", "analyze", "--source", package, "--output", self.root / "run", "--dry-run")
        self.assertEqual([row["id"] for row in plan["result"]["steps"]], ["scan", "gameplay", "report"])
        self.assertFalse((self.root / "run").exists())
        receipt = grea("workflow", "analyze", "--source", package, "--output", self.root / "run")
        result = receipt["result"]
        self.assertEqual((receipt["exit_code"], result["status"], result["product"]["complete"]), (0, "ok", True))
        self.assertTrue(result["product"]["path"].endswith(str(Path("report/index.html"))))
        self.assertTrue(Path(result["product"]["path"]).is_file())
        self.assertTrue(Path(result["product"]["files"]["报告压缩包"]).is_file())
        again = grea("workflow", "run-resume", "--run", self.root / "run")
        self.assertEqual(again["result"]["status"], "ok")
        self.assertEqual([row.get("attempts") for row in again["result"]["steps"][1:]], [1, 1, 1])
        status = grea("workflow", "run-status", "--run", self.root / "run")
        self.assertEqual(status["result"]["state"], "ok")
        locked = self.root / "locked.wxapkg"
        locked.write_bytes(b"V1MMWX" + bytes(64))
        blocked = grea("workflow", "analyze", "--source", locked, "--output", self.root / "run2")
        self.assertEqual((blocked["exit_code"], blocked["result"]["reason"]["code"]), (3, "SOURCE_ENCRYPTED"))


if __name__ == "__main__":
    unittest.main()
