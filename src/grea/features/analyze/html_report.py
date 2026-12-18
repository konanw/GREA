"""Render the analysis and the analyst's evidence as a report folder and a Markdown twin.

``write(folder, analysis, evidence)`` produces::

    report/index.html      the entry page
    report/assets/         report.css, report.js and pictures (the app icon, later screenshots)
    report.zip             the same folder, to pass on and open after unpacking
    report.md              the conclusions as text

The report states conclusions only. How each one was derived (basis, confidence, evidence locations) stays in
analysis.json for tracing; unknown values are not shown as rows but listed at the end with what would cover them.
The overview, the figures and the main tables are written into the HTML, so they read without scripts.

The page is written for readers of the game, not of the package: the head and the overview say what the game is, how it
plays, how it earns and how good it is; then come the game sections (``gameplay_report.sections``), and everything
technical follows in the appendix (``APPENDIX`` and ``gameplay_report.appendix``). Without the analyst's judgments there
is no game analysis to show: the page says so first, with the next steps, and calls itself technical statistics.
Each section is a ``Section`` whose body is built from ``report_components``, so all of them look alike.
"""

import base64
import html
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import report_components as ui

CATEGORY = {"engine": "引擎", "language": "编程语言", "scripting-backend": "脚本后端", "ui": "UI 框架", "network": "网络通信",
            "resource-loading": "资源加载", "packing": "打包与压缩", "hot-update": "热更新", "render-pipeline": "渲染管线",
            "animation": "动画", "audio": "声音中间件", "sdk.ads": "广告", "sdk.analytics": "统计", "sdk.payment": "支付",
            "sdk.login": "登录", "sdk.push": "推送", "sdk.crash": "崩溃收集", "sdk.other": "平台与其他 SDK",
            "library": "第三方库", "protection.encryption": "加密痕迹", "protection.obfuscation": "混淆痕迹",
            "protection.tamper": "防篡改与加固"}
GROUPS = (("引擎与语言", "engine", ("engine", "language", "scripting-backend", "render-pipeline", "ui")),
          ("网络与协议", "network", ("network",)),
          ("资源与打包", "layers", ("resource-loading", "packing", "hot-update", "animation", "audio")),
          ("平台与 SDK", "platform", ("sdk.login", "sdk.payment", "sdk.ads", "sdk.analytics", "sdk.push", "sdk.crash", "sdk.other")),
          ("第三方库", "library", ("library",)),
          ("保护痕迹", "shield", ("protection.encryption", "protection.obfuscation", "protection.tamper")))
APK_FIELDS = {"packageName": "包名", "label": "应用名", "versionName": "版本名", "versionCode": "版本号",
              "minSdk": "最低系统（API）", "targetSdk": "目标系统（API）", "abis": "CPU 架构", "permissions": "权限",
              "signatures": "签名证书 SHA-256", "languages": "语言", "orientation": "屏幕方向"}
MINIGAME_FIELDS = {"buildPlatform": "构建平台", "designResolution": "设计分辨率", "resourceVersion": "资源版本",
                   "orientation": "屏幕方向", "minigame": "小游戏配置", "languages": "语言"}
PLATFORMS = {"wechatgame": "微信小游戏", "bytedance": "抖音小游戏", "android": "Android"}
SOURCES = {"apk": "APK", "xapk": "XAPK", "wxapkg": "微信小游戏包", "directory": "目录"}
REMOTE = {"wechat-cache": "微信缓存", "index": "URL 索引", "mirror": "CDN 镜像"}
KINDS = {"image": "图片", "audio": "音频", "video": "视频", "font": "字体", "config": "配置与数据", "code": "代码",
         "bundle": "资源包", "other": "其他", "spine": "Spine", "archive": "压缩包"}
LATER = {"captures": "界面截图与录屏对照", "gameplay": "玩法、美术、商业化与竞品"}
COMPOSITION = (("prefab", "Prefab"), ("image", "图片"), ("sprite", "SpriteFrame"), ("spine", "Spine"), ("audio", "音频"))


@dataclass
class Section:
    id: str
    title: str
    html: str
    markdown: list = field(default_factory=list)
    icon: str = "info"
    lede: str = ""
    cls: str = ""
    files: dict = field(default_factory=dict)  # pictures and pages of the section, path below the report folder -> bytes
    appendix: bool = False


@dataclass
class Report:
    title: str
    head: str
    sections: list
    files: dict


def e(value):
    return html.escape("" if value is None else str(value))


size = ui.size


def known(row):
    return row and row.get("basis") != "unknown"


def text_of(value):
    if isinstance(value, list):
        if value and isinstance(value[0], dict):
            return "；".join("，".join(f"{k} {v}" for k, v in row.items()) for row in value)
        return "、".join(map(str, value))
    if isinstance(value, dict):
        return "；".join(f"{k}：{text_of(v)}" for k, v in value.items() if v not in (None, [], {}))
    return "" if value is None else str(value)


def table(head, rows, numeric=(), **options):
    """Cells of numeric columns are escaped here; other cells arrive escaped."""
    rows = [[e(cell) if index in numeric else cell for index, cell in enumerate(row)] for row in rows]
    return ui.data_table(head, rows, numeric=numeric, **options)


