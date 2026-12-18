"""Report sections of the gameplay analysis: gameplay, progression, monetization, art style and competitors.

Each section has two kinds of cards. A judged card ("分析判断") holds what the analyst concluded, with who judged it
and when; a counted card ("程序统计") holds what GREA counted in the package. Neither shows basis, confidence or
evidence; those stay in gameplay-evidence.json and judgments.json. What was not covered goes to the closing section.

``sections(analysis, gameplay)`` returns the sections; the art section carries the contact sheets for assets/.
"""

from pathlib import Path

from . import report_components as ui
from .gameplay import load_terms

GROUPS = {"monetization": "商业化", "currency": "货币与资源", "progression": "养成", "content": "玩法与内容",
          "social": "社交", "retention": "留存与活动", "meta": "引导与剧情"}
PARTS = {"ui": "界面", "scene": "场景与背景", "icon": "图标", "character": "角色与立绘", "effect": "特效", "other": "其他"}
TOPICS = {**GROUPS, "art": "美术", "system": "系统", "other": "其他"}
APIS = {"支付": "支付接口", "广告": "广告接口", "分享": "分享接口", "登录": "登录接口"}
SYSTEM_TITLE = "包里与各系统相关的文字、类和配置（点开看例子）"
PRODUCT_ROWS = 3000  # rows of the product table in the page; every product stays in gameplay-evidence.json
MARKET = (("downloads", "下载量"), ("revenue", "收入"), ("rank", "榜单"), ("rating", "评分"))


def e(value):
    return ui.e(value)


def _section():
    from .html_report import Section

    return Section


def by(judgments):
    return f"{judgments['analyst']} · {judgments['judgedUtc'][:10]}"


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


def judged_items(rows):
    return ui.items([f"{row['name']}：{row['detail']}" for row in rows]) if rows else ""


# -- sections -------------------------------------------------------------------------------------------------------


def gameplay(analysis, evidence, judgments, animations=None):
    Section = _section()
    cards, md = [], []
    genre, loop = (judgments or {}).get("genre"), (judgments or {}).get("coreLoop")
    if genre or loop:
        body = ""
        if genre:
            body += f'<p class="lead"><b>{e(genre["primary"])}</b></p>'
            labels = [*genre.get("secondary", []), *genre.get("tags", [])]
            body += ui.tags(labels) if labels else ""
            body += f"<p>{e(genre['summary'])}</p>" + (f'<p class="muted">{e(genre["audience"])}</p>' if genre.get("audience") else "")
            md += [f"**类型**：{genre['primary']}" + (f"（{'、'.join(labels)}）" if labels else ""), "", genre["summary"], ""]
        if loop:
            body += "<h3>核心循环</h3>" + ui.flow([(row["name"], row["detail"]) for row in loop["steps"]])
            body += f"<p>{e(loop['summary'])}</p>" + (f'<p class="muted">{e(loop["session"])}</p>' if loop.get("session") else "")
            md += ["**核心循环**：" + " → ".join(row["name"] for row in loop["steps"]), "", loop["summary"], ""]
        cards.append(ui.judged_card(body, "类型与核心循环", "loop", by(judgments)))
    if evidence:
        content = evidence["content"]
        volume = sorted((row for row in content["counts"] if row.get("unit")), key=lambda row: (row["unit"] != "章", -row["count"]))
        # Pages of one table with the same shape, for example several towers, share a row.
        alike = {}
        for row in volume:
            alike.setdefault((row["label"], row["unit"], row.get("table"), row["count"], row["highest"]), []).append(row)
        volume = [(rows[0], len(rows)) for rows in alike.values()]
        amounts = [(row["label"], (f"{times} × " if times > 1 else "") + f"{row['count']:,} {row['unit']}" + (f"，{row['entries']:,} 条" if row.get("entries") else ""),
                    f"第 {row['highest']:,} {row['unit']}", row.get("table", "")) for row, times in volume]
        modes = [(whole(row["name"]), f"{row.get('prefabs', len(row['assets'])):,}" if row["assets"] else "",
                  ui.tags([path.rsplit("/", 1)[-1] for path in row["assets"][:6]] or row["classes"][:6], plain=True))
                 for row in content["modes"]]
        body = ""
        if amounts:
            body += ui.data_table(["内容", "数量", "最大编号", "配置表"], [tuple(map(e, row)) for row in amounts],
                                                      table_id="volume-table", sortable=False, fold=10)
            md += ["### 内容量", "", *(f"- {label}：{amount}，编号到{highest}" + (f"（{table}）" if table else "")
                                      for label, amount, highest, table in amounts), ""]
        entrances = ""
        if modes:
            entrances = ui.data_table(["玩法", "相关 Prefab", "例子"], modes, numeric=(1,), table_id="mode-table", fold=10)
            md += ["### 玩法入口", "", *(f"- {row['name']}：" + "、".join(row["assets"][:4] or row["classes"][:4]) for row in content["modes"]), ""]
        groups = [(GROUPS[key], sum(row["hits"] for row in evidence["terms"] if row["group"] == key)) for key in GROUPS]
        chart = ui.bar_list("按类别合计", "处", [(label, value, "") for label, value in groups])
        bars = term_bars(terms(evidence, "content", "social", "retention", "meta"), SYSTEM_TITLE)
        cards.append(ui.grid(ui.counted_card(body + '<div style="height:18px"></div>' * bool(body) + chart, "内容量与系统分布", "grid"),
                             ui.counted_card(bars, "玩法、社交与留存系统", "layers") if bars else "", widths=(1, 1)))
        if entrances:
            cards.append(ui.counted_card(entrances, "玩法入口", "target"))
        texts = evidence["texts"]
        tables = tables_of(evidence, *TOPICS)
        cards.append(ui.counted_card(ui.facts([("界面文字", f"{texts['total']:,}"), ("不同文字", f"{texts['unique']:,}"),
                                               ("有文字的界面", f"{texts['assets']:,}"), ("代码里的文字", f"{texts['code']:,}"),
                                               ("配置表", f"{len(tables):,}")])
                                     + table_list(tables, "gameplay-tables", "配置表（按主题）"), "文字与配置", "config"))
        md += [f"界面文字 {texts['total']:,} 条（{texts['unique']:,} 条不同），代码里的文字 {texts['code']:,} 条，配置表 {len(tables)} 张。", ""]
        md += ["### 系统", "", *term_lines(terms(evidence, "content", "social", "retention", "meta")), ""]
    if not cards:
        return None
    lede = (judgments or {}).get("genre", {}).get("primary") or "系统、入口与内容"
    return Section("gameplay", "玩法", ui.stack(*cards), md, icon="target", lede=lede)


