"""One readable report of a converted Unity mini game: what was recovered, what has only fields, and what was not given."""

import argparse
import re
from pathlib import Path

from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json

ROWS = 200  # names listed in the readable report; the JSON beside it keeps all
KINDS = ((".prefab", "Prefab"), (".unity", "场景"), (".png", "图片"), (".tga", "图片"), (".jpg", "图片"), (".bmp", "图片"), (".mat", "材质"),
         (".shader", "Shader"), (".anim", "动画片段"), (".controller", "动画状态机"), (".ttf", "字体"), (".otf", "字体"), (".wav", "音频"),
         (".ogg", "音频"), (".mp3", "音频"), (".txt", "文本"), (".bytes", "文本"), (".json", "文本"), (".asset", "其他资产（精灵、网格、数据）"))
FIELD_TEXT = {"ok": "来自原包的 IL2CPP 元数据", "mismatch": "来自资源包自带的字段信息和公开组件布局", "altered": "只有公开组件（uGUI、TextMeshPro）",
              "unsupported": "只有公开组件（uGUI、TextMeshPro）和资源包自带的字段信息", "none": "来自资源包自带的字段信息和公开组件布局"}

# The converter's reasons in the words of the report; recovery.json keeps the original text.
SHADER_REASONS = ((re.compile("No exact authored form with GLES programs"), "原包里没有能对应的 GLES 着色程序"),
                  (re.compile("No non-instanced GLES program"), "原包只保留了 GPU 实例化的版本，还不能翻译"),
                  (re.compile(r"No translation for GLSL (\w+)"), r"用了还不能翻译的 GLSL 功能 \1"),
                  (re.compile("Unsupported texture array sample arity"), "用了还不能翻译的贴图数组采样"))
PIPELINE_SHADER = re.compile(r"/Hidden_Universal[ _][^/]*$")


def shader_reason(text):
    return next((match.expand(words) for pattern, words in SHADER_REASONS if (match := pattern.match(text))), text)


def document(path):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        fail("REPORT_INPUT_MISSING", str(path), "找不到这一步的结果文件。")
    return load(read(path, max_bytes=512 * 1024 * 1024), max_nodes=64_000_000)


def assets(conversion):
    found = {}
    for suffix, count in conversion["assets"].items():
        name = dict(KINDS).get(suffix, "其他资产（精灵、网格、数据）")
        found[name] = found.get(name, 0) + count
    return found


def collect(prepared, conversion, imported):
    """The figures and lists of the report; ``imported`` is None when Unity was not run."""
    left_out = [row for batch in conversion["batches"] for row in batch.get("leftOut") or ()]
    failed = [dict(name=f"第 {number} 批（{batch['bundles']} 个资源包）", reason=batch["reason"])
              for number, batch in enumerate(conversion["batches"], 1) if batch.get("reason")]
    compiled = imported["counts"] if imported else {}
    not_compiled = {row["script"]: row["reason"] for row in (imported or {}).get("scriptsLeftOut", ())}
    shaders = [dict(row, stage="转换") for row in conversion["shaderGaps"]]
    shaders += [dict(asset=row["path"], reason=row["detail"], stage="编译") for row in (imported or {}).get("shaderErrors", ())]
    return dict(
        schemaVersion=1, unityVersion=prepared["unityVersion"], edition=prepared["edition"], assets=assets(conversion),
        loaded=dict(prefabs=compiled.get("prefabs"), unloadable=imported["unloadablePrefabs"], components=compiled["components"],
                    missingScripts=compiled["missingScripts"], imagesWithoutSprite=compiled["imagesWithoutSprite"]) if imported else None,
        scripts=dict(fieldsFrom=prepared["fields"]["status"], metadataVersion=prepared["fields"]["metadataVersion"],
                     reason=prepared["fields"]["reason"], fieldsOnly=conversion["scripts"]["withFields"] - len(not_compiled),
                     package=conversion["scripts"]["packageBindings"], componentsWithFields=conversion["components"]["read"],
                     componentsWithoutFields=conversion["components"]["unread"], methodBodies=0,
                     withoutDeclaration=conversion["scriptGaps"], notCompiled=[dict(script=k, reason=v) for k, v in not_compiled.items()],
                     missing=(imported or {}).get("missingScriptClasses", [])),
        notGiven=dict(files=prepared["absentFiles"], textures=prepared["missingTextures"]),
        bundles=dict(converted=len(prepared["bundles"]) - len(left_out), duplicates=prepared["duplicates"], superseded=prepared["superseded"],
                     unreadable=prepared["unreadable"] + left_out + failed),
        unreadObjects=prepared["unreadObjects"], shaders=shaders,
        pipeline=(imported or {}).get("pipeline") and dict(status=imported["pipeline"]["status"]),
        previews=(imported or {}).get("previews", []))


def listing(rows, show):
    lines = [f"- {show(row)}" for row in rows[:ROWS]]
    return lines + ([f"- 其余 {len(rows) - ROWS} 项见 recovery.json。"] if len(rows) > ROWS else [])


