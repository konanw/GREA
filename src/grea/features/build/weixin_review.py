"""The list before a mini-game version is submitted for review: what can be looked up is looked up, the rest waits for a person.

Nobody but a named person confirms an item, and an item without an answer stays not_run. The platform's demands are
rephrased from its public pages, each with its address, the date of its last edit and the date it was read; where no
page was found, the rule says so.
"""

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.weixin import ANSWERS, ANSWERS_DOCUMENT, REVIEW, REVIEW_DOCUMENT
from grea.development.release.weixin_package import Package, without_ids
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json

from .weixin_check import check

READ = "2026-12-25"
GUIDE = "https://developers.weixin.qq.com/minigame/introduction/guide/"
RULES = ("https://developers.weixin.qq.com/minigame/product/", "2026-11-03")
TEXT_CHECK = ("https://developers.weixin.qq.com/minigame/dev/api-backend/wxa-sec-check/api_gamemsgseccheck.html", "2026-04-08")


def guide(page, edited="2026-04-01"):
    return GUIDE + page, edited


# Interfaces whose use has to be declared in the privacy guideline: table 1 of guide/privacy.html.
PRIVACY = {
    "昵称、头像": ("getUserInfo", "getUserProfile", "createUserInfoButton"),
    "位置信息": ("getLocation", "getFuzzyLocation", "scope.userLocation", "scope.userLocationBackground"),
    "微信运动步数": ("getWeRunData", "scope.werun"),
    "选中的照片或视频信息": ("chooseImage", "chooseMedia"),
    "选中的文件": ("chooseMessageFile",),
    "麦克风": ("startRecord", "getRecorderManager", "joinVoIPChat", "scope.record"),
    "摄像头": ("createVKSession", "createCamera", "scope.camera"),
    "蓝牙": ("openBluetoothAdapter", "createBLEPeripheralServer"),
    "相册（仅写入）权限": ("saveImageToPhotosAlbum", "scope.writePhotosAlbum"),
    "微信朋友关系": ("getFriendCloudStorage", "getGroupCloudStorage", "getGroupInfo", "getPotentialFriendList", "getUserCloudStorageKeys",
               "getFriendsStateData", "getUserInteractiveStorage", "getUserCloudStorage", "removeUserCloudStorage", "setUserCloudStorage"),
    "游戏社区数据": ("getGameClubData",),
    "直播数据": ("getChannelsLiveInfo",),
    "加速传感器": ("startAccelerometer",),
    "磁场传感器": ("startCompass",),
    "方向传感器": ("startDeviceMotionListening",),
    "陀螺仪传感器": ("startGyroscope",),
    "剪切板": ("setClipboardData", "getClipboardData"),
}
KIND = {name.lower(): kind for kind, names in PRIVACY.items() for name in names}
_CALLS = "|".join(sorted((re.escape(name) for names in PRIVACY.values() for name in names if not name.startswith("scope.")), key=len, reverse=True))
# wx.getLocation and wx["getLocation"] in scripts, WX.GetLocation in C#.
CALL = re.compile(rf"(?i)\bwx\s*(?:\?\.|\.|\[\s*['\"])\s*({_CALLS})\b|\b(getFriendsStateData)\b".encode())
SCOPE = re.compile(rb"\bscope\.(?:userLocationBackground|userLocation|werun|record|camera|writePhotosAlbum)\b")
HOST = re.compile(rb"(?i)\b(?:https|wss)://([a-z0-9-]+(?:\.[a-z0-9-]+)+)")
CONTENT_CHECK = re.compile(rb"(?i)msg_?sec_?check|media_?check_?async|img_?sec_?check")
# Parts of the official Unity plugin: they name every interface, whether the game uses it or not.
PLUGIN = ("wx-game-kit/", "unity-sdk/", "workers/", "framework.js")
SKIPPED = {"com.qq.weixin.minigame", "wx-wasm-sdk-v2", "node_modules", "library", "temp", "obj", "bin", "build", "vendor"}
SOURCES = (".cs", ".js", ".ts", ".go", ".py", ".java", ".php")
SOURCE_BYTES = 8 * 1024**2


