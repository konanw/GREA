"""Render the analysis and the analyst's evidence as one self-contained HTML page and a Markdown twin.

The report states conclusions only. How each one was derived (basis, confidence, evidence locations) stays in
analysis.json for tracing; unknown values are not shown as rows but summed up at the end under "not covered", with
what to give to cover them. The page uses no network resource: styles, charts and pictures are inline.

The report is a cover, a row of metric cards and a list of sections. Each section is one function
``(analysis, evidence) -> Section | None`` in ``SECTIONS``; a later analysis phase adds its own function there and
builds its body from ``report_components`` (cards, tables, charts, thumbnail grid), so it looks like the rest.
"""

import html
from dataclasses import dataclass, field

from . import report_components as ui

CATEGORY = {"engine": "引擎", "language": "编程语言", "scripting-backend": "脚本后端", "ui": "UI 框架", "network": "网络通信",
            "resource-loading": "资源加载", "packing": "打包与压缩", "hot-update": "热更新", "render-pipeline": "渲染管线",
            "animation": "动画", "audio": "声音中间件", "sdk.ads": "广告", "sdk.analytics": "统计", "sdk.payment": "支付",
            "sdk.login": "登录", "sdk.push": "推送", "sdk.crash": "崩溃收集", "sdk.other": "平台与其他 SDK",
            "library": "第三方库", "protection.encryption": "加密痕迹", "protection.obfuscation": "混淆痕迹",
            "protection.tamper": "防篡改与加固"}
APK_FIELDS = {"packageName": "包名", "label": "应用名", "versionName": "版本名", "versionCode": "版本号",
              "minSdk": "最低系统（API）", "targetSdk": "目标系统（API）", "abis": "CPU 架构", "permissions": "权限",
              "signatures": "签名证书 SHA-256", "languages": "语言", "orientation": "屏幕方向"}
MINIGAME_FIELDS = {"buildPlatform": "构建平台", "designResolution": "设计分辨率", "resourceVersion": "资源版本",
                   "orientation": "屏幕方向", "minigame": "小游戏配置", "languages": "语言"}
PLATFORMS = {"wechatgame": "微信小游戏", "bytedance": "抖音小游戏", "android": "Android"}
SOURCES = {"apk": "APK", "xapk": "XAPK", "wxapkg": "微信小游戏包", "directory": "目录"}
REMOTE = {"wechat-cache": "微信缓存", "index": "URL 索引", "mirror": "CDN 镜像"}
LATER = {"captures": "界面截图与录屏对照", "gameplay": "玩法、美术、商业化与竞品"}
STATUS = {"ok": "完成", "partial": "部分完成", "not_checked": "没有可分析的内容", "blocked": "需要处理", "not_run": "未运行"}
STACK_PARTS = (("prefab", "Prefab"), ("image", "图片"), ("sprite", "SpriteFrame"), ("spine", "Spine"), ("audio", "音频"))


@dataclass
class Section:
    id: str
    title: str
    html: str
    markdown: list = field(default_factory=list)
    cls: str = ""        # "weak" for a section that is less important than the body


def e(value):
    return html.escape("" if value is None else str(value))


size = ui.size


def known(row):
    return row and row.get("basis") != "unknown"


def text_of(value):
    """A value as short readable text."""
    if isinstance(value, list):
        if value and isinstance(value[0], dict):
            return "；".join("，".join(f"{k} {v}" for k, v in row.items()) for row in value)
        return "、".join(map(str, value))
    if isinstance(value, dict):
        return "；".join(f"{k}：{text_of(v)}" for k, v in value.items() if v not in (None, [], {}))
    return "" if value is None else str(value)


def table(head, rows, numeric=(), key_column=False):
    """Cells of numeric columns are escaped here; other cells arrive escaped."""
    rows = [[e(cell) if index in numeric else cell for index, cell in enumerate(row)] for row in rows]
    return ui.data_table(head, rows, numeric=numeric, key_column=key_column)


def md_table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head),
            *("| " + " | ".join(str(cell).replace("|", "/") for cell in row) + " |" for row in rows), ""]