def md_table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head),
            *("| " + " | ".join(str(cell).replace("|", "/") for cell in row) + " |" for row in rows), ""]


def metric(analysis, id):
    return next((row for row in analysis["scale"] if row["id"] == id and row["basis"] != "unknown"), None)


def count(analysis, id):
    row = metric(analysis, id)
    return row["count"] if row and row["count"] else None


def composition(analysis):
    """Resource counts by type with the rest as "other", over all bundles."""
    bundles = [row for row in analysis.get("bundles") or [] if row.get("counts")]
    if not bundles:
        return []
    parts = [(label, sum(row["counts"].get(key, 0) for row in bundles)) for key, label in COMPOSITION]
    total = sum(row.get("assets", 0) for row in bundles)
    paired = sum(row["counts"].get("texture", 0) for row in bundles if row["counts"].get("image") != row["counts"].get("texture"))
    parts.append(("其他", max(0, total - paired - sum(value for _, value in parts))))
    return [(label, value) for label, value in parts if value]


# -- head and figures -----------------------------------------------------------------------------------------------


def platform_kind(analysis):
    platform = (analysis["platform"].get("buildPlatform") or {}).get("value")
    return PLATFORMS.get(platform, platform) or ("Android 游戏" if analysis["source"]["kind"] in ("apk", "xapk") else "游戏")


def is_judged(view):
    """Whether the analyst said what the game is: only then is the page a game analysis."""
    return bool(view.judged("overview") or view.judged("genre"))


def heading(view, evidence=None):
    """The title: the game's name when it is known, else what kind of game it is."""
    analysis, about = view.analysis, view.judged("overview")
    if about.get("name"):
        return about["name"]
    if not analysis and not is_judged(view):
        return (evidence or {}).get("game", "分析报告")
    rows = (analysis or {}).get("platform") or {}
    title = next((rows[name]["value"] for name in ("label", "packageName") if known(rows.get(name))), None)
    if is_judged(view):
        return title or view.judged("genre").get("primary") or "游戏分析"
    return title or f"{platform_kind(analysis)}技术统计"


def screen_shape(analysis):
    rows = analysis["platform"]
    value = rows["orientation"]["value"] if known(rows.get("orientation")) else None
    return {"portrait": "竖屏", "landscape": "横屏"}.get(value[0], value[0]) if value else None


def head(view, title, evidence=None):
    analysis = view.analysis
    icon = "assets/icon.png" if any(row["kind"] == "icon" for row in (analysis or {}).get("media", [])) else None
    if is_judged(view):
        about, genre = view.judged("overview"), view.judged("genre")
        primary = genre.get("primary")
        badges = [("target", primary if primary != title else None), ("palette", about.get("theme")),
                  ("platform", about.get("platform") or (platform_kind(analysis) if analysis else None)),
                  ("image", screen_shape(analysis) if analysis else None)]
        corner = [("分析日期", view.judgments["judgedUtc"][:10]), ("分析", view.judgments["analyst"])]
        return ui.hero(title, badges, corner, art=ui.phones(view.shots("overview")), picture=icon, eyebrow="游戏分析报告",
                       tagline=about.get("positioning") or genre.get("summary"), cls="report")
    if not analysis:
        return ui.hero(title, [], [], eyebrow="GREA · 分析记录")
    engine, rows = analysis["engine"], analysis["platform"]
    resolution = str(rows["designResolution"]["value"]).replace("x", " × ") if known(rows.get("designResolution")) else None
    badges = [("engine", f"{engine['name']} {engine.get('version') or ''}".strip()), ("platform", platform_kind(analysis)),
              ("image", " · ".join(filter(None, [screen_shape(analysis), resolution]))),
              ("cloud", f"资源版本 {rows['resourceVersion']['value']}" if known(rows.get("resourceVersion")) else None)]
    parts = composition(analysis)
    art = ui.donut(parts, center=ui.compact(sum(v for _, v in parts)), caption="个资源", radius=46, thickness=13) if parts else ""
    return ui.hero(title, badges, [("分析日期", analysis["generatedUtc"][:10]), ("GREA", analysis["greaVersion"])], inputs(analysis), art, icon)


def inputs(analysis):
    """What the analysis was made from, in one line."""
    remote = ((analysis.get("sizes") or {}).get("remote") or {}).get("sources") or []
    kinds = {}
    for row in remote:
        name = REMOTE.get(row["kind"], row["kind"])
        kinds[name] = kinds.get(name, 0) + 1
    return " · ".join([f"原包（{SOURCES.get(analysis['source']['kind'], analysis['source']['kind'])}）"]
                      + [name + (f" ×{n}" if n > 1 else "") for name, n in kinds.items()])