def progression(analysis, evidence, judgments, animations=None):
    Section = _section()
    cards, md = [], []
    judged = (judgments or {}).get("progression")
    if judged:
        body = f"<p>{e(judged['summary'])}</p>"
        if judged.get("lines"):
            body += "<h3>养成线</h3>" + judged_items(judged["lines"])
        if judged.get("currencies"):
            body += "<h3>货币与资源</h3>" + judged_items(judged["currencies"])
        cards.append(ui.judged_card(body, "养成拆解", "trend", by(judgments)))
        md += [judged["summary"], "", *(f"- {row['name']}：{row['detail']}" for row in judged.get("lines", [])),
               *(f"- 货币 {row['name']}：{row['detail']}" for row in judged.get("currencies", [])), ""]
    if evidence:
        lines = term_bars(terms(evidence, "progression"), SYSTEM_TITLE)
        money = term_bars(terms(evidence, "currency"), "相关的文字、类和配置")
        tables = table_list(tables_of(evidence, "progression", "currency"), "progression-tables", "养成相关配置表")
        if lines or money or tables:
            cards.append(ui.grid(ui.counted_card(lines, "养成线", "trend") if lines else "",
                                 ui.counted_card(money, "货币与资源", "coin") if money else "", widths=(3, 2)))
            if tables:
                cards.append(ui.counted_card(tables, "配置", "config"))
            md += ["### 包里的养成线与货币", "", *term_lines(terms(evidence, "progression", "currency")), ""]
    if not cards:
        return None
    return Section("progression", "养成", ui.stack(*cards), md, icon="trend", lede="养成线与货币")