def metric_of(analysis, id):
    return next((row for row in analysis["scale"] if row["id"] == id and row["basis"] != "unknown"), None)


# -- sections -------------------------------------------------------------------------------------------------------


def key_figures(analysis):
    """The metric cards under the cover: sizes, game classes and the main counts."""
    sizes = analysis.get("sizes") or {}
    remote = sizes.get("remote") or {}

    def count(id):
        row = metric_of(analysis, id)
        return ui.compact(row["count"]) if row and row["count"] else None
    game = metric_of(analysis, "code.game")
    return [("包体", size(sizes.get("package")) or None, f"{analysis['source']['files']:,} 个文件"),
            ("首包", size(sizes.get("firstPackage")) or None, "启动时下载"),
            ("远程资源", size(remote.get("bytes")) if remote.get("bytes") else None,
             f"{remote.get('bundles', 0)} 个资源包" if remote else None),
            ("游戏类", count("code.game"), f"代码 {size(game['bytes'])}" if game else None),
            ("配置", count("config"), None), ("Prefab", count("prefab"), None), ("Spine", count("spine"), None),
            ("音频", count("audio"), None), ("消息", count("protocols"), "消息号")]


def overview(analysis, evidence):
    if not analysis:
        return None
    lines = analysis.get("overview") or []
    body = "".join(f"<p>{e(line)}</p>" for line in lines)
    return Section("overview", "概览", ui.kpis(key_figures(analysis)) + ui.card(body, "overview"), [*lines, ""])


def platform(analysis, evidence):
    if not analysis:
        return None
    rows = analysis["platform"]
    apk = analysis["source"]["kind"] in ("apk", "xapk") or "packageName" in rows and known(rows["packageName"]) and "minigame" not in rows
    fields = APK_FIELDS if apk else MINIGAME_FIELDS
    shown = []
    for name, label in fields.items():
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
    return Section("platform", "平台信息", ui.card(table(["项目", "内容"], [(e(a), e(b)) for a, b in shown], key_column=True)),
                   md_table(["项目", "内容"], shown))


def stack_rows(analysis):
    engine = analysis["engine"]
    title = f"{engine['name']} {engine.get('version') or ''}".strip()
    if engine.get("includes"):
        title += "（含 " + "、".join(engine["includes"]) + "）"
    rows = [("引擎", title)]
    order = list(CATEGORY)
    findings = [row for row in analysis["stack"] if row.get("origin") != "engine" and row["basis"] != "unknown"]
    detailed = bool(analysis.get("game"))  # network, SDK and library details are in the game code section
    grouped = {}
    for row in sorted(findings, key=lambda row: (order.index(row["category"]) if row["category"] in order else 99, row["name"])):
        value = row.get("value")
        brief = None
        if isinstance(value, (str, int)) and not str(value).endswith("处命中") and len(str(value)) <= 40 and not (
                detailed and row["category"] in ("network", "library")):
            brief = str(value)
        name = row["name"]
        if detailed and name.startswith("小游戏平台") and isinstance(value, list):
            # Platform APIs: the category already names the capability, the APIs are the conclusion.
            name, brief = name.replace("小游戏平台", "平台"), "、".join(value[:6]) + ("……" if len(value) > 6 else "")
            if row["category"] != "sdk.other":
                name = "平台接口"
        grouped.setdefault(row["category"], []).append(name + (f"（{brief}）" if brief else ""))
    for category, names in grouped.items():
        rows.append((CATEGORY.get(category, category), "、".join(dict.fromkeys(names))))
    return rows


