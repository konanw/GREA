"""Engine and version of mini-game packages whose engine is inside game.js, in a platform plugin or on a server."""

import json
import tempfile
import unittest
from pathlib import Path

import brotli
from jsonschema import Draft202012Validator

from grea.contracts.analysis import DOCUMENT
from grea.features.analyze.scan import analyse

from . import samples

UNITY_CODE = 'GameGlobal.unityNamespace=GameGlobal.unityNamespace||{};var f="webgl.wasm.framework.unityweb.js";\n'
LAYA_CODE = 'Mini.loader=null,Mini.version="%s",Mini.ready=!1;Laya.init(1,1);\n'
EGRET_CODE = 'Caps.engineVersion="5.2.32",Caps.renderMode="none";app.runEgret=function(){};\n'


class EngineVersions(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.count = 0

    def tearDown(self):
        self.temporary.cleanup()

    def scan(self, files, packed=False):
        """The document of one invented package: a folder, or with ``packed`` a wxapkg."""
        self.count += 1
        path = self.root / f"p{self.count}"
        files = {"game.json": b'{"deviceOrientation":"portrait"}', **files}
        files = {name: data.encode() if isinstance(data, str) else data for name, data in files.items()}
        if packed:
            samples.wxapkg(path, files)
        else:
            for name, data in files.items():
                (path / name).parent.mkdir(parents=True, exist_ok=True)
                (path / name).write_bytes(data)
        document = analyse(path)
        Draft202012Validator(DOCUMENT).validate(document)
        self.assertLessEqual(set(document["engine"]["evidence"]), {row["id"] for row in document["evidence"]})
        return document

    def engine(self, files, **options):
        row = self.scan(files, **options)["engine"]
        return row["name"], row.get("version"), row["basis"]

    def reason(self, files):
        return self.scan(files)["engine"]["reason"]["code"]

    def bundle(self, unity):
        return samples.unityfs([("CAB-ui", samples.serialized([(1, 1, b"\0" * 8, -1)], unity=unity, platform=20), 4)], unity=unity)

    def test_a_version_with_a_line_break_is_its_first_line(self):
        document = analyse(samples.unity_minigame(self.root / "game", unity="2022.3.62t7\n2", signature=b"TuanjieWebData1.0\0"))
        self.assertEqual((document["engine"]["name"], document["engine"]["version"]), ("团结引擎（Unity）", "2022.3.62t7"))

    def test_unity_package_with_scripts_only(self):
        for literal, name, version in (('unityVersion:"2022.3.62f2"', "Unity", "2022.3.62f2"),
                                       ('unityVersion: "6000.6.0f1"', "Unity", "6000.6.0f1"),
                                       ("unityVersion='2022.3.14f1c1'", "Unity", "2022.3.14f1c1"),
                                       ('unityVersion:"2022.3.62t7\\n2"', "团结引擎（Unity）", "2022.3.62t7"),
                                       ("unityVersion:`2022.3.48t1\n1`", "团结引擎（Unity）", "2022.3.48t1")):
            with self.subTest(literal=literal):
                document = self.scan({"game.js": UNITY_CODE + f"var c={{{literal.replace('=', ':')}}};"}, packed=True)
                engine = document["engine"]
                self.assertEqual((engine["name"], engine["version"], engine["basis"]), (name, version, "fact"))
                self.assertEqual(document["status"], "partial")  # the data is on a server, so nothing was counted

    def test_unity_version_that_is_not_stated_stays_unknown(self):
        self.assertEqual(self.engine({"game.js": UNITY_CODE + "var c={unityVersion:n(4)};"}), ("Unity", None, "inference"))
        self.assertEqual(self.reason({"game.js": UNITY_CODE}), "UNITY_VERSION_UNKNOWN")
        two = UNITY_CODE + 'a={unityVersion:"2022.3.1f1"};b={unityVersion:"2021.3.1f1"};'
        self.assertEqual(self.engine({"game.js": two}), ("Unity", None, "inference"))
        self.assertEqual(self.reason({"game.js": two}), "ENGINE_VERSION_CONFLICT")
        # A script that only names a Unity version does not make the package a Unity game.
        self.assertEqual(self.engine({"game.js": 'var c={unityVersion:"2022.3.62f2"};'})[0], "未识别")

    def test_unity_version_comes_from_bundle_headers(self):
        packed = b"\x1b\xaa\x55" * 50  # compressed Player data in a format that is not recognised
        for data, name in (("webgl.data.unityweb.bin", "assets/ui"), ("webgl.data.bin", "assets/ui.bin"),
                           ("webgl.data.unityweb.bin.txt", "assets/ui.txt")):
            with self.subTest(name=name):
                document = self.scan({data: packed, name: self.bundle("2021.3.18f1")})
                engine = document["engine"]
                self.assertEqual((document["status"], engine["name"], engine["version"], engine["basis"]),
                                 ("ok", "Unity", "2021.3.18f1", "fact"))
                self.assertIn("UNITY_WEBDATA_COMPRESSED", [row["code"] for row in document["followUps"]])
        # The header still tells the version when the rest of the bundle is cut off.
        self.assertEqual(self.engine({"assets/ui.bin": self.bundle("2022.3.62t7\n2")[:100]}), ("团结引擎（Unity）", "2022.3.62t7", "fact"))
        self.assertEqual(self.engine({"assets/ui.bin": self.bundle("0.0.0")[:100]}), ("Unity", None, "inference"))

    def test_engine_resources_only_hint_at_the_version(self):
        """The damaged Player data states no version, so the older one of the engine's own resources is an inference."""
        engine = analyse(samples.unity_minigame(self.root / "game", unity="0.0.0", damaged=True))["engine"]
        self.assertEqual((engine["version"], engine["basis"], engine["reason"]["code"]), ("2022.3.15f1", "inference", "UNITY_VERSION_INDIRECT"))

    def test_cocos_version_in_game_code(self):
        code = 't.CocosEngine=cc.ENGINE_VERSION="%s";cc._RF.push(module,"x","Main");\n'
        self.assertEqual(self.engine({"game.js": code % "2.4.11"}), ("Cocos Creator", "2.4.11", "fact"))
        self.assertEqual(self.engine({"game.js": 'cc.ENGINE_VERSION = "2.1.2";'}), ("Cocos Creator", "2.1.2", "fact"))
        # "2.0.0 alpha" is the placeholder of a custom engine build, and other literals are not the engine's version.
        other = code % "2.0.0 alpha" + 'var lib={ENGINE_VERSION:"2.3.4"};'
        self.assertEqual(self.engine({"game.js": other}), ("Cocos Creator", None, "inference"))
        self.assertEqual(self.reason({"game.js": other}), "COCOS_VERSION_UNKNOWN")
        files = {"game.js": other, "subContext.js": code % "2.4.11"}
        self.assertEqual(self.engine(files), ("Cocos Creator", "2.4.11", "inference"))
        self.assertEqual(self.reason(files), "COCOS_VERSION_FROM_OPEN_DATA")

    def test_engine_plugins_state_the_version(self):
        def config(plugin, version, key="gamePlugins"):
            return json.dumps({"deviceOrientation": "portrait", key: {plugin: {"version": version}}})

        game = {"game.js": "require('./main.js');"}
        self.assertEqual(self.engine({**game, "app-config.json": config("cocos", "2.4.18")}), ("Cocos Creator", "2.4.18", "fact"))
        self.assertEqual(self.engine({**game, "game.json": config("cocos", "2.4.18", "plugins")}), ("Cocos Creator", "2.4.18", "fact"))
        # The platform runs the plugin, whatever the open data context was built with.
        self.assertEqual(self.engine({"app-config.json": config("cocos", "2.4.15"), "subContext.js": 'cc.ENGINE_VERSION="2.4.13"'}),
                         ("Cocos Creator", "2.4.15", "fact"))
        self.assertEqual(self.engine({"game.js": LAYA_CODE % "2.0.0", "app-config.json": config("layaPlugin", "2.13.0")}),
                         ("LayaAir", "2.13.0", "fact"))
        self.assertEqual(self.engine({**game, "app-config.json": config("layaPlugin", "latest")}), ("LayaAir", None, "inference"))
        self.assertEqual(self.engine({**game, "app-config.json": config("helper", "2.4.18")})[0], "未识别")

    def test_laya_and_egret_inside_game_code(self):
        document = self.scan({"libs/game.js": LAYA_CODE % "2.13.0", "subContext.js": LAYA_CODE % "2.0.0"})
        engine = document["engine"]
        self.assertEqual((engine["name"], engine["version"], engine["coverage"]), ("LayaAir", "2.13.0", "identify"))  # no content in the package
        self.assertEqual(self.engine({"game.js": 'Laya.version = "3.1.2";Laya.init(1,1);'}), ("LayaAir", "3.1.2", "fact"))
        for files in ({"game.js": LAYA_CODE % "0.0.0"}, {"game.js": "Laya.init(1,1);", "subContext.js": LAYA_CODE % "2.0.0"}):
            self.assertEqual(self.engine(files), ("LayaAir", None, "inference"))
            self.assertEqual(self.reason(files), "ENGINE_VERSION_UNKNOWN")
        self.assertEqual(self.engine({"game.js": EGRET_CODE}), ("Egret", "5.2.32", "fact"))
        # A library that supports several engines names Egret, but does not contain it.
        library = 'function isEgret(){return window.egret&&egret.Capabilities.runtimeType}var engineVersion="1.2.3";'
        self.assertEqual(self.engine({"game.js": library})[0], "未识别")
        self.assertEqual(self.engine({"game.js": library + 'cc.ENGINE_VERSION="2.4.15";'}), ("Cocos Creator", "2.4.15", "fact"))


    def test_cocos2dx_inside_a_wasm_module(self):
        module = b"\0asm\1\0\0\0" + bytes(40) + b"cocos2d-x-3.10\0 Lua 5.1\0" + bytes(40)
        for name, data in (("game/main.wasm.br", brotli.compress(module)), ("game/main.wasm", module), ("lib/arm64-v8a/libcocos2dlua.so", module)):
            with self.subTest(name):
                document = self.scan({"game.js": "start();", name: data})
                engine = document["engine"]
                self.assertEqual((engine["name"], engine["version"], engine["basis"], engine["coverage"]), ("Cocos2d-x", "3.10", "fact", "identify"))
                self.assertIn("Lua", [row["name"] for row in document["stack"]])
        self.assertEqual(self.engine({"game/main.wasm": b"\0asm" + b"cocos2d-x" + bytes(40)}), ("Cocos2d-x", None, "inference"))
        self.assertEqual(self.engine({"game/main.wasm": b"\0asm" + bytes(90)})[0], "未识别")


if __name__ == "__main__":
    unittest.main()
