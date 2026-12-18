"""The game part of the report: how it plays, its content, progression, monetization, art, competitors and verdict.

Every section opens with the analyst's conclusion and shows pictures and diagrams for it. Counted facts that help a
reader of the game (price tiers, amounts) are marked "程序统计"; names of classes, tables, fields and interfaces and the
full lists go to the technical appendix (``appendix``). What was not covered goes to the closing list.

``sections(view)`` and ``appendix(view)`` take a ``View``: the package analysis, the evidence, the judgments, the
animated previews and the pictures.
"""

from dataclasses import dataclass
from pathlib import Path

from . import loops
from . import report_components as ui
from .gameplay import load_terms

GROUPS = {"monetization": "商业化", "currency": "货币与资源", "progression": "养成", "content": "玩法与内容",
          "social": "社交", "retention": "留存与活动", "meta": "引导与剧情"}
PARTS = {"ui": "界面", "scene": "场景与背景", "icon": "图标", "character": "角色与立绘", "effect": "特效", "other": "其他"}
TOPICS = {**GROUPS, "art": "美术", "system": "系统", "other": "其他"}
APIS = {"支付": "支付接口", "广告": "广告接口", "分享": "分享接口", "登录": "登录接口"}
SYSTEM_TITLE = "包里与各系统相关的文字、类和配置（点开看例子）"
CONTENT = {"stage": "关卡", "dungeon": "副本", "versus": "竞技", "social": "社交", "event": "活动", "other": "其他"}
PRODUCT_ROWS = 3000  # rows of the product table in the page; every product stays in gameplay-evidence.json
MARKET = (("downloads", "下载量"), ("revenue", "收入"), ("rank", "榜单"), ("rating", "评分"))


def e(value):
    return ui.e(value)


def _section():
    from .html_report import Section

    return Section


@dataclass
class View:
    analysis: dict = None
    evidence: dict = None
    judgments: dict = None
    animations: dict = None
    pictures: object = None

    def judged(self, name):
        return (self.judgments or {}).get(name) or {}

    def shots(self, section):
        return self.pictures.of(section) if self.pictures else []


def shown(view, section, title="相关画面", min_width=150):
    """The pictures of a section as a card, or nothing."""
    rows = view.shots(section)
    return ui.card(ui.thumbnails(rows, ratio=f"{min(row['ratio'] for row in rows):.3f}", min_width=min_width), title, "image") if rows else ""


def md_points(rows):
    return [*(f"- **{row['name']}**" + (f"（{row['amount']}）" if row.get("amount") else "") + f"：{row['detail']}" for row in rows), ""] if rows else []


def volume_rows(evidence):
    """Amounts of chapters, stages and floors; pages of one table with the same shape (several towers) share a row."""
    rows = sorted((row for row in evidence["content"]["counts"] if row.get("unit")), key=lambda row: (row["unit"] != "章", -row["count"]))
    alike = {}
    for row in rows:
        alike.setdefault((row["label"], row["unit"], row.get("table"), row["count"], row["highest"]), []).append(row)
    return [(rows[0], len(rows)) for rows in alike.values()]


def amount_text(row, times):
    return (f"{times} × " if times > 1 else "") + f"{row['count']:,} {row['unit']}" + (f"，{row['entries']:,} 条" if row.get("entries") else "")


def terms(evidence, *groups):
    return [row for row in evidence["terms"] if row["group"] in groups] if evidence else []


def term_bars(rows, title):
    """System terms as bars; a bar opens to the texts, classes, configs and Prefabs that name the system."""
    entries = []
    for row in rows:
        parts = []
        for key, label in (("texts", "界面文字"), ("classes", "类"), ("configs", "配置表"), ("assets", "Prefab")):
            if row.get(key):
                parts.append(f'<div class="faint" style="font-size:12px;margin:6px 0 4px">{label}</div>'
                             + ui.tags(row[key][:10], plain=key != "texts"))
        entries.append((row["name"], row["hits"], "".join(parts)))
    return ui.bar_list(title, "处", entries)


def term_lines(rows):
    return [f"- {row['name']}：{row['hits']} 处" + (f"（{'、'.join(row.get('texts', [])[:4])}）" if row.get("texts") else "")
            for row in rows]


def tables_of(evidence, *topics):
    return [row for row in (evidence or {}).get("configs", {}).get("tables", []) if row["topic"] in topics]