def stack(analysis, evidence):
    if not analysis:
        return None
    rows = stack_rows(analysis)
    return Section("stack", "技术栈", ui.card(table(["类别", "结论"], [(e(a), e(b)) for a, b in rows], key_column=True)),
                   md_table(["类别", "结论"], rows))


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
    pf = facts["platform"]
    sdk = [f"{kind}：{'、'.join(apis)}" for kind, apis in pf["apis"].items()]
    if pf["capabilities"]:
        sdk.append("平台封装类提供：" + "、".join(pf["capabilities"]) + f"（{'、'.join(pf['wrappers'][:10])}）")
    if pf["sdkModules"]:
        sdk.append("发行方 SDK 与桥接：" + "、".join(pf["sdkModules"]))
    libraries = facts["libraries"]["found"]
    if libraries:
        sdk.append("第三方库：" + "、".join(row["name"] + (f"（游戏调用 {row['gameUses']} 处）" if row["gameUses"] else "")
                                       for row in libraries))
    left = f"<p>{e(summary)}</p>"
    if net:
        left += "<h3>网络与协议</h3>" + ui.items(net)
        md += ["### 网络与协议", "", *(f"- {line}" for line in net), ""]
    if sdk:
        left += "<h3>平台 SDK 与第三方库</h3>" + ui.items(sdk)
        md += ["### 平台 SDK 与第三方库", "", *(f"- {line}" for line in sdk), ""]
    chart = ui.bar_chart("主要系统（按类数）", "个类", [(row["name"], row["classes"]) for row in facts["systems"][:14]],
                         value_text=lambda value: f"{value:,.0f}", label_width=130)
    systems = [(row["name"], f"{row['classes']:,}", "、".join(row["examples"][:8])) for row in facts["systems"]]
    detail = "<h3>系统清单</h3>" + table(["系统", "类", "例子"], [(e(a), b, e(c)) for a, b, c in systems], numeric=(1,))
    md += ["### 系统", "", *md_table(["系统", "类", "例子"], systems)]
    if facts["unclassified"]:
        total = sum(row["classes"] for row in facts["unclassified"])
        groups = "、".join(f"{row['prefix']}（{row['classes']}）" for row in facts["unclassified"][:40])
        detail += (f'<p class="muted">另有 {total:,} 个类的名字对不出系统（多为拼音缩写），按前缀原样列出：{e(groups)}'
                   + ("……" if len(facts["unclassified"]) > 40 else "") + "</p>")
        md += [f"另有 {total:,} 个类的名字对不出系统，按前缀原样列出：{groups}", ""]
    return Section("game", "游戏代码", ui.grid(ui.card(left), ui.card(chart)) + ui.card(detail), md)