def monetization(analysis, evidence, judgments, animations=None):
    Section = _section()
    cards, md = [], []
    judged = (judgments or {}).get("monetization")
    if judged:
        body = f'<p class="lead"><b>{e(judged["model"])}</b></p><p>{e(judged["summary"])}</p>'
        if judged.get("systems"):
            rows = [(e(row["name"]), e(row.get("kind", "")), e(row["detail"])) for row in judged["systems"]]
            body += "<h3>付费点</h3>" + ui.data_table(["系统", "类型", "拆解"], rows, table_id="paying-table", sortable=False)
        cards.append(ui.judged_card(body, "商业化拆解", "coin", by(judgments)))
        md += [f"**模式**：{judged['model']}", "", judged["summary"], "",
               *(f"- {row['name']}" + (f"（{row['kind']}）" if row.get("kind") else "") + f"：{row['detail']}"
                 for row in judged.get("systems", [])), ""]
    if evidence:
        products = evidence["products"]
        bars = term_bars(terms(evidence, "monetization"), SYSTEM_TITLE)
        side = ""
        if products.get("tiers"):
            tiers = price_tiers(products)
            side += ui.bar_list("商品的价格档", "个商品", [(label, count, "") for label, count in tiers])
            md += [f"商品价格档（共 {sum(count for _, count in tiers):,} 个）：" + "、".join(f"{label} {count:,} 个" for label, count in tiers), ""]
        elif products["pricePoints"]:
            points = sorted(products["pricePoints"], key=lambda row: row["price"])
            side += ui.bar_list("界面文字里的价格", "次", [(f"¥{row['price']:g}", row["mentions"], ui.tags(row.get("examples", []), plain=True))
                                                    for row in points])
            md += ["界面文字里的价格：" + "、".join(f"¥{row['price']:g}" for row in points), ""]
        platform = ""
        apis = [(APIS[kind], names) for kind, names in products["apis"].items() if kind in APIS and names]
        if apis:
            platform = "<h3>平台接口</h3>" + "".join(f'<div class="faint" style="font-size:12px;margin:6px 0 4px">{e(label)}</div>'
                                                + ui.tags(names, plain=True) for label, names in apis)
        cards.append(ui.grid(ui.counted_card(bars + platform, "商业化系统与平台接口", "coin") if bars or platform else "",
                             ui.counted_card(side, "价格", "chart") if side else "", widths=(3, 2)))
        if products["items"]:
            names = {row["id"]: row["name"] for row in evidence["terms"]}
            names.update({row["id"]: row["name"] for row in load_terms()["systems"]})
            rows = [(e(row["id"]), e(row.get("name", "")), f"{row['price']:g}", e(row["table"]), e(names.get(row.get("kind"), row.get("kind", ""))))
                    for row in products["items"][:PRODUCT_ROWS]]
            total, linked = products.get("total", len(rows)), products.get("linked", 0)
            title = f"商品（{total:,} 个" + (f"，另有 {linked:,} 个礼包经由它们购买" if linked else "") + "）"
            more = (f'<p class="faint" style="font-size:12px">表中列出前 {len(rows):,} 行。</p>' if total + linked > len(rows) else "")
            cards.append(ui.counted_card(ui.data_table(["编号", "名称", "价格", "表", "类别"], rows, numeric=(2,), search="搜索商品",
                                                       fold=15, table_id="product-table") + more, title, "package"))
            md += ["### 商品", "", *(f"- {row['id']} {row.get('name', '')}：{row['price']:g}（{row['table']}）" for row in products["items"][:60]), ""]
        tables = table_list(tables_of(evidence, "monetization"), "money-tables", "商业化相关配置表")
        if tables:
            cards.append(ui.counted_card(tables, "配置", "config"))
        md += ["### 包里的商业化系统", "", *term_lines(terms(evidence, "monetization")), ""]
    if not cards:
        return None
    return Section("monetization", "商业化", ui.stack(*cards), md, icon="coin",
                   lede=(judgments or {}).get("monetization", {}).get("model") or "付费点与价格")


def art(analysis, evidence, judgments, animations=None):
    Section = _section()
    cards, md = [], []
    judged = (judgments or {}).get("art")
    if judged:
        body = f"<p>{e(judged['summary'])}</p>"
        if judged.get("palette"):
            body += ui.swatches([(hex, hex) for hex in judged["palette"]])
        md += [judged["summary"], ""]
        parts = []
        for row in judged["parts"]:
            parts.append(ui.card(f"<p>{e(row['style'])}</p>" + ui.prompt(row["prompt"], negative=row.get("negative")),
                                 PARTS.get(row["part"], row["part"]), "palette"))
            md += [f"### {PARTS.get(row['part'], row['part'])}", "", row["style"], "", "提示词：" + row["prompt"],
                   *(["", "反向提示词：" + row["negative"]] if row.get("negative") else []), ""]
        cards.append(ui.judged_card(body + ui.grid(*parts), "美术风格与出图提示词", "palette", by(judgments)))
    if evidence:
        rows = [row for row in evidence["art"]["parts"]]
        screens = evidence["art"].get("screens")
        blocks, screen_block = [], ""
        for row in ([screens] if screens else []) + rows:
            figures = [("张", f"{row['images']:,}"), ("中位尺寸", "×".join(map(str, row.get("size", []))) if row.get("size") else None),
                       ("透明占比", f"{row['transparent']:.0%}" if row.get("transparent") is not None and row["id"] != "screens" else None),
                       ("亮度", f"{row['brightness']:.2f}" if row.get("brightness") is not None else None),
                       ("饱和度", f"{row['saturation']:.2f}" if row.get("saturation") is not None else None)]
            body = ui.facts(figures)
            if row.get("palette"):
                body += ui.swatches([(item["hex"], f"{item['share']:.0%}") for item in row["palette"]], wide=True)
            if row.get("sheet"):
                src = f"assets/gameplay/{row['sheet']}"
                body += (f'<a href="{e(src)}" data-zoom data-caption="{e(row["label"])}"><img alt="{e(row["label"])}" src="{e(src)}" '
                         'loading="lazy" style="display:block;width:100%;border-radius:8px;margin-top:10px;background:var(--raised)"></a>')
            if row["id"] == "screens":
                screen_block = ui.card(body, "界面截图", "image")
            else:
                blocks.append(ui.card(body, row["label"], "image"))
            md.append(f"- {row['label']}：{row['images']:,} 张，中位 {'×'.join(map(str, row.get('size', [])))}，主色 "
                      + "、".join(item["hex"] for item in row.get("palette", [])[:5]))
        md.append("")
        if blocks or screen_block:
            cards.append(ui.counted_card(ui.stack(screen_block, ui.grid(*blocks, cols=3) if blocks else ""), "包内图片与截图", "image"))
    if animations and animations["items"]:
        body, lines = animation_examples(animations)
        cards.append(ui.counted_card(body, "动画示例", "spine"))
        md += lines
    if not cards:
        return None
    return Section("art", "美术风格", ui.stack(*cards), md, icon="palette", lede="界面、场景、图标与角色",
                   files={**pictures(evidence), **animation_files(animations)})


