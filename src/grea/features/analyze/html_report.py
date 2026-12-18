"""Render the analysis and the analyst's evidence as one self-contained HTML page and a Markdown twin.

The report states conclusions only. How each one was derived (basis, confidence, evidence locations) stays in
analysis.json for tracing; unknown values are not shown as rows but summed up at the end under "not covered", with
what to give to cover them. The page uses no network resource: styles are inline and pictures are data URIs.

The report is a list of sections. Each section is one function ``(analysis, evidence) -> Section | None`` in
``SECTIONS``; a later analysis phase adds its own function there, and both the HTML and the Markdown follow.
"""

import html
from dataclasses import dataclass, field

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
LATER = {"captures": "界面截图与录屏对照", "gameplay": "玩法、美术、商业化与竞品"}
STATUS = {"ok": "完成", "partial": "部分完成", "not_checked": "没有可分析的内容", "blocked": "需要处理", "not_run": "未运行"}
STYLE = """
:root{--ink:#1d2330;--muted:#5b6475;--line:#dde2ea;--soft:#f5f7fa;--accent:#2f5bd3}
*{box-sizing:border-box}body{margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:var(--ink);background:#fff}
main{max-width:1080px;margin:0 auto;padding:28px 24px 64px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:34px 0 10px;
padding-bottom:6px;border-bottom:2px solid var(--line)}h3{font-size:15px;margin:18px 0 6px}.muted{color:var(--muted)}
table{width:100%;border-collapse:collapse;margin:8px 0}th,td{text-align:left;vertical-align:top;padding:6px 8px;border-bottom:1px solid var(--line)}
th{background:var(--soft);font-weight:600;white-space:nowrap}td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.head{display:flex;gap:16px;align-items:center}.head img{width:64px;height:64px;border-radius:14px}
.overview{background:var(--soft);border-radius:8px;padding:12px 16px;margin:14px 0}.overview p{margin:4px 0}
code{font:12px ui-monospace,Menlo,monospace;word-break:break-all}details{margin:4px 0}summary{cursor:pointer;color:var(--muted)}
ul{margin:6px 0;padding-left:22px}
"""


@dataclass
class Section:
    id: str
    title: str
    html: str
    markdown: list = field(default_factory=list)


def e(value):
    return html.escape("" if value is None else str(value))


def size(value):
    if value is None:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024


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


def table(head, rows, numeric=()):
    cells = "".join(f"<th>{e(name)}</th>" for name in head)
    body = "".join("<tr>" + "".join(f'<td class="num">{e(cell)}</td>' if index in numeric else f"<td>{cell}</td>"
                                    for index, cell in enumerate(row)) + "</tr>" for row in rows)
    return f"<table><tr>{cells}</tr>{body}</table>"


def md_table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head),
            *("| " + " | ".join(str(cell).replace("|", "/") for cell in row) + " |" for row in rows), ""]


# -- sections -------------------------------------------------------------------------------------------------------


def overview(analysis, evidence):
    if not analysis:
        return None
    lines = analysis.get("overview") or []
    body = "".join(f"<p>{e(line)}</p>" for line in lines)
    return Section("overview", "概览", f'<div class="overview">{body}</div>', [*lines, ""])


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
        if name == "orientation":
            value = "、".join({"portrait": "竖屏", "landscape": "横屏"}.get(item, item) for item in value)
        if name == "designResolution":
            value = str(value).replace("x", "×")
        shown.append((label, text_of(value)))
    if not shown:
        return None
    return Section("platform", "平台信息", table(["项目", "内容"], [(e(a), e(b)) for a, b in shown]),
                   md_table(["项目", "内容"], shown))


def stack(analysis, evidence):
    if not analysis:
        return None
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
    return Section("stack", "技术栈", table(["类别", "结论"], [(e(a), e(b)) for a, b in rows]), md_table(["类别", "结论"], rows))