def item(name, title, rule, *sources, todo, every_version=False, declares=None):
    return dict(id=name, title=title, rule=rule, sources=[dict(url=url, edited=edited, read=READ) for url, edited in sources], todo=todo,
                every_version=every_version, declares=declares)


NOT_FOUND = "没有查到官方说明。"
ITEMS = (
    item("package", "代码包", "正式包里不能带测试代码和本机地址，大小在上限内，苹果手机画得出来。", todo="处理 weixin-check 报的每一项。", every_version=True),
    item("finished", "是完成品", "提交的要能打开、能运行，不能是测试版。", RULES,
         todo="用要提审的这个包，在苹果和安卓手机上各从新号玩一遍。", every_version=True),
    item("notes", "版本说明和开发引擎", "提审前要选好开发引擎，写版本更新说明；开发者信息里苹果开发者账号是必填。", guide("bbsh.html"),
         todo="在后台填好，说明里不写别人的名字和商标。", every_version=True),
    item("privacy", "用户隐私保护指引", "提审前要完善。用到下面列出的接口，对应的信息类型就要声明，没有声明的接口调不通；自己收集的信息用自定义类型补上。",
         guide("privacy.html"), guide("bbsh.html"), todo="在后台填好，再把填了哪些类型写进 declared。", every_version=True, declares="信息类型"),
    item("domains", "服务器域名", "正式环境只能访问后台登记过的域名。这一条是接入时的做法，这次没有去查官方页面。",
         todo="把下面每个域名和后台登记的逐个比，写进 declared；平台自己的域名用备注说明。", every_version=True, declares="域名"),
    item("content", "玩家写的内容", "玩家能写字、传图的地方，要用内容安全接口或人工先查，被投诉时能及时处理。文字接口只能从服务器调。页面没有写提审时怎样验证。",
         RULES, TEXT_CHECK, todo="列出每一处玩家能写的地方（起名、聊天、公告、签名、头像），确认都查过；没有的写 not_applicable。", every_version=True),
    item("content-statement", "用户内容声明", "后台有这一项，" + NOT_FOUND, todo="按实际有没有聊天、起名填写。"),
    item("age", "适龄提示", "提审前要设好，分 8+、12+、16+。能和陌生人自由交流的不能是 8+；写实 3D、大型团队对抗属于 16+。标准写明仅供参考。",
         guide("slts.html"), guide("bbsh.html"), todo="按有没有聊天、对战和画面风格选，不要选低。"),
    item("category", "服务类目", "二级类目和内容不符会被驳回，发布后不能再改；个人主体不能选角色类。", guide("type.html"), todo="核对类目和玩法一致。"),
    item("qualification", "资质材料",
         "开虚拟支付：要网络游戏出版物号核发单和软件著作权证书。不开虚拟支付：名称含英文或“软件”字样、涉及品牌或公众人物合作时要软件著作权证书，"
         "其余要交哪些材料没有查到（官方页面的清单是一张图，没有读到）。", guide("zzsh-iap.html", "2026-07-04"), guide("zzsh-iaa.html"),
         todo="在后台看清单图，逐份核对主体、名称、公章和日期。"),
    item("real-name", "实名认证和防沉迷", "开虚拟支付的要自己接入中宣部实名认证系统；不开的由平台统一接入。", guide("zxbsm.html"), todo="确认属于哪一种。"),
    item("certification", "微信认证", "企业主体要先完成认证才能备案。认证到期能不能提审没有查到。", guide("", "2026-07-04"), guide("wxrz.html"), todo="看后台的到期日。"),
    item("filing", "备案", "联机游戏完成小程序备案才能发布；单机游戏完成小游戏备案可以先发布。", guide("nrjs.html", "2026-11-16"), guide("bbsh.html"),
         todo="看后台的备案状态，名称和主体要与提审的一致。"),
    item("assets", "素材授权", "图片、声音、字体、模型和名字都要有权使用。" + NOT_FOUND, todo="换皮的工程先跑 grea build release-art，再由负责人确认授权。", every_version=True),
    item("access", "审核人员能玩到", "服务器要开着，不靠内部账号就能进，新功能不等以后的服务器更新。" + NOT_FOUND, todo="从新号走一遍，审核期间不停服。", every_version=True),
    item("commitment", "提审须知和承诺", "后台提审时要勾选须知和承诺，代表的是主体。" + NOT_FOUND, todo="由有权代表主体的人自己看、自己勾，工具不代劳。", every_version=True),
)