def game_figures(view):
    """(html, Markdown lines) of the figures a reader of the game asks for: how much content, how many ways to grow,
    how many ways to pay, and the price range."""
    from .gameplay_report import volume_rows

    cards, md = [], []

    def add(label, value, unit, note, icon):
        cards.append(ui.kpi(label, value, unit, note, icon))
        md.append(f"- {label}：{value}{' ' + unit if unit else ''}" + (f"（{note}）" if note else ""))

    systems = view.judged("content").get("systems", [])
    rows = volume_rows(view.evidence) if view.evidence else []
    main = next((row for row, _ in rows if row["unit"] == "章"), None)
    if main:
        add("主线内容", f"{main['count']:,}", "章", f"{main['entries']:,} 个关卡" if main.get("entries") else None, "layers")
    elif amount := next((row for row in systems if row.get("amount")), None):
        add(amount["name"], amount["amount"], "", None, "layers")
    lines = view.judged("progression").get("lines", [])
    if lines:
        add("养成线", f"{len(lines)}", "条", "、".join(row["name"] for row in lines[:2]) + ("等" if len(lines) > 2 else ""), "trend")
    paying = view.judged("monetization").get("systems", [])
    if paying:
        add("付费点", f"{len(paying)}", "类", "、".join(row["name"] for row in paying[:2]) + ("等" if len(paying) > 2 else ""), "coin")
    tiers = (view.evidence or {}).get("products", {}).get("tiers") or []
    if tiers:
        prices = [row["price"] for row in tiers]
        often = sorted(tiers, key=lambda row: -row["products"])[:3]
        add("单笔价格", f"¥{min(prices):,g}–{max(prices):,g}" if len(prices) > 1 else f"¥{prices[0]:,g}", "",
            "最常见 " + "、".join(f"¥{row['price']:,g}" for row in often) if len(prices) > 3 else None, "package")
    return ui.kpis(cards, big=True), [*md, ""] if md else []


def figures(analysis):
    sizes = analysis.get("sizes") or {}
    remote = sizes.get("remote") or {}
    game = analysis.get("game") or {}
    big, small = [], []
    if sizes.get("package"):
        number, unit = ui.size_parts(sizes["package"])
        first = sizes.get("firstPackage")
        note = f"首包 {size(first)} · {analysis['source']['files']:,} 个文件" if first else f"{analysis['source']['files']:,} 个文件"
        big.append(ui.kpi("包体", number, unit, note, "package", [("首包", first), ("其他", sizes["package"] - first)] if first else None))
    if remote.get("bytes"):
        number, unit = ui.size_parts(remote["bytes"])
        bundles = sorted([(row["name"], row.get("cachedBytes", 0)) for row in analysis.get("bundles") or [] if row.get("cachedBytes")],
                         key=lambda row: -row[1])
        parts = bundles[:3] + [("其他", remote["bytes"] - sum(value for _, value in bundles[:3]))]
        big.append(ui.kpi("远程资源", number, unit, f"{remote['bundles']} 个资源包 · 取得 {remote['files']:,} 个文件", "cloud", parts))
    if game:
        kinds = game.get("bytesByKind", {})
        big.append(ui.kpi("游戏类", f"{game['classes']:,}", "", f"游戏代码 {size(game['bytes'])} · 另有引擎 {size(kinds.get('engine'))}",
                          "code", [("游戏代码", kinds.get("game")), ("引擎", kinds.get("engine")), ("第三方库", kinds.get("library")),
                                   ("其他", kinds.get("sdk"))]))
    messages = count(analysis, "protocols")
    if messages:
        info = (game.get("network") or {}).get("messages") or {}
        big.append(ui.kpi("消息", f"{messages:,}", "", f"发送 {info.get('sent', 0):,} · 注册处理 {info.get('registered', 0):,}"
                          if info else "协议消息", "message"))
    configs = analysis.get("configs") or {}
    for id, label, name, note in (("config", "配置", "config", f"取得 {configs.get('obtained', 0)} 个" if configs.get("declared") else None),
                                  ("prefab", "Prefab", "prefab", None), ("spine", "Spine", "spine", None), ("audio", "音频", "audio", None),
                                  ("image", "图片", "image", None), ("scene", "场景", "grid", None)):
        value = count(analysis, id)
        if value:
            small.append(ui.kpi(label, f"{value:,}", "", note, name))
    return ui.kpis(big, big=True) + ui.kpis(small[:6])


# -- sections -------------------------------------------------------------------------------------------------------


NEXT_STEPS = (
    ("抽取玩法、商业化和美术材料", "grea analyze gameplay-evidence --source 原包 --analysis analysis.json --output 新目录"),
    ("按 grea-analyze 技能的《玩法美术与商业化分析》写出 judgments.json：类型、玩法循环、养成、商业化、美术、竞品和总体评价", None),
    ("重新生成报告", "grea analyze report --analysis analysis.json --gameplay gameplay-evidence.json --judgments judgments.json --output 新目录"))


