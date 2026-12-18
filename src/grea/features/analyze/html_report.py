"""Render the analysis and the analyst evidence as one self-contained HTML page and a Markdown twin.

The page uses no network resource: styles and charts are inline and pictures are data URIs. Every conclusion links to
its evidence in the appendix. Sections of later analysis phases appear as "not run" until their results exist.
"""

import html
import json

BASIS = {"fact": "事实", "inference": "推断", "unknown": "未知", "exact": "精确", "estimate": "估计"}
CONFIDENCE = {"high": "高", "medium": "中", "low": "低"}
CATEGORY = {"engine": "引擎", "language": "编程语言", "scripting-backend": "脚本后端", "ui": "UI 框架", "network": "网络通信",
            "resource-loading": "资源加载", "packing": "打包与压缩", "hot-update": "热更新", "render-pipeline": "渲染管线",
            "animation": "动画", "audio": "声音中间件", "sdk.ads": "广告 SDK", "sdk.analytics": "统计 SDK",
            "sdk.payment": "支付 SDK", "sdk.login": "登录 SDK", "sdk.push": "推送 SDK", "sdk.crash": "崩溃收集",
            "sdk.other": "其他 SDK", "protection.encryption": "加密痕迹", "protection.obfuscation": "混淆痕迹",
            "protection.tamper": "防篡改与加固"}
PLATFORM = {"packageName": "包名", "label": "应用名", "versionName": "版本名", "versionCode": "版本号", "minSdk": "最低系统（API）",
            "targetSdk": "目标系统（API）", "abis": "CPU 架构", "permissions": "权限", "signatures": "签名指纹",
            "languages": "语言", "orientation": "屏幕方向", "minigame": "小游戏配置", "buildPlatform": "构建平台",
            "designResolution": "设计分辨率", "resourceVersion": "资源版本"}
SECTIONS = {"captures": "界面截图与录屏对照", "gameplay": "玩法、美术、商业化与竞品"}
STATUS = {"ok": "完成", "partial": "部分完成", "not_checked": "没有可分析的内容", "blocked": "需要处理", "not_run": "未运行"}
STYLE = """
:root{--ink:#1d2330;--muted:#5b6475;--line:#dde2ea;--soft:#f5f7fa;--fact:#1f7a4d;--guess:#9a6700;--unknown:#a33;--accent:#2f5bd3}
*{box-sizing:border-box}body{margin:0;font:14px/1.55 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:var(--ink);background:#fff}
main{max-width:1120px;margin:0 auto;padding:28px 24px 64px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:36px 0 10px;
padding-bottom:6px;border-bottom:2px solid var(--line)}h3{font-size:15px;margin:20px 0 6px}.muted{color:var(--muted)}
table{width:100%;border-collapse:collapse;margin:8px 0}th,td{text-align:left;vertical-align:top;padding:6px 8px;border-bottom:1px solid var(--line)}
th{background:var(--soft);font-weight:600;white-space:nowrap}td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.tag{display:inline-block;padding:0 6px;border-radius:9px;font-size:12px;border:1px solid currentColor;white-space:nowrap}
.fact,.exact{color:var(--fact)}.inference,.estimate{color:var(--guess)}.unknown{color:var(--unknown)}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px}.card{background:var(--soft);border-radius:8px;padding:10px 12px}
.card b{display:block;font-size:18px}.head{display:flex;gap:16px;align-items:center}.head img{width:64px;height:64px;border-radius:14px}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}code{font:12px ui-monospace,Menlo,monospace;word-break:break-all}
details{margin:4px 0}summary{cursor:pointer;color:var(--muted)}.note{background:#fff8e6;border-left:3px solid #e0a800;padding:8px 12px;margin:10px 0}
"""


def e(value):
    return html.escape("" if value is None else str(value))


def tag(basis):
    return f'<span class="tag {e(basis)}">{e(BASIS.get(basis, basis))}</span>'


def size(value):
    if value is None:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024


def number(value):
    return "未知" if value is None else f"{value:,}"


def links(ids):
    return " ".join(f'<a href="#{e(i)}">{e(i)}</a>' for i in ids) or '<span class="muted">—</span>'


def show(value):
    if value is None:
        return '<span class="muted">—</span>'
    if isinstance(value, list):
        if value and isinstance(value[0], dict):
            return "<br>".join(e(", ".join(f"{k}: {v}" for k, v in row.items())) for row in value)
        if len(value) > 12:
            return e(", ".join(map(str, value[:12]))) + f'<details><summary>全部 {len(value)} 项</summary>{e(", ".join(map(str, value)))}</details>'
        return e(", ".join(map(str, value))) or '<span class="muted">（空）</span>'
    if isinstance(value, dict):
        return "<br>".join(f"{e(k)}：{show(v)}" for k, v in value.items())
    return e(value)