def whole(text):
    """A short label that stays on one line in a narrow column."""
    return f'<span style="white-space:nowrap">{e(text)}</span>'


def table_list(rows, table_id, title="配置表"):
    """Config tables with their fields; fields from the code are marked as read by the code."""
    if not rows:
        return ""
    lines = []
    for row in rows:
        fields = "、".join(row.get("fields", [])[:14])
        if fields and row.get("fieldsFrom") == "code":
            fields = "代码读取：" + fields
        lines.append((e(row["name"]), whole(TOPICS.get(row["topic"], row["topic"])), f"{row['rows']:,}" if row.get("rows") else "",
                      e(fields)))
    if not any(row.get("rows") for row in rows):  # encoded tables only: no row counts to show
        return (f"<h3>{e(title)}</h3>" + ui.data_table(["表", "主题", "字段"], [(a, b, d) for a, b, _, d in lines],
                                                       search="搜索表名或字段", fold=12, table_id=table_id))
    return (f"<h3>{e(title)}</h3>" + ui.data_table(["表", "主题", "行数", "字段"], lines, numeric=(2,), search="搜索表名或字段",
                                                   fold=12, table_id=table_id))


def price_tiers(products):
    """[(label, products)] for the price chart. Tiers with very few products share one last row, so the rows add up to
    the total and the highest price stays visible."""
    least = max(1, products.get("total", 0) // 500)
    shown = [(f"¥{row['price']:,g}", row["products"]) for row in products["tiers"] if row["products"] >= least]
    rest = [row for row in products["tiers"] if row["products"] < least]
    if rest:
        shown.append((f"其他 {len(rest)} 档（最高 ¥{max(row['price'] for row in rest):,g}）", sum(row["products"] for row in rest)))
    return shown


def system_names(evidence, *groups):
    """Which systems the game has, by name; how often the package mentions them is in the appendix."""
    entries = [(GROUPS[key], [row["name"] for row in terms(evidence, key)]) for key in groups]
    entries = [(label, names) for label, names in entries if names]
    html = "".join(f'<div class="row"><span class="k">{e(label)}</span><span>{ui.tags(names, plain=True)}</span></div>' for label, names in entries)
    return (f'<div class="group">{html}</div>' if html else ""), [*(f"- {label}：{'、'.join(names)}" for label, names in entries), ""] if entries else []


# -- sections -------------------------------------------------------------------------------------------------------


def gameplay(view):
    genre, loop, diagram = view.judged("genre"), view.judged("coreLoop"), view.judged("playLoop")
    cards, md = [], []
    if genre:
        labels = [*genre.get("secondary", []), *genre.get("tags", [])]
        body = f'<p class="lead"><b>{e(genre["primary"])}</b></p><p>{e(genre["summary"])}</p>' + (ui.tags(labels, plain=True) if labels else "")
        cards.append(ui.card(body, "这是什么游戏", "target"))
        md += [f"**类型**：{genre['primary']}" + (f"（{'、'.join(labels)}）" if labels else ""), "", genre["summary"], ""]
        md += [f"**适合谁玩**：{genre['audience']}", ""] if genre.get("audience") else []
    if loop:
        body = f"<p>{e(loop['summary'])}</p>"
        md += ["**核心循环**：" + " → ".join(row["name"] for row in loop["steps"]), "", loop["summary"], ""]
        if not diagram:
            body += ui.flow([(row["name"], row["detail"]) for row in loop["steps"]])
        if loop.get("session"):
            body += f"<h3>上线一次做什么</h3><p>{e(loop['session'])}</p>"
            md += [f"**上线一次做什么**：{loop['session']}", ""]
        if genre.get("audience"):
            body += f"<h3>适合谁玩</h3><p>{e(genre['audience'])}</p>"
        cards.append(ui.card(body, "怎么玩", "loop"))
    blocks = [ui.grid(*cards, even=True) if cards and diagram else ui.stack(*cards)] if cards else []
    if diagram:
        html, lines = loops.play(diagram)
        blocks.insert(1 if cards else 0, ui.card((f'<p class="intro">{e(diagram["summary"])}</p>' if diagram.get("summary") else "") + html))
        md += lines
    if not blocks:
        return None
    return _section()("gameplay", "核心玩法与循环", ui.stack(*blocks, shown(view, "gameplay")), md, icon="target", lede=genre.get("primary", ""))


def content(view):
    judged, evidence = view.judged("content"), view.evidence
    blocks, md = [], []
    if judged:
        blocks.append(ui.card(f'<p class="lead" style="margin:0">{e(judged["summary"])}</p>'))
        md += [judged["summary"], ""]
        kinds = {}
        for row in judged.get("systems", []):
            kinds.setdefault(row["kind"], []).append(row)
        cards = []
        for kind in (key for key in CONTENT if key in kinds):
            cards.append(ui.card(ui.points(kinds[kind], min_width=200), CONTENT[kind],
                                 "layers" if kind in ("stage", "dungeon") else "people" if kind == "social" else "star"))
            md += [f"### {CONTENT[kind]}", "", *md_points(kinds[kind])]
        if cards:
            blocks.append(ui.grid(*cards, even=True))
    elif evidence:
        rows = [(row["label"], amount_text(row, times)) for row, times in volume_rows(evidence)]
        if rows:
            blocks.append(ui.counted_card(ui.data_table(["内容", "数量"], [tuple(map(e, row)) for row in rows], table_id="amount-table", sortable=False), "内容量", "grid"))
            md += ["### 内容量", "", *(f"- {label}：{amount}" for label, amount in rows), ""]
    if evidence:
        names, lines = system_names(evidence, "content", "social", "retention")
        if names:
            blocks.append(ui.counted_card(names, "有哪些系统", "grid"))
            md += ["### 有哪些系统", "", *lines]
    blocks.append(shown(view, "content"))
    if not any(blocks):
        return None
    return _section()("content", "内容与系统", ui.stack(*blocks), md, icon="layers", lede="关卡、副本、竞技、社交与活动")


def progression(view):
    judged, diagram, evidence = view.judged("progression"), view.judged("resourceLoop"), view.evidence
    blocks, md = [], []
    if judged:
        blocks.append(ui.card(f'<p class="lead" style="margin:0">{e(judged["summary"])}</p>'))
        md += [judged["summary"], ""]
    if diagram:
        html, lines = loops.resources(diagram)
        blocks.append(ui.card((f'<p class="intro">{e(diagram["summary"])}</p>' if diagram.get("summary") else "") + html))
        md += lines
    for key, title, name in (("lines", "养成线", "trend"), ("currencies", "货币与资源", "coin")):
        if judged.get(key):
            blocks.append(ui.card(ui.points(judged[key]), title, name))
            md += [f"### {title}", "", *md_points(judged[key])]
    if evidence and not judged:
        names, lines = system_names(evidence, "progression", "currency")
        if names:
            blocks.append(ui.counted_card(names, "养成与货币", "trend"))
            md += lines
    blocks.append(shown(view, "progression"))
    if not any(blocks):
        return None
    return _section()("progression", "养成与数值", ui.stack(*blocks), md, icon="trend", lede="养成线、资源来源与去处")


def monetization(view):
    judged, evidence = view.judged("monetization"), view.evidence
    blocks, md = [], []
    prices = ""
    if evidence and evidence["products"].get("tiers"):
        tiers = price_tiers(evidence["products"])
        total = sum(count for _, count in tiers)
        prices = ui.counted_card(ui.bar_list(f"{total:,} 个商品的价格", "个商品", [(label, count, "") for label, count in tiers]), "价格分布", "chart")
        md += [f"商品价格（共 {total:,} 个）：" + "、".join(f"{label} {count:,} 个" for label, count in tiers), ""]
    elif evidence and evidence["products"]["pricePoints"]:
        points = sorted(evidence["products"]["pricePoints"], key=lambda row: row["price"])
        prices = ui.counted_card(ui.bar_list("界面文字里的价格", "次", [(f"¥{row['price']:g}", row["mentions"], ui.tags(row.get("examples", []), plain=True))
                                                                  for row in points]), "价格", "chart")
        md += ["界面文字里的价格：" + "、".join(f"¥{row['price']:g}" for row in points), ""]
    if judged:
        text = ui.card(f'<p class="lead"><b>{e(judged["model"])}</b></p><p>{e(judged["summary"])}</p>', "靠什么赚钱", "coin")
        md = [f"**模式**：{judged['model']}", "", judged["summary"], "", *md]
        systems = ""
        if judged.get("systems"):
            rows = [(f"<b>{e(row['name'])}</b>", whole(row.get("kind", "")), e(row["detail"])) for row in judged["systems"]]
            systems = ui.card(ui.data_table(["付费点", "类型", "卖什么、多少钱"], rows, table_id="paying-table", sortable=False), "付费点", "package")
            md += ["### 付费点", "", *(f"- **{row['name']}**" + (f"（{row['kind']}）" if row.get("kind") else "") + f"：{row['detail']}" for row in judged["systems"]), ""]
        blocks += [text, ui.grid(systems, prices, widths=(3, 2)) if systems and prices else systems or prices]
    elif evidence:
        names, lines = system_names(evidence, "monetization")
        blocks.append(ui.grid(ui.counted_card(names, "有哪些付费系统", "coin") if names else "", prices, widths=(3, 2)))
        md += lines
        if not names and not prices:
            blocks = []
    blocks.append(shown(view, "monetization"))
    if not any(blocks):
        return None
    return _section()("monetization", "商业化", ui.stack(*blocks), md, icon="coin", lede=judged.get("model") or "付费点与价格")


def sheet_files(row):
    return f"assets/gameplay/{row['sheet']}" if row.get("sheet") else None


def art(view):
    judged, evidence, animations = view.judged("art"), view.evidence, view.animations
    blocks, md = [], []
    if judged:
        body = f"<p>{e(judged['summary'])}</p>" + (ui.swatches([(hex, hex) for hex in judged["palette"]]) if judged.get("palette") else "")
        blocks.append(ui.card(body, "整体风格", "palette"))
        md += [judged["summary"], ""]
    blocks.append(shown(view, "art", "主要界面"))
    if animations and animations["items"]:
        body, lines = animation_examples(animations)
        blocks.append(ui.card(body, "动画示例", "spine"))
        md += lines
    if judged.get("parts"):
        parts = []
        for row in judged["parts"]:
            parts.append(ui.card(f"<p>{e(row['style'])}</p>" + ui.prompt(row["prompt"], negative=row.get("negative")),
                                 PARTS.get(row["part"], row["part"]), "palette"))
            md += [f"### {PARTS.get(row['part'], row['part'])}", "", row["style"], "", "出图提示词：" + row["prompt"],
                   *(["", "反向提示词：" + row["negative"]] if row.get("negative") else []), ""]
        blocks.append("<h3>各部分的风格与出图提示词</h3>" + ui.grid(*parts, even=True))
    if evidence:
        sheets = []
        for row in ([evidence["art"]["screens"]] if evidence["art"].get("screens") else []) + evidence["art"]["parts"]:
            palette = ui.swatches([(item["hex"], f"{item['share']:.0%}") for item in row["palette"]], wide=True) if row.get("palette") else ""
            src = sheet_files(row)
            picture = (f'<a href="{e(src)}" data-zoom data-caption="{e(row["label"])}"><img alt="{e(row["label"])}" src="{e(src)}" loading="lazy" '
                       'style="display:block;width:100%;border-radius:8px;margin-top:10px;background:var(--raised)"></a>') if src else ""
            if palette or picture:
                sheets.append(ui.card(palette + picture, row["label"], "image"))
                md.append(f"- {row['label']}主色：" + "、".join(item["hex"] for item in row.get("palette", [])[:5]))
        if sheets:
            blocks.append("<h3>素材样张与主色</h3>" + ui.grid(*sheets, cols=3).replace('class="grid"', 'class="grid sheets"', 1))
            md.append("")
    if not any(blocks):
        return None
    return _section()("art", "美术与界面", ui.stack(*blocks), md, icon="palette", lede="风格、主要界面、动画与出图提示词",
                      files={**pictures(evidence), **animation_files(animations)})


def animation_examples(animations):
    """(html, Markdown lines) of the animated previews, characters and effects apart."""
    totals, body, md = animations["totals"], "", ["### 动画示例", ""]
    for part, title in (("character", "角色"), ("effect", "特效")):
        rows = [row for row in animations["items"] if row["part"] == part]
        if not rows:
            continue
        total = totals.get(part, 0) + (totals.get("particles", 0) if part == "effect" else 0)
        note = (f"全部 {total:,} 个，" if total else "") + f"示例 {len(rows)} 个"
        body += f'<h3>{e(title)} <span class="faint" style="font-weight:400;font-size:12px">{e(note)}</span></h3>' + ui.animations([
            dict(gif=f"assets/{row['gif']}", still=f"assets/{row['still']}", caption=f"{title} {index}", note=f"{row['seconds']:g} 秒") for index, row in enumerate(rows, 1)])
        md += [f"{title}：{note}", ""]
    return body, md


def animation_files(animations):
    """The GIF files and their still pictures, report path -> bytes."""
    if not animations:
        return {}
    folder = Path(animations["_folder"])
    return {f"assets/{row[key]}": (folder / row[key]).read_bytes() for row in animations["items"] for key in ("gif", "still")}


def competitors(view):
    judged = view.judged("competitors")
    if not judged.get("items"):
        return None
    rows, md = [], []
    for item in judged["items"]:
        market = []
        for key, label in MARKET:
            value = (item.get("market") or {}).get(key)
            if value:
                source = item["sources"][value["source"]]
                market.append(f"{e(label)} {e(value['value'])}" + (f"（{e(value['asOf'])}）" if value.get("asOf") else "")
                              + f' <span class="faint">· {e(source.get("publisher") or source["title"])}</span>')
        sources = "<br>".join(ui.link(source["url"], source.get("publisher") or source["title"]) + f' <span class="faint">{e(source["accessed"])}</span>'
                              for source in item["sources"])
        name = f"<b>{e(item['name'])}</b>" + (f'<div class="faint">{e(" · ".join(filter(None, [item.get("developer"), item.get("platform")])))}</div>'
                                              if item.get("developer") or item.get("platform") else "")
        rows.append((name, e(item["similarity"]), e(item.get("difference", "")), "<br>".join(market), sources))
        md.append(f"- **{item['name']}**：相似 {item['similarity']}" + (f"；差异 {item['difference']}" if item.get("difference") else "")
                  + "；来源 " + "、".join(f"{source['url']}（{source['accessed']}）" for source in item["sources"]))
    table = ui.data_table(["产品", "相似之处", "不同之处", "市场数据", "来源与查阅日期"], rows, table_id="competitor-table", sortable=False)
    summary = f"<p>{e(judged['summary'])}</p>" if judged.get("summary") else ""
    note = f'<p class="faint" style="font-size:12px">检索于 {e(judged["searched"])}；没有公开来源的市场数据留空。</p>'
    body = ui.card(summary + table + note)
    return _section()("competitors", "竞品对比", body, ([judged["summary"], ""] if judged.get("summary") else []) + md + [""],
                   icon="compare", lede=f"{len(rows)} 个同类产品")


def highlights(view):
    judged = view.judged("highlights")
    columns = [(title, name, cls, judged.get(key, [])) for key, title, name, cls in (
        ("strengths", "亮点", "star", "good"), ("weaknesses", "不足", "info", "weak-points"), ("lessons", "可借鉴之处", "target", "take"))]
    if not any(rows for *_, rows in columns):
        return None
    md = []
    for title, _, _, rows in columns:
        md += [f"### {title}", "", *md_points(rows)] if rows else []
    return _section()("highlights", "亮点、不足与可借鉴之处", ui.verdicts(columns), md, icon="star")


SECTIONS = (gameplay, content, progression, monetization, art, competitors, highlights)


def sections(view):
    return [row for row in (render(view) for render in SECTIONS) if row]


# -- technical appendix ---------------------------------------------------------------------------------------------


def systems_appendix(view):
    """Amounts with their tables, entrances, the system words of the package and every config table."""
    evidence = view.evidence
    if not evidence:
        return None
    blocks, md = [], []
    amounts = [(row["label"], amount_text(row, times), f"第 {row['highest']:,} {row['unit']}", row.get("table", "")) for row, times in volume_rows(evidence)]
    if amounts:
        blocks.append(ui.card(ui.data_table(["内容", "数量", "最大编号", "配置表"], [tuple(map(e, row)) for row in amounts],
                                            table_id="volume-table", sortable=False, fold=10), "内容量", "grid"))
        md += ["### 内容量", "", *(f"- {label}：{amount}，编号到{highest}" + (f"（{table}）" if table else "") for label, amount, highest, table in amounts), ""]
    modes = evidence["content"]["modes"]
    if modes:
        rows = [(whole(row["name"]), f"{row.get('prefabs', len(row['assets'])):,}" if row["assets"] else "",
                 ui.tags([path.rsplit("/", 1)[-1] for path in row["assets"][:6]] or row["classes"][:6], plain=True)) for row in modes]
        blocks.append(ui.card(ui.data_table(["玩法", "相关 Prefab", "例子"], rows, numeric=(1,), table_id="mode-table", fold=10), "玩法入口", "target"))
        md += ["### 玩法入口", "", *(f"- {row['name']}：" + "、".join(row["assets"][:4] or row["classes"][:4]) for row in modes), ""]
    bars = [term_bars(terms(evidence, *groups), title) for title, groups in (
        ("玩法、社交与留存", ("content", "social", "retention", "meta")), ("养成", ("progression",)), ("货币与资源", ("currency",)), ("商业化", ("monetization",)))]
    if any(bars):
        totals = [(GROUPS[key], sum(row["hits"] for row in terms(evidence, key)), "") for key in GROUPS]
        blocks.append(ui.card(ui.grid(ui.stack(ui.bar_list("按类别合计", "处", totals), *bars[1:3]), ui.stack(bars[0], bars[3])), SYSTEM_TITLE, "layers"))
        md += ["### 包里与各系统相关的文字、类和配置", "", *term_lines(evidence["terms"]), ""]
    texts, tables = evidence["texts"], tables_of(evidence, *TOPICS)
    blocks.append(ui.card(ui.facts([("界面文字", f"{texts['total']:,}"), ("不同文字", f"{texts['unique']:,}"), ("有文字的界面", f"{texts['assets']:,}"),
                                    ("代码里的文字", f"{texts['code']:,}"), ("配置表", f"{len(tables):,}")])
                          + table_list(tables, "gameplay-tables", "配置表（按主题）"), "文字与配置", "config"))
    md += [f"界面文字 {texts['total']:,} 条（{texts['unique']:,} 条不同），代码里的文字 {texts['code']:,} 条，配置表 {len(tables)} 张。", ""]
    return _section()("systems", "系统、文字与配置表", ui.stack(*blocks), md, icon="config")


def products_appendix(view):
    """The whole product table and the platform interfaces behind it."""
    evidence = view.evidence
    if not evidence:
        return None
    products, blocks, md = evidence["products"], [], []
    apis = [(APIS[kind], names) for kind, names in products["apis"].items() if kind in APIS and names]
    if apis:
        blocks.append(ui.card("".join(f'<div class="faint" style="font-size:12px;margin:6px 0 4px">{e(label)}</div>' + ui.tags(names, plain=True)
                                      for label, names in apis), "平台接口", "platform"))
        md += ["### 平台接口", "", *(f"- {label}：{'、'.join(names)}" for label, names in apis), ""]
    if products["items"]:
        names = {row["id"]: row["name"] for row in evidence["terms"]}
        names.update({row["id"]: row["name"] for row in load_terms()["systems"]})
        rows = [(e(row["id"]), e(row.get("name", "")), f"{row['price']:g}", e(row["table"]), e(names.get(row.get("kind"), row.get("kind", ""))))
                for row in products["items"][:PRODUCT_ROWS]]
        total, linked = products.get("total", len(rows)), products.get("linked", 0)
        title = f"商品（{total:,} 个" + (f"，另有 {linked:,} 个礼包经由它们购买" if linked else "") + "）"
        more = (f'<p class="faint" style="font-size:12px">表中列出前 {len(rows):,} 行。</p>' if total + linked > len(rows) else "")
        blocks.append(ui.card(ui.data_table(["编号", "名称", "价格", "表", "类别"], rows, numeric=(2,), search="搜索商品",
                                            fold=15, table_id="product-table") + more, title, "package"))
        md += ["### 商品", "", *(f"- {row['id']} {row.get('name', '')}：{row['price']:g}（{row['table']}）" for row in products["items"][:60]), ""]
    return _section()("products", "商品清单与平台接口", ui.stack(*blocks), md, icon="package") if blocks else None


def md_table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head), *("| " + " | ".join(row).replace("\n", " ") + " |" for row in rows), ""]