def game(analysis, evidence):
    facts = analysis and analysis.get("game")
    if not facts:
        return None
    by_kind = facts.get("bytesByKind", {})
    parts = [f"<p>{facts['classes']:,} 个游戏类，代码 {size(facts['bytes'])}，{facts['statements']:,} 条语句（压缩代码共 "
             f"{facts['lines']:,} 行）。同一批文件里另有引擎与适配层 {size(by_kind.get('engine'))}、第三方库 "
             f"{size(by_kind.get('library'))}、SDK {size(by_kind.get('sdk'))}，不计入游戏代码。</p>"]
    md = [f"{facts['classes']:,} 个游戏类，代码 {size(facts['bytes'])}，{facts['statements']:,} 条语句（压缩代码共 {facts['lines']:,} 行）。", ""]
    systems = [(row["name"], row["classes"], "、".join(row["examples"][:8])) for row in facts["systems"]]
    parts += ["<h3>系统</h3>", table(["系统", "类", "例子"], [(e(a), f"{b:,}", e(c)) for a, b, c in systems], numeric=(1,))]
    md += ["### 系统", "", *md_table(["系统", "类", "例子"], systems)]
    if facts["unclassified"]:
        total = sum(row["classes"] for row in facts["unclassified"])
        groups = "、".join(f"{row['prefix']}（{row['classes']}）" for row in facts["unclassified"][:40])
        parts.append(f"<p>另有 {total:,} 个类的名字对不出系统（多为拼音缩写），按前缀原样列出：{e(groups)}"
                     + ("……" if len(facts["unclassified"]) > 40 else "") + "</p>")
        md += [f"另有 {total:,} 个类的名字对不出系统，按前缀原样列出：{groups}", ""]
    network = facts["network"]
    lines = []
    for row in network["transports"]:
        if row["code"] != "engine":
            detail = "，".join(filter(None, ["二进制帧" if row["binary"] else "", "自定义封包" if row["customPacking"] else ""]))
            lines.append(f"{row['kind']}：{row['module'].rsplit('/', 1)[-1]}" + (f"（{detail}）" if detail else ""))
    if network["serialization"]:
        lines.append("消息格式：" + "、".join(network["serialization"]))
    messages = network["messages"]
    if messages["count"]:
        lines.append(f"消息 {messages['count']:,} 个：发送 {messages['sent']:,} 个消息号，注册处理 {messages['registered']:,} 个"
                     + (f"，号段 {messages['range'][0]}–{messages['range'][1]}" if messages.get("range") else "")
                     + (f"；收发函数 {'、'.join(messages['functions'])}" if messages.get("functions") else ""))
    if lines:
        parts += ["<h3>网络与协议</h3><ul>", *(f"<li>{e(line)}</li>" for line in lines), "</ul>"]
        md += ["### 网络与协议", "", *(f"- {line}" for line in lines), ""]
    pf = facts["platform"]
    lines = [f"{kind}：{'、'.join(apis)}" for kind, apis in pf["apis"].items()]
    if pf["capabilities"]:
        lines.append("平台封装类提供：" + "、".join(pf["capabilities"]) + f"（{'、'.join(pf['wrappers'][:10])}）")
    if pf["sdkModules"]:
        lines.append("发行方 SDK 与桥接：" + "、".join(pf["sdkModules"]))
    libraries = facts["libraries"]["found"]
    if libraries:
        lines.append("第三方库：" + "、".join(row["name"] + (f"（游戏调用 {row['gameUses']} 处）" if row["gameUses"] else "")
                                         for row in libraries))
    if lines:
        parts += ["<h3>平台 SDK 与第三方库</h3><ul>", *(f"<li>{e(line)}</li>" for line in lines), "</ul>"]
        md += ["### 平台 SDK 与第三方库", "", *(f"- {line}" for line in lines), ""]
    return Section("game", "游戏代码", "".join(parts), md)


def scale(analysis, evidence):
    if not analysis:
        return None
    has_game = any(row["id"] == "code.game" for row in analysis["scale"])
    explained = ("config", "protocols")  # rows whose number needs its sentence
    rows = [(row["label"], f"{row['count']:,}", size(row["bytes"]), row["method"] if row["id"] in explained else "")
            for row in analysis["scale"]
            if row["basis"] != "unknown" and row["count"] and row["id"] != "systems" and not (has_game and row["id"] == "code.js")]
    parts, md = [], []
    if rows:
        parts.append(table(["项目", "数量", "体积", "说明"], [(e(a), b, c, e(d)) for a, b, c, d in rows], numeric=(1, 2)))
        md += md_table(["项目", "数量", "体积", "说明"], rows)
    sizes = analysis.get("sizes") or {}
    volume = [("包内", size(sizes.get("package")))]
    if sizes.get("firstPackage"):
        volume.append(("首包", size(sizes["firstPackage"])))
    remote = sizes.get("remote")
    if remote:
        volume.append(("远程（已取得）", f"{remote['files']:,} 个文件 {size(remote['bytes'])}；资源包声明的原生文件 {remote['declaredNativeFiles']:,} 个"))
    parts += ["<h3>体积</h3>", table(["部分", "体积"], [(e(a), e(b)) for a, b in volume])]
    md += ["### 体积", "", *md_table(["部分", "体积"], volume)]
    bundles = [row for row in analysis.get("bundles") or [] if row.get("counts")]
    if bundles:
        kinds = (("prefab", "Prefab"), ("image", "图片"), ("sprite", "SpriteFrame"), ("atlas", "图集"), ("spine", "Spine"),
                 ("audio", "音频"), ("font", "字体"), ("material", "材质"), ("shader", "Effect"), ("config", "配置"))
        used = [(key, label) for key, label in kinds if any(row["counts"].get(key) for row in bundles)]
        head = ["资源包", "位置", "资源", *[label for _, label in used]]
        where = {"package": "包内", "remote": "远程"}
        lines = [(row["name"], where.get(row["where"], row["where"]), f"{row.get('assets', 0):,}",
                  *[f"{row['counts'].get(key, 0):,}" for key, _ in used]) for row in bundles]
        parts += ["<h3>按资源包分布</h3>", table(head, [(e(a), e(b), *rest) for a, b, *rest in lines],
                                                 numeric=tuple(range(2, len(head))))]
        md += ["### 按资源包分布", "", *md_table(head, lines)]
    return Section("scale", "量级", "".join(parts), md)