def overview(view):
    """What the game is, how it plays, how it earns and the verdict; or, without judgments, that the analysis is open."""
    if is_judged(view):
        about, genre, loop, money = (view.judged(name) for name in ("overview", "genre", "coreLoop", "monetization"))
        answers = [("核心玩法", "loop", about.get("gameplay") or loop.get("summary") or genre.get("summary")),
                   ("商业模式", "coin", about.get("business") or money.get("model")), ("总体评价", "star", about.get("verdict"))]
        cards, lines = game_figures(view)
        body, md = [ui.answers(answers), cards], [f"**{about.get('positioning') or genre.get('primary')}**", ""]
        for title, _, text in answers:
            md += [f"**{title}**：{text}", ""] if text else []
        md += lines
        if about.get("conclusions"):
            body.append(ui.card(ui.items(about["conclusions"]), "主要结论", "chart"))
            md += ["### 主要结论", "", *(f"- {line}" for line in about["conclusions"]), ""]
        note = "标“程序统计”的数字由 GREA 从原包里数出，其余是分析者的结论；技术细节在最后的技术附录。"
        body.append(f'<p class="faint" style="font-size:12.5px">{e(note)}</p>')
        return Section("overview", "概览与结论", ui.stack(*body), md, icon="chart")
    if not view.analysis:
        return None
    todo = NEXT_STEPS[1:] if view.evidence else NEXT_STEPS
    steps = "".join(f"<li>{e(text)}" + (f"<br><code>{e(command)}</code>" if command else "") + "</li>" for text, command in todo)
    notice = ('<div class="notice"><b class="title">只有技术统计，游戏分析未完成</b>下面是 GREA 从原包里数出来的内容，'
              f'还不是游戏分析报告：类型、玩法、商业化和评价都要由分析者判断。接下来：<ol>{steps}</ol></div>')
    lines = technical_lines(view)
    md = ["**只有技术统计，游戏分析未完成。** 接下来：", "",
          *(f"{index}. {text}" + (f"：`{command}`" if command else "") for index, (text, command) in enumerate(todo, 1)), "", *lines, ""]
    return Section("overview", "概览", notice + figures(view.analysis) + ui.card("".join(f"<p>{e(line)}</p>" for line in lines), cls="overview"), md, icon="chart")


def technical_lines(view):
    from .gameplay_report import decoded_tables

    lines = list(view.analysis.get("overview") or [])
    if plain := decoded_tables(view.evidence):
        lines.append(f"另外给出了 {len(plain)} 张明文配置表，共 {sum(row.get('rows', 0) for row in plain):,} 行，已读取字段和内容。")
    return lines


def technical(view):
    """The figures and lines of the package analysis, first in the appendix of a game analysis."""
    if not view.analysis or not is_judged(view):
        return None
    lines = technical_lines(view)
    body = figures(view.analysis) + ui.card("".join(f"<p>{e(line)}</p>" for line in lines) + f'<p class="muted">输入：{e(inputs(view.analysis))}</p>', cls="overview")
    return Section("technical", "包体与资源概况", body, [*lines, ""], icon="chart")


def platform(analysis, evidence):
    if not analysis:
        return None
    rows = analysis["platform"]
    apk = analysis["source"]["kind"] in ("apk", "xapk") or "packageName" in rows and known(rows["packageName"]) and "minigame" not in rows
    shown = []
    for name, label in (APK_FIELDS if apk else MINIGAME_FIELDS).items():
        row = rows.get(name)
        if not known(row):
            continue
        value = row.get("value")
        if name == "permissions":
            value = f"{len(value)} 项：" + "、".join(item.rsplit(".", 1)[-1] for item in value) if value else "无"
        elif name == "signatures":
            value = "；".join(f"{item['scheme']} {item['sha256']}" for item in value)
        elif name == "languages":
            value = "；".join(f"{'系统资源' if key == 'androidResources' else '游戏语言文件'}：{text_of(items)}"
                             for key, items in value.items() if items)
        elif name == "minigame":
            value = text_of({"分包": value.get("subpackages"), "插件": list((value.get("plugins") or {}).keys()) or None,
                             "开放数据域": value.get("openDataContext")})
        elif name == "orientation":
            value = "、".join({"portrait": "竖屏", "landscape": "横屏"}.get(item, item) for item in value)
        elif name == "designResolution":
            value = str(value).replace("x", " × ")
        elif name == "buildPlatform":
            value = f"{PLATFORMS.get(value, value)}（{value}）"
        shown.append((label, text_of(value)))
    if not shown:
        return None
    return Section("platform", "平台信息", ui.card(table(["项目", "内容"], [(e(a), e(b)) for a, b in shown], key_column=True,
                                                     sortable=False, table_id="platform-table")),
                   md_table(["项目", "内容"], shown), icon="platform")


def findings(analysis):
    return [row for row in analysis["stack"] if row.get("origin") != "engine" and row["basis"] != "unknown"]


def describe(row, detailed):
    value = row.get("value")
    name = row["name"]
    if detailed and name.startswith("小游戏平台") and isinstance(value, list):
        return name.replace("小游戏平台", "平台") + "（" + "、".join(value[:6]) + ("……" if len(value) > 6 else "") + "）"
    if isinstance(value, (str, int)) and not str(value).endswith("处命中") and len(str(value)) <= 40 and not (
            detailed and row["category"] in ("network", "library")):
        return f"{name}（{value}）"
    return name