def reason(row):
    item = row.get("reason")
    return f'<code>{e(item["code"])}</code> {e(item["message"])}' if item else ""


def chart(volumes):
    rows = [row for row in volumes if row["bytes"]]
    if not rows:
        return ""
    rows.sort(key=lambda row: -row["bytes"])
    top, width = rows[0]["bytes"], 560
    bars = []
    for index, row in enumerate(rows[:14]):
        y, w = index * 24, max(2, int(width * row["bytes"] / top))
        bars.append(f'<text x="0" y="{y + 15}" font-size="12">{e(row["label"])}</text>'
                    f'<rect x="110" y="{y + 4}" width="{w}" height="14" rx="3" fill="#2f5bd3" opacity=".75"/>'
                    f'<text x="{116 + w}" y="{y + 15}" font-size="12" fill="#5b6475">{e(size(row["bytes"]))}，{row["files"]:,} 个文件</text>')
    return (f'<svg role="img" aria-label="各类体积" width="100%" viewBox="0 0 860 {len(bars) * 24 + 4}" '
            f'xmlns="http://www.w3.org/2000/svg">{"".join(bars)}</svg>')


def analysis_html(document):
    engine, platform = document["engine"], document["platform"]
    icon = next((row for row in document.get("media", []) if row["kind"] == "icon"), None)
    title = (platform.get("label") or {}).get("value") or (platform.get("packageName") or {}).get("value") or document["source"]["name"]
    unknown = sum(1 for row in document["scale"] if row["basis"] == "unknown")
    parts = [f'<div class="head">{f'<img alt="icon" src="data:{e(icon["mime"])};base64,{e(icon["data"])}">' if icon else ""}'
             f'<div><h1>{e(title)}</h1><div class="muted">技术栈和量级报告 · {e(STATUS.get(document["status"], document["status"]))}'
             f' · 来源 <code>{e(document["source"]["name"])}</code></div></div></div>',
             '<h2 id="overview">概览</h2><div class="cards">',
             f'<div class="card">引擎<b>{e(engine["name"])} {e(engine.get("version") or "")}</b>{tag(engine["basis"])}</div>',
             f'<div class="card">覆盖<b>{"完整统计" if engine.get("coverage") == "full" else "只做识别" if engine.get("coverage") == "identify" else "—"}</b></div>',
             f'<div class="card">包体<b>{size(document["source"]["bytes"])}</b>{document["source"]["files"]:,} 个文件</div>',
             f'<div class="card">技术栈<b>{len(document["stack"])} 项</b></div>',
             f'<div class="card">未知量级<b>{unknown} 项</b>原因见量级表</div></div>']
    parts += ['<h2 id="platform">平台信息</h2><table><tr><th>项目</th><th>值</th><th>依据</th><th>证据</th></tr>']
    for field in PLATFORM:
        if field in platform:
            row = platform[field]
            parts.append(f'<tr><td>{e(PLATFORM[field])}</td><td>{show(row.get("value")) if row["basis"] != "unknown" else reason(row)}'
                         f'{"<div class=muted>" + reason(row) + "</div>" if row["basis"] != "unknown" and row.get("reason") else ""}</td>'
                         f'<td>{tag(row["basis"])} {CONFIDENCE[row["confidence"]]}</td><td>{links(row["evidence"])}</td></tr>')
    parts.append("</table>")
    parts += ['<h2 id="stack">技术栈</h2><table><tr><th>类别</th><th>结论</th><th>依据</th><th>说明</th><th>证据</th></tr>',
              f'<tr><td>引擎</td><td>{e(engine["name"])} {e(engine.get("version") or "")}</td><td>{tag(engine["basis"])} '
              f'{CONFIDENCE[engine["confidence"]]}</td><td>{reason(engine)}</td><td>{links(engine["evidence"])}</td></tr>']
    order = list(CATEGORY)
    for row in sorted(document["stack"], key=lambda row: (order.index(row["category"]) if row["category"] in order else 99, row["name"])):
        note = " ".join(filter(None, [show(row.get("value")) if row.get("value") is not None else "", reason(row)]))
        parts.append(f'<tr><td>{e(CATEGORY.get(row["category"], row["category"]))}</td><td>{e(row["name"])}</td>'
                     f'<td>{tag(row["basis"])} {CONFIDENCE[row["confidence"]]}</td><td>{note}</td><td>{links(row["evidence"])}</td></tr>')
    parts.append("</table>")
    found = {row["category"] for row in document["stack"]}
    missing = [CATEGORY[name] for name in CATEGORY if name not in found and name != "engine"]
    if missing:
        parts.append(f'<p class="muted">没有找到特征的类别（不等于没有使用）：{e("、".join(missing))}</p>')
    parts += ['<h2 id="scale">量级</h2><table><tr><th>项目</th><th>数量</th><th>体积</th><th>依据</th><th>方法或原因</th><th>证据</th></tr>']
    for row in document["scale"]:
        detail = reason(row) if row["basis"] == "unknown" else e(row["method"])
        if row.get("breakdown"):
            detail += f'<details><summary>明细</summary>{show(row["breakdown"])}</details>'
        files = f'<div class="muted">{row["files"]:,} 个文件</div>' if row.get("files") is not None else ""
        parts.append(f'<tr><td>{e(row["label"])}</td><td class="num">{number(row["count"])}</td><td class="num">{size(row["bytes"])}{files}</td>'
                     f'<td>{tag(row["basis"])} {CONFIDENCE[row["confidence"]]}</td><td>{detail}</td><td>{links(row["evidence"])}</td></tr>')
    parts.append("</table>")
    parts += ['<h2 id="volumes">包内各类文件体积</h2>', chart(document["volumes"]),
              '<table><tr><th>类别</th><th>文件</th><th>体积</th><th>示例</th></tr>']
    for row in document["volumes"]:
        parts.append(f'<tr><td>{e(row["label"])}</td><td class="num">{row["files"]:,}</td><td class="num">{size(row["bytes"])}</td>'
                     f'<td><code>{e(", ".join(row.get("examples", [])[:3]))}</code></td></tr>')
    parts.append("</table>")
    parts += ['<h2 id="follow">后续工作</h2>']
    if document["followUps"]:
        parts.append("<ul>")
        for row in document["followUps"]:
            command = f' <code>{e(" ".join(row["command"]))}</code>' if row.get("command") else ""
            count = f"（{row['count']}）" if "count" in row else ""
            details = f'<details><summary>明细</summary>{show(row["details"])}</details>' if row.get("details") else ""
            parts.append(f'<li><code>{e(row["code"])}</code>{count} {e(row["message"])}{command}{details}</li>')
        parts.append("</ul>")
    else:
        parts.append('<p class="muted">没有。</p>')
    parts += ['<h3>没有验证</h3><ul>'] + [f"<li>{e(text)}</li>" for text in document["limitations"]] + ["</ul>"]
    return "".join(parts)