def judgments(analysis, evidence):
    if not evidence:
        return None
    types = {"fact": "事实", "inference": "推断", "hypothesis": "假设", "experience": "经验", "unknown": "未知"}
    rows = [(types.get(row["type"], row["type"]), row["topic"], row["text"]) for row in evidence.get("judgments", [])]
    parts = [table(["类型", "主题", "内容"], [(e(a), e(b), e(c)) for a, b, c in rows])] if rows else ["<p class=muted>尚无分析判断。</p>"]
    md = md_table(["类型", "主题", "内容"], rows) if rows else ["尚无分析判断。", ""]
    coverage = [(row["area"], row["system"], row["status"], row["understanding"]) for row in evidence.get("play_coverage", [])]
    if coverage:
        parts += ["<h3>实玩覆盖</h3>", table(["方面", "系统", "状态", "理解"], [tuple(map(e, row)) for row in coverage])]
        md += ["### 实玩覆盖", "", *md_table(["方面", "系统", "状态", "理解"], coverage)]
    estimates = [(row["role"], row["active_hours"], row["collaboration_days"], "；".join(row["assumptions"])) for row in evidence.get("estimates", [])]
    if estimates:
        parts += ["<h3>成本假设</h3>", table(["工种", "主动小时", "协作工作日", "前提"], [tuple(map(e, row)) for row in estimates])]
        md += ["### 成本假设", "", *md_table(["工种", "主动小时", "协作工作日", "前提"], estimates)]
    return Section("judgments", "分析判断", "".join(parts), md)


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
    return Section("not-covered", "本次没有覆盖", "<ul>" + "".join(f"<li>{e(line)}</li>" for line in lines) + "</ul>",
                   [*(f"- {line}" for line in lines), ""])


def run_info(analysis, evidence):
    if not analysis:
        return None
    line = f"GREA {analysis['greaVersion']} · 生成于 {analysis['generatedUtc']} · 来源 {analysis['source']['name']} SHA-256 {analysis['source']['sha256']}"
    return Section("run", "运行信息", f'<p class="muted">{e(line)}</p>', [line, ""])


SECTIONS = [overview, platform, stack, game, scale, judgments, not_covered, run_info]


def sections(analysis=None, evidence=None):
    return [section for section in (render(analysis, evidence) for render in SECTIONS) if section]


def heading(analysis, evidence):
    if analysis:
        rows = analysis["platform"]
        title = next((rows[name]["value"] for name in ("label", "packageName") if known(rows.get(name))), None) or analysis["source"]["name"]
        status = STATUS.get(analysis["status"], analysis["status"])
        return title, f"技术栈和量级报告 · {status}"
    return (evidence or {}).get("game", "分析证据报告"), "分析证据报告"


def page(analysis=None, evidence=None, title=None):
    name, subtitle = heading(analysis, evidence)
    icon = next((row for row in (analysis or {}).get("media", []) if row["kind"] == "icon"), None)
    picture = f'<img alt="icon" src="data:{e(icon["mime"])};base64,{e(icon["data"])}">' if icon else ""
    body = [f'<div class="head">{picture}<div><h1>{e(name)}</h1><div class="muted">{e(subtitle)}</div></div></div>']
    for section in sections(analysis, evidence):
        body.append(f'<h2 id="{e(section.id)}">{e(section.title)}</h2>{section.html}')
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(title or name)} · GREA 分析报告</title><style>{STYLE}</style></head><body><main>{"".join(body)}</main></body></html>\n')


def markdown(analysis=None, evidence=None):
    name, subtitle = heading(analysis, evidence)
    lines = [f"# {name}", "", subtitle, ""]
    for section in sections(analysis, evidence):
        lines += [f"## {section.title}", "", *section.markdown]
    return "\n".join(lines).rstrip() + "\n"