def stack_rows(analysis):
    """(category, conclusion) rows, for the Markdown."""
    engine = analysis["engine"]
    title = f"{engine['name']} {engine.get('version') or ''}".strip()
    if engine.get("includes"):
        title += "（含 " + "、".join(engine["includes"]) + "）"
    rows = [("引擎", title)]
    order = list(CATEGORY)
    grouped = {}
    for row in sorted(findings(analysis), key=lambda row: (order.index(row["category"]) if row["category"] in order else 99, row["name"])):
        grouped.setdefault(row["category"], []).append(describe(row, bool(analysis.get("game"))))
    for category, names in grouped.items():
        rows.append((CATEGORY.get(category, category), "、".join(dict.fromkeys(names))))
    return rows


def stack(analysis, evidence):
    if not analysis:
        return None
    engine = analysis["engine"]
    detailed = bool(analysis.get("game"))
    rows = findings(analysis)
    entries = []
    for title, icon_name, categories in GROUPS:
        lines = []
        if title == "引擎与语言":
            lines.append(("引擎", f"<b>{e(engine['name'])} {e(engine.get('version') or '')}</b>"))
            if engine.get("includes"):
                lines.append(("引擎自带", ui.tags(engine["includes"], plain=True)))
        for category in categories:
            members = [row for row in rows if row["category"] == category]
            if not members:
                continue
            if category.startswith("sdk.") and detailed:
                for row in members:
                    value = row.get("value")
                    if row["name"].startswith("小游戏平台") and isinstance(value, list):
                        lines.append((row["name"].replace("小游戏平台", ""), ui.tags(value)))
                    elif isinstance(value, list):
                        lines.append((row["name"].replace("与桥接", ""), ui.tags([v.rsplit("/", 1)[-1] for v in value], plain=True)))
                    elif isinstance(value, dict) and value.get("classes"):
                        lines.append(("封装类", ui.tags(value["classes"][:12], plain=True)))
                    else:
                        lines.append((CATEGORY.get(category, category), e(describe(row, detailed))))
            elif category == "library":
                lines.append(("库", ui.tags([row["name"] for row in members])))
            else:
                lines.append((CATEGORY.get(category, category), e("、".join(dict.fromkeys(describe(row, detailed) for row in members)))))
        entries.append((title, icon_name, lines))
    return Section("stack", "技术栈", ui.groups(entries), md_table(["类别", "结论"], stack_rows(analysis)), icon="layers",
                   lede="引擎自带的部分合在引擎一组")


def game(analysis, evidence):
    facts = analysis and analysis.get("game")
    if not facts:
        return None
    by_kind = facts.get("bytesByKind", {})
    summary = (f"{facts['classes']:,} 个游戏类，代码 {size(facts['bytes'])}，{facts['statements']:,} 条语句（压缩代码共 "
               f"{facts['lines']:,} 行）。同一批文件里另有引擎与适配层 {size(by_kind.get('engine'))}、第三方库 "
               f"{size(by_kind.get('library'))}、SDK {size(by_kind.get('sdk'))}，不计入游戏代码。")
    md = [summary, ""]
    network = facts["network"]
    net = []
    for row in network["transports"]:
        if row["code"] != "engine":
            detail = "，".join(filter(None, ["二进制帧" if row["binary"] else "", "自定义封包" if row["customPacking"] else ""]))
            net.append(f"{row['kind']}：{row['module'].rsplit('/', 1)[-1]}" + (f"（{detail}）" if detail else ""))
    if network["serialization"]:
        net.append("消息格式：" + "、".join(network["serialization"]))
    messages = network["messages"]
    if messages["count"]:
        net.append(f"消息 {messages['count']:,} 个：发送 {messages['sent']:,} 个消息号，注册处理 {messages['registered']:,} 个"
                   + (f"，号段 {messages['range'][0]}–{messages['range'][1]}" if messages.get("range") else "")
                   + (f"；收发函数 {'、'.join(messages['functions'])}" if messages.get("functions") else ""))
    ring = ui.donut([("游戏代码", by_kind.get("game")), ("引擎与适配层", by_kind.get("engine")), ("第三方库", by_kind.get("library")),
                     ("SDK", by_kind.get("sdk"))], center=size(sum(v or 0 for v in by_kind.values())), caption="脚本", radius=44,
                    thickness=12, other=False, value_text=size)
    left = (f'<figure class="chart">{ring}</figure>' if ring else "") + f"<p>{e(summary)}</p>"
    if net:
        left += "<h3>网络与协议</h3>" + ui.items(net)
        md += ["### 网络与协议", "", *(f"- {line}" for line in net), ""]
    systems = facts["systems"]
    chart = ui.bar_list("主要系统（点开看类名）", "个类", [(row["name"], row["classes"], ui.tags(row["examples"][:12], plain=True))
                                                    for row in systems])
    rows = [(row["name"], f"{row['classes']:,}", "、".join(row["examples"][:8])) for row in systems]
    detail = table(["系统", "类", "例子"], [(e(a), b, e(c)) for a, b, c in rows], numeric=(1,), search="搜索系统或类名",
                   fold=10, table_id="system-table")
    md += ["### 系统", "", *md_table(["系统", "类", "例子"], rows)]
    unclassified = ""
    if facts["unclassified"]:
        total = sum(row["classes"] for row in facts["unclassified"])
        unclassified = (f'<h3>名字对不出系统的类（{total:,} 个，按前缀原样列出）</h3>'
                        + ui.tags([f"{row['prefix']} {row['classes']}" for row in facts["unclassified"][:60]], plain=True))
        md += ["另有 {:,} 个类的名字对不出系统，按前缀原样列出：".format(total)
               + "、".join(f"{row['prefix']}（{row['classes']}）" for row in facts["unclassified"][:40]), ""]
    body = ui.stack(ui.grid(ui.card(left, "代码构成", "code", cls="sticky"), ui.card(chart)), ui.card(detail + unclassified, "系统清单", "grid"))
    return Section("game", "游戏代码", body, md, icon="code", lede=f"{facts['classes']:,} 个游戏类 · {len(systems)} 类系统")


