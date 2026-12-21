"""A self-made Unity mini game: its packages and downloads are prepared, split into batches and reported."""

import gzip
import json
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("UnityPy")
brotli = pytest.importorskip("brotli")

from grea.features.source import unity_minigame, unity_minigame_report  # noqa: E402
from grea.kernel.errors import DevelopmentError  # noqa: E402
from grea.recovery.unity.unity_source_preparation import web_data  # noqa: E402

from recovery.test_package import wxpackage  # noqa: E402
from recovery.unity.test_unity_source_preparation import BUNDLE, KEY, astc, edition_bundle, token  # noqa: E402

BUILD, OLDER = "0123456789abcdef", "fedcba9876543210"
LOADER = ('GameGlobal.unityNamespace={unityVersion:"6000.6.2t1",DATA_FILE_MD5:"%s",CODE_FILE_MD5:"00"};' % BUILD).encode()


def player(extra=()):
    return web_data([("data.tj3d", edition_bundle()), ("boot.config", b"a=1"), *extra])


def game(root, *, data=None, packed=brotli.compress):
    """Packages with the loader and the Player data, and a download cache with bundles, an older build and a picture."""
    packages, cache = root / "packages", root / "cache"
    packages.mkdir(parents=True)
    (packages / "main.wxapkg").write_bytes(wxpackage({"/game.json": b"{}", "/game.js": LOADER}))
    name = f"/data-package/{BUILD}.webgl.data.unityweb.bin.txt"
    (packages / "data.wxapkg").write_bytes(wxpackage({name: packed(player() if data is None else data)}))
    (cache / "StreamingAssets").mkdir(parents=True)
    (cache / f"{OLDER}.webgl.data.unityweb.bin.txt").write_bytes(web_data([("data.tj3d", BUNDLE.read_bytes())]))
    bundle = edition_bundle("CAB-shop", pixels=token())
    (cache / "StreamingAssets/shop ui.bundle").write_bytes(bundle)
    (cache / "StreamingAssets/copy.bundle").write_bytes(bundle)
    (cache / f"{KEY}.txt").write_bytes(astc(32, 32))
    return packages, cache


# -- finding the parts -------------------------------------------------------------------------------------------


def test_compression_is_undone_only_for_the_expected_content():
    raw = player()
    heads = unity_minigame.WEB_DATA
    assert [unity_minigame.unpacked(blob, heads) for blob in (raw, gzip.compress(raw), brotli.compress(raw))] == [raw] * 3
    assert unity_minigame.unpacked(brotli.compress(b"something else" * 9), heads) is None
    assert unity_minigame.unpacked(brotli.compress(raw)[:-40], heads) is None
    assert unity_minigame.unpacked(b"\x1f\x8b" + bytes(40), heads) is None


def test_the_build_the_package_names_wins_over_a_newer_download(tmp_path):
    packages, cache = game(tmp_path)
    package, parts = unity_minigame.find_parts(packages, [cache])
    try:
        origin, member, data = parts.player_data()
        assert (origin, unity_minigame.build_of(member.name), data) == ("package", BUILD, player())
        assert sorted(member.name for _, member in parts.bundles) == ["copy.bundle", "shop ui.bundle"] and len(parts.pictures) == 1
    finally:
        package.__exit__(None, None, None)