def scale(analysis, evidence):
    if not analysis:
        return None
    has_game = any(row["id"] == "code.game" for row in analysis["scale"])
    explained = ("config", "protocols")  # rows whose number needs its sentence
    rows = [(row["label"], f"{row['count']:,}", size(row["bytes"]), row["method"] if row["id"] in explained else "")
            for row in analysis["scale"]
            if row["basis"] != "unknown" and row["count"] and row["id"] != "systems" and not (has_game and row["id"] == "code.js")]
    md = []
    numbers = [(label, count, bytes_) for label, count, bytes_, _ in rows]
    notes = [f"{label}：{note}" for label, _, _, note in rows if note]
    left = table(["项目", "数量", "体积"], [(e(a), b, c) for a, b, c in numbers], numeric=(1, 2))
    if notes:
        left += '<h3>说明</h3>' + ui.items(notes)
    md += md_table(["项目", "数量", "体积", "说明"], rows)
    sizes = analysis.get("sizes") or {}
    remote = sizes.get("remote")
    volume = [("包内", sizes.get("package")), ("首包", sizes.get("firstPackage")),
              ("远程（已取得）", remote["bytes"] if remote and remote.get("bytes") else None)]
    volume = [(label, value) for label, value in volume if value]
    charts = ui.bar_chart("包内、首包与远程体积", "MB", [(label, value / 1024 / 1024) for label, value in volume],
                          value_text=lambda value: f"{value:,.1f} MB", label_width=100)
    if remote:
        line = (f"远程资源：{remote['bundles']} 个资源包，取得 {remote['files']:,} 个文件；资源包声明的原生文件 "
                f"{remote['declaredNativeFiles']:,} 个。")
        charts += f'<p class="muted">{e(line)}</p>'
        md += ["### 体积", "", *md_table(["部分", "体积"], [(label, size(value)) for label, value in volume]), line, ""]
    else:
        md += ["### 体积", "", *md_table(["部分", "体积"], [(label, size(value)) for label, value in volume])]
    bundles = [row for row in analysis.get("bundles") or [] if row.get("counts")]
    bundle_table = ""
    if bundles:
        parts = [(key, label) for key, label in STACK_PARTS if any(row["counts"].get(key) for row in bundles)]
        stacked_rows = []
        for row in sorted(bundles, key=lambda row: -row.get("assets", 0)):
            values = [row["counts"].get(key, 0) for key, _ in parts]
            # Creator 3 keeps an image and its texture as two assets; count the picture once.
            paired = row["counts"].get("texture", 0) if row["counts"].get("image") != row["counts"].get("texture") else 0
            stacked_rows.append((row["name"], values + [max(0, row.get("assets", 0) - sum(values) - paired)]))
        charts += '<div class="spacer"></div>' + ui.stacked_chart("各资源包的资源分布", "个资源", [label for _, label in parts] + ["其他"],
                                                 stacked_rows, other=True)
        kinds = (("prefab", "Prefab"), ("image", "图片"), ("sprite", "SpriteFrame"), ("atlas", "图集"), ("spine", "Spine"),
                 ("audio", "音频"), ("font", "字体"), ("material", "材质"), ("shader", "Effect"), ("config", "配置"))
        used = [(key, label) for key, label in kinds if any(row["counts"].get(key) for row in bundles)]
        head = ["资源包", "位置", "资源", *[label for _, label in used]]
        where = {"package": "包内", "remote": "远程"}
        lines = [(row["name"], where.get(row["where"], row["where"]), f"{row.get('assets', 0):,}",
                  *[f"{row['counts'][key]:,}" if row["counts"].get(key) else "" for key, _ in used]) for row in bundles]
        bundle_table = "<h3>按资源包分布</h3>" + table(head, [(e(a), e(b), *rest) for a, b, *rest in lines],
                                                       numeric=tuple(range(2, len(head))))
        md += ["### 按资源包分布", "", *md_table(head, lines)]
    body = ui.grid(ui.card(left), ui.card(charts)) + (ui.card(bundle_table) if bundle_table else "")
    return Section("scale", "量级", body, md)


def judgments(analysis, evidence):
    if not evidence:
        return None
    types = {"fact": "事实", "inference": "推断", "hypothesis": "假设", "experience": "经验", "unknown": "未知"}
    rows = [(types.get(row["type"], row["type"]), row["topic"], row["text"]) for row in evidence.get("judgments", [])]
    parts = [table(["类型", "主题", "内容"], [(e(a), e(b), e(c)) for a, b, c in rows])] if rows else ['<p class="muted">尚无分析判断。</p>']
    md = md_table(["类型", "主题", "内容"], rows) if rows else ["尚无分析判断。", ""]
    coverage = [(row["area"], row["system"], row["status"], row["understanding"]) for row in evidence.get("play_coverage", [])]
    if coverage:
        parts += ["<h3>实玩覆盖</h3>", table(["方面", "系统", "状态", "理解"], [tuple(map(e, row)) for row in coverage])]
        md += ["### 实玩覆盖", "", *md_table(["方面", "系统", "状态", "理解"], coverage)]
    estimates = [(row["role"], row["active_hours"], row["collaboration_days"], "；".join(row["assumptions"])) for row in evidence.get("estimates", [])]
    if estimates:
        parts += ["<h3>成本假设</h3>", table(["工种", "主动小时", "协作工作日", "前提"], [tuple(map(e, row)) for row in estimates])]
        md += ["### 成本假设", "", *md_table(["工种", "主动小时", "协作工作日", "前提"], estimates)]
    return Section("judgments", "分析判断", ui.card("".join(parts)), md)


