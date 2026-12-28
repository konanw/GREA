"""Gameplay evidence of an original package: what a person or a model needs to judge genre, loop, progression,
monetization and art, extracted the same way every time.

``extract`` reads the package (and the remote files given) a second time, beside the package analysis, and collects:

- interface text: the strings of the text components of every Prefab and scene (Cocos Label, RichText and EditBox;
  Unity through ``unity_content``), and the string literals of the game's own code that hold Chinese, Japanese or Korean text;
- system terms: words of a shared table (``gameplay-terms.json``) found in that text, in class names, config names
  and asset paths, grouped as monetization, currency, progression, content, social, retention and meta;
- configs: every declared table with its topic; fields, rows and sample rows of the readable ones, the fields the
  code reads for the encoded ones;
- products: rows of readable tables that carry a price, and the price points named in the interface text;
- content: chapter and stage numbers in the text, rows of content tables, and the Prefabs of each play mode;
- art: pictures of the package by part (UI, scene, icon, character, effect) and the screenshots given, with size,
  transparency, brightness, saturation and dominant colours, and one contact sheet per part.

Nothing is decrypted or decoded beyond the engine's own published formats; encoded configs can be given in plain
form with ``configs`` (one JSON file per table, named after it), produced by the project's own tools.
"""

import colorsys
import hashlib
import importlib.util
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from grea import __version__
from grea.contracts.analysis_gameplay import EVIDENCE_CONTRACT

from . import cocos_files, game_code, texture_files
from .package_reader import Package, sha256_file
from .remote import RemoteFiles

TERMS = Path(__file__).with_name("gameplay-terms.json")
CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯]")
LITERAL = re.compile(r'"((?:[^"\\\n]|\\.){1,300})"|\'((?:[^\'\\\n]|\\.){1,300})\'')
TAG = re.compile(r"<[^<>]{0,120}>")
PRICE = re.compile(r"(?:[¥￥]\s*(\d{1,5}(?:\.\d{1,2})?))|(?<![\d.])(\d{1,5}(?:\.\d{1,2})?)\s*元(?![宝素气神])")
CHAPTER = re.compile(r"第\s*(\d{1,4})\s*([章关层回节])")
IMAGES = (".png", ".jpg", ".jpeg", ".webp")
COMPRESSED = texture_files.SUFFIXES
# Columns that hold a price in real money; a shop row priced in game currency is not a product. The generic names
# (price, pay, amount) count only in a table of a system sold for real money.
MONEY_FIELDS = ("cny", "rmb", "yuan", "price_cny", "cost_rmb", "real_price")
PRICE_FIELDS = MONEY_FIELDS + ("price", "pay", "amount", "recharge", "money", "cash")
# Systems sold for real money; a shop or gacha table usually prices in game currency.
MONEY_TERMS = {"first-charge", "month-card", "vip", "battle-pass", "growth-fund", "gift-pack", "recharge"}
# Columns that point at a priced row of another table (a gift pack bought through a recharge entry).
LINK_FIELDS = ("charge_id", "pay_id", "product_id", "productid", "recharge_id", "goods_id")
ID_FIELDS = ("product_id", "productid", "goods_id", "goodsid", "sku", "charge_id", "pay_id", "id")
NAME_FIELDS = ("name", "title", "goods_name", "desc", "des", "label")
JS_WORDS = frozenset("""length push pop call apply bind then catch prototype constructor indexOf forEach map filter
reduce join split slice splice concat keys values toString hasOwnProperty node active parent children getComponent
emit on off once string get set add remove has size data instance ins default exports module require log error warn
splice sort find some every substr substring replace match test exec charAt charCodeAt floor ceil round random max
min abs parseInt parseFloat now position scale opacity color width height x y z""".split())
BUDGET = dict(products=10_000, assets=40_000, texts_per_asset=200, text_chars=240, code_strings=6_000, sample_rows=3, part_samples=240,
              sheet=36, screens=400)


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_terms(path=TERMS):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    return value


class Evidence:
    """Evidence rows with ids derived from their content: the same evidence keeps its id in every run, whatever else was
    given, so judgments stay valid; an id that is gone is refused when the report is written."""

    def __init__(self):
        self.rows, self.keys = [], {}

    def cite(self, location, kind, detail=None):
        key = (location, kind, detail)
        if key not in self.keys:
            digest = hashlib.sha256("\0".join((kind, str(location), str(detail or ""))).encode()).hexdigest()
            row = dict(id="g" + digest[:10], location=str(location)[:600], kind=kind)
            if detail:
                row["detail"] = str(detail)[:400]
            self.rows.append(row)
            self.keys[key] = row["id"]
        return self.keys[key]


def clean(text):
    text = TAG.sub("", str(text)).replace("\\n", " ").replace("\n", " ").strip()
    return text[:BUDGET["text_chars"]]


def name_words(name):
    """Lower-case words of an identifier or path: CamelCase, snake_case, folders and digits apart."""
    return [word for part in re.split(r"[/_.\-\s]+", str(name)) for word in game_code.words(part)]


# -- Cocos text and pictures ----------------------------------------------------------------------------------------


def asset_table(bundle):
    """{asset index: (path, class)} of a bundle, scenes included."""
    config = bundle.config
    types = config.get("types") or []
    table = {}
    for key, entry in (config.get("paths") or {}).items():
        if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[1], int) and 0 <= entry[1] < len(types) and str(key).isdigit():
            table[int(key)] = (str(entry[0]), types[entry[1]])
    for name, index in (config.get("scenes") or {}).items():
        if isinstance(index, int):
            table[index] = (str(name).replace("db://assets/", ""), "cc.SceneAsset")
    return table


def instance_texts(instances):
    found = []
    for item in instances:
        if isinstance(item, dict) and (item.get("__type__") in cocos_files.LABELS or "_string" in item or "_N$string" in item):
            for name in cocos_files.TEXT_FIELDS:
                value = item.get(name)
                if isinstance(value, str) and value.strip():
                    text = clean(value)
                    if text:
                        found.append(text)
                    break
    return found


