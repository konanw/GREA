"""Android and iOS builds: what the package holds, its symbols, signing per channel, store limits and the check on a device.

The Editor, the Android programs and adb are stand-ins here. Their real behaviour is checked by the maintainer with a real
Unity and an emulator, see the release steps in docs/维护与发布.md."""

import contextlib
import io
import json
import os
import struct
import zipfile
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.release import CONFIG, CONFIG_DOCUMENT, MANIFEST_DOCUMENT, PACKAGE_DOCUMENT, SIZE_DOCUMENT, SMOKE_DOCUMENT
from grea.development.release import android_smoke, build, mobile, package, size, smoke
from grea.development.release.compare import compare
from grea.development.unity import VERSION
from grea.kernel.errors import DevelopmentError

pytestmark = pytest.mark.skipif(os.name == "nt", reason="The stand-in programs are scripts with an interpreter line")
APP = "org.example.game"
SCENE = "Assets/Boot.unity"


def cli(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route([str(arg) for arg in args])
    return code, json.loads(output.getvalue())


def configure(project, **fields):
    path = project / "Release/release.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(dict(contract=CONFIG, **fields)))


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Game"
    for name, text in {"ProjectSettings/ProjectVersion.txt": f"m_EditorVersion: {VERSION}\n", "Packages/manifest.json": '{"dependencies": {}}',
                       "ProjectSettings/EditorBuildSettings.asset": f"m_Scenes:\n  - enabled: 1\n    path: {SCENE}\n", SCENE: "scene"}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def elf(identity, body=b"", wide=True):
    """A minimal ELF file whose only section is the note with its build ID."""
    note = struct.pack("<III", 4, len(identity), 3) + b"GNU\0" + identity + b"\0" * (-len(identity) % 4)
    header = 64 if wide else 52
    raw = bytearray(header)
    raw[:6] = b"\x7fELF" + bytes([2 if wide else 1, 1])
    table = header + len(note) + len(body)
    if wide:
        struct.pack_into("<Q", raw, 0x28, table)
        struct.pack_into("<HH", raw, 0x3A, 64, 1)
        section = struct.pack("<IIQQQQIIQQ", 0, 7, 0, 0, header, len(note), 0, 0, 4, 0)
    else:
        struct.pack_into("<I", raw, 0x20, table)
        struct.pack_into("<HH", raw, 0x2E, 40, 1)
        section = struct.pack("<IIIIIIIIII", 0, 7, 0, 0, header, len(note), 0, 0, 4, 0)
    return bytes(raw) + note + body + section


# Stands in for the Unity Editor: it reads the same job and writes the files an Android or iOS build writes.
EDITOR = f'''#!/usr/bin/env python3
import base64, json, os, secrets, sys, zipfile
from pathlib import Path
job = json.loads(Path(base64.b64decode(os.environ["GREA_DEVELOPMENT_RELEASE_JOB_BASE64"]).decode()).read_text())
project, log = (Path(sys.argv[sys.argv.index(name) + 1]) for name in ("-projectPath", "-logFile"))
mode = (project / "Assets/mode.txt").read_text() if (project / "Assets/mode.txt").is_file() else ""
assert sys.argv[sys.argv.index("-buildTarget") + 1] == job["target"] and not any(name.startswith("GREA_ANDROID") for name in os.environ)
out, report = Path(job["output"]), Path(job["report"])
done = dict(stage="done", error="", result="Succeeded", errors=0, warnings=1, missingScenes=[], applicationId=job["applicationId"] or "{APP}",
            version=job["version"] or "1.0.0", buildNumber=str(job["buildNumber"] or 1))
if mode == "offline":
    log.write_text("* What went wrong:\\n> Could not resolve com.android.tools.build:gradle:9.0.0.\\n")
    sys.exit(1)
log.write_text("ok")
if mode == "stopped":
    log.write_text("Error building Player: BuildFailedException: build the content first\\n")
    report.write_text(json.dumps(dict(done, stage="player", error="BuildPlayer returned Failed with 2 errors")))
    sys.exit(1)
if job["target"] == "iOS":
    for name, text in {{"Unity-iPhone.xcodeproj/project.pbxproj": "x", "Data/boot.config": "a=1\\nbuild-guid=" + secrets.token_hex(16) + "\\n",
                       "Data/Raw/a.bundle": "b" * 50, "Classes/main.mm": "int main;"}}.items():
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_text(text)
else:
    assert Path(os.environ["GRADLE_USER_HOME"]).is_relative_to(os.environ["HOME"]) is False and os.environ["ANDROID_USER_HOME"]
    (Path(os.environ["ANDROID_USER_HOME"]) / "debug.keystore").write_text("test key")
    elves = project / "Assets/elf"
    base = "base/" if job["package"] == "aab" else ""
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as file:
        def add(name, raw): file.writestr(zipfile.ZipInfo(base + name), raw)
        for arch in job["architectures"]:
            for path in sorted(elves.iterdir()): add(f"lib/{{arch}}/{{path.name}}", path.read_bytes())
        add("classes.dex", b"dex" * 10)
        add("assets/bin/Data/boot.config", "a=1\\nbuild-guid=" + job["buildGuid"] + "\\n")
        add("assets/bin/Data/data.unity3d", (project / "{SCENE}").read_bytes() * 100)
        add("assets/own.txt", "x")
        file.writestr(zipfile.ZipInfo("META-INF/TEST.SF" if base else "META-INF/com/android/build/app.properties"), "x")  # ZipInfo: no time of day
    with zipfile.ZipFile(out.parent / "game-1-IL2CPP.symbols.zip", "w") as file:
        for path in sorted(elves.iterdir()):
            if not (mode == "nosymbols" and path.name == "libil2cpp.so"): file.writestr("arm64-v8a/" + path.name + ".sym", path.read_bytes() + b"more")
    (out.parent / "game_BackUpThisFolder_ButDontShipItWithYourGame").mkdir()
Path(job["assets"]).write_text(json.dumps(dict(contract="grea-release-assets/1", files=[dict(file="sharedassets0.assets", overhead=1,
    assets=[dict(path="Assets/Art/Big.png", type="Texture2D", bytes=900)])], scenes=[])))
report.write_text(json.dumps(done))
'''
# Stands in for the programs of the Android module. Every call is written down, so a secret on a command line shows up.
PROGRAM = '''#!/usr/bin/env python3
import json, os, shutil, sys
from pathlib import Path
name, args = Path(sys.argv[0]).name, sys.argv[1:]
with (Path(__file__).resolve().parents[2] / "calls.jsonl").open("a") as file: file.write(json.dumps([name, *args]) + "\\n")
def value(flag): return args[args.index(flag) + 1]
if name == "zipalign":
    if "-c" not in args: shutil.copy(args[-2], args[-1])
elif name == "jarsigner":
    if "-verify" not in args:
        assert os.environ[value("-storepass:env")] == "pass-word"
        shutil.copy(args[-2], value("-signedjar"))
elif name == "keytool": print("SHA256: " + ":".join(["AB"] * 32))
elif "sign" in args:
    if os.environ[value("--ks-pass")[4:]] not in ("pass-word", "android"):
        print("Failed to load signer\\n\\tat java.base/KeyStore.load(KeyStore.java:1)\\nwrong " + os.environ[value("--ks-pass")[4:]], file=sys.stderr)
        sys.exit(2)
    shutil.copy(args[-1], value("--out"))
elif "verify" in args: print("Signer #1 certificate SHA-256 digest: " + "cd" * 32)
elif "build-apks" in args: Path(next(arg for arg in args if arg.startswith("--output="))[9:]).write_text("apks")
elif "get-size" in args: print("MIN,MAX\\n100," + ("600000000" if "--modules=base" in args else "700000000"))
'''
ADB = '''#!/usr/bin/env python3
import sys
from pathlib import Path
here = Path(sys.argv[0]).resolve().parent
mode, args, text = (here / "mode").read_text(), sys.argv[1:], " ".join(sys.argv[1:])
if (here / "restarted").is_file() and (here / "restarted").read_text() == "cut":
    if "am start" in text:
        (here / "restarted").unlink()
        print("Starting: Intent { cmp=APP/com.unity.Main }")
        sys.exit(255)
elif (here / "restarted").is_file() and "screencap" in text:
    if (here / "restarted").read_text() == "half":
        (here / "restarted").unlink()
        sys.stdout.buffer.write((here / "shot.png").read_bytes()[:60])
        sys.exit()
    (here / "restarted").unlink()
    sys.exit("* daemon not running; starting now at tcp:5037\\nerror: device 'emulator-1' not found")
if args == ["devices"]:
    print("List of devices attached\\nemulator-1\\tdevice\\nphone-2\\tunauthorized\\n")
    sys.exit()
assert args[:2] == ["-s", "emulator-1"]
with (here / "calls.txt").open("a") as file: file.write(" ".join(args[2:]) + "\\n")
answers = {"sys.boot_completed": "1", "cpu.abilist": "x86" if mode == "x86" else "arm64-v8a,armeabi-v7a", "cpu.abi": "arm64-v8a", "product.model": "Test",
           "version.release": "13", "resolve-activity": "priority=0\\nAPP/com.unity.Main", "pidof": "" if mode == "crash" else "77",
           "meminfo": "TOTAL PSS:   2048", "wm size": "Physical size: 750x1334"}
if "list packages" in text: print("package:APP.other" + ("\\npackage:APP" if mode == "installed" else ""))
elif "screencap" in text: sys.stdout.buffer.write((here / ("black.png" if mode == "black" else "shot.png")).read_bytes())
elif "logcat -d" in text: print((here / "log.txt").read_text() if mode in ("crash", "throws") else "12-20 10:00:00.000  9 9 I Unity   : fine")
elif "dumpsys activity" in text: print("  topResumedActivity=Record{1 u0 " + ("com.android.permission" if mode == "hidden" else "APP") + "/.Main}")
else: print(next((value for key, value in answers.items() if key in text), ""))
'''.replace("APP", APP)
LOG = f"""12-20 10:00:00.100   500   600 I ActivityManager: Start proc 77:{APP}/u0a126 for next-top-activity
12-20 10:00:01.000    77    90 I Unity   : starting
12-20 10:00:02.000    77    90 E Unity   : NullReferenceException: Object reference not set to an instance of an object
12-20 10:00:02.000    77    90 E Unity   :   at Game.Broken () [0x00000] in <0>:0
12-20 10:00:02.000    77    90 E Unity   : --- End of inner exception stack trace ---
12-20 10:00:02.000    77    90 E Unity   :
12-20 10:00:02.000    77    90 E Unity   : Game.Boot:MoveNext()
12-20 10:00:02.000    77    90 E Unity   :
12-20 10:00:02.000    77    90 E Unity   : System.InvalidOperationException: in the same moment
12-20 10:00:02.100    77    90 E Unity   : Shader is missing
12-20 10:00:02.200    33    33 E Unity   : another game
12-20 10:00:03.000    77    90 F libc    : Fatal signal 11 (SIGSEGV), code 1 in tid 90 (UnityMain), pid 77
12-20 10:00:03.100    77    77 E AndroidRuntime: FATAL EXCEPTION: main
12-20 10:00:03.100    77    77 E AndroidRuntime: Process: {APP}, PID: 77
12-20 10:00:03.100    77    77 E AndroidRuntime: java.lang.RuntimeException: boom
12-20 10:00:03.100    77    77 E AndroidRuntime: 	at com.example.Main.run(Main.java:1)
"""


def program(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture
def editor(tmp_path, monkeypatch, project):
    monkeypatch.setenv("GREA_TOOLS_HOME", str(tmp_path / "tools"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in (package.KEYSTORE, package.STORE_PASSWORD, package.ALIAS, package.KEY_PASSWORD):
        monkeypatch.delenv(name, raising=False)
    for name, identity in {"libil2cpp.so": b"\1" * 20, "libunity.so": b"\2" * 8}.items():
        (project / "Assets/elf").mkdir(exist_ok=True)
        (project / "Assets/elf" / name).write_bytes(elf(identity, name.encode()))
    root = tmp_path / "editor" / VERSION / "Editor"
    module = root / "Data/PlaybackEngines/AndroidPlayer"
    (root / "Data/PlaybackEngines/iOSSupport").mkdir(parents=True)
    for name in ("OpenJDK/bin/java", "OpenJDK/bin/jarsigner", "OpenJDK/bin/keytool", "SDK/build-tools/zipalign"):
        program(module / name, PROGRAM)
    for version in ("9.0.0", "36.0.0"):
        (module / f"SDK/build-tools/{version}/lib").mkdir(parents=True)
        (module / f"SDK/build-tools/{version}/lib/apksigner.jar").write_text("jar")
    program(module / "SDK/build-tools/36.0.0/zipalign", PROGRAM)
    (module / "Tools").mkdir()
    (module / "Tools/bundletool-all-1.jar").write_text("jar")
    program(root / "Unity", EDITOR)
    return root / "Unity"


def calls(editor):
    rows = []
    for path in editor.parent.rglob("calls.jsonl"):
        rows += [json.loads(line) for line in path.read_text().splitlines()]
    return rows


def failed(code, operation, *args, **options):
    with pytest.raises(DevelopmentError) as caught:
        operation(*args, **options)
    assert caught.value.code == code, caught.value
    return str(caught.value)


# -- build -------------------------------------------------------------------------------------------------------


def test_an_android_build_records_its_identity_sizes_and_symbols(project, editor, tmp_path):
    configure(project, applicationId="com.studio.game", androidArchitectures=["arm64-v8a", "armeabi-v7a"])
    arguments = ["build", "release-build", "--project", project, "--platform", "android", "--editor-path", editor, "--app-version", "1.2.0",
                 "--build-number", "7", "--output"]
    code, receipt = cli(*arguments, tmp_path / "one")
    assert code == 0, receipt
    cli(*arguments, tmp_path / "two")
    one, two = (json.loads((tmp_path / name / "release-manifest.json").read_text()) for name in ("one", "two"))
    Draft202012Validator(MANIFEST_DOCUMENT).validate(one)
    assert one["app"] == dict(id="com.studio.game", version="1.2.0", buildNumber="7") and one["releaseId"].endswith("-android")
    assert one["parameters"]["architectures"] == ["arm64-v8a", "armeabi-v7a"] and one["tools"]["emscripten"] is None
    assert one["artifact"]["normalized"] == [dict(path="game.apk", entry="assets/bin/Data/boot.config", field="build-guid")]
    assert one["files"] == two["files"] and compare(tmp_path / "one", tmp_path / "two")["identical"]
    # Only the package is delivered; what Unity writes beside it is kept apart.
    assert [path.name for path in (tmp_path / "one/player").iterdir()] == ["game.apk"]
    assert one["symbols"]["path"] == "symbols/game-1-IL2CPP.symbols.zip" and all(row["symbols"] for row in one["symbols"]["libraries"])
    assert {row["buildId"] for row in one["symbols"]["libraries"]} == {"01" * 20, "02" * 8}
    assert set(one["sizes"]["roles"]) == {"code", "java", "data", "streaming", "resources"}
    assert one["sizes"]["total"]["bytes"] == (tmp_path / "one/player/game.apk").stat().st_size
    # Gradle and the test key stay in GREA's folder.
    assert (tmp_path / "tools/android/gradle").is_dir() and not (tmp_path / "home").exists()


def test_a_changed_android_build_names_the_entries_that_differ(project, editor, tmp_path):
    build.build(project, tmp_path / "one", editor, platform="android")
    (project / SCENE).write_text("another scene")
    build.build(project, tmp_path / "two", editor, platform="android", build_number=2)
    result = compare(tmp_path / "one", tmp_path / "two")
    assert result["files"] == [dict(path="game.apk", change="modified", entries=["assets/bin/Data/boot.config", "assets/bin/Data/data.unity3d"])]
    assert result["settings"] == ["parameters.buildNumber"]


def test_a_build_whose_symbols_do_not_fit_is_refused(project, editor, tmp_path):
    (project / "Assets/mode.txt").write_text("nosymbols")
    assert "libil2cpp.so" in failed("RELEASE_SYMBOLS", build.build, project, tmp_path / "out", editor, platform="android")
    assert not (tmp_path / "out/release-manifest.json").exists()


def test_a_failed_gradle_download_is_named(project, editor, tmp_path):
    (project / "Assets/mode.txt").write_text("offline")
    assert "com.android.tools.build" in failed("RELEASE_GRADLE_DOWNLOAD", build.build, project, tmp_path / "out", editor, platform="android")


def test_a_build_stopped_by_the_project_says_why(project, editor, tmp_path):
    (project / "Assets/mode.txt").write_text("stopped")
    assert "build the content first" in failed("RELEASE_BUILD_FAILED", build.build, project, tmp_path / "out", editor, platform="android")


def test_an_ios_build_is_an_xcode_project_without_a_delivered_size(project, editor, tmp_path):
    for name in ("one", "two"):
        code, receipt = cli("build", "release-build", "--project", project, "--platform", "ios", "--editor-path", editor, "--output", tmp_path / name)
        assert code == 0, receipt
    manifest = json.loads((tmp_path / "one/release-manifest.json").read_text())
    assert compare(tmp_path / "one", tmp_path / "two")["identical"] and manifest["parameters"]["package"] == "xcode"
    assert manifest["sizes"]["total"]["compressedBytes"] is None and set(manifest["sizes"]["roles"]) == {"data", "streaming", "project"}
    assert "architectures" not in manifest["parameters"] and "symbols" not in manifest
    for action, extra in (("release-size", ()), ("release-smoke", ("--browser-path", editor)), ("release-package", ("--output", tmp_path / "p", "--editor-path", editor))):
        code, receipt = cli("build", action, "--build", tmp_path / "one", *extra)
        assert code == 3 and receipt["error"]["code"] == "RELEASE_PLATFORM", receipt


def test_options_of_another_platform_are_refused(project, editor, tmp_path):
    for platform, options in (("ios", ("--package", "aab")), ("web", ("--build-number", "3")), ("web", ("--app-version", "1"))):
        code, receipt = cli("build", "release-build", "--project", project, "--platform", platform, "--editor-path", editor, "--output",
                            tmp_path / "out", *options)
        assert code == 3 and not (tmp_path / "out").exists(), receipt
    assert "SDK" in failed("RELEASE_ANDROID_MODULE", build.support, tmp_path / "none/Editor/Unity", "android")
    for bad in ("game", "1com.x", "com..x", "com.x y"):
        assert next(Draft202012Validator(CONFIG_DOCUMENT).iter_errors(dict(contract=CONFIG, applicationId=bad)), None)


@pytest.mark.parametrize("wide", [True, False])
def test_build_ids_are_read_from_both_kinds_of_library(wide):
    assert mobile.build_id(elf(b"\xab\xcd" * 10, b"code", wide)) == "abcd" * 10
    for raw in (b"", b"\x7fELF", b"MZ" * 40, elf(b"\1" * 20, wide=wide)[:-38]):
        assert mobile.build_id(raw) is None


# -- signing -----------------------------------------------------------------------------------------------------


@pytest.fixture
def key(tmp_path, monkeypatch):
    store = tmp_path / "release.jks"
    store.write_text("key")
    for name, value in {package.KEYSTORE: store, package.STORE_PASSWORD: "pass-word", package.ALIAS: "game"}.items():
        monkeypatch.setenv(name, str(value))
    return store


@pytest.mark.parametrize("kind, prefix", [("apk", ""), ("aab", "base/")])
def test_every_channel_gets_the_same_content_and_its_own_mark(project, editor, tmp_path, key, kind, prefix):
    build.build(project, tmp_path / "one", editor, platform="android", package=kind, version="1.2.0", build_number=7)
    code, receipt = cli("build", "release-package", "--build", tmp_path / "one", "--output", tmp_path / "signed", "--editor-path", editor,
                        "--channel", "store-a", "--channel", "store_b")
    assert code == 0, receipt
    document = json.loads((tmp_path / "signed/release-package.json").read_text())
    Draft202012Validator(PACKAGE_DOCUMENT).validate(document)
    assert [row["path"] for row in document["packages"]] == [f"{APP}-1.2.0-7-store-a.{kind}", f"{APP}-1.2.0-7-store_b.{kind}"]
    assert document["signing"] == dict(mode="release", certificateSha256=("cd" if kind == "apk" else "ab") * 32) and document["warnings"]
    original = mobile.entry_digests(tmp_path / f"one/player/game.{kind}")
    for row in document["packages"]:
        path = tmp_path / "signed" / row["path"]
        entries = mobile.entry_digests(path)
        with zipfile.ZipFile(path) as archive:
            assert json.loads(archive.read(prefix + package.MARK))["channel"] == row["channel"]
        del entries[prefix + package.MARK]
        assert entries == {name: value for name, value in original.items() if name != "META-INF/TEST.SF"}  # The old signature is gone.
    assert sorted(path.name for path in (tmp_path / "signed").iterdir()) == sorted([row["path"] for row in document["packages"]] + ["release-package.json"])
    # Passwords reach the programs through the environment only, and nothing written contains them.
    assert "pass-word" not in json.dumps(calls(editor)) + json.dumps(receipt) + json.dumps(document)
    assert str(key) not in json.dumps(document)


def test_signing_names_what_is_missing_and_leaves_nothing_behind(project, editor, tmp_path, monkeypatch, key):
    build.build(project, tmp_path / "one", editor, platform="android")
    sign = dict(build=tmp_path / "one", output=tmp_path / "signed", editor=editor)
    monkeypatch.setenv(package.STORE_PASSWORD, "wrong-one")
    message = failed("RELEASE_SIGNING", package.package, **sign)
    assert "Failed to load signer" in message and "wrong-one" not in message and "KeyStore.java" not in message
    monkeypatch.delenv(package.ALIAS)
    assert package.ALIAS in failed("RELEASE_SIGNING_KEY", package.package, **sign)
    for channels in (["A"], ["a b"], ["a", "a"], ["../x"]):
        failed("RELEASE_CHANNEL", package.package, **sign, channels=channels, test=True)
    assert not (tmp_path / "signed").exists()
    assert package.package(**sign, test=True)["signing"]["mode"] == "test"


def test_a_development_build_or_default_identifier_is_not_signed_for_release(project, editor, tmp_path, key):
    build.build(project, tmp_path / "dev", editor, platform="android", development=True)
    failed("RELEASE_DEVELOPMENT_BUILD", package.package, tmp_path / "dev", tmp_path / "signed", editor)
    configure(project, applicationId="com.DefaultCompany.Game")
    build.build(project, tmp_path / "default", editor, platform="android")
    failed("RELEASE_APPLICATION_ID", package.package, tmp_path / "default", tmp_path / "signed", editor)


# -- store limits ------------------------------------------------------------------------------------------------


def test_store_limits_of_both_package_formats(project, editor, tmp_path, monkeypatch):
    configure(project, budget={"package": "1KiB", "startup": "1MiB"})
    build.build(project, tmp_path / "apk", editor, platform="android")
    build.build(project, tmp_path / "aab", editor, platform="android", package="aab")
    result = size.size(tmp_path / "apk")
    Draft202012Validator(SIZE_DOCUMENT).validate({key: value for key, value in result.items() if key != "report"})
    assert result["platform"] == "googleplay" and result["verdict"] == "within" and result["limits"]["values"] == dict(package=100_000_000)
    [late] = result["warnings"]
    assert late["code"] == "BUDGET_TARGET_MISSED" and "Assets/Art/Big.png" in late["message"]
    assert any(note.startswith("包内按用途：") and "StreamingAssets" in note for note in result["notes"])
    assert any("首次下载 不适用" in note for note in result["notes"])
    monkeypatch.setitem(size.PLAY_LIMITS["apk"], "package", 100)
    assert size.size(tmp_path / "apk")["verdict"] == "exceeded"
    code, receipt = cli("build", "release-size", "--build", tmp_path / "aab", "--editor-path", editor)
    states = {row["budget"]: (row["state"], row["actual"]) for row in receipt["result"]["checks"]}
    assert code == 1 and states == dict(main=("exceeded", 600_000_000), package=("target_missed", 700_000_000)), receipt
    failed("RELEASE_PLATFORM", size.size, tmp_path / "apk", platform="weixin")
    failed("EDITOR_MISSING", size.size, tmp_path / "aab")


# -- device check ------------------------------------------------------------------------------------------------


@pytest.fixture
def adb(tmp_path):
    from PIL import Image

    root = tmp_path / "sdk"
    program(root / "adb", ADB)
    picture = Image.new("RGB", (20, 20), "black")
    picture.save(root / "black.png")
    picture.paste("white", (0, 0, 10, 20))
    picture.save(root / "shot.png")
    (root / "log.txt").write_text(LOG)
    return root / "adb"


CASES = {"good": [], "black": ["画面是空的"], "hidden": ["不是这个游戏"], "throws": ["NullReferenceException", "Shader is missing"],
         "crash": ["自己退出", "SIGSEGV"]}


@pytest.mark.parametrize("mode", CASES)
def test_the_start_check_on_a_device(project, editor, tmp_path, adb, monkeypatch, mode):
    monkeypatch.setattr(android_smoke.time, "sleep", lambda seconds: None)
    build.build(project, tmp_path / "one", editor, platform="android")
    (adb.parent / "mode").write_text(mode)
    code, receipt = cli("build", "release-smoke", "--build", tmp_path / "one", "--device", "emulator-1", "--adb-path", adb)
    result = receipt["result"]
    assert code == (1 if CASES[mode] else 0) and result["status"] == ("failed" if CASES[mode] else "passed"), receipt
    Draft202012Validator(SMOKE_DOCUMENT).validate({key: value for key, value in result.items() if key != "report"})
    for text in CASES[mode]:
        assert any(text in reason for reason in result["reasons"]), result["reasons"]
    assert result["device"] == dict(serial="emulator-1", model="Test", android="13", abi="arm64-v8a") and result["viewport"] == "750x1334"
    assert result["memoryBytes"] == (None if mode == "crash" else 2048 * 1024)
    done = (adb.parent / "calls.txt").read_text().splitlines()
    assert sum(line.startswith("install ") for line in done) == 1 and f"shell pm uninstall {APP}" in done
    assert (tmp_path / "one/smoke/attempt-1/logcat.txt").is_file()


@pytest.mark.parametrize("how", ["lost", "half", "cut"])
def test_a_restarted_adb_server_does_not_end_the_check(project, editor, tmp_path, adb, monkeypatch, how):
    monkeypatch.setattr(android_smoke.time, "sleep", lambda seconds: None)
    build.build(project, tmp_path / "one", editor, platform="android")
    (adb.parent / "mode").write_text("good")
    (adb.parent / "restarted").write_text(how)
    assert smoke.smoke(tmp_path / "one", adb=adb, device="emulator-1", seconds=5)["status"] == "passed"
    assert not (adb.parent / "restarted").exists()


def test_a_device_is_named_by_the_user_and_an_installed_game_is_left_alone(project, editor, tmp_path, adb, monkeypatch):
    monkeypatch.setattr(android_smoke.time, "sleep", lambda seconds: None)
    build.build(project, tmp_path / "one", editor, platform="android")
    (adb.parent / "mode").write_text("installed")
    check = dict(build=tmp_path / "one", adb=adb, seconds=5)
    assert "emulator-1" in failed("RELEASE_DEVICE", smoke.smoke, **check)
    assert "没有授权" in failed("RELEASE_DEVICE", smoke.smoke, **check, device="phone-2")
    failed("RELEASE_APP_INSTALLED", smoke.smoke, **check, device="emulator-1")
    (adb.parent / "mode").write_text("x86")
    assert "arm64-v8a" in failed("RELEASE_DEVICE", smoke.smoke, **check, device="emulator-1")
    done = (adb.parent / "calls.txt").read_text()
    assert "install" not in done.replace("list packages", "") and not (tmp_path / "one/smoke").exists()
    build.build(project, tmp_path / "aab", editor, platform="android", package="aab")
    failed("RELEASE_PACKAGE_FORMAT", smoke.smoke, tmp_path / "aab", adb=adb, device="emulator-1")


def test_only_problems_of_the_game_itself_are_counted():
    rows = android_smoke.problems(LOG, android_smoke.processes(LOG, APP))
    assert [(row["kind"], row["text"].split(":")[0]) for row in rows] == [("exception", "NullReferenceException"),
                                                                        ("exception", "System.InvalidOperationException"), ("console", "Shader is missing"),
                                                                        ("crash", "Fatal signal 11 (SIGSEGV), code 1 in tid 90 (UnityMain), pid 77"),
                                                                        ("crash", "java.lang.RuntimeException")]
    assert android_smoke.problems(LOG, android_smoke.processes(LOG, "org.example")) == []