def _walk(folder):
    root = safe(folder)
    if not root.is_dir():
        fail("WEIXIN_SOURCE", folder, "找不到这个目录。")
    for place, folders, names in os.walk(root):
        folders[:] = sorted(name for name in folders if name.lower() not in SKIPPED and not name.startswith("."))
        for name in sorted(names):
            path = Path(place) / name
            if name.lower().endswith(SOURCES) and not path.is_symlink() and path.stat().st_size <= SOURCE_BYTES:
                yield path.relative_to(root).as_posix(), path.read_bytes()


def _interfaces(texts):
    """{information type: [interface in file]}"""
    found = {}
    for path, raw in texts:
        names = {(one or other).decode() for one, other in CALL.findall(raw)} | {name.decode() for name in SCOPE.findall(raw)}
        for name in sorted(names):
            found.setdefault(KIND[name.lower()], []).append(f"{name}（{path}）")
    return found


def _is_plugin(path):
    return any(path == name or path.startswith(name) for name in PLUGIN)


def _look(package, folder, sources, server, config, data):
    """{item: (what was found, names a person has to have declared or None, whether it is wrong or unsettled)}"""
    checked = check(folder, config, data)
    lines = [f"{row['message']}" for row in checked["checks"] if row["state"] in ("failed", "not_run", "warning")]
    found = {"package": (lines or ["每一项都通过。"], None, checked["verdict"])}
    scripts = [(path, package.raw(path)) for path in package.scripts()]
    own = [row for row in scripts if not _is_plugin(row[0])]
    used = _interfaces([*own, *((f"{Path(source).name}/{path}", raw) for source in sources for path, raw in _walk(source))])
    lines = [f"{kind}：" + "、".join(names[:5]) for kind, names in used.items()]
    if len(own) != len(scripts) and not sources:
        lines.append("包里有官方 Unity 插件，它写着全部接口，看不出游戏用了哪些。没有给游戏源码（--source），C# 里用到的没有查。")
    found["privacy"] = (lines or ["没有找到要声明的接口。自己收集的信息仍要声明。"], sorted(used), None)
    hosts = sorted({host.decode().lower() for path, raw in own for host in HOST.findall(raw)}
                   | {host.decode().lower() for path in ("wx-game-kit/config.json",) if (package.root / path).is_file() for host in HOST.findall(package.raw(path))})
    found["domains"] = ([f"脚本和设置里有：{host}" for host in hosts] or ["脚本和设置里没有写域名，程序里的没有查。"], hosts, None)
    if server:
        places = [path for path, raw in _walk(server) if CONTENT_CHECK.search(raw)]
        text = [f"服务端有内容安全接口的调用：{path}" for path in places[:5]] or ["服务端源码里没有找到内容安全接口的调用。"]
        found["content"] = (text, None, None)
    else:
        found["content"] = (["没有给服务端源码（--server），有没有接内容安全接口没有查。"], None, None)
    return checked["contentSha256"], found


def _answers(path, version):
    if not path:
        return {}, False
    if not Path(path).is_file():
        fail("WEIXIN_ANSWERS", path, "找不到这个文件。")
    try:
        document = load(read(path))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        fail("WEIXIN_ANSWERS", path, f"这个文件不是正确的 JSON：{error}")
    if error := next(Draft202012Validator(ANSWERS_DOCUMENT).iter_errors(document), None):
        fail("WEIXIN_ANSWERS", f"{path}#{'/'.join(map(str, error.absolute_path)) or '$'}", error.message[:500])
    names = [row["id"] for row in document["items"]]
    if wrong := {name for name in names if name not in {row["id"] for row in ITEMS} or names.count(name) > 1}:
        fail("WEIXIN_ANSWERS", path, f"编号不对或重复：{'、'.join(sorted(wrong))}")
    return {row["id"]: row for row in document["items"]}, document["version"] == version


