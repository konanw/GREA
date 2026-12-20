"""The content store: versions that never change, the check against the installed app, shares, rollback and the difference."""

import contextlib
import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.content import CHANNEL_DOCUMENT, RELEASE_DOCUMENT
from grea.contracts.release import MANIFEST
from grea.development.release import artifact, content, workspace
from grea.development.unity import VERSION
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import write_json


def cli(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route([str(arg) for arg in args])
    return code, json.loads(output.getvalue())


def failed(code, operation, *args, **options):
    with pytest.raises(DevelopmentError) as caught:
        operation(*args, **options)
    assert caught.value.code == code, caught.value
    return str(caught.value)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Game"
    for name, text in {"ProjectSettings/ProjectVersion.txt": f"m_EditorVersion: {VERSION}\n", "Packages/manifest.json": "{}",
                       "Assets/Hero.cs": "class Hero {}", "Assets/Editor/Build.cs": "class Build {}", "Assets/Hero.prefab": "hero"}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def app(tmp_path, project, name="app", number="5", platform="android"):
    """What release-build leaves behind for one installed app."""
    build = tmp_path / name
    (build / "player").mkdir(parents=True)
    (build / "player/game.apk").write_bytes(b"app" + number.encode())
    shutil.copytree(project, build / "workspace")
    rows = [dict(path=path.relative_to(project).as_posix(), bytes=path.stat().st_size, sha256=content.digest_file(path, max_bytes=1 << 30))
            for path in workspace.inputs(project, ())]
    write_json(build / "inputs.json", dict(schemaVersion=1, files=rows))
    files = artifact.inventory(build / "player")
    write_json(build / "release-manifest.json", dict(
        schemaVersion=1, contract=MANIFEST, releaseId="x", createdUtc="x", source=dict(commit=None, dirty=None, ignoredInputs=None, inputsSha256="0" * 64, inputFiles=len(rows)),
        tools=dict(grea="x", unity=VERSION, emscripten=None, host="x", buildScriptsSha256="0" * 64),
        parameters=dict(platform=platform, development=False, scenes=["Assets/A.unity"], contentBuild=None, viewport=None, library="cold", package="apk"),
        artifact=dict(root="player", contentSha256=artifact.content_sha256(files), normalized=[]),
        sizes=dict(total=dict(bytes=1, compressedBytes=1), roles={}, data=[], largest=[]), files=files, app=dict(id="org.example.game", version="1", buildNumber=number)))
    return build


def built(tmp_path, version, **bundles):
    """A content folder as YooAsset writes it: hashed names, the manifest of this version, and files beside the content."""
    root = tmp_path / f"content-{version}"
    root.mkdir()
    for name, text in {**{f"{key}_{value}.bundle": value * 10 for key, value in bundles.items()}, f"Main_{version}.bytes": version, f"Main_{version}.hash": version,
                       "Main.version": version, f"Main_{version}.report": version, "link.xml": version}.items():
        (root / name).write_text(text)
    return root


@pytest.fixture
def store(tmp_path, project):
    """Three published versions; v1 is current."""
    build, place = app(tmp_path, project), tmp_path / "store"
    for version, hero in (("v1", "aa"), ("v2", "bb"), ("v3", "cc")):
        content.publish(place, built(tmp_path, version, hero=hero, ui="same"), version, build, project=project)
    content.rollout(place, "android", "stable", "v1", 10_000)
    return place


def state(store):
    return json.loads((store / "channels/android/stable.json").read_text())


# -- publish -----------------------------------------------------------------------------------------------------


def test_a_version_holds_the_content_once_and_records_the_apps_it_fits(tmp_path, project):
    build, place = app(tmp_path, project), tmp_path / "store"
    code, receipt = cli("build", "content-publish", "--store", place, "--source", built(tmp_path, "v1", hero="aa", ui="same"), "--version", "v1",
                        "--build", build, "--project", project)
    assert code == 0, receipt
    result = receipt["result"]
    assert (result["files"], result["newFiles"], result["minBuild"], result["maxBuild"], result["code"]["state"]) == (4, 4, 5, None, "same")
    assert sorted(result["leftOut"]) == ["Main.version", "Main_v1.report", "link.xml"]
    second = content.publish(place, built(tmp_path, "v2", hero="bb", ui="same"), "v2", build, project=project, max_build=9)
    assert second["newFiles"] == 3 and second["maxBuild"] == 9  # The shared bundle is stored once.
    document = json.loads((place / "releases/android/v1.json").read_text())
    Draft202012Validator(RELEASE_DOCUMENT).validate(document)
    assert document["unity"] == VERSION and str(tmp_path) not in json.dumps(document)
    failed("CONTENT_VERSION_EXISTS", content.publish, place, tmp_path / "content-v1", "v1", build, project=project)


def test_content_from_other_code_than_the_app_is_refused(tmp_path, project):
    build, source = app(tmp_path, project), built(tmp_path, "v1", hero="aa")
    publish = dict(store=tmp_path / "store", source=source, version="v1", build=build)
    assert "--project" in failed("CONTENT_PROJECT", content.publish, **publish)
    (project / "Assets/Hero.prefab").write_text("changed art")
    (project / "Assets/Editor/Build.cs").write_text("class Build { int x; }")  # Editor code is in no app.
    (project / "Assets/Hero.cs").write_text("class Hero { int speed; }")
    assert "Assets/Hero.cs" in failed("CONTENT_CODE_CHANGED", content.publish, **publish, project=project)
    assert not (tmp_path / "store/releases/android/v1.json").exists()
    result = content.publish(**publish, project=project, accept="speed is only read by the server tool")
    assert result["code"] == dict(state="accepted", changed=["Assets/Hero.cs"], reason="speed is only read by the server tool")
    # Content that the app's own build generated was made from the app's code.
    shutil.copytree(source, build / "workspace/Bundles/v1")
    assert content.publish(tmp_path / "other", build / "workspace/Bundles/v1", "v1", build)["code"]["state"] == "same"


def test_names_versions_and_numbers_that_would_confuse_players_are_refused(tmp_path, project):
    build, place = app(tmp_path, project), tmp_path / "store"
    content.publish(place, built(tmp_path, "v1", hero="aa"), "v1", build, project=project)
    second = built(tmp_path, "v2", hero="aa")
    (second / "hero_aa.bundle").write_text("other bytes")
    assert "hero_aa.bundle" in failed("CONTENT_NAME_REUSED", content.publish, place, second, "v2", build, project=project)
    assert "v2" in failed("CONTENT_VERSION_NAME", content.publish, place, second, "v9", build, project=project)
    failed("CONTENT_NAME", content.publish, place, second, "../v2", build, project=project)
    failed("CONTENT_BUILDS", content.publish, place, second, "v2", build, project=project, max_build=4)
    failed("CONTENT_BUILD", content.publish, place, second, "v2", app(tmp_path, project, "old", number="0"), project=project)
    failed("RELEASE_PLATFORM", content.publish, place, second, "v2", app(tmp_path, project, "web", platform="web"), project=project)
    (tmp_path / "documents").mkdir()
    (tmp_path / "documents/letter.txt").write_text("x")
    failed("CONTENT_STORE", content.publish, tmp_path / "documents", second, "v2", build, project=project)


# -- hand out and take back --------------------------------------------------------------------------------------


def test_a_version_goes_to_a_share_then_to_everybody(store):
    code, receipt = cli("build", "content-rollout", "--store", store, "--platform", "android", "--channel", "stable", "--version", "v2", "--percent", "12.5")
    assert code == 0, receipt
    Draft202012Validator(CHANNEL_DOCUMENT).validate(state(store))
    assert state(store)["candidate"]["share"] == 1250 and state(store)["current"]["version"] == "v1"
    installs = [f"install-{number}" for number in range(4000)]
    early = {install for install in installs if content.pick(state(store), 5, install) == "v2"}
    assert 400 < len(early) < 600
    assert {content.pick(state(store), 5, install) for install in installs} == {"v1", "v2"}
    content.rollout(store, "android", "stable", "v2", 5000)
    later = {install for install in installs if content.pick(state(store), 5, install) == "v2"}
    assert early < later and 1850 < len(later) < 2150
    assert "v2" in failed("CONTENT_CANDIDATE", content.rollout, store, "android", "stable", "v3", 100)
    content.rollout(store, "android", "stable", "v2", 10_000, "no new crashes")
    assert state(store)["candidate"] is None and state(store)["current"]["version"] == "v2" and state(store)["previous"][0]["version"] == "v1"
    # Another version picks other players first.
    content.rollout(store, "android", "stable", "v3", 1250)
    assert len({install for install in installs if content.pick(state(store), 5, install) == "v3"} & early) < 200


def test_one_command_takes_a_version_back_and_it_stays_away(store):
    content.rollout(store, "android", "stable", "v2", 1000)
    code, receipt = cli("build", "content-rollback", "--store", store, "--platform", "android", "--channel", "stable", "--reason", "crash after login")
    assert code == 0 and receipt["result"]["withdrawn"] == ["v2"], receipt
    assert state(store)["candidate"] is None and state(store)["current"]["version"] == "v1"
    failed("CONTENT_WITHDRAWN", content.rollout, store, "android", "stable", "v2", 10_000)
    content.rollout(store, "android", "stable", "v3", 10_000)
    content.rollback(store, "android", "stable", "wrong prices")
    assert state(store)["current"]["version"] == "v1" and state(store)["withdrawn"] == ["v2", "v3"] and state(store)["previous"] == []
    failed("CONTENT_NO_PREVIOUS", content.rollback, store, "android", "stable", "again")
    code, receipt = cli("build", "content-status", "--store", store, "--verify")
    assert code == 0 and receipt["result"]["ok"]
    [channel] = receipt["result"]["channels"]
    assert [row["action"] for row in channel["history"]] == ["start", "rollout", "rollback", "promote", "rollback"]
    assert channel["history"][2]["reason"] == "crash after login" and channel["revision"] == 5


def test_a_rollback_can_name_an_older_version(store):
    content.rollout(store, "android", "stable", "v2", 10_000)
    content.rollout(store, "android", "stable", "v3", 10_000)
    content.rollback(store, "android", "stable", "both are broken", to="v1")
    assert state(store)["current"]["version"] == "v1" and state(store)["withdrawn"] == ["v3"]


def test_older_apps_keep_the_version_that_fits_them(tmp_path, project, store):
    newer = app(tmp_path, project, "newer", number="8")
    content.publish(store, built(tmp_path, "v4", hero="dd"), "v4", newer, project=project)
    result = content.rollout(store, "android", "stable", "v4", 9999)
    assert result["warnings"] and "8" in result["warnings"][0]
    assert {content.pick(state(store), 5, str(number)) for number in range(50)} == {"v1"}
    assert content.pick(state(store), 8, "someone") == "v4" and content.pick(state(store), 4, "someone") is None


def test_a_damaged_version_is_never_handed_out(store):
    (store / "files/android/hero_bb.bundle").write_text("cut off")
    assert "hero_bb.bundle" in failed("CONTENT_DAMAGED", content.rollout, store, "android", "stable", "v2", 100)
    code, receipt = cli("build", "content-status", "--store", store, "--verify")
    assert code == 1 and [row["damaged"] for row in receipt["result"]["releases"]] == [[], ["hero_bb.bundle"], []]


def test_a_channel_starts_with_everybody(store):
    failed("CONTENT_FIRST", content.rollout, store, "android", "test", "v1", 500)
    failed("CONTENT_CURRENT", content.rollout, store, "android", "stable", "v1", 500)
    failed("CONTENT_VERSION", content.rollout, store, "android", "stable", "v8", 500)
    failed("CONTENT_VERSION", content.rollout, store, "ios", "stable", "v1", 10_000)
    failed("CONTENT_CHANNEL", content.rollback, store, "android", "beta", "x")
    for bad in ("0", "101", "5.123", "many"):
        code, receipt = cli("build", "content-rollout", "--store", store, "--platform", "android", "--channel", "a", "--version", "v1", "--percent", bad)
        assert code == 2 and "--percent" in receipt["diagnostics"]


def test_the_difference_is_what_a_player_still_has_to_download(tmp_path, store):
    code, receipt = cli("build", "content-diff", "--store", store, "--platform", "android", "--from", "v1", "--to", "v2", "--archive", tmp_path / "v1-v2.zip")
    result = receipt["result"]
    assert code == 0 and result["download"] == dict(files=3, bytes=24) and result["unused"]["files"] == 3 and result["kept"] == 1, receipt
    # Unpacked over a store that only has v1, the archive completes v2.
    other = tmp_path / "server"
    shutil.copytree(store, other)
    for name in ("hero_bb.bundle", "Main_v2.bytes", "Main_v2.hash"):
        (other / "files/android" / name).unlink()
    (other / "releases/android/v2.json").unlink()
    with zipfile.ZipFile(tmp_path / "v1-v2.zip") as file:
        file.extractall(other)
    assert content.status(other, verify=True)["ok"]
    failed("OUTPUT_EXISTS", content.difference, store, "android", "v1", "v2", tmp_path / "v1-v2.zip")


def test_the_tool_and_the_game_place_an_install_alike():
    # The same numbers are in ContentRolloutTests.cs of the Unity framework.
    assert content.bucket("v2", "0" * 32) == 6750 and content.bucket("2026.12.20-1", "a") == 3605
    text = (Path(__file__).parents[2] / "tools/unity/framework/packages/com.grea.framework/Tests/Game/Editor/ContentRolloutTests.cs").read_text(encoding="utf-8")
    assert "AreEqual(6750, " in text and "AreEqual(3605, " in text