def pictures_appendix(view):
    """Figures of the pictures by art part, and where each animated example comes from; what they show is in the art
    section."""
    blocks, md = [], []
    if view.evidence:
        rows = []
        for row in ([view.evidence["art"]["screens"]] if view.evidence["art"].get("screens") else []) + view.evidence["art"]["parts"]:
            share = lambda key, text: text.format(row[key]) if row.get(key) is not None else ""
            rows.append((row["label"], f"{row['images']:,}", "×".join(map(str, row.get("size", []))),
                         share("transparent", "{:.0%}") if row["id"] != "screens" else "", share("brightness", "{:.2f}"), share("saturation", "{:.2f}")))
        if rows:
            head = ["类别", "张数", "中位尺寸", "透明占比", "亮度", "饱和度"]
            blocks.append(ui.card(ui.data_table(head, [tuple(map(e, row)) for row in rows], numeric=(1, 2, 3, 4, 5), table_id="picture-table"), "图片", "image"))
            md += ["### 图片", "", *md_table(head, rows)]
    if view.animations and view.animations["items"]:
        totals, rows = view.animations["totals"], []
        for part, title in (("character", "角色"), ("effect", "特效")):
            rows += [(f"{title} {index}", row["path"], "粒子" if row["kind"] == "particles" else "Spine", "、".join(row.get("played") or []), f"{row['seconds']:g}")
                     for index, row in enumerate((row for row in view.animations["items"] if row["part"] == part), 1)]
        counted = "、".join(f"{totals[key]:,} 个{label}" for key, label in (("spine", " Spine"), ("particles", "粒子 Prefab")) if totals.get(key))
        head = ["示例", "资源", "类型", "播放的动画", "秒"]
        blocks.append(ui.card(ui.data_table(head, [tuple(map(e, row)) for row in rows], numeric=(4,), fold=10, table_id="animation-table"),
                              "动画示例的来源" + (f"（共 {counted}）" if counted else ""), "spine"))
        md += ["### 动画示例的来源", "", *md_table(head, rows)]
    return _section()("picture-figures", "图片与动画统计", ui.stack(*blocks), md, icon="image") if blocks else None