def scale(analysis, evidence):
    if not analysis:
        return None
    has_game = any(row["id"] == "code.game" for row in analysis["scale"])
    explained = ("config", "protocols")
    rows = [(row["label"], f"{row['count']:,}", size(row["bytes"]), row["method"] if row["id"] in explained else "")
            for row in analysis["scale"]
            if row["basis"] != "unknown" and row["count"] and row["id"] != "systems" and not (has_game and row["id"] == "code.js")]
    md = md_table(["项目", "数量", "体积", "说明"], rows)
    numbers = table(["项目", "数量", "体积"], [(e(a), b, c) for a, b, c, _ in rows], numeric=(1, 2), fold=10, table_id="metric-table")
    notes = [f"{label}：{note}" for label, _, _, note in rows if note]
    sizes = analysis.get("sizes") or {}
    remote = sizes.get("remote") or {}
    bundles = [row for row in analysis.get("bundles") or [] if row.get("counts")]
    tiles, drill = [], {}
    for row in bundles:
        if row.get("cachedBytes"):
            tiles.append((row["name"], row["cachedBytes"], f"{row['name']}：{row.get('cachedFiles', 0):,} 个文件，{size(row['cachedBytes'])}；"
                          f"资源 {row.get('assets', 0):,} 个"))
            drill[row["name"]] = [(KINDS.get(kind, kind), value, f"{KINDS.get(kind, kind)}：{size(value)}")
                                  for kind, value in (row.get("cachedKinds") or {}).items()]
    configs = analysis.get("configs") or {}
    if configs.get("obtainedBytes"):
        tiles.append(("运行时配置", configs["obtainedBytes"], f"运行时配置：{configs['obtained']} 个文件，{size(configs['obtainedBytes'])}"))
    treemap = ui.treemap("远程资源体积（点开看文件类型）", "MB", tiles, drill=drill,
                         note=(f"共取得 {remote.get('files', 0):,} 个文件 {size(remote.get('bytes'))}；资源包声明的原生文件 "
                               f"{remote.get('declaredNativeFiles', 0):,} 个。") if remote else None)
    parts = composition(analysis)
    ring = (ui.chart_head("资源构成", "个资源") + ui.donut(parts, center=ui.compact(sum(v for _, v in parts)), caption="个资源")) if parts else ""
    ring = f'<figure class="chart">{ring}</figure>' if ring else ""
    volume = [("包内", sizes.get("package")), ("首包", sizes.get("firstPackage")), ("远程（已取得）", remote.get("bytes"))]
    volume = [(label, value) for label, value in volume if value]
    md += ["### 体积", "", *md_table(["部分", "体积"], [(label, size(value)) for label, value in volume])]
    stacked = bundle_table = ""
    if bundles:
        keys = [(key, label) for key, label in COMPOSITION if any(row["counts"].get(key) for row in bundles)]
        ordered = sorted(bundles, key=lambda row: -row.get("assets", 0))
        by_count = []
        for row in ordered:
            values = [row["counts"].get(key, 0) for key, _ in keys]
            paired = row["counts"].get("texture", 0) if row["counts"].get("image") != row["counts"].get("texture") else 0
            by_count.append((row["name"], values + [max(0, row.get("assets", 0) - sum(values) - paired)]))
        kinds = [kind for kind in ("image", "audio", "config", "spine", "font", "video")
                 if any((row.get("cachedKinds") or {}).get(kind) for row in bundles)]
        by_bytes = [(row["name"], [((row.get("cachedKinds") or {}).get(kind, 0)) / 1024 / 1024 for kind in kinds]
                     + [sum(v for k, v in (row.get("cachedKinds") or {}).items() if k not in kinds) / 1024 / 1024]) for row in ordered]
        stacked = ui.views("各资源包的分布", None, [
            ("按数量", ui.stacked_chart("按数量", "个资源", [label for _, label in keys] + ["其他"], by_count, head=False)),
            ("按体积", ui.stacked_chart("按体积", "MB", [KINDS.get(kind, kind) for kind in kinds] + ["其他"], by_bytes, head=False,
                                       value_text=lambda value: f"{value:,.1f} MB") if any(sum(v) for _, v in by_bytes) else "")])
        columns = (("prefab", "Prefab"), ("image", "图片"), ("sprite", "SpriteFrame"), ("atlas", "图集"), ("spine", "Spine"),
                   ("audio", "音频"), ("font", "字体"), ("material", "材质"), ("shader", "Effect"), ("config", "配置"))
        used = [(key, label) for key, label in columns if any(row["counts"].get(key) for row in bundles)]
        head_row = ["资源包", "位置", "资源", *[label for _, label in used], "已取得体积"]
        where = {"package": "包内", "remote": "远程"}
        lines = [(row["name"], where.get(row["where"], row["where"]), f"{row.get('assets', 0):,}",
                  *[f"{row['counts'][key]:,}" if row["counts"].get(key) else "" for key, _ in used], size(row.get("cachedBytes")))
                 for row in ordered]
        bundle_table = table(head_row, [(e(a), e(b), *rest) for a, b, *rest in lines], numeric=tuple(range(2, len(head_row))),
                             search="搜索资源包", fold=10, table_id="bundle-table")
        md += ["### 按资源包分布", "", *md_table(head_row, lines)]
    side = ui.card(ring + ("<h3>说明</h3>" + ui.items(notes) if notes else "")) if ring or notes else ""
    body = ui.stack(ui.grid(ui.card(treemap) if treemap else "", side, widths=(3, 2)),
                    ui.grid(ui.card(stacked) if stacked else "", ui.card(numbers, "全部数量", "chart"), widths=(3, 2)),
                    ui.card(bundle_table, "按资源包分布", "layers") if bundle_table else "")
    return Section("scale", "量级", body, md, icon="layers", lede="资源、体积与资源包分布")