def test_encrypted_packages_and_packages_without_unity_data_stop(tmp_path):
    (tmp_path / "locked").mkdir()
    (tmp_path / "locked/main.wxapkg").write_bytes(b"V1MMWX" + bytes(64))
    with pytest.raises(DevelopmentError, match="SOURCE_ENCRYPTED"):
        unity_minigame.prepare(tmp_path / "locked", [], tmp_path / "out")
    (tmp_path / "bare").mkdir()
    (tmp_path / "bare/main.wxapkg").write_bytes(wxpackage({"/game.js": LOADER}))
    with pytest.raises(DevelopmentError, match="UNITY_DATA_MISSING"):
        unity_minigame.prepare(tmp_path / "bare", [], tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_bundle_names_are_unique_and_valid_on_every_system():
    taken = {"webgl.data"}
    names = [unity_minigame.portable(name, taken) for name in ("a/Shop UI:1.ab", "b/shop_ui_1.ab", "商店", "webgl.data")]
    assert names == ["Shop_UI_1.ab", "1-shop_ui_1.ab", "bundle", "1-webgl.data"]


# -- preparing ---------------------------------------------------------------------------------------------------


def test_packages_and_downloads_become_plain_unity_files(tmp_path):
    packages, cache = game(tmp_path)
    before = {path: path.read_bytes() for root in (packages, cache) for path in root.rglob("*") if path.is_file()}
    path, report = unity_minigame.prepare(packages, [cache], tmp_path / "out", jobs=1)
    assert json.loads(path.read_bytes()) == report
    assert (report["edition"], report["unityVersion"], report["playerData"]["declaredBuild"]) == ("tuanjie", "6000.6.2t1", True)
    assert report["source"]["path"] == "webgl.data" and report["duplicates"] == 1 and report["unreadable"] == []
    bundle, = report["bundles"]
    assert bundle["names"] == ["CAB-shop"] and bundle["path"].startswith("bundles/")
    assert report["texturesRestored"] == 1 and report["missingTextures"] == []
    assert (report["fields"]["status"], report["fields"]["reason"]) == ("none", "主数据里没有 IL2CPP 元数据。")
    assert not (tmp_path / "out/inputs").exists()
    assert all(path.read_bytes() == raw for path, raw in before.items())
    manifest = json.loads((tmp_path / "out" / report["fields"]["path"]).read_bytes())
    assert [row["path"] for row in manifest["files"]] == ["../" + bundle["path"]]


def test_the_command_process_itself_needs_no_unitypy(tmp_path, monkeypatch):
    """The plugin's own environment has none; only the worker, in the managed environment, reads Unity files."""
    packages, cache = game(tmp_path)
    monkeypatch.setitem(sys.modules, "UnityPy", None)
    _, report = unity_minigame.prepare(packages, [cache], tmp_path / "out", sys.executable, jobs=1)
    assert report["unreadable"] == [] and len(report["bundles"]) == 1


def test_a_picture_that_was_not_given_is_listed(tmp_path):
    packages, cache = game(tmp_path)
    (cache / f"{KEY}.txt").unlink()
    _, report = unity_minigame.prepare(packages, [cache], tmp_path / "out", jobs=1)
    row, = report["missingTextures"]
    assert (report["texturesRestored"], row["file"], row["reason"]) == (0, KEY, "not given")


@pytest.mark.parametrize("raw, status", [(b"\x01\x02\x03\x04" + bytes(400), "altered"),
                                         (b"\xaf\x1b\xb1\xfa\x18\0\0\0" + bytes(400), "unsupported"),
                                         (b"\xaf\x1b\xb1\xfa\x1d\0\0\0" + bytes(400), "mismatch")])
def test_metadata_that_cannot_be_used_is_named_and_not_worked_around(tmp_path, raw, status):
    packages, cache = game(tmp_path, data=player([("Il2CppData/Metadata/global-metadata.dat", raw)]))
    _, report = unity_minigame.prepare(packages, [cache], tmp_path / "out", jobs=1)
    assert report["fields"]["status"] == status and report["fields"]["reason"]
    manifest = json.loads((tmp_path / "out" / report["fields"]["path"]).read_bytes())
    assert "il2cppLayouts" not in manifest and manifest["packageLayouts"]


def test_packages_of_the_render_pipeline_are_left_to_the_editor(tmp_path):
    names = json.dumps({"names": ["Assembly-CSharp.dll", "Unity.RenderPipelines.Universal.Runtime.dll"]}).encode()
    packages, cache = game(tmp_path, data=player([("ScriptingAssemblies.json", names)]))
    _, report = unity_minigame.prepare(packages, [cache], tmp_path / "out", jobs=1)
    manifest = json.loads((tmp_path / "out" / report["fields"]["path"]).read_bytes())
    assert manifest["installedAssemblies"] == ["Unity.RenderPipelines.Universal.Runtime"]


# -- converting --------------------------------------------------------------------------------------------------


def rows(*needs, size=10):
    return dict(bundles=[dict(path=f"bundles/{n}", name=str(n), bytes=size, names=[f"CAB-{n}"], needs=[f"cab-{i}" for i in wanted])
                         for n, wanted in enumerate(needs)])


def test_bundles_that_need_each_other_share_a_batch():
    report = rows((2,), (), (), (1,))
    names = lambda batches: [[row["name"] for row in batch] for batch in batches]
    assert names(unity_minigame.partition(report, 9, 999)) == [["0", "1", "2", "3"]]
    split = names(unity_minigame.partition(report, 2, 999))
    assert split == [["0", "2"], ["1", "3"]]
    # More than one batch can hold: the references are repaired when the batches are merged.
    assert names(unity_minigame.partition(rows((1, 2), (), ()), 2, 999)) == [["0", "1"], ["2"]]
    assert unity_minigame.partition(rows(), 2, 999) == []


def test_unreadable_bundles_are_left_out_and_the_rest_is_converted(tmp_path, monkeypatch):
    runs = []

    def converter(folder, report, chosen, out, budget):
        runs.append([row["name"] for row in chosen])
        (out / "out/BatchInspection").mkdir(parents=True)
        receipts = [dict(path=f"x/{row['name']}", receipt=dict(status="failed", error=dict(message="broken")) if row["name"] == "1"
                         else dict(status="partial")) for row in chosen]
        (out / "out/BatchInspection/batch.json").write_text(json.dumps(dict(files=receipts)))
        return dict(reason="UNITY_BATCH_FAILED") if "1" in runs[-1] else dict(project="p", receipt="r")

    monkeypatch.setattr(unity_minigame, "run_converter", converter)
    result = unity_minigame.convert_batch(tmp_path, {}, rows((), (), ())["bundles"], tmp_path / "batch", 60)
    assert runs == [["0", "1", "2"], ["0", "2"]]
    assert result == dict(project="p", receipt="r", bundles=2, leftOut=[dict(name="1", reason="broken")])
    # A failure that names no bundle is not tried again.
    runs.clear()
    monkeypatch.setattr(unity_minigame, "run_converter", lambda *args: runs.append(1) or dict(reason="other"))
    assert unity_minigame.convert_batch(tmp_path, {}, [], tmp_path / "again", 60)["reason"] == "other" and runs == [1]


def test_prepared_files_that_changed_are_refused(tmp_path):
    packages, cache = game(tmp_path)
    unity_minigame.prepare(packages, [cache], tmp_path / "out", jobs=1)
    unity_minigame.load_prepared(tmp_path / "out")
    with (tmp_path / "out/webgl.data").open("ab") as stream:
        stream.write(b"1")
    with pytest.raises(DevelopmentError, match="UNITY_PREPARED_CHANGED"):
        unity_minigame.load_prepared(tmp_path / "out")
    with pytest.raises(DevelopmentError, match="UNITY_PREPARED_MISSING"):
        unity_minigame.load_prepared(packages)


# -- the report --------------------------------------------------------------------------------------------------


def results():
    prepared = dict(unityVersion="2022.3.2t13", edition="tuanjie", fields=dict(status="altered", metadataVersion=None, reason="元数据被改写。"),
                    absentFiles=[dict(name="CAB-x", users=3)], duplicates=1, superseded=[], unreadable=[], bundles=[{}, {}, {}, {}],
                    missingTextures=[dict(texture="Icon", width=8, height=4, file="icon.01234567", reason="not given")],
                    unreadObjects=dict(AnimationClip=2))
    conversion = dict(assets={".prefab": 4, ".png": 3, ".tga": 1}, scripts=dict(withFields=5, packageBindings=6),
                      components=dict(read=7, unread=8, reasons=[dict(reason="No layout of this package class is known", count=6), dict(reason="odd 12", count=1), dict(reason="odd 7", count=1)]), scriptGaps=[], shaderGaps=[dict(asset="A.asset", reason="no GLSL")],
                      batches=[dict(bundles=2, project="p", reason=None, leftOut=[dict(name="b", reason="broken")]),
                               dict(bundles=1, reason="stopped", leftOut=[])])
    imported = dict(status="completed", counts=dict(prefabs=4, components=20, missingScripts=2, imagesWithoutSprite=1),
                    unloadablePrefabs=[dict(path="Assets/B.prefab")], scriptsLeftOut=[dict(script="Assets/C.cs", reason="CS0246")],
                    shaderErrors=[dict(path="Assets/D.shader", detail="undeclared")], missingScriptClasses=[dict(script="Game/E", references=2)],
                    pipeline=dict(status="default"), previews=[dict(prefab="Assets/F.prefab", picture="previews/1.png")])
    return prepared, conversion, imported


def test_the_report_names_what_is_missing_and_why(tmp_path):
    data = unity_minigame_report.collect(*results())
    assert data["scripts"]["fieldsOnly"] == 4 and data["bundles"]["converted"] == 2
    assert [row["stage"] for row in data["shaders"]] == ["转换", "编译"]
    text = unity_minigame_report.markdown(data)
    for part in ("来源：团结引擎 2022.3.2t13", "| 图片 | 4 |", "能加载的 Prefab：3 / 4", "`Assets/B.prefab`", "元数据被改写",
                 "`Game/E`（2 处）", "`Assets/C.cs`：CS0246", "`CAB-x`（3 个文件引用）", "`Icon`，8×4", "1 个：broken，例如 `b`", "第 2 批（1 个资源包）没有转换出来：stopped", "2 个：odd N。",
                 "`A.asset`（转换）：no GLSL", "`Assets/D.shader`（编译）", "AnimationClip 2", "默认管线资产", "没有和原版对照", "C# 方法体没有恢复"):
        assert part in text, part


def test_without_an_import_the_report_claims_nothing_about_loading(tmp_path):
    prepared, conversion, _ = results()
    text = unity_minigame_report.markdown(unity_minigame_report.collect(prepared, conversion, None))
    assert "没有在 Unity 中导入" in text and "能加载的 Prefab" not in text and "画面抽查" not in text


def test_long_lists_are_cut_in_the_readable_report_only():
    prepared, conversion, imported = results()
    prepared["absentFiles"] = [dict(name=f"CAB-{n}", users=1) for n in range(250)]
    data = unity_minigame_report.collect(prepared, conversion, imported)
    assert len(data["notGiven"]["files"]) == 250 and "其余 50 项见 recovery.json" in unity_minigame_report.markdown(data)


def test_shader_failures_are_explained_and_the_pipelines_own_are_set_apart():
    prepared, conversion, imported = results()
    conversion["shaderGaps"] = [dict(asset="Assets/Shader/Hidden_Universal Render Pipeline_CopyDepth.asset", reason="No translation for GLSL sampler2DMS"),
                                dict(asset="Assets/Glow.asset", reason="No translation for GLSL texelFetch"),
                                dict(asset="Assets/Fog.asset", reason="No exact authored form with GLES programs")]
    imported["shaderErrors"] = []
    text = unity_minigame_report.markdown(unity_minigame_report.collect(prepared, conversion, imported))
    assert "有 2 个没有恢复" in text and "另有 1 个是来源里 URP 自带" in text and "CopyDepth" not in text
    assert "`Assets/Glow.asset`（转换）：用了还不能翻译的 GLSL 功能 texelFetch" in text and "`Assets/Fog.asset`（转换）：原包里没有" in text
    # Without the target's URP nothing provides them.
    imported["pipeline"] = None
    assert "有 3 个没有恢复" in unity_minigame_report.markdown(unity_minigame_report.collect(prepared, conversion, imported))


def complete():
    """Results in which everything that was given was read; a bundle and a texture were not given."""
    prepared, conversion, imported = results()
    conversion.update(components=dict(read=7, unread=0, reasons=[]), batches=[dict(bundles=4, project="p", reason=None, leftOut=[])])
    return prepared, conversion, dict(imported, unloadablePrefabs=[])


def test_the_report_starts_with_how_much_of_what_was_given_was_read():
    prepared, conversion, imported = complete()
    top = lambda: unity_minigame_report.markdown(unity_minigame_report.collect(prepared, conversion, imported)).split("## ")[0]
    text = top()
    assert "**结论：完成**。" in text and "给出 4 个资源包，全部读出。" in text and "1 个资源包文件和 1 张贴图被引用但没有给出，不影响这个结论" in text
    assert "另有 2 个单独的对象读不出" in text
    prepared["unreadable"] = [dict(name=f"b{n}", reason=f"LZ4BlockError: Decompression failed. Error code: {n}") for n in range(774)]
    assert "**结论：部分完成**。" in top() and "给出 778 个资源包，读出 4 个，读不出 774 个。主要原因：内容解不开" in top()
    prepared["unreadable"] = []
    conversion["components"] = dict(read=7, unread=15, reasons=[dict(reason="No layout of this package class is known for its properties hash", count=15)])
    assert "部分完成" in top() and "15 个脚本组件没有读出字段。主要原因：没有可用的元数据" in top()
    conversion["components"] = dict(read=7, unread=0, reasons=[])
    imported["unloadablePrefabs"] = [dict(path="Assets/B.prefab")]
    assert "部分完成" in top() and "4 个 Prefab 中有 1 个不能加载" in top()


def test_files_unity_could_not_use_make_the_result_partial_and_are_listed():
    prepared, conversion, imported = complete()
    data = unity_minigame_report.collect(prepared, conversion, imported)
    assert not unity_minigame_report.shortfalls(data) and "声音、图片、字体、模型和场景都能用" in unity_minigame_report.markdown(data)
    imported["unusableAssets"] = [dict(path=f"Assets/{n}.wav", kind="sound", detail="Failed decoding audio clip.") for n in range(41)] + [
        dict(path="Assets/Level.unity", kind="scene", detail="the scene opens without its objects")]
    text = unity_minigame_report.markdown(unity_minigame_report.collect(prepared, conversion, imported))
    assert "**结论：部分完成**" in text.split("## ")[0] and "42 个文件在工程里，但 Unity 导入失败或导入后不能用：音频 41、场景 1。" in text.split("## ")[0]
    assert "- `Assets/40.wav`：Failed decoding audio clip." in text and "`Assets/Level.unity`：the scene opens without its objects" in text


def test_bundles_with_one_reason_are_one_line_and_their_names_a_file(tmp_path):
    prepared, conversion, imported = complete()
    prepared["unreadable"] = [dict(name=f"b{n}", reason=f"LZ4BlockError: failed\nError code: {n}") for n in range(300)] + [dict(name="odd", reason="other")]
    paths = []
    for name, value in (("prepared", prepared), ("conversion", conversion), ("imported", imported)):
        paths.append(tmp_path / (name + ".json"))
        paths[-1].write_text(json.dumps(value))
    unity_minigame_report.run(SimpleNamespace(prepared=paths[0], conversion=paths[1], imported=paths[2], output=tmp_path / "out"))
    text = (tmp_path / "out/恢复报告.md").read_text(encoding="utf-8")
    assert "- 300 个：内容解不开，多半是游戏自己压缩或加密过，例如 `b0`。" in text and "- 1 个：other" in text and "`b1`" not in text
    names = (tmp_path / "out/读不出的资源包.txt").read_text(encoding="utf-8").splitlines()
    assert len(names) == 302 and names[1] == "b0\tLZ4BlockError: failed Error code: 0"
    assert json.loads((tmp_path / "out/recovery.json").read_text(encoding="utf-8"))["status"] == "partial"


def test_the_editors_own_resources_are_no_components_of_the_game(tmp_path):
    groups = [dict(file="unity_default_resources", reason="x", count=1), dict(file="level0", reason="y", count=2), dict(file="level1", reason="y", count=1),
              dict(file="level1", reason="The component has no script in the source", count=4)]
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(dict(codeModel=dict(unityEventCalls=dict(coverage=dict(inspectedComponents=5, uninspectedComponents=4), uninspected=groups)))))
    summary = unity_minigame.summarize([dict(receipt=str(receipt), project=str(tmp_path))], dict(fields=dict(status="ok", metadataVersion=31, reason=None)))
    assert summary["components"] == dict(read=5, unread=3, withoutScript=4, reasons=[dict(reason="y", count=3)])