def import_texts(files, bundle, table):
    """([(asset path, kind, [texts], location)] of the Prefabs and scenes, files unread, [(asset path, class, content,
    location)] of the JSON and text assets) among import files [(location, bytes)]."""
    from grea.recovery.sources.compiled import ParseError

    packs = bundle.config.get("packs") or {} if bundle else {}
    rows, unread, data = [], 0, []
    for location, raw in files:
        stem = PurePosixPath(location.split("?", 1)[0]).name.split(".")[0]
        packed = stem in packs
        try:
            sections, _ = cocos_files.import_rows(raw, packed)
        except (ParseError, ValueError, UnicodeError, RecursionError, KeyError, IndexError, TypeError, AttributeError):
            unread += 1
            continue
        for ordinal, (kind, instances) in enumerate(sections):
            if kind not in ("cc.Prefab", "cc.SceneAsset", "cc.JsonAsset", "cc.TextAsset"):
                continue
            index = None
            if bundle is not None:
                if packed:
                    members = packs[stem]
                    index = members[ordinal] if ordinal < len(members) else None
                    index = int(index) if isinstance(index, str) and index.isdigit() else index
                else:
                    index = bundle.lookup.get(stem)
            path = table.get(index, (None, None))[0] if isinstance(index, int) else None
            if kind in ("cc.JsonAsset", "cc.TextAsset"):
                item = next((row for row in instances if isinstance(row, dict) and row.get("__type__") == kind), {})
                content = item.get("json" if kind == "cc.JsonAsset" else "text")
                if content not in (None, ""):
                    data.append((path or str(item.get("_name") or stem), kind, content, location))
                continue
            rows.append((path or stem, "scene" if kind == "cc.SceneAsset" else "prefab", instance_texts(instances), location))
    return rows, unread, data


# -- pictures -------------------------------------------------------------------------------------------------------


def part_of(path, rules):
    tokens = set(name_words(path)) | {part.lower() for part in re.split(r"[/_.\-]+", path)}
    for rule in rules:
        if tokens & set(rule["words"]):
            return rule["part"]
    return "other"


def _opaque_pixels(image, size=48):
    picture = image.convert("RGBA")
    picture.thumbnail((size, size))
    data = list(picture.getdata())
    opaque = [pixel[:3] for pixel in data if pixel[3] >= 200]
    return opaque, 1 - len(opaque) / max(1, len(data))