def judgments(analysis, evidence):
    if not evidence:
        return None
    types = {"fact": "事实", "inference": "推断", "hypothesis": "假设", "experience": "经验", "unknown": "未知"}
    rows = [(types.get(row["type"], row["type"]), row["topic"], row["text"]) for row in evidence.get("judgments", [])]
    parts = [table(["类型", "主题", "内容"], [(e(a), e(b), e(c)) for a, b, c in rows], table_id="judgment-table")] if rows else [
        '<p class="muted">尚无分析判断。</p>']
    md = md_table(["类型", "主题", "内容"], rows) if rows else ["尚无分析判断。", ""]
    coverage = [(row["area"], row["system"], row["status"], row["understanding"]) for row in evidence.get("play_coverage", [])]
    if coverage:
        parts += ["<h3>实玩覆盖</h3>", table(["方面", "系统", "状态", "理解"], [tuple(map(e, row)) for row in coverage], table_id="play-table")]
        md += ["### 实玩覆盖", "", *md_table(["方面", "系统", "状态", "理解"], coverage)]
    estimates = [(row["role"], row["active_hours"], row["collaboration_days"], "；".join(row["assumptions"])) for row in evidence.get("estimates", [])]
    if estimates:
        parts += ["<h3>成本假设</h3>", table(["工种", "主动小时", "协作工作日", "前提"], [tuple(map(e, row)) for row in estimates], table_id="cost-table")]
        md += ["### 成本假设", "", *md_table(["工种", "主动小时", "协作工作日", "前提"], estimates)]
    return Section("judgments", "分析判断", ui.card("".join(parts)), md, icon="message")


def captures(found):
    """The interface pictures and recording section, from the results of ``analyze captures`` (see captures_report)."""
    from .captures_report import render

    body, md, files, gaps = render(found)
    return (Section("captures", LATER["captures"], body, md, icon="image", files=files) if body else None), gaps


def not_covered(analysis, evidence, extra=(), gameplay=None):
    from .gameplay_report import not_covered as gameplay_gaps

    rows = list((analysis or {}).get("coverage") or [])
    rows += [dict(item=item, reason=reason, need=need) for item, reason, need in extra]
    for key, title in LATER.items():
        if key == "captures" and extra or key == "gameplay" and gameplay:
            continue
        if analysis and ((analysis.get("sections") or {}).get(key, {}).get("status", "not_run") == "not_run"):
            rows.append(dict(item=title, reason="属于后续分析阶段，本次没有运行", need=""))
    if gameplay:
        from .gameplay_report import decoded_tables

        # With plain tables given, the gameplay evidence says which ones are still encoded; otherwise the package
        # analysis already names its encoded configs.
        if decoded_tables(gameplay.get("evidence")):
            rows = [row for row in rows if not row["item"].startswith("配置内容")]
        encoded = any(row["item"].startswith("配置内容") for row in rows)
        rows += [row for row in gameplay_gaps(gameplay) if not (encoded and row["item"].startswith("配置表内容"))]
    if evidence and not analysis:
        rows += [dict(item=gap, reason="", need="") for gap in evidence.get("play_coverage_gaps", [])]
    if not rows:
        return None
    lines = [row["item"] + (f"：{row['reason'].rstrip('。')}" if row["reason"] else "") + (f"。补充：{row['need']}" if row["need"] else "")
             for row in rows]
    box = ui.callout("这些内容本次没有覆盖，右列是补什么材料能覆盖", [(row["item"], row["reason"].rstrip("。"), row["need"]) for row in rows])
    return Section("not-covered", "本次没有覆盖", box, [*(f"- {line}" for line in lines), ""], icon="info", cls="weak")