def sections_html(document):
    parts = []
    for key, title in SECTIONS.items():
        row = document.get("sections", {}).get(key, {"status": "not_run"}) if document else {"status": "not_run"}
        parts.append(f'<h2 id="{key}">{e(title)}</h2><p class="muted">{e(STATUS.get(row["status"], row["status"]))}。</p>')
    return "".join(parts)


def judgments_html(value):
    parts = ['<h2 id="evidence-judgments">分析判断</h2>', '<p class="note">分析者申报的判断与实玩覆盖；工具只核对来源校验值，不认证结论。</p>',
             '<table><tr><th>类型</th><th>主题</th><th>内容</th><th>来源</th></tr>']
    types = {"fact": "事实", "inference": "推断", "hypothesis": "假设", "experience": "经验", "unknown": "未知"}
    for row in value.get("judgments", []):
        parts.append(f'<tr><td>{e(types.get(row["type"], row["type"]))}</td><td>{e(row["topic"])}</td><td>{e(row["text"])}</td>'
                     f'<td><code>{e(", ".join(row["source_ids"]))}</code></td></tr>')
    if not value.get("judgments"):
        parts.append('<tr><td colspan="4" class="muted">尚无分析者判断。</td></tr>')
    parts.append("</table><h3>实玩覆盖</h3><table><tr><th>方面</th><th>系统</th><th>状态</th><th>理解</th><th>下一步</th></tr>")
    for row in value.get("play_coverage", []):
        parts.append(f'<tr><td>{e(row["area"])}</td><td>{e(row["system"])}</td><td>{e(row["status"])}</td>'
                     f'<td>{e(row["understanding"])}</td><td>{e(row["next_step"])}</td></tr>')
    parts.append("</table><ul>" + "".join(f"<li>{e(gap)}</li>" for gap in value.get("play_coverage_gaps", [])) + "</ul>")
    if value.get("estimates"):
        parts.append("<h3>成本假设</h3><table><tr><th>工种</th><th>主动小时</th><th>协作工作日</th><th>置信度</th><th>前提</th></tr>")
        for row in value["estimates"]:
            parts.append(f'<tr><td>{e(row["role"])}</td><td>{e(row["active_hours"])}</td><td>{e(row["collaboration_days"])}</td>'
                         f'<td>{e(row["confidence"])}</td><td>{e("；".join(row["assumptions"]))}</td></tr>')
        parts.append("</table>")
    parts.append("<h3>来源</h3><table><tr><th>编号</th><th>文件</th><th>SHA-256</th></tr>")
    for row in value.get("sources", []):
        parts.append(f'<tr><td>{e(row["id"])}</td><td><code>{e(row["path"])}</code></td><td><code>{e(row["sha256"])}</code></td></tr>')
    parts.append("</table>")
    return "".join(parts)