@pytest.mark.parametrize("canvas, text", [
    (dict(width=750, height=1334, scaler=None), "没有 CanvasScaler"),
    (dict(width=750, height=1334, scaler=dict(mode=1, width=720.0, height=1280.0, pixelsPerUnit=1.0)), "参考分辨率 720×1280，Reference Pixels Per Unit 1。")])
def test_the_report_says_with_which_canvas_the_previews_were_made(canvas, text):
    prepared, conversion, imported = complete()
    assert text in unity_minigame_report.markdown(unity_minigame_report.collect(prepared, conversion, dict(imported, previewCanvas=canvas)))


def test_the_converter_gets_the_widest_limits_its_command_allows(tmp_path, monkeypatch):
    """The meshes of large Player data used up the limit of the file, and its components were left unread."""
    from grea.commands.catalog import commands
    from grea.recovery.unity.unity_parse_limits import parse_limits

    ran = []
    monkeypatch.setattr(unity_minigame.subprocess, "run", lambda argv, **_: ran.append(argv))
    report = dict(source=dict(path="webgl.data"), fields=dict(path="fields/fields.json"))
    assert "reason" in unity_minigame.run_converter(tmp_path, report, [], tmp_path / "out", 60)
    args = commands()["source", "convert"].parser.parse_args(ran[0][ran[0].index("convert") + 1:])
    limits = dict(objectValues=args.unity_object_value_limit, containerValues=args.unity_container_value_limit)
    assert parse_limits(limits) == limits == dict(objectValues=1_000_000, containerValues=16_000_000)