def not_covered(analysis, evidence):
    rows = list((analysis or {}).get("coverage") or [])
    for key, title in LATER.items():
        if ((analysis or {}).get("sections") or {}).get(key, {}).get("status", "not_run") == "not_run" and analysis:
            rows.append(dict(item=title, reason="属于后续分析阶段，本次没有运行", need=""))
    if evidence and not analysis:
        rows += [dict(item=gap, reason="", need="") for gap in evidence.get("play_coverage_gaps", [])]
    if not rows:
        return None
    lines = [row["item"] + (f"：{row['reason'].rstrip('。')}" if row["reason"] else "") + (f"。补充：{row['need']}" if row["need"] else "")
             for row in rows]
    return Section("not-covered", "本次没有覆盖", ui.card(ui.items(lines)), [*(f"- {line}" for line in lines), ""], cls="weak")


SECTIONS = [overview, platform, stack, game, scale, judgments, not_covered]


def sections(analysis=None, evidence=None):
    return [section for section in (render(analysis, evidence) for render in SECTIONS) if section]


def heading(analysis, evidence):
    if analysis:
        rows = analysis["platform"]
        platform = (rows.get("buildPlatform") or {}).get("value")
        kind = PLATFORMS.get(platform, platform) or ("Android 游戏" if analysis["source"]["kind"] in ("apk", "xapk") else "游戏")
        # A mini game package carries no name of its own; the report is then named by what it is.
        title = next((rows[name]["value"] for name in ("label", "packageName") if known(rows.get(name))), None) or f"{kind}技术栈与量级分析"
        status = STATUS.get(analysis["status"], analysis["status"])
        return title, f"技术栈和量级报告 · {status}"
    return (evidence or {}).get("game", "分析证据报告"), "分析证据报告"


def cover(analysis, evidence):
    name, subtitle = heading(analysis, evidence)
    if not analysis:
        return ui.cover(name, subtitle, [], eyebrow="GREA 分析证据报告")
    engine = analysis["engine"]
    platform = (analysis["platform"].get("buildPlatform") or {}).get("value")
    lead = " · ".join(filter(None, [analysis["source"]["name"], f"{engine['name']} {engine.get('version') or ''}".strip(),
                                     PLATFORMS.get(platform, platform) or ("Android" if analysis["source"]["kind"] in ("apk", "xapk") else None),
                                     STATUS.get(analysis["status"], analysis["status"])]))
    remote = ((analysis.get("sizes") or {}).get("remote") or {}).get("sources") or []
    inputs = "；".join([f"原包 {analysis['source']['name']}（{SOURCES.get(analysis['source']['kind'], analysis['source']['kind'])}）"]
                      + [f"{REMOTE.get(row['kind'], row['kind'])} {row['path'].rstrip('/').rsplit('/', 1)[-1]}" for row in remote])
    meta = [("分析日期", analysis["generatedUtc"][:10]), ("GREA", analysis["greaVersion"]), ("输入", inputs)]
    icon = next((row for row in analysis.get("media", []) if row["kind"] == "icon"), None)
    return ui.cover(name, lead, meta, icon=icon)


def page(analysis=None, evidence=None, title=None):
    name, _ = heading(analysis, evidence)
    rendered = sections(analysis, evidence)
    body = [cover(analysis, evidence)]
    for section in rendered:
        body.append(f'<section id="{e(section.id)}" class="{e(section.cls)}"><h2>{e(section.title)}</h2>{section.html}</section>')
    if analysis:
        body.append(f'<div class="footer">GREA {e(analysis["greaVersion"])} · 生成于 {e(analysis["generatedUtc"])} · 来源 '
                    f'{e(analysis["source"]["name"])} · SHA-256 {e(analysis["source"]["sha256"])}</div>')
    return ui.page(f"{title or name} · GREA 分析报告", [(section.id, section.title) for section in rendered], "".join(body))


def markdown(analysis=None, evidence=None):
    name, subtitle = heading(analysis, evidence)
    lines = [f"# {name}", "", subtitle, ""]
    for section in sections(analysis, evidence):
        lines += [f"## {section.title}", "", *section.markdown]
    if analysis:
        lines += ["## 运行信息", "", f"GREA {analysis['greaVersion']} · 生成于 {analysis['generatedUtc']} · 来源 "
                  f"{analysis['source']['name']} SHA-256 {analysis['source']['sha256']}", ""]
    return "\n".join(lines).rstrip() + "\n"