def animation_examples(animations):
    """(html, Markdown lines) of the animated previews, characters and effects apart."""
    totals, body, md = animations["totals"], "", ["### 动画示例", ""]
    for part, title in (("character", "角色 Spine"), ("effect", "特效")):
        rows = [row for row in animations["items"] if row["part"] == part]
        if not rows:
            continue
        counted = [f"{totals[part]:,} 个 Spine"] if totals.get(part) else []
        counted += [f"{totals['particles']:,} 个粒子 Prefab"] if part == "effect" and totals.get("particles") else []
        note = (f"共 {'、'.join(counted)}，" if counted else "") + f"示例 {len(rows)} 个"
        body += f'<h3>{e(title)} <span class="faint" style="font-weight:400;font-size:12px">{e(note)}</span></h3>' + ui.animations([
            dict(gif=f"assets/{row['gif']}", still=f"assets/{row['still']}", caption="/".join(row["path"].split("/")[-3:-1] or row["path"].split("/")[-1:]),
                 note=("、".join(row.get("played") or []) or ("粒子" if row["kind"] == "particles" else "")) + f" · {row['seconds']:g} 秒")
            for row in rows])
        md += [f"{title}：{note}", "", *(f"- {row['path']}（{row['seconds']:g} 秒）" for row in rows), ""]
    return body, md


def animation_files(animations):
    """The GIF files and their still pictures, report path -> bytes."""
    if not animations:
        return {}
    folder = Path(animations["_folder"])
    return {f"assets/{row[key]}": (folder / row[key]).read_bytes() for row in animations["items"] for key in ("gif", "still")}


def competitors(analysis, evidence, judgments, animations=None):
    Section = _section()
    judged = (judgments or {}).get("competitors")
    if not judged or not judged.get("items"):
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
    body = ui.judged_card(summary + table + note, "同类产品", "compare", by(judgments))
    return Section("competitors", "竞品", body, ([judged["summary"], ""] if judged.get("summary") else []) + md + [""],
                   icon="compare", lede=f"{len(rows)} 个同类产品")


SECTIONS = (gameplay, progression, monetization, art, competitors)


def sections(analysis, gameplay):
    evidence, judgments = (gameplay or {}).get("evidence"), (gameplay or {}).get("judgments")
    animations = (gameplay or {}).get("animations")
    if not evidence and not judgments and not animations:
        return []
    return [row for row in (render(analysis, evidence, judgments, animations) for render in SECTIONS) if row]


def decoded_tables(gameplay):
    """Config tables read from the plain files the project's own tools decoded."""
    evidence = (gameplay or {}).get("evidence")
    return [row for row in evidence["configs"]["tables"] if row["format"] == "decoded"] if evidence else []


def not_covered(gameplay):
    """Rows for the closing section: what the extraction and the judgments did not cover."""
    evidence, judgments = (gameplay or {}).get("evidence"), (gameplay or {}).get("judgments")
    rows = list((evidence or {}).get("coverage") or [])
    if evidence and not judgments:
        rows.append(dict(item="玩法、养成、商业化、美术风格和竞品的分析判断", reason="没有给出 judgments.json",
                         need="按 grea-analyze 技能的方法判断后，用 --judgments 给出"))
    elif judgments:
        missing = [label for key, label in (("genre", "游戏类型"), ("coreLoop", "核心循环"), ("progression", "养成拆解"),
                                            ("monetization", "商业化拆解"), ("art", "美术风格"), ("competitors", "竞品"))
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