def picture_stats(items, label, id, sheet_path=None, screens=False):
    """Statistics of pictures [(name, opener)] where ``opener()`` returns bytes or a path."""
    from PIL import Image, ImageFilter

    sizes, transparent, bright, sat, colorful, edges, pixels, thumbs = [], [], [], [], [], [], [], []
    resolutions = Counter()
    sampled = placeholders = 0
    budget = BUDGET["part_samples"]
    step = max(1, len(items) // budget) if items else 1
    # Evenly spread first; when some are blank placeholders, the pictures between the first picks fill the budget.
    order = items[::step] + [item for index, item in enumerate(items) if index % step]
    sheet_every = max(1, min(budget, len(items)) // BUDGET["sheet"])
    next_thumb = 0
    chosen = []
    for name, opener in order:
        if sampled >= budget:
            break
        ordinal = sampled
        chosen.append((name, opener))
        try:
            source = opener()
            with texture_files.open_image(source) as image:
                if max(image.size) <= 2:  # a blank placeholder kept where a file was not published
                    placeholders += 1
                    continue
                image.load()
                sizes.append(image.size)
                resolutions[f"{image.size[0]}x{image.size[1]}"] += 1
                opaque, clear = _opaque_pixels(image)
                # A screenshot sheet shows full screens; mostly transparent renders (pop-ups alone) are left out.
                if ordinal >= next_thumb and len(thumbs) < BUDGET["sheet"] and not (screens and clear > 0.3):
                    next_thumb = ordinal + sheet_every
                    thumb = image.convert("RGBA")
                    thumb.thumbnail((160, 284) if screens else (128, 128))
                    thumbs.append(thumb)
                gray = image.convert("L")
                gray.thumbnail((160, 160))
                edge = gray.filter(ImageFilter.FIND_EDGES)
                edges.append(sum(1 for value in edge.getdata() if value > 40) / max(1, edge.width * edge.height))
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            continue
        sampled += 1
        transparent.append(clear)
        if not opaque:
            continue
        pixels += opaque[:: max(1, len(opaque) // 400)]
        hsv = [colorsys.rgb_to_hsv(r / 255, g / 255, b / 255) for r, g, b in opaque]
        bright.append(sum(v for _, _, v in hsv) / len(hsv))
        sat.append(sum(s for _, s, _ in hsv) / len(hsv))
        rg = [r - g for r, g, _ in opaque]
        yb = [(r + g) / 2 - b for r, g, b in opaque]
        colorful.append(_colorfulness(rg, yb))
    if not sampled:
        return None
    row = dict(id=id, label=label, images=len(items), sampled=sampled)
    if placeholders:
        row["placeholders"] = placeholders
    widths = sorted(w for w, _ in sizes)
    heights = sorted(h for _, h in sizes)
    row["size"] = [widths[len(widths) // 2], heights[len(heights) // 2]]
    classes = Counter("≤64" if max(w, h) <= 64 else "≤256" if max(w, h) <= 256 else "≤1024" if max(w, h) <= 1024 else ">1024"
                      for w, h in sizes)
    row["sizes"] = {key: round(value / len(sizes), 3) for key, value in classes.items()}
    row["transparent"] = round(sum(transparent) / len(transparent), 3)
    for key, values in (("brightness", bright), ("saturation", sat), ("colorfulness", colorful), ("edges", edges)):
        if values:
            row[key] = round(sum(values) / len(values), 3)
    if screens:
        row["resolutions"] = dict(resolutions.most_common(6))
    row["palette"] = palette(pixels)
    if sheet_path and thumbs:
        contact_sheet(thumbs, sheet_path, screens)
        row["sheet"] = sheet_path.name
    row["examples"] = [name for name, _ in chosen[:8]]
    return row


def _colorfulness(rg, yb):
    """Hasler and Süsstrunk's colourfulness, scaled to 0..1 (about 0.4 is very colourful)."""
    def spread(values):
        mean = sum(values) / len(values)
        return mean, math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
    (mrg, srg), (myb, syb) = spread(rg), spread(yb)
    return min(1.0, (math.hypot(srg, syb) + 0.3 * math.hypot(mrg, myb)) / 255)


def palette(pixels, colors=8):
    """Dominant colours of opaque pixels, median cut, with their shares."""
    from PIL import Image

    if not pixels:
        return []
    side = int(math.ceil(math.sqrt(len(pixels))))
    image = Image.new("RGB", (side, side))
    image.putdata(pixels + [pixels[-1]] * (side * side - len(pixels)))
    quantized = image.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)
    counts = sorted(quantized.getcolors() or [], reverse=True)
    table = quantized.getpalette() or []
    total = sum(count for count, _ in counts) or 1
    rows = []
    for count, index in counts:
        r, g, b = table[index * 3:index * 3 + 3]
        rows.append(dict(hex=f"#{r:02x}{g:02x}{b:02x}", share=round(count / total, 3)))
    return rows


def contact_sheet(thumbs, path, screens):
    from PIL import Image

    cell = (168, 292) if screens else (136, 136)
    columns = 6
    rows = math.ceil(len(thumbs) / columns)
    sheet = Image.new("RGB", (columns * cell[0], rows * cell[1]), (238, 240, 243))
    for index, thumb in enumerate(thumbs):
        x = (index % columns) * cell[0] + (cell[0] - thumb.width) // 2
        y = (index // columns) * cell[1] + (cell[1] - thumb.height) // 2
        if not screens:  # a checker behind transparent pictures
            for cx in range(0, thumb.width, 8):
                for cy in range(0, thumb.height, 8):
                    if (cx // 8 + cy // 8) % 2:
                        sheet.paste((222, 225, 230), (x + cx, y + cy, x + min(cx + 8, thumb.width), y + min(cy + 8, thumb.height)))
        sheet.paste(thumb, (x, y), thumb)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path, "PNG", optimize=True)


# -- configs --------------------------------------------------------------------------------------------------------


def _row_like(value):
    return isinstance(value, dict) and bool(value) and sum(not isinstance(v, (dict, list)) for v in value.values()) >= 0.6 * len(value)


def table_sheets(value, name="", depth=0):
    """[(sheet, rows, row ids)] of a config table. A table may be one sheet of rows or a workbook of sheets (sheet -> rows),
    each sheet an object of id -> row or a list of rows."""
    rows = table_rows(value)
    if rows and sum(_row_like(row) for row in rows) >= 0.8 * len(rows):
        # Row ids: the keys of an object of id -> row; a list has none.
        keys = [str(key) for key, row in value.items() if isinstance(row, dict)] if isinstance(value, dict) else []
        return [(name, rows, keys if len(keys) == len(rows) else [])]
    if depth >= 3 or not isinstance(value, (dict, list)):
        return []
    items = value.items() if isinstance(value, dict) else enumerate(value)
    found = []
    for key, item in items:
        if isinstance(item, (dict, list)):
            found += table_sheets(item, f"{name}/{key}" if name else str(key), depth + 1)
    return found


def table_rows(value):
    """Rows of a config table: a list of objects, an object of id -> object, or either below one wrapper key."""
    if isinstance(value, dict):
        rows = [row for row in value.values() if isinstance(row, dict)]
        if rows and len(rows) >= 0.8 * len(value):
            return rows
        for key in ("data", "rows", "list", "items", "records", "datas"):
            if key in value:
                return table_rows(value[key])
        lists = [item for item in value.values() if isinstance(item, (list, dict))]
        if len(lists) == 1:
            return table_rows(lists[0])
        return []
    if isinstance(value, list):
        rows = [row for row in value if isinstance(row, dict)]
        if rows and len(rows) >= 0.8 * len(value):
            return rows
        if value and all(isinstance(row, list) for row in value[:50]) and value and all(isinstance(cell, str) for cell in value[0]):
            head = value[0]
            return [dict(zip(head, row)) for row in value[1:] if isinstance(row, list)]
    return []


def short(value):
    if isinstance(value, str):
        return value[:60]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return json.dumps(value, ensure_ascii=False)[:60]


def field(row, names):
    lower = {str(key).lower(): key for key in row}
    for name in names:
        if name in lower:
            return lower[name]
    return None


def code_fields(name, game_text, limit=24):
    """Fields the code reads from a config: property names used near where the table is named."""
    counted = Counter()
    for text in game_text:
        start = 0
        while True:
            at = text.find(f'"{name}"', start)
            if at < 0:
                break
            start = at + len(name) + 2
            window = text[at: at + 1600]
            for match in re.finditer(r"\.([a-z][a-z0-9]*(?:_[a-z0-9]+)+|[a-z]{2,12}[0-9]?)\b(?!\s*\()", window):
                token = match.group(1)
                if token not in JS_WORDS:
                    counted[token] += 1
            if sum(counted.values()) > 5000:
                break
    return [token for token, hits in counted.most_common(limit) if hits >= 2 or "_" in token]


def numbered_content(table, sheets, row, names):
    """Amount of content in a table whose rows are named "第 N 关 / 层 / 章": one entry per page and unit. Rows are counted,
    except for chapters, where many rows (the stages) share one chapter: those count the different chapters and keep the
    rows as ``entries``. Reward and setting pages carry no such names and are left out."""
    found = []
    for sheet, rows, _ in sheets:
        named = {}
        for item in rows:
            for key, value in item.items():
                if isinstance(value, str) and (match := CHAPTER.search(value)):
                    named.setdefault(match[2], {}).setdefault(key, []).append(int(match[1]))
        for unit, fields in named.items():
            numbers = max(fields.values(), key=len)
            if len(numbers) < 10:
                continue
            modes = [id for id in ("tower", "dungeon", "world-boss", "stage", "guild-war", "mini-game", "idle", "arena")
                     if id in row.get("terms", [])]
            entry = dict(id=f"table.{table}.{sheet}.{unit}", label="章节" if unit == "章" else names[modes[0]] if modes else "内容",
                         count=len(set(numbers)) if unit == "章" else len(numbers), unit=unit, highest=max(numbers), table=table,
                         method=f"配置表里名为“第 N {unit}”的行", evidence=row["evidence"][:1])
            if unit == "章":
                entry["entries"] = len(numbers)
            found.append(entry)
    return found


# -- the extraction -------------------------------------------------------------------------------------------------


class Extraction:
    def __init__(self, scan, analysis, terms, evidence):
        self.scan, self.analysis, self.terms, self.cite = scan, analysis, terms, evidence.cite
        self.coverage, self.limitations = [], []
        self.assets = []         # (path, kind, texts, location)
        self.code_strings = []   # (text, location)
        self.data_texts = 0
        self.data_strings = []   # (text, config) of readable tables
        self.pictures = {}       # part -> [(path, opener)]
        self.gpu_textures = 0    # pictures that only the extra library decodes
        self.prefabs = []        # every Prefab path named in the bundle configs
        self.tables = []
        self.unity_tables = []   # unity_content.Table rows
        self.bundle_tables = []  # the same, of Creator bundles
        self.asset_source = "cocos-import"

    # texts ---------------------------------------------------------------------------------------------------------

    def cocos(self):
        scan = self.scan
        version = (scan.facts.get("cocosVersion") or (None, None))[0]
        members = {m.location: m for m in scan.package.members}
        unread = 0
        for row in scan.bundles:
            if not row.get("config"):
                continue
            if row["where"] == "package":
                member = members.get(row["config"])
                raw = member.read() if member else None
            elif row["where"] == "remote":
                path = scan.remote.find(row["config"])
                raw = path.read_bytes() if path else None
            else:
                continue
            bundle = cocos_files.open_bundle(raw, version)[0] if raw else None
            packed = set()           # remote GPU textures; the cache may keep them under another suffix
            table = asset_table(bundle) if bundle else {}
            self.prefabs += [path for path, kind in table.values() if kind == "cc.Prefab"]
            if row["where"] == "package":
                folder = str(PurePosixPath(PurePosixPath(row["config"].rsplit("!", 1)[-1]).parent))
                base = "" if folder == "." else folder + "/"  # The bundle may be the package itself
                prefix = base + (bundle.bases["import"] if bundle else "import") + "/"
                files = [(m.location, m.read()) for m in scan.package.members if m.path.startswith(prefix) and m.path.endswith(".json")]
                natives = {PurePosixPath(m.path).name.split(".")[0]: m for m in scan.package.members
                           if m.path.startswith(base + "native/") and m.name.lower().endswith(IMAGES + COMPRESSED)}
                opener = lambda m: m.read()  # noqa: E731
            else:
                base = row["base"]
                files = [(url, path.read_bytes()) for url, path, _ in scan.remote.under(base + "import/") if url.split("?", 1)[0].endswith(".json")]
                natives = {}
                for url, path, _ in scan.remote.under(base + "native/"):
                    if url.split("?", 1)[0].lower().endswith(IMAGES + COMPRESSED):
                        stem = url.rsplit("/", 1)[1].split(".")[0]
                        natives.setdefault(stem, path)
                        if url.split("?", 1)[0].lower().endswith(COMPRESSED):
                            packed.add(stem)
                opener = lambda p: p  # noqa: E731
            rows, missed, data = import_texts(files, bundle, table)
            unread += missed
            self.data_assets(row["name"], data)
            self.assets += [(path, kind, texts, location) for path, kind, texts, location in rows]
            if bundle:
                spines = {str(PurePosixPath(path).parent) for path, kind in table.values() if kind == "sp.SkeletonData"}
                # Only assets loaded by name have a path; a picture used by a Prefab alone is listed under its identity.
                names = {}
                for index, (path, _) in table.items():
                    if index < len(bundle.keys):
                        names.setdefault(str(bundle.keys[index]).split("@")[0], re.sub(r"/(spriteFrame|texture)$", "", path))
                self.gpu_textures += sum(str(getattr(native, "name", native)).lower().endswith(COMPRESSED) or stem in packed
                                         for stem, native in natives.items())
                for stem, native in natives.items():
                    path = names.get(stem, stem)
                    part = "character" if str(PurePosixPath(path).parent) in spines and part_of(path, self.terms["art"]) in ("other", "effect") else part_of(path, self.terms["art"])
                    self.pictures.setdefault(part, []).append((f"{row['name']}/{path}", lambda native=native, opener=opener: opener(native)))
        if unread:
            self.limitations.append(f"{unread} 个 import 文件读不出，其中的界面文字没有计入。")
        if not self.assets and scan.facts.get("cocos"):
            self.coverage.append(dict(item="界面文字", reason="给出的材料里没有 Prefab 的 import 文件",
                                      need="用 --remote 给出远程资源缓存或 CDN 镜像"))

    def data_assets(self, bundle, data):
        """JSON and text assets of a Creator bundle as config tables; what they hold is in their import files."""
        from .unity_content import Table, text_table

        for path, kind, content, _ in data:
            name, where = path.rsplit("/", 1)[-1], f"{bundle}/{path}"
            if kind == "cc.JsonAsset":
                raw, found = json.dumps(content, ensure_ascii=False).encode("utf-8", errors="replace"), ("json", content)
                if isinstance(content, dict) and "bones" in content and "skeleton" in content:
                    continue  # a Spine skeleton
            else:
                raw = content.encode("utf-8", errors="replace")
                found = text_table(name, raw)
            if found and found[0] != "binary":
                self.bundle_tables.append(Table(name, found[0], len(raw), where, found[1], digest=hashlib.sha256(raw).hexdigest()))

    def unity(self, revision):
        """Text, pictures and configs of the Unity objects; ``unity_content`` says how they are read."""
        from . import unity_content

        content = unity_content.read(self.scan, revision)
        self.asset_source = "unity-object"
        self.assets, self.prefabs, self.unity_tables = content.assets, content.prefabs, content.tables
        for names in self.scan.unity_state["scripts"].values():
            self.scan.token(names[0], "MonoScript")
        used = {"spine": "character", "particles": "effect", "sprite": "ui"}
        for name, opener, use in content.pictures:
            part = part_of(name, self.terms["art"])
            if use == "spine" and part == "effect" or part == "other":
                part = used.get(use, part)
            self.pictures.setdefault(part, []).append((name, opener))
        if content.unread:
            self.coverage.append(dict(item=f"界面文字、图片和配置（{sum(content.unread.values())} 个 Unity 文件没有读出）",
                                      reason="；".join(f"{reason}：{count} 个" for reason, count in content.unread.most_common(4)),
                                      need="文件损坏或加密时给出完整的明文文件"))
        if content.untyped:
            self.coverage.append(dict(item=f"界面文字（{sum(content.untyped.values())} 个文字组件）",
                                      reason="发布包里没有这些组件的字段信息，按标准布局也读不出",
                                      need="给出这个游戏带类型信息的资源包，或用 --screens 给出截图"))
        if content.unknown:
            self.limitations.append(f"{content.unknown} 个游戏自己的脚本组件在包里没有字段信息；其中如果有自定义的文字组件，它的文字没有计入。")
        if missed := content.failures.pop("Texture2D", 0) + content.failures.pop("Sprite", 0):
            self.coverage.append(dict(item=f"包内图片（{missed} 张）", reason="没有类型信息，图片字段和这个引擎版本的标准布局不同，多见于团结引擎",
                                      need="用 --screens 给出截图，或给出这个游戏带类型信息的资源包"))
        if content.failures:
            self.limitations.append("这些 Unity 对象读不出，没有计入：" + "、".join(
                f"{name} {count} 个" for name, count in content.failures.most_common(6)) + "。")
        if content.empty_textures:
            self.limitations.append(f"{content.empty_textures} 张贴图在包里没有像素数据，内容由游戏另行加载，没有计入美术统计。")
        if content.elsewhere:
            self.coverage.append(dict(item=f"包内图片（{content.elsewhere} 张）", reason="微信的纹理压缩工具把像素移到了单独的文件，给出的材料里没有",
                                      need="用 --remote 给出含 Assets/Textures 目录的下载缓存或 CDN 镜像"))
        self.undecoded = content.undecoded

    def table_rows(self, tables, kind, skip):
        """(name, row, value) of config tables whose content was read with the assets."""
        for table in tables:
            if table.name in skip:
                continue
            row = dict(name=table.name, topic="other", format=table.format, bytes=table.bytes,
                       evidence=[self.cite(table.location, kind)])
            if table.files > 1:
                row["files"] = table.files
            yield table.name, row, table.value

    def code(self):
        """String literals with CJK text in the game's own code (script sources and IL2CPP or .NET string literals)."""
        seen = set()
        game = []
        pieces = [(text, row) for location, text in self.scan.texts for row in game_code.regions(location, text)]
        sizes = Counter()
        for _, (_, kind, _, start, end) in pieces:
            sizes[kind] += end - start
        # Only Creator's own build registers classes. In other builds and engines the game's code cannot be told from the
        # libraries beside it, so both are read; a Unity mini game has no game code in its scripts.
        wanted = {"game"} if sizes["game"] >= 0.1 * sizes["library"] or self.scan.unity_marked() else {"game", "library"}
        for text, (piece, kind, _, start, end) in pieces:
            if kind in wanted:
                game.append(text[start:end])
                for match in LITERAL.finditer(text, start, end):
                    value = match.group(1) or match.group(2) or ""
                    if "\\" in value:
                        try:
                            value = json.loads('"' + value + '"') if match.group(1) else value
                        except ValueError:
                            pass
                    if CJK.search(value):
                        value = clean(value)
                        if value and value not in seen:
                            seen.add(value)
                            self.code_strings.append((value, piece))
        self.game_text = game
        for member in self.scan.package.members:
            if member.name == "global-metadata.dat":
                for value in metadata_strings(member.read()):
                    if value not in seen:
                        seen.add(value)
                        self.code_strings.append((value, member.location))

    def class_names(self):
        names = set()
        for text in getattr(self, "game_text", []):
            names.update(name for _, name in game_code.RF.findall(text))
        if not names:
            names = {name for name in self.scan.tokens if re.fullmatch(r"[A-Z][A-Za-z0-9]{3,60}", name)}
        return sorted(names)

    # configs ---------------------------------------------------------------------------------------------------------

    def configs(self, decoded):
        scan = self.scan
        summary = scan.configs() or {}
        declared = ((scan.facts.get("game") or {}).get("configs") or {}).get("declared") or []
        obtained = {row["name"]: row for row in summary.get("obtainedFiles", [])}
        plain = {}
        if decoded:
            for path in sorted(Path(decoded).glob("*.json")):
                plain[path.stem] = path
        names = list(dict.fromkeys(list(declared) + sorted(plain)))
        from .unity_content import merge_series

        # Tables the code declares are described below, from the file the server delivers; the bundles may hold a copy.
        read = {table.name for table in self.bundle_tables}
        bundled = merge_series([table for table in self.bundle_tables if table.name not in names])
        for bundle in scan.bundles:
            for item in bundle.get("data", []):
                if item["role"] == "config" and item["path"].rsplit("/", 1)[-1] not in names and item["path"].rsplit("/", 1)[-1] not in read:
                    names.append(item["path"].rsplit("/", 1)[-1])
                    obtained.setdefault(item["path"].rsplit("/", 1)[-1], dict(format=item.get("format") or "missing",
                                                                              url=f"{bundle['name']}/{item['path']}", bytes=item.get("bytes")))
        for name, row, value in (*self.table_rows(self.unity_tables, "unity-object", plain),
                                 *self.table_rows(bundled, "config-file", plain)):
            yield self.described(name, self.named(row), value)
        binary = [table for table in self.unity_tables if table.format == "binary" and table.name not in plain]
        if binary:
            self.coverage.append(dict(item=f"配置表内容（{sum(table.files for table in binary)} 个二进制文本资源）",
                                      reason="内容是二进制或编码过的，GREA 不解码",
                                      need="用项目自己的工具解出明文，以 --configs 目录（每表一个 JSON）给出"))
        for name in names:
            row = self.named(dict(name=name, topic="other", format="missing"))
            source = obtained.get(name)
            value = None
            if name in plain:
                row["format"] = "decoded"
                row["evidence"] = [self.cite(plain[name], "decoded-config")]
                try:
                    value = json.loads(plain[name].read_text(encoding="utf-8"))
                except (ValueError, UnicodeError):
                    value = None
            elif source:
                row["format"] = source.get("format") if source.get("format") in ("json", "text", "encoded") else "binary"
                if source.get("bytes") is not None:
                    row["bytes"] = source["bytes"]
                row["evidence"] = [self.cite(source.get("url", name), "config-file")]
                if row["format"] == "json" and source.get("url", "").startswith("http"):
                    path = scan.remote.find(source["url"])
                    try:
                        value = json.loads(path.read_bytes()) if path else None
                    except (ValueError, UnicodeError):
                        value = None
            else:
                row["evidence"] = [self.cite(f"code#{name}", "config-declaration")]
            yield self.described(name, row, value)
        encoded = [name for name in names if (obtained.get(name) or {}).get("format") == "encoded" and name not in plain]
        if encoded:
            self.coverage.append(dict(item=f"配置表内容（{len(encoded)} 张编码过）",
                                      reason="表是编码过的，GREA 不解码；字段取自代码里读取它们的地方",
                                      need="用项目自己的工具解出明文，以 --configs 目录（每表一个 JSON）给出"))

    def named(self, row):
        """The row with the systems its name stands for."""
        if terms := self.match_name(row["name"]):
            row["terms"] = terms
            row["topic"] = self.groups[terms[0]]
        return row

    def described(self, name, row, value):
        """The row with the fields, the row count and sample rows of its content, or the fields the code reads from it."""
        sheets = table_sheets(value) if value is not None else []
        rows = [item for _, part, _ in sheets for item in part]
        if rows:
            keys = Counter(key for _, part, _ in sheets for item in part[:500] for key in item)
            row["rows"] = len(rows)
            if len(sheets) > 1:
                row["sheets"] = len(sheets)
            row["fields"] = [str(key) for key, _ in keys.most_common(40)]
            row["fieldsFrom"] = "table"
            row["sample"] = [{str(k): short(v) for k, v in list(item.items())[:12]} for item in rows[:BUDGET["sample_rows"]]]
            self.tables.append((name, sheets, row))
            strings = [clean(v) for item in rows for v in item.values() if isinstance(v, str) and CJK.search(v)]
            self.data_texts += len(strings)
            self.data_strings += [(text, f"config#{name}") for text in dict.fromkeys(strings)][:20000]
        elif row["format"] in ("encoded", "binary", "missing") and getattr(self, "game_text", None):
            if fields := code_fields(name, self.game_text):
                row["fields"] = fields
                row["fieldsFrom"] = "code"
        return row

    # terms -----------------------------------------------------------------------------------------------------------

    def prepare_terms(self):
        self.groups = {row["id"]: row["group"] for row in self.terms["systems"]}
        self.phrases = []
        for row in self.terms["systems"]:
            for phrase in row.get("names", []):
                self.phrases.append((tuple(phrase.lower().split()), row["id"]))
        self.phrases.sort(key=lambda item: -len(item[0]))

    def match_name(self, name):
        tokens = name_words(name)
        found = []
        for phrase, id in self.phrases:
            size = len(phrase)
            if any(tuple(tokens[i:i + size]) == phrase for i in range(len(tokens) - size + 1)) and id not in found:
                found.append(id)
        return found

    def match_text(self, text):
        return [row["id"] for row in self.terms["systems"] if any(word in text for word in row.get("text", []))]


def metadata_strings(raw):
    """String literals with CJK text in IL2CPP metadata. The literals are stored without separators: the first table holds
    the length and the position of each. Where that table has another layout, runs of CJK text stand in for them."""
    import struct

    from .unity_files import METADATA_MAGIC

    if len(raw) < 64 or struct.unpack_from("<I", raw)[0] != METADATA_MAGIC:
        return []
    first = struct.unpack_from("<I", raw, 8)[0]
    step = 12 if (first - 8) % 12 == 0 else 8
    offset, size = struct.unpack_from("<II", raw, 8 + step)  # table 1: string literal data
    if offset + size > len(raw):
        return []
    if step == 8:
        table, length = struct.unpack_from("<II", raw, 8)
        found = {}
        if length % 8 == 0 and table + length <= len(raw):
            for count, at in struct.iter_unpack("<II", raw[table:table + length]):
                if 0 < count <= 4000 and at + count <= size:
                    try:
                        value = raw[offset + at:offset + at + count].decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    if CJK.search(value) and (value := clean(value)):
                        found[value] = None
        if found:
            return list(found)[:BUDGET["code_strings"]]
    text = raw[offset:offset + size].decode("utf-8", errors="ignore")
    runs = re.findall(r"[　-〿぀-ヿ㐀-䶿一-鿿＀-￯가-힯0-9%（）]{2,120}", text)
    return list(dict.fromkeys(clean(run) for run in runs if CJK.search(run)))[:BUDGET["code_strings"]]


def extract(source, analysis, remote=(), screens=(), configs=None, output=None, unity_reader=None):
    """The gameplay evidence document; contact sheets go below ``output``/samples when it is given. ``unity_reader`` is
    the reason why Unity objects cannot be read here, or None."""
    from .scan import Scan, directory_digest

    terms = load_terms()
    evidence = Evidence()
    source = Path(source).expanduser().resolve()
    with Package(source) as package:
        scan = Scan(package, RemoteFiles(remote))
        sha = sha256_file(source) if source.is_file() else directory_digest(package)
        scan.inventory()
        scan.scripts()
        engine = (analysis or {}).get("engine", {}).get("value") or "unknown"
        if scan.unity_marked():
            scan.unity()
        else:
            scan.cocos()
            scan.game()
        work = Extraction(scan, analysis, terms, evidence)
        work.prepare_terms()
        if not scan.unity_marked() and scan.facts.get("cocos"):
            work.cocos()
        elif scan.unity_marked():
            need = "联网安装一次 UnityPy 后重新运行，或用 --screens 给出截图"
            if unity_reader is None and not importlib.util.find_spec("UnityPy"):
                # The command asks for the managed environment when the analysis names Unity; one of an earlier version may not.
                unity_reader = "给出的分析结果没有认出 Unity，所以没有启用读取它的 UnityPy"
                need = "用当前版本重新运行 grea analyze scan-package，再用新的分析结果运行一次"
            if unity_reader is None:
                version = (analysis or {}).get("engine", {}).get("version")
                work.unity(version if re.match(r"\d+\.\d+\.\d+", version or "") else None)
            else:
                work.coverage.append(dict(item="界面文字、图片和配置（Unity 资源内容）", reason=unity_reader, need=need))
        work.code()
        for member in package.members:  # loose pictures of engines without bundles (Laya, Egret, plain folders)
            if member.name.lower().endswith(IMAGES + COMPRESSED) and "/native/" not in "/" + member.path:
                part = part_of(member.path, terms["art"])
                work.pictures.setdefault(part, []).append((member.path, lambda member=member: member.read()))
                work.gpu_textures += member.name.lower().endswith(COMPRESSED)
        if work.gpu_textures and not texture_files.available():
            work.coverage.append(dict(item=f"包内图片（{work.gpu_textures} 张压缩贴图）", reason="解开这类贴图需要的组件没有装上",
                                      need="联网安装一次后重新运行，或用 --screens 给出截图"))
        tables = list(work.configs(configs))
        classes = work.class_names()
        document = assemble(work, tables, classes, screens, output, evidence, terms)
    document.update(contract=EVIDENCE_CONTRACT, greaVersion=__version__, generatedUtc=now(),
                    source=dict(name=source.name, sha256=sha, engine=engine))
    if analysis and analysis.get("source", {}).get("sha256") and analysis["source"]["sha256"] != sha:
        document["coverage"].insert(0, dict(item="分析结果与原包", reason="analysis.json 来自另一个原包", need="用同一个原包重新运行 scan-package"))
    return document


def assemble(work, tables, classes, screens, output, evidence, terms):
    cite = evidence.cite
    # Texts.
    by_asset, total, unique = [], 0, set()
    text_hits = {}
    for path, kind, texts, location in work.assets:
        total += len(texts)
        unique.update(texts)
        if texts and len(by_asset) < BUDGET["assets"]:
            by_asset.append(dict(asset=path, kind=kind, texts=list(dict.fromkeys(texts))[:BUDGET["texts_per_asset"]],
                                 evidence=[cite(location, work.asset_source, path)]))
    all_texts = ([(text, row["asset"]) for row in by_asset for text in row["texts"]] + list(work.code_strings)
                 + list(work.data_strings))
    for text, where in all_texts:
        for id in work.match_text(text):
            text_hits.setdefault(id, Counter())[text] += 1
    texts = dict(total=total, unique=len(unique), assets=sum(1 for row in by_asset), code=len(work.code_strings),
                 byAsset=by_asset, codeStrings=[text for text, _ in work.code_strings[:BUDGET["code_strings"]]],
                 data=work.data_texts, truncated=len(by_asset) >= BUDGET["assets"] or len(work.code_strings) > BUDGET["code_strings"],
                 evidence=sorted({id for row in by_asset[:5] for id in row["evidence"]}))
    # Terms over texts, classes, configs and asset paths.
    class_hits, config_hits, asset_hits = {}, {}, {}
    for name in classes:
        for id in work.match_name(name):
            class_hits.setdefault(id, []).append(name)
    for row in tables:
        for id in row.get("terms", []):
            config_hits.setdefault(id, []).append(row["name"])
    for path in dict.fromkeys(work.prefabs):
        for id in work.match_name(path):
            asset_hits.setdefault(id, []).append(path)
    found = []
    for row in terms["systems"]:
        id = row["id"]
        hits_text = text_hits.get(id, Counter())
        hits = sum(hits_text.values()) + len(class_hits.get(id, [])) + len(config_hits.get(id, [])) + len(asset_hits.get(id, []))
        if not hits:
            continue
        item = dict(id=id, name=row["name"], group=row["group"], hits=hits,
                    texts=[text for text, _ in hits_text.most_common(12)], classes=class_hits.get(id, [])[:16],
                    configs=config_hits.get(id, [])[:16], assets=asset_hits.get(id, [])[:16])
        item["evidence"] = [cite(f"class#{name}", "class-name") for name in item["classes"][:3]] + \
                           [cite(f"config#{name}", "config-name") for name in item["configs"][:3]] + \
                           [cite(f"asset#{path}", "asset-path") for path in item["assets"][:3]] + \
                           ([cite("texts#" + item["texts"][0], "interface-text")] if item["texts"] else [])
        found.append({key: value for key, value in item.items() if value not in ([], None)} | dict(evidence=item["evidence"]))
    # Products: rows with a price in real money, and rows of other tables that are bought through one of them.
    items, prices = [], {}
    for name, sheets, row in work.tables:
        for sheet, rows, ids in sheets:
            keys = {str(key).lower(): key for item in rows[:50] for key in item}
            allowed = PRICE_FIELDS if set(row.get("terms", [])) & MONEY_TERMS else MONEY_FIELDS
            price_key = next((keys[key] for key in allowed if key in keys), None)
            if not price_key:
                continue
            id_key = field(rows[0], ID_FIELDS)
            name_key = field(rows[0], NAME_FIELDS)
            for index, item in enumerate(rows[:BUDGET["products"]]):
                try:
                    price = float(item.get(price_key))
                except (TypeError, ValueError):
                    continue
                if price <= 0:
                    continue
                identity = str(item[id_key]) if id_key and id_key in item else ids[index] if ids else str(index)
                product = dict(id=identity, table=name, price=price, evidence=row["evidence"][:1])
                if sheet:
                    product["sheet"] = sheet
                if name_key and isinstance(item.get(name_key), str):
                    product["name"] = clean(item[name_key])[:60]
                if row.get("terms"):
                    product["kind"] = row["terms"][0]
                kind_key = field(item, ("type", "kind", "category", "charge_type"))
                if kind_key is not None:
                    product["fields"] = {str(kind_key): short(item[kind_key])}
                items.append(product)
                if id_key:
                    prices.setdefault(identity, price)
    for name, sheets, row in work.tables:
        for sheet, rows, ids in sheets:
            link = next((key for key in rows[0] if str(key).lower() in LINK_FIELDS), None) if rows else None
            if not link:
                continue
            name_key = field(rows[0], NAME_FIELDS)
            id_key = field(rows[0], ("id", "gift_id", "index"))
            for index, item in enumerate(rows[:BUDGET["products"]]):
                target = str(item.get(link))
                if target not in prices or field(item, PRICE_FIELDS):
                    continue
                identity = str(item[id_key]) if id_key and id_key in item else ids[index] if ids else str(index)
                product = dict(id=identity, table=name, price=prices[target],
                               charge=target, evidence=row["evidence"][:1])
                if sheet:
                    product["sheet"] = sheet
                label = next((item[key] for key in item if str(key).lower() in NAME_FIELDS + ("gift_name",) and isinstance(item[key], str)), None)
                if label:
                    product["name"] = clean(label)[:60]
                if row.get("terms"):
                    product["kind"] = row["terms"][0]
                items.append(product)
    points = Counter()
    examples = {}
    for text, _ in all_texts:
        for match in PRICE.finditer(text):
            value = float(match.group(1) or match.group(2))
            if 0 < value <= 10000:
                points[value] += 1
                examples.setdefault(value, [])
                if len(examples[value]) < 3 and text not in examples[value]:
                    examples[value].append(text)
    game = (work.analysis or {}).get("game") or {}
    apis = {kind: names for kind, names in ((game.get("platform") or {}).get("apis") or {}).items() if kind in ("支付", "广告", "分享", "登录")}
    sizes = Counter(row["table"] for row in items)
    items.sort(key=lambda row: -sizes[row["table"]])  # the main recharge table first
    # A pack bought through a priced row is the same purchase, so totals and tiers count the priced rows only.
    priced = [row for row in items if "charge" not in row]
    tiers = Counter(row["price"] for row in priced)
    products = dict(total=len(priced), linked=len(items) - len(priced), tiers=[dict(price=price, products=count) for price, count in sorted(tiers.items())],
                    items=items[:BUDGET["products"]], pricePoints=[dict(price=value, mentions=count, examples=examples[value])
                                                     for value, count in sorted(points.items(), key=lambda kv: (-kv[1], kv[0]))[:40]],
                    apis=apis)
    # Content.
    counts = []
    for name, sheets, row in work.tables:
        if row.get("topic") == "content":
            counts += numbered_content(name, sheets, row, {item["id"]: item["name"] for item in terms["systems"]})
    if not counts:
        # Without readable tables only the interface hints at the amount; such a text may be a placeholder.
        mentioned = {}
        for text, where in [(text, row["asset"]) for row in by_asset for text in row["texts"]] + list(work.code_strings):
            for number, unit in CHAPTER.findall(text):
                mentioned[unit] = max(mentioned.get(unit, 0), int(number))
        for unit, number in mentioned.items():
            counts.append(dict(id=f"text.{unit}", label="界面文字提到的最大编号", count=number, unit=unit, highest=number,
                               method=f"界面和代码文字里“第 N {unit}”的最大 N，可能是占位文字",
                               evidence=[cite(f"texts#第{number}{unit}", "interface-text")]))
    prefabs = list(dict.fromkeys(work.prefabs))
    if prefabs:
        counts.append(dict(id="prefabs", label="Prefab", count=len(prefabs), method="资源包和 Resources 清单里的 Prefab" if work.asset_source == "unity-object" else "资源包配置里的 Prefab 路径",
                           evidence=[cite("bundles#paths", "bundle-config")]))
    modes = []
    for row in terms["systems"]:
        if row["group"] != "content":
            continue
        assets = asset_hits.get(row["id"], [])
        names = class_hits.get(row["id"], [])
        if assets or names:
            modes.append(dict(id=row["id"], name=row["name"], prefabs=len(assets), assets=assets[:12], classes=names[:12],
                              evidence=[cite(f"asset#{path}", "asset-path") for path in assets[:2]]
                              + [cite(f"class#{name}", "class-name") for name in names[:2]]))
    # Art.
    labels = {"ui": "界面", "scene": "场景与背景", "icon": "图标", "character": "角色与立绘", "effect": "特效", "other": "其他"}
    samples = Path(output) / "samples" if output else None
    parts = []
    for part in ("ui", "scene", "icon", "character", "effect", "other"):
        rows = sorted(work.pictures.get(part, []), key=lambda item: item[0])
        if not rows:
            continue
        stats = picture_stats(rows, labels[part], part, samples / f"{part}.png" if samples else None)
        if stats:
            stats["evidence"] = [cite(f"pictures#{part}", "package-pictures", f"{len(rows)} 张")]
            parts.append(stats)
    shots = []
    for folder in screens or ():
        folder = Path(folder)
        shots += [(str(path), lambda path=path: path) for path in sorted(folder.rglob("*")) if path.suffix.lower() in IMAGES]
    screen_row = None
    if shots:
        screen_row = picture_stats(shots[:: max(1, len(shots) // BUDGET["screens"])], "截图", "screens",
                                   samples / "screens.png" if samples else None, screens=True)
        if screen_row:
            screen_row["images"] = len(shots)
            screen_row["evidence"] = [cite(str(folder), "screenshots") for folder in screens]
    blank = sum(row.get("placeholders", 0) for row in parts)
    if blank:
        work.limitations.append(f"抽样时遇到 {blank} 张 1×1 或 2×2 的空白占位图（给出的材料里没有原图），没有计入美术统计。")
    if undecoded := sum(getattr(work, "undecoded", {}).values()):
        work.limitations.append(f"抽样时有 {undecoded} 张图片解不开，用同类的下一张代替。")
    if not parts:
        work.coverage.append(dict(item="包内图片的美术统计", reason="给出的材料里没有能读的图片",
                                  need="用 --remote 给出远程资源，或用 --screens 给出截图"))
    if not screen_row:
        work.coverage.append(dict(item="截图的美术统计", reason="没有给出截图", need="用 --screens 给出界面截图或录屏关键帧目录"))
    status = "ok" if (by_asset or work.code_strings) else "not_checked"
    if status == "ok" and any(row["item"].startswith(("界面文字", "配置表内容")) for row in work.coverage):
        status = "partial"
    return dict(status=status, texts=texts, terms=sorted(found, key=lambda row: -row["hits"]), configs=dict(tables=tables),
                products=products, content=dict(counts=counts, modes=modes),
                art=dict(parts=parts, screens=screen_row), evidence=evidence.rows, coverage=work.coverage,
                limitations=["只读原包和给出的远程资源、截图与明文配置，不运行游戏。",
                             "系统词按通用词表匹配文字和名字，命中说明包里出现过，不说明系统已开放或被玩家使用。",
                             "从代码推出的配置字段是读取位置附近的属性名，可能混入别的对象的属性。",
                             *work.limitations])