def _state(entry, answer, is_current, declared, checked):
    """(state, lines to add): what a check proved stands above what a person wrote."""
    if checked == "passed":
        return "passed", []
    if checked == "failed":
        return "problem", []
    state = answer.get("state", "not_run")
    if state == "not_run":
        return "not_run", []
    if entry["every_version"] and not is_current:
        return "not_run", ["上次确认的是另一个版本，这一项每个版本都要重新确认。"]
    if declared and state in ("confirmed", "not_applicable"):
        listed = {name.strip().lower() for name in answer.get("declared", [])}
        if missing := [name for name in declared if name.lower() not in listed]:
            return "problem", [f"包里用到、declared 里没有的{entry['declares']}：" + "、".join(missing)]
    return state, []


def review(folder, version, output, *, answers=None, sources=(), server=None, config=None, data=None):
    package = Package(folder)
    given, is_current = _answers(answers, version)
    output = new_output(output, [package.root, *sources, *([server] if server else [])])
    digest, found = _look(package, folder, sources, server, config, data)
    rows = []
    for entry in ITEMS:
        lines, declared, checked = found.get(entry["id"], ([], None, None))
        answer = given.get(entry["id"], {})
        state, more = _state(entry, answer, is_current, declared, checked)
        rows.append(dict(id=entry["id"], title=entry["title"], state=state, rule=entry["rule"], sources=entry["sources"],
                         found=[without_ids(line) for line in (*lines, *more)], todo=entry["todo"],
                         **{key: answer[key] for key in ("by", "date", "note") if key in answer and state != "not_run"}))
    states = {row["state"] for row in rows}
    verdict = "problem" if "problem" in states else "incomplete" if "not_run" in states else "ready"
    result = dict(contract=REVIEW, verdict=verdict, version=version, createdUtc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), contentSha256=digest, items=rows,
                  notes=[f"官方要求在 {READ} 查阅，可能已经改了，以公众平台后台显示的为准。", "全部确认也不保证审核通过。这条命令不提交任何东西。"])
    Draft202012Validator(REVIEW_DOCUMENT).validate(result)
    write_json(output / "review.json", result)
    (output / "review.md").write_text(_page(result), encoding="utf-8", newline="\n")
    template = dict(contract=ANSWERS, version=version, items=[_kept(entry, given.get(entry["id"]), is_current) for entry in ITEMS])
    Draft202012Validator(ANSWERS_DOCUMENT).validate(template)
    (output / "answers.json").write_text(json.dumps(template, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return dict(result, report=str(output / "review.md"), answers=str(output / "answers.json"))


def _kept(entry, answer, is_current):
    if answer and (is_current or not entry["every_version"]):
        return answer
    return dict(id=entry["id"], state="not_run", **({"declared": []} if entry["declares"] else {}))


STATES = {"passed": "通过", "confirmed": "已确认", "not_applicable": "不涉及", "problem": "有问题", "not_run": "没有确认"}
VERDICTS = {"ready": "都确认过了。", "problem": "有问题，先不要提审。", "incomplete": "还有没确认的，先不要提审。"}


def _page(result):
    counts = [f"{label} {sum(row['state'] == state for row in result['items'])}" for state, label in STATES.items()]
    lines = [f"# 小游戏提审清单 {result['version']}", "", f"**{VERDICTS[result['verdict']]}** {'，'.join(counts)}。", "",
             "| 项 | 状态 | 谁确认的 |", "| --- | --- | --- |"]
    lines += [f"| {row['title']} | {STATES[row['state']]} | {_cell(' '.join(row.get(key, '') for key in ('by', 'date')).strip())} |" for row in result["items"]]
    for row in result["items"]:
        lines += ["", f"## {row['title']}（{STATES[row['state']]}）", "", row["rule"], ""]
        lines += [f"- 查到：{text}" for text in row["found"]]
        lines += [f"- 备注：{row['note']}"] if "note" in row else []
        lines += [f"- 要做：{row['todo']}"] if row["state"] in ("not_run", "problem") else []
        lines += [f"- 出处：{source['url']}（页面 {source['edited']} 编辑，{source['read']} 查阅）" for source in row["sources"]]
    return "\n".join([*lines, "", *result["notes"], ""])


def _cell(text):
    return text.replace("|", "\\|").replace("\n", " ")