def appendix(view):
    return [row for row in (render(view) for render in (systems_appendix, products_appendix, pictures_appendix)) if row]


def decoded_tables(evidence):
    """Config tables read from the plain files the project's own tools decoded."""
    return [row for row in evidence["configs"]["tables"] if row["format"] == "decoded"] if evidence else []


def not_covered(gameplay):
    """Rows for the closing section: what the extraction and the judgments did not cover."""
    evidence, judgments = (gameplay or {}).get("evidence"), (gameplay or {}).get("judgments")
    rows = list((evidence or {}).get("coverage") or [])
    if evidence and not judgments:
        rows.append(dict(item="玩法、养成、商业化、美术风格和竞品的分析判断", reason="没有给出 judgments.json",
                         need="按 grea-analyze 技能的方法写出后，用 --judgments 给出"))
    elif judgments:
        missing = [label for key, label in (("overview", "概览与总体评价"), ("genre", "游戏类型"), ("coreLoop", "核心循环"),
                                            ("playLoop", "玩法循环图"), ("content", "内容与系统"), ("progression", "养成拆解"),
                                            ("resourceLoop", "资源产出与消耗循环图"), ("monetization", "商业化拆解"), ("art", "美术风格"),
                                            ("competitors", "竞品"), ("highlights", "亮点、不足与可借鉴之处"))
                   if not judgments.get(key)]
        if missing:
            rows.append(dict(item="分析判断：" + "、".join(missing), reason="judgments.json 里没有这些部分", need="补写后重新生成报告"))
        rows += judgments.get("notCovered") or []
    rows += ((gameplay or {}).get("animations") or {}).get("coverage") or []
    if judgments and not evidence:
        rows.append(dict(item="玩法证据的程序统计", reason="没有给出 gameplay-evidence.json",
                         need="用 grea analyze gameplay-evidence 抽取后，用 --gameplay 给出"))
    return rows


def pictures(evidence):
    """Contact sheets of the gameplay evidence, report path -> bytes."""
    if not evidence:
        return {}
    folder = Path(evidence["_folder"]) / "samples"
    result = {}
    for row in evidence["art"]["parts"] + ([evidence["art"]["screens"]] if evidence["art"].get("screens") else []):
        if row.get("sheet") and (folder / row["sheet"]).is_file():
            result[f"assets/gameplay/{row['sheet']}"] = (folder / row["sheet"]).read_bytes()
    return result