APPENDIX = (platform, stack, game, scale)
APPENDIX_TEXT = "这部分给开发人员：平台、技术栈、代码、资源规模、配置表和商品清单、界面截图与录屏对照，以及本次没有覆盖的内容。"


def build(analysis=None, evidence=None, found=None, gameplay=None):
    """The whole report: the overview and the game sections, then the technical appendix. ``found``: the interface
    pictures and recording results; ``gameplay``: the gameplay evidence, the judgments and the animated previews."""
    from .captures_report import Pictures
    from .gameplay_report import View, appendix as gameplay_appendix, sections as gameplay_sections

    gameplay = gameplay or {}
    judged = gameplay.get("judgments")
    pictures = Pictures(found, (judged or {}).get("pictures")) if found or (judged or {}).get("pictures") else None
    view = View(analysis, gameplay.get("evidence"), judged, gameplay.get("animations"), pictures)
    main = [overview(view), *gameplay_sections(view), judgments(analysis, evidence)]
    extra = []
    rest = [technical(view), *(render(analysis, evidence) for render in APPENDIX), *gameplay_appendix(view)]
    if found:
        section, extra = captures(found)
        rest.append(section)
    if pictures and pictures.missing:
        extra = [*extra, (f"{pictures.missing} 张指定的代表画面", "界面截图或录屏关键帧里没有找到", "核对 judgments.json 里 pictures 的画面编号和功能名")]
    given = gameplay if any(gameplay.get(key) for key in ("evidence", "judgments", "animations")) else None
    rest.append(not_covered(analysis, evidence, extra, given))
    main, rest = [row for row in main if row], [row for row in rest if row]
    for row in rest:
        row.appendix = True
    title = heading(view, evidence)
    top = head(view, title, evidence)
    files = dict(pictures.files) if pictures else {}
    for row in main + rest:
        files.update(row.files)
    for row in (analysis or {}).get("media", []):
        if row["kind"] == "icon":
            files["assets/icon.png"] = base64.b64decode(row["data"])
    return Report(title, top, main + rest, files)


def page(report, analysis=None):
    """index.html of the report folder."""
    main, rest = [row for row in report.sections if not row.appendix], [row for row in report.sections if row.appendix]
    body = [report.head, *(ui.section(row.id, row.title, row.html, row.lede, row.cls, str(index)) for index, row in enumerate(main, 1))]
    nav = [(row.id, row.title, row.icon) for row in main]
    if rest:
        body.append(ui.part_head("appendix", "技术附录", APPENDIX_TEXT))
        body += [ui.section(row.id, row.title, row.html, row.lede, f"{row.cls} appendix".strip(), f"附 {index}") for index, row in enumerate(rest, 1)]
        nav += [("appendix", "技术附录", None), *((row.id, row.title, row.icon) for row in rest)]
    if analysis:
        body.append(f'<div class="footer">GREA {e(analysis["greaVersion"])} · 生成于 {e(analysis["generatedUtc"])} · 来源 SHA-256 '
                    f'{e(analysis["source"]["sha256"])}</div>')
    return ui.page(f"{report.title} · GREA 分析报告", nav, "".join(body))


def _markdown(report, analysis=None):
    lines, opened = [f"# {report.title}", ""], False
    for row in report.sections:
        if row.appendix and not opened:
            opened = True
            lines += ["## 技术附录", "", APPENDIX_TEXT, ""]
        if row.appendix:
            lines += [f"### {row.title}", "", *("#" + line if line.startswith("### ") else line for line in row.markdown)]
        else:
            lines += [f"## {row.title}", "", *row.markdown]
    if analysis:
        lines += ["## 运行信息", "", f"GREA {analysis['greaVersion']} · 生成于 {analysis['generatedUtc']} · 来源 "
                  f"{analysis['source']['name']} SHA-256 {analysis['source']['sha256']}", ""]
    return "\n".join(lines).rstrip() + "\n"


def markdown(analysis=None, evidence=None, found=None, gameplay=None):
    return _markdown(build(analysis, evidence, found, gameplay), analysis)


def write_folder(output, analysis=None, evidence=None, found=None, gameplay=None, report=None):
    """Write report/ and report.zip below ``output``; returns their paths."""
    output = Path(output)
    folder = output / "report"
    report = report or build(analysis, evidence, found, gameplay)
    content = {"index.html": page(report, analysis).encode(), **ui.assets(), **report.files}
    for name, data in content.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    archive = output / "report.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name in sorted(content):
            bundle.writestr(f"report/{name}", content[name])
    return dict(index=str(folder / "index.html"), folder=str(folder), zip=str(archive))


def write(output, analysis=None, evidence=None, found=None, gameplay=None):
    """Write report/, report.zip and report.md below ``output``; returns their paths. ``found``: the interface
    pictures and recording results (``captures_report.load``); ``gameplay``: the gameplay evidence and the analyst's
    judgments (``judgments.load_gameplay``)."""
    report = build(analysis, evidence, found, gameplay)
    paths = write_folder(output, analysis, report=report)
    path = Path(output) / "report.md"
    path.write_text(_markdown(report, analysis), encoding="utf-8", newline="\n")
    return dict(paths, markdown=str(path))