def markdown(data):
    scripts, loaded, missing, bundles = data["scripts"], data["loaded"], data["notGiven"], data["bundles"]
    edition = "团结引擎" if data["edition"] == "tuanjie" else "Unity"
    lines = ["# 恢复报告", "", f"来源：{edition} {data['unityVersion']}。", "", "## 资产和场景", "", "| 种类 | 数量 |", "| --- | --- |"]
    lines += [f"| {name} | {count} |" for name, count in data["assets"].items()]
    if loaded:
        total, failed = loaded["prefabs"], len(loaded["unloadable"])
        lines += ["", f"在 Unity 中能加载的 Prefab：{total - failed} / {total}。组件 {loaded['components']} 个，其中缺脚本的 {loaded['missingScripts']} 个。"
                  f"没有图片的 Image 组件 {loaded['imagesWithoutSprite']} 个，原包里本来就为空的也算在内。"]
        lines += listing(loaded["unloadable"], lambda row: f"没有加载：`{row['path']}`")
    else:
        lines += ["", "没有在 Unity 中导入，能否加载没有核对。"]
    lines += ["", "## 脚本", "", f"- 字段来源：{FIELD_TEXT[scripts['fieldsFrom']]}。" + (scripts["reason"] or ""),
              f"- 只有字段、没有方法体的脚本：{scripts['fieldsOnly']} 个。它们保存原来的数值和引用，不会执行任何逻辑。",
              f"- 使用安装包里的脚本：{scripts['package']} 个类。",
              f"- 读出字段的组件：{scripts['componentsWithFields']} 个；没有读出的：{scripts['componentsWithoutFields']} 个。",
              "- C# 方法体没有恢复。小游戏的代码在 WebAssembly 里，恢复方法体是另一条路线。"]
    if scripts["missing"]:
        lines += ["", "工程里没有、但资产引用了的脚本：", "", *listing(scripts["missing"], lambda row: f"`{row['script']}`（{row['references']} 处）")]
    if scripts["notCompiled"]:
        lines += ["", "生成后不能编译、已移到 `SourceRecovery/Code/NotCompiled` 的脚本：", "",
                  *listing(scripts["notCompiled"], lambda row: f"`{row['script']}`：{row['reason']}")]
    if scripts["withoutDeclaration"]:
        lines += ["", "没有生成声明的脚本：", "", *listing(scripts["withoutDeclaration"], lambda row: f"`{row['script']}`：{row['reason']}")]
    lines += ["", "## 没有给出的内容", "", f"被引用但没有给出的资源包文件：{len(missing['files'])} 个。没有给出的贴图：{len(missing['textures'])} 张，"
              "工程里用同样大小的灰色占位图代替。"]
    if missing["files"]:
        lines += ["", "资源包文件（原包里只有内部名称）：", "", *listing(missing["files"], lambda row: f"`{row['name']}`（{row['users']} 个文件引用）")]
    if missing["textures"]:
        lines += ["", "贴图：", "", *listing(missing["textures"], lambda row: f"`{row['texture']}`，{row['width']}×{row['height']}，文件名 `{row['file']}`"
                                           + ("（给出的文件尺寸不符）" if row["reason"] != "not given" else ""))]
    lines += ["", "## 资源包", "", f"转换 {bundles['converted']} 个，去掉内容相同的 {bundles['duplicates']} 个、旧版本 {len(bundles['superseded'])} 个，"
              f"读不出 {len(bundles['unreadable'])} 个。"]
    lines += listing(bundles["unreadable"], lambda row: f"读不出：`{row['name']}`，{row['reason']}")
    if data["unreadObjects"]:
        lines += ["", "读不出、没有放进工程的对象（多为工程设置）：" + "，".join(f"{name} {count}" for name, count in sorted(data["unreadObjects"].items())) + "。"]
    lines += ["", "## Shader", ""]
    # With the target's own URP these internal Shaders of the source are not used.
    own = [row for row in data["shaders"] if data["pipeline"] and data["pipeline"]["status"] == "default" and PIPELINE_SHADER.search(row["asset"])]
    if lost := [row for row in data["shaders"] if row not in own]:
        lines += [f"有 {len(lost)} 个没有恢复或不能编译，使用它们的材质会显示异常：", "",
                  *listing(lost, lambda row: f"`{row['asset']}`（{row['stage']}）：{shader_reason(row['reason'])}")]
    else:
        lines += ["没有失败的 Shader。"]
    if own:
        lines += ["", f"另有 {len(own)} 个是来源里 URP 自带的内部 Shader，没有转换。工程使用目标 Unity 的 URP，由它自己提供，不影响画面。名单见 recovery.json。"]
    if data["pipeline"]:
        lines += ["", "来源使用 URP。工程里新建了默认管线资产，没有还原原来的画质、阴影和后处理参数。"]
    if data["previews"]:
        lines += ["", "## 画面抽查", "", f"渲染了 {len(data['previews'])} 个 Prefab，图片在导入步骤的 `previews/`。只能说明工程能画出内容，没有和原版对照。"]
    return "\n".join(lines) + "\n"


def run(args):
    prepared, conversion = document(args.prepared), document(args.conversion)
    imported = document(args.imported) if args.imported else None
    if imported and imported.get("status") != "completed":
        imported = None
    out = new_output(args.output, [Path(path) for path in (args.prepared, args.conversion, args.imported) if path])
    data = collect(prepared, conversion, imported)
    write_json(out / "recovery.json", data)
    (out / "恢复报告.md").write_text(markdown(data), encoding="utf-8", newline="\n")
    return dict(status="ok", report=str(out / "恢复报告.md"), data=str(out / "recovery.json"))


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--prepared", required=True, help="prepared.json of grea source prepare-unity-minigame")
    parser.add_argument("--conversion", required=True, help="conversion.json of grea source convert-unity-minigame")
    parser.add_argument("--imported", help="import.json of grea project import-unity-minigame, when it was run")
    parser.add_argument("--output", required=True, help="New directory for 恢复报告.md and recovery.json")
    command_help(parser, effects=("Writes the output directory. The results of the earlier steps are only read.",),
                 next_steps=("Give what the section 没有给出的内容 lists with --remote and convert again.",))
    return Command("source", "report-unity-minigame", (), parser, dict(command="source", action="report-unity-minigame"),
                   "Write one report of a converted Unity mini game: assets, scripts with fields only, and files that were not given.",
                   structured(lambda args: development_result(args, operation=run)))