def evidence_html(document):
    parts = ['<h2 id="evidence">证据附录</h2><p class="muted">位置写法：包内路径；<code>!</code> 后是嵌套容器里的文件，'
             '<code>#</code> 后是字段或对象。</p><table><tr><th>编号</th><th>位置</th><th>种类</th><th>说明</th></tr>']
    for row in document["evidence"]:
        parts.append(f'<tr id="{e(row["id"])}"><td>{e(row["id"])}</td><td><code>{e(row["location"])}</code></td>'
                     f'<td>{e(row["kind"])}</td><td>{e(row.get("detail", ""))}</td></tr>')
    return "".join(parts) + "</table>"


def page(analysis=None, evidence=None, title=None):
    body = []
    if analysis:
        body.append(analysis_html(analysis))
    if evidence:
        if not analysis:
            body.append(f'<h1>{e(evidence.get("game", "分析证据报告"))}</h1><p class="muted">分析证据报告</p>')
        body.append(judgments_html(evidence))
    if analysis:
        body.append(sections_html(analysis))
        body.append(evidence_html(analysis))
        body.append(f'<h2 id="run">运行信息</h2><p class="muted">GREA {e(analysis["greaVersion"])} · 生成于 {e(analysis["generatedUtc"])}'
                    f' · 来源 SHA-256 <code>{e(analysis["source"]["sha256"])}</code></p>')
    name = title or (analysis and analysis["source"]["name"]) or (evidence and evidence.get("game")) or "GREA 报告"
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(name)} · GREA 分析报告</title><style>{STYLE}</style></head><body><main>{"".join(body)}</main></body></html>\n')


def markdown(analysis=None, evidence=None):
    lines = []
    if analysis:
        engine = analysis["engine"]
        lines += [f"# {analysis['source']['name']}：技术栈和量级", "",
                  f"状态：{STATUS.get(analysis['status'], analysis['status'])}。引擎：{engine['name']} {engine.get('version') or ''}"
                  f"（{BASIS[engine['basis']]}）。", "", "## 平台信息", "", "| 项目 | 值 | 依据 |", "| --- | --- | --- |"]
        for field, label in PLATFORM.items():
            if field in analysis["platform"]:
                row = analysis["platform"][field]
                value = row["reason"]["message"] if row["basis"] == "unknown" else json.dumps(row.get("value"), ensure_ascii=False)[:200]
                lines.append(f"| {label} | {value} | {BASIS[row['basis']]} |")
        lines += ["", "## 技术栈", "", "| 类别 | 结论 | 依据 | 证据 |", "| --- | --- | --- | --- |"]
        for row in analysis["stack"]:
            lines.append(f"| {CATEGORY.get(row['category'], row['category'])} | {row['name']} | {BASIS[row['basis']]}/"
                         f"{CONFIDENCE[row['confidence']]} | {' '.join(row['evidence'])} |")
        lines += ["", "## 量级", "", "| 项目 | 数量 | 字节 | 依据 | 方法或原因 |", "| --- | --- | --- | --- | --- |"]
        for row in analysis["scale"]:
            detail = f"{row['reason']['code']} {row['reason']['message']}" if row["basis"] == "unknown" else row["method"]
            lines.append(f"| {row['label']} | {number(row['count'])} | {'' if row['bytes'] is None else row['bytes']} | "
                         f"{BASIS[row['basis']]} | {detail} |")
        lines += ["", "## 后续工作", ""] + ([f"- `{row['code']}` {row['message']}" for row in analysis["followUps"]] or ["- 没有"])
        lines += ["", "## 没有验证", ""] + [f"- {text}" for text in analysis["limitations"]]
        lines += ["", "## 后续各期", ""] + [f"- {title}：{STATUS[analysis.get('sections', {}).get(key, {}).get('status', 'not_run')]}"
                                          for key, title in SECTIONS.items()]
        lines += ["", "## 证据", ""] + [f"- {row['id']} `{row['location']}` {row['kind']} {row.get('detail', '')}".rstrip()
                                       for row in analysis["evidence"]]
    if evidence:
        lines += ["", "## 分析判断", ""] + [f"- [{row['type']}] {row['topic']}: {row['text']}" for row in evidence.get("judgments", [])]
    return "\n".join(lines).strip() + "\n"
