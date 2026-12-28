"""Gameplay evidence and judgments (#26 phase 3) on self-made samples."""

import copy
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.analysis_gameplay import ANIMATIONS_DOCUMENT, EVIDENCE_DOCUMENT, JUDGMENTS_DOCUMENT, TERMS_DOCUMENT
from grea.features.analyze import loops
from grea.features.analyze.gameplay import TERMS, load_terms
from grea.features.analyze.judgments import check

from . import samples
from .test_analysis import check_folder, grea

JUDGMENTS = {
    "contract": "grea-analysis-judgments/1", "analyst": "测试分析者", "judgedUtc": "2026-01-05", "names": ["示例游戏"],
    "genre": {"primary": "放置卡牌 RPG", "secondary": ["竞技"], "tags": ["竖屏"], "summary": "战斗自动进行，成长靠角色收集。"},
    "coreLoop": {"summary": "推关拿资源再养角色。", "steps": [{"name": "推关卡", "detail": "自动战斗"},
                                                       {"name": "养角色", "detail": "升级、升星"}]},
    "progression": {"summary": "角色升星为主线。", "lines": [{"name": "升星", "detail": "消耗碎片"}],
                    "currencies": [{"name": "钻石", "detail": "付费货币"}]},
    "monetization": {"summary": "首充和月卡拉首付。", "model": "内购为主", "systems": [{"name": "首充", "kind": "首充", "detail": "6 元"}]},
    "art": {"summary": "暖色描金界面。", "palette": ["#c23d1e", "#f9e4ae"],
            "parts": [{"part": "ui", "style": "描金边框", "prompt": "ornate gold-trimmed fantasy game UI panel, warm red and cream palette",
                       "negative": "photo, text"}]},
    "competitors": {"searched": "2026-01-05", "summary": "同类放置卡牌较多。", "items": [{
        "name": "某同类游戏", "developer": "某公司", "similarity": "同为放置卡牌", "difference": "题材不同",
        "market": {"rank": {"value": "畅销榜第 30 名", "source": 0, "asOf": "2026-01-04"}},
        "sources": [{"title": "榜单页面", "url": "https://example.org/rank", "accessed": "2026-01-05", "publisher": "示例榜单"}]}]},
    "overview": {"name": "示例游戏", "theme": "奇幻", "positioning": "靠收集角色变强的放置卡牌。", "gameplay": "自动战斗推关。",
                 "business": "卖礼包和月卡。", "verdict": "循环清楚，内容偏少。", "conclusions": ["主线短，靠竞技拉长。"]},
    "playLoop": {"nodes": [
        {"id": "push", "name": "推关卡", "kind": "core", "amount": "2 章", "detail": "自动战斗"}, {"id": "gain", "name": "领奖励", "kind": "core"},
        {"id": "grow", "name": "养角色", "kind": "core"}, {"id": "arena", "name": "竞技场", "kind": "outer", "detail": "和其他玩家对战"}],
        "links": [{"from": "push", "to": "gain", "label": "打赢"}, {"from": "grow", "to": "arena"},
                  {"from": "arena", "to": "grow", "detail": "荣誉换角色碎片"}]},
    "resourceLoop": {"nodes": [
        {"id": "stage", "name": "主线关卡", "kind": "play"}, {"id": "charge", "name": "充值", "kind": "pay", "amount": "6 元起"},
        {"id": "gem", "name": "钻石", "kind": "resource"}, {"id": "ticket", "name": "招募券", "kind": "resource"},
        {"id": "draw", "name": "招募角色", "kind": "sink"}],
        "links": [{"from": "stage", "to": "gem", "kind": "produce", "detail": "首次通关"}, {"from": "charge", "to": "gem", "kind": "produce"},
                  {"from": "gem", "to": "ticket", "kind": "exchange"}, {"from": "ticket", "to": "draw", "kind": "consume", "detail": "一张一次"},
                  {"from": "draw", "to": "stage", "kind": "back"}]},
    "content": {"summary": "主线加竞技。", "systems": [{"name": "主线", "kind": "stage", "amount": "2 章", "detail": "十二关"},
                                                {"name": "好友", "kind": "social", "detail": "互赠体力"}]},
    "highlights": {"strengths": [{"name": "上手快", "detail": "第一关就能抽角色"}], "weaknesses": [{"name": "内容少", "detail": "只有两章"}],
                   "lessons": [{"name": "券换抽", "detail": "钻石先换券再抽"}]},
    "notCovered": [{"item": "付费深度", "reason": "没有实玩数据", "need": "付费账号录屏"}],
}


def sections(html):
    return re.findall(r'<section id="([^"]+)"', html)


class Loops(unittest.TestCase):
    """The diagrams at their limits: nodes stay inside the picture and never cover each other."""

    def boxes(self, svg):
        return [tuple(map(float, row)) for row in re.findall(
            r'<g class="node[^>]*><rect x="([-\d.]+)" y="([-\d.]+)" width="([-\d.]+)" height="([-\d.]+)"', svg)]

    def check(self, html, nodes):
        for svg in re.findall(r"<svg.*?</svg>", html, re.S):
            width, height = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg).groups())
            boxes = self.boxes(svg)
            self.assertEqual(len(boxes), nodes)
            for index, (x, y, w, h) in enumerate(boxes):
                self.assertTrue(x >= 0 and y >= 0 and x + w <= width and y + h <= height + 1, (x, y, w, h, width, height))
                for a, b, c, d in boxes[index + 1:]:
                    self.assertFalse(x < a + c and a < x + w and y < b + d and b < y + h, "two nodes overlap")
            self.assertNotIn("nan", svg)

    def test_play_loop_of_every_size(self):
        for core in range(3, 9):
            for outer in (0, 1, 5, 10):
                nodes = [dict(id=f"c{index}", name=f"核心步骤{index}", kind="core") for index in range(core)]
                nodes += [dict(id=f"o{index}", name="名字很长的外围玩法一二三四五六", kind="outer", amount="100 层") for index in range(outer)]
                links = [{"from": f"o{index}", "to": f"c{index * 3 % core}"} for index in range(outer)]
                links += [{"from": f"c{index % core}", "to": f"o{index}"} for index in range(outer)]
                spec = dict(nodes=nodes, links=links)
                with self.subTest(core=core, outer=outer):
                    self.assertIsNone(loops.problem("playLoop", spec))
                    self.check(loops.play(spec)[0], core + outer)

    def test_resource_loop_of_every_size(self):
        for left, middle, right in ((1, 1, 1), (9, 2, 5), (4, 9, 9)):
            nodes = [dict(id=f"p{index}", name="产出玩法", kind="pay" if index == 8 else "play") for index in range(left)]
            nodes += [dict(id=f"r{index}", name=f"资源{index}", kind="resource") for index in range(middle)]
            nodes += [dict(id=f"s{index}", name="消耗", kind="sink") for index in range(right)]
            links = [{"from": f"p{index % left}", "to": f"r{index % middle}", "kind": "produce"} for index in range(max(left, middle))]
            links += [{"from": f"r{index % middle}", "to": f"s{index % right}", "kind": "consume"} for index in range(max(middle, right))]
            links += [{"from": f"s{index}", "to": "p0", "kind": "back"} for index in range(right)]
            spec = dict(nodes=nodes, links=links)
            with self.subTest(left=left, middle=middle, right=right):
                self.assertIsNone(loops.problem("resourceLoop", spec))
                self.check(loops.resources(spec)[0], left + middle + right)

    def test_every_broken_diagram_is_named(self):
        """What the analyst can get wrong, and the words of the message that says it."""
        play, resource = JUDGMENTS["playLoop"], JUDGMENTS["resourceLoop"]
        self.assertIsNone(loops.problem("playLoop", play))
        self.assertIsNone(loops.problem("resourceLoop", resource))

        def node(id, kind):
            return dict(id=id, name=id, kind=kind)

        def outer(count):
            rows = [f"o{index}" for index in range(count)]
            return dict(nodes=play["nodes"][:3] + [node(id, "outer") for id in rows], links=[{"from": id, "to": "grow"} for id in rows])

        cases = (
            ("playLoop", dict(play, nodes=play["nodes"] + [play["nodes"][0]]), "share an id"),
            ("playLoop", dict(play, links=play["links"] + [{"from": "arena", "to": "shop"}]), "does not exist: shop"),
            ("playLoop", dict(play, nodes=play["nodes"][1:], links=play["links"][1:]), "3 to 8 core nodes"),
            ("playLoop", dict(play, nodes=play["nodes"] + [node(f"c{index}", "core") for index in range(6)]), "3 to 8 core nodes"),
            ("playLoop", outer(loops.OUTER + 1), "At most 10 outer nodes"),
            ("playLoop", dict(play, links=play["links"][:2]), "arena has no link back"),
            ("resourceLoop", dict(resource, links=resource["links"] + [{"from": "gem", "to": "stage", "kind": "produce"}]), "produce link cannot join gem and stage"),
            ("resourceLoop", dict(resource, links=resource["links"] + [{"from": "draw", "to": "charge", "kind": "back"}]), "back link cannot join"),
            ("resourceLoop", dict(resource, nodes=[row for row in resource["nodes"] if row["kind"] != "sink"], links=resource["links"][:3]), "nodes of kind sink"),
            ("resourceLoop", dict(resource, nodes=resource["nodes"] + [node(f"r{index}", "resource") for index in range(9)]), "nodes of kind resource"),
            ("resourceLoop", dict(resource, nodes=resource["nodes"] + [node("idle", "play")]), "without a link: idle"))
        for name, spec, words in cases:
            with self.subTest(words):
                self.assertIn(words, loops.problem(name, spec) or "nothing wrong")
                with self.assertRaisesRegex(Exception, re.escape(words)) as raised:
                    check(dict(JUDGMENTS, **{name: spec}))
                self.assertIn("LOOP_INVALID", repr(vars(raised.exception)) + str(raised.exception))

    def test_the_example_of_the_skill_is_valid(self):
        text = (samples.ROOT / "plugin/skills/grea-analyze/references/玩法美术与商业化分析.md").read_text(encoding="utf-8")
        example = json.loads(text[text.index("```json") + 7:text.index("```", text.index("```json") + 7)])
        check(example)
        self.assertTrue({"overview", "playLoop", "resourceLoop"} <= set(example))

    def test_long_names_are_cut(self):
        self.assertEqual(loops.wrap("一二三四五六七八", 48, 12), ["一二三四", "五六七八"])
        self.assertEqual(loops.wrap("一二三四五六七八九", 48, 12), ["一二三四", "五六七…"])


class Gameplay(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_terms_follow_their_schema(self):
        terms = load_terms()
        Draft202012Validator(TERMS_DOCUMENT).validate(terms)
        ids = [row["id"] for row in terms["systems"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(TERMS.is_file())

    def test_unity_code_strings(self):
        from grea.features.analyze.gameplay import metadata_strings

        raw = samples.metadata_v29(["Player"], data="Start首充礼包OK月卡30天".encode())
        self.assertEqual(metadata_strings(raw), ["首充礼包", "月卡30天"])
        exact = samples.metadata_v29(["Player"], strings_of=["首充礼包", "log: ok", "月卡", "每日商店 {0}"])
        self.assertEqual(metadata_strings(exact), ["首充礼包", "月卡", "每日商店 {0}"])  # not run together
        self.assertEqual(metadata_strings(b"not metadata" * 10), [])
        package = samples.unity_apk(self.root / "unity.apk")
        scan = grea("analyze", "scan-package", "--source", package, "--output", self.root / "scan")
        receipt = grea("analyze", "gameplay-evidence", "--source", package, "--analysis", scan["result"]["analysis"],
                       "--output", self.root / "unity")
        self.assertIn(receipt["exit_code"], (1, 3), receipt)
        document = json.loads(Path(receipt["result"]["gameplay"]).read_text(encoding="utf-8"))
        # The objects of this sample are empty; what could not be read is said, and the code strings are still there.
        self.assertTrue(any("没有读出" in row["item"] for row in document["coverage"]), document["coverage"])

    def test_a_package_that_is_one_bundle_is_read(self):
        package = self.root / "shop"  # config.json, import and native lie at the top
        samples.shutil.copytree(Path(__file__).parents[3] / "examples/cocos-shop", package)
        scan = grea("analyze", "scan-package", "--source", package, "--output", self.root / "scan")
        receipt = grea("analyze", "gameplay-evidence", "--source", package, "--analysis", scan["result"]["analysis"], "--output", self.root / "gameplay")
        document = json.loads(Path(receipt["result"]["gameplay"]).read_text(encoding="utf-8"))
        self.assertGreater(document["texts"]["total"], 0, receipt)

    def evidence(self):
        package, cache, screens, configs = samples.gameplay_game(self.root / "game")
        scan = grea("analyze", "scan-package", "--source", package, "--remote", cache, "--output", self.root / "scan")
        analysis = scan["result"]["analysis"]
        receipt = grea("analyze", "gameplay-evidence", "--source", package, "--analysis", analysis, "--screens", screens,
                       "--configs", configs, "--output", self.root / "gameplay")
        return analysis, receipt

    def test_extract_report_and_judgments(self):
        analysis, receipt = self.evidence()
        self.assertEqual(receipt["exit_code"], 1, receipt)  # one declared config is encoded
        path = Path(receipt["result"]["gameplay"])
        document = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator(EVIDENCE_DOCUMENT).validate(document)
        texts = document["texts"]
        self.assertEqual((texts["total"], texts["assets"]), (6, 2))
        self.assertEqual({row["asset"] for row in texts["byAsset"]}, {"ui/shop/shop_view", "ui/arena/arena_view"})
        self.assertIn("首充送豪华礼包", texts["codeStrings"])
        self.assertIn("观看视频", texts["codeStrings"])  # escaped literals are read as text
        terms = {row["id"]: row for row in document["terms"]}
        for id in ("first-charge", "month-card", "vip", "arena", "rewarded-ads", "premium-currency"):
            self.assertIn(id, terms)
        self.assertIn("MonthlyCardView", terms["month-card"]["classes"])
        self.assertIn("ui/arena/arena_view", terms["arena"]["assets"])
        tables = {row["name"]: row for row in document["configs"]["tables"]}
        self.assertEqual((tables["item_cfg"]["format"], tables["item_cfg"]["rows"], tables["item_cfg"]["fields"]), ("json", 2, ["name", "type"]))
        self.assertEqual((tables["hero_cfg"]["format"], tables["hero_cfg"]["fieldsFrom"]), ("encoded", "code"))
        self.assertIn("star_max", tables["hero_cfg"]["fields"])
        self.assertEqual((tables["charge_cfg"]["format"], tables["charge_cfg"]["topic"]), ("decoded", "monetization"))
        products = document["products"]
        self.assertEqual([(row["table"], row["id"], row["price"]) for row in products["items"]],
                         [("charge_cfg", "101", 6.0), ("charge_cfg", "102", 30.0), ("gift_cfg", "7", 30.0)])
        self.assertEqual((products["items"][2]["charge"], products["items"][2]["name"]), ("102", "成长礼包"))
        self.assertEqual((products["total"], products["linked"], products["tiers"]),
                         (2, 1, [dict(price=6.0, products=1), dict(price=30.0, products=1)]))
        self.assertEqual((tables["charge_cfg"]["sheets"], tables["charge_cfg"]["rows"]), (2, 3))
        self.assertEqual({row["price"] for row in products["pricePoints"]}, {6.0, 30.0})
        self.assertEqual(products["apis"]["支付"], ["requestMidasPayment"])
        counts = {row["id"]: row["count"] for row in document["content"]["counts"]}
        self.assertEqual(counts, {"table.stage_cfg.1.章": 2, "table.stage_cfg.2.关": 12, "prefabs": 2})
        chapters = next(row for row in document["content"]["counts"] if row["unit"] == "章")
        self.assertEqual((chapters["entries"], chapters["highest"]), (12, 2))  # twelve stages below two chapters
        self.assertIn("arena", [row["id"] for row in document["content"]["modes"]])
        parts = {row["id"]: row for row in document["art"]["parts"]}
        self.assertEqual(set(parts), {"ui", "icon", "character", "scene"})  # the only effect picture is a blank 1×1 placeholder
        self.assertEqual(parts["character"]["size"], [512, 768])
        # Pictures of the bundle in the package and of the remote bundle are both read.
        self.assertEqual((parts["icon"]["images"], parts["icon"]["sampled"]), (2, 2))
        self.assertEqual(parts["icon"]["transparent"], 0.5)  # one of the two is half-transparent, which counts as see-through
        self.assertTrue((path.parent / "samples" / parts["ui"]["sheet"]).is_file())
        screens = document["art"]["screens"]
        self.assertEqual((screens["images"], screens["resolutions"]), (2, {"75x133": 2}))
        self.assertIn("配置表内容（1 张编码过）", [row["item"] for row in document["coverage"]])
        ids = {row["id"] for row in document["evidence"]}
        self.assertTrue(all(set(row["evidence"]) <= ids for row in document["terms"]))

        # The report without judgments: counted facts only, the judgments listed as not covered.
        report = grea("analyze", "report", "--analysis", analysis, "--gameplay", path, "--output", self.root / "r1")
        self.assertEqual(report["exit_code"], 0, report)
        html = check_folder(self, dict(folder=Path(report["result"]["report"]).parent, index=report["result"]["report"],
                                       zip=report["result"]["zip"]))
        # It says so on the first page, with the next steps, and does not pass for a game analysis.
        self.assertEqual(sections(html), ["overview", "content", "progression", "monetization", "art", "appendix", "platform", "stack", "game", "scale",
                                          "systems", "products", "picture-figures", "not-covered"])
        markdown = Path(report["result"]["markdown"]).read_text(encoding="utf-8")
        for text in ("只有技术统计，游戏分析未完成", "grea analyze report --analysis analysis.json --gameplay gameplay-evidence.json --judgments judgments.json"):
            self.assertIn(text, html)
            self.assertIn(text, markdown)
        self.assertIn("技术统计</h1>", html)
        self.assertNotIn("游戏分析报告</div>", html)
        self.assertNotIn("玩法循环图", html[:html.index('id="not-covered"')])
        self.assertIn("程序统计", html)
        self.assertIn("没有给出 judgments.json", html)
        for text in ("2 章，12 条", "12 关", "第 12 关", "包里与各系统相关的文字、类和配置"):
            self.assertIn(text, html)
        self.assertNotIn("命中", html + Path(report["result"]["markdown"]).read_text(encoding="utf-8"))
        # Plain tables were given: the page says so, and only the table that is still encoded is listed as not covered.
        self.assertIn("另外给出了 4 张明文配置表", html)
        closing = html[html.index('id="not-covered"'):]
        self.assertIn("配置表内容（1 张编码过）", closing)
        self.assertNotIn("配置内容（", closing)
        self.assertIn("assets/gameplay/ui.png", html)
        for word in ("依据", "置信度", "证据"):
            self.assertNotIn(word, html)

        # With judgments: marked as judgments, with who and when; competitors with sources and dates.
        judgments = copy.deepcopy(JUDGMENTS)
        judgments["genre"]["evidence"] = [document["terms"][0]["evidence"][0]]
        judgments["gameplayEvidence"] = {"sha256": samples.digest(path)}
        Draft202012Validator(JUDGMENTS_DOCUMENT).validate(judgments)
        file = self.root / "judgments.json"
        file.write_text(json.dumps(judgments, ensure_ascii=False), encoding="utf-8")
        report = grea("analyze", "report", "--analysis", analysis, "--gameplay", path, "--judgments", file, "--output", self.root / "r2")
        self.assertEqual(report["exit_code"], 0, report)
        html = check_folder(self, dict(folder=Path(report["result"]["report"]).parent, index=report["result"]["report"],
                                       zip=report["result"]["zip"]))
        order = ["overview", "gameplay", "content", "progression", "monetization", "art", "competitors", "highlights", "appendix", "technical",
                 "platform", "stack", "game", "scale", "systems", "products", "picture-figures", "not-covered"]
        self.assertEqual(sections(html), order)
        self.assertNotIn("只有技术统计", html)
        # The first page answers what it is, how it plays, how it earns and how good it is, before any technical word.
        first = html[html.index("<header"):html.index('id="gameplay"')]
        for text in ("<h1>示例游戏</h1>", "靠收集角色变强的放置卡牌。", "自动战斗推关。", "卖礼包和月卡。", "循环清楚，内容偏少。", "单笔价格", "主要结论"):
            self.assertIn(text, first)
        for text in ("Prefab", "Spine", "Cocos", "包体", "消息"):
            self.assertNotIn(text, first)
        # Table, class and interface names are in the appendix only, and nothing the package gave is lost.
        main, appendix = html[html.index("<header"):html.index('id="appendix"')], html[html.index('id="appendix"'):]
        for text in ("charge_cfg", "MonthlyCardView", "requestMidasPayment", "相关 Prefab", "product-table", "配置表（按主题）"):
            self.assertNotIn(text, main)
            self.assertIn(text, appendix)
        for text in ("测试分析者", "放置卡牌 RPG", "推关卡", "ornate gold-trimmed", "data-copy",
                     'id="competitors"', "https://example.org/rank", "2026-01-05", "畅销榜第 30 名", "付费深度"):
            self.assertIn(text, html)
        self.assertNotIn("没有给出 judgments.json", html)
        markdown = Path(report["result"]["markdown"]).read_text(encoding="utf-8")
        titles = [line[3:] for line in markdown.splitlines() if line.startswith("## ")]
        self.assertEqual(titles, ["概览与结论", "核心玩法与循环", "内容与系统", "养成与数值", "商业化", "美术与界面", "竞品对比",
                                  "亮点、不足与可借鉴之处", "技术附录", "运行信息"])
        # Both diagrams: drawn for wide and narrow boxes, with notes, and as tables for print and Markdown.
        self.assertEqual((html.count('class="viz loop-svg for-wide"'), html.count('class="viz loop-svg for-narrow"')), (2, 2))
        for text in ('data-node="arena"', 'data-from="arena" data-to="grow"', "接回 养角色", "荣誉换角色碎片", 'class="link pay"', 'class="link back"'):
            self.assertIn(text, html)
        for text in ("### 玩法循环图", "| 竞技场 | 外围玩法 | 养角色 | 养角色 | 和其他玩家对战 |", "### 资源产出与消耗循环图", "| 钻石 | 主线关卡、充值 | 招募券 |  |"):
            self.assertIn(text, markdown)

        # Judgments of an earlier version have none of the new parts: the page leaves them out, without empty columns.
        earlier = {key: value for key, value in judgments.items() if key not in ("overview", "playLoop", "resourceLoop", "content", "highlights")}
        file.write_text(json.dumps(earlier, ensure_ascii=False), encoding="utf-8")
        report = grea("analyze", "report", "--analysis", analysis, "--gameplay", path, "--judgments", file, "--output", self.root / "r3")
        self.assertEqual(report["exit_code"], 0, report)
        html = Path(report["result"]["report"]).read_text(encoding="utf-8")
        self.assertEqual(sections(html), [name for name in order if name != "highlights"])
        self.assertIn("<h1>放置卡牌 RPG</h1>", html)
        self.assertIn('class="flow"', html)  # the steps are drawn plainly
        self.assertNotIn('class="loop"><div', html)
        self.assertNotIn("总体评价</span>", html)
        self.assertNotIn("示例游戏", html)  # names are only for checking prompts

        def rejected(change, code):
            broken = copy.deepcopy(judgments)
            change(broken)
            target = self.root / f"{code}.json"
            target.write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
            result = grea("analyze", "report", "--analysis", analysis, "--gameplay", path, "--judgments", target,
                          "--output", self.root / f"out-{code}")
            self.assertNotEqual(result["exit_code"], 0)
            self.assertIn(code, json.dumps(result, ensure_ascii=False))

        rejected(lambda value: value["genre"].update(evidence=["g99999"]), "JUDGMENT_EVIDENCE_UNKNOWN")
        rejected(lambda value: value["art"]["parts"][0].update(prompt="in the style of 示例游戏"), "PROMPT_NAMES_WORK")
        rejected(lambda value: value["art"]["parts"][0].update(prompt="like 某同类游戏 menus"), "PROMPT_NAMES_WORK")
        rejected(lambda value: value["competitors"]["items"][0]["market"]["rank"].update(source=3), "MARKET_FIGURE_SOURCE")
        rejected(lambda value: value.update(gameplayEvidence={"sha256": "0" * 64}), "JUDGMENT_EVIDENCE_STALE")
        rejected(lambda value: value.update(gameplayEvidence={"source": "0" * 64}), "JUDGMENT_EVIDENCE_STALE")
        rejected(lambda value: value["competitors"]["items"][0].update(sources=[]), "minItems")
        rejected(lambda value: value["playLoop"]["links"].pop(), "LOOP_INVALID")  # the arena no longer leads back
        rejected(lambda value: value["resourceLoop"]["links"][0].update(to="nothing"), "LOOP_INVALID")
        rejected(lambda value: value["resourceLoop"]["links"][0].update(kind="consume"), "LOOP_INVALID")

    @unittest.skipIf(os.name == "nt", "The stand-in editor is a script with a #! line, which Windows cannot start")
    def test_animations_are_played_into_gifs_for_the_report(self):
        package, cache, _, _ = samples.gameplay_game(self.root / "game")
        scan = grea("analyze", "scan-package", "--source", package, "--remote", cache, "--output", self.root / "scan")
        analysis = scan["result"]["analysis"]
        project = samples.animated_project(self.root / "Project")
        before = sorted(path.relative_to(project).as_posix() for path in project.rglob("*"))
        editor = samples.animations_editor(self.root)
        receipt = grea("analyze", "animation-previews", "--source", package, "--analysis", analysis, "--project", project,
                       "--editor-path", editor, "--output", self.root / "a")
        self.assertEqual(receipt["exit_code"], 0, receipt)
        path = Path(receipt["result"]["animations"])
        document = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator(ANIMATIONS_DOCUMENT).validate(document)
        self.assertEqual({(row["path"], row["kind"], row["part"]) for row in document["items"]},
                         {("main/spine/knight/knight", "spine", "character"), ("main/spine/boom/boom", "spine", "effect"),
                          ("Assets/Effects/Spark.prefab", "particles", "effect")})
        self.assertEqual(document["totals"], dict(spine=3, particles=1, character=1, effect=2))
        self.assertEqual([row["code"] for row in document["followUps"]], ["ANIMATIONS_STILL"])  # one never moves
        from PIL import Image
        for row in document["items"]:
            with Image.open(path.parent / row["gif"]) as image:
                self.assertEqual((image.format, image.n_frames, image.info["loop"]), ("GIF", 10, 0))  # two empty frames are cut
                self.assertLess(max(image.size), 261)
        # Nothing but the document, the log and the previews stays, and the project is untouched.
        self.assertEqual(sorted(item.name for item in (path.parent / "gifs").iterdir()),
                         sorted(Path(row[key]).name for row in document["items"] for key in ("gif", "still")))
        self.assertFalse((path.parent / "project").exists() or (path.parent / "frames").exists())
        self.assertEqual(sorted(item.relative_to(project).as_posix() for item in project.rglob("*")), before)

        report = grea("analyze", "report", "--analysis", analysis, "--animations", path, "--output", self.root / "r")
        self.assertEqual(report["exit_code"], 0, report)
        html = check_folder(self, dict(folder=Path(report["result"]["report"]).parent, index=report["result"]["report"],
                                       zip=report["result"]["zip"]))
        for text in ("动画示例", "全部 1 个，示例 1 个", "全部 3 个，示例 2 个", "共 3 个 Spine、1 个粒子 Prefab", "spine/knight",
                     "prefers-reduced-motion: reduce", "idle、attack"):
            self.assertIn(text, html)
        self.assertEqual(html.count('.gif" loading="lazy"'), 3)

        # A runtime of another version cannot read the package's skeletons: said so, not failed.
        other = samples.animated_project(self.root / "Other", runtime="3.8.99")
        receipt = grea("analyze", "animation-previews", "--source", package, "--analysis", analysis, "--project", other,
                       "--editor-path", editor, "--output", self.root / "b")
        self.assertEqual([row["kind"] for row in json.loads(Path(receipt["result"]["animations"]).read_text(encoding="utf-8"))["items"]], ["particles"])
        self.assertEqual((receipt["exit_code"], receipt["result"]["coverage"][0]["item"]), (1, "Spine 动画示例（3 个）"))

        # A project saved with another Unity version is not opened, not even in a copy.
        (other / "ProjectSettings").mkdir()
        (other / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 2022.3.0f1\n", encoding="utf-8")
        receipt = grea("analyze", "animation-previews", "--source", package, "--analysis", analysis, "--project", other,
                       "--editor-path", editor, "--output", self.root / "c")
        self.assertEqual((receipt["exit_code"], receipt["result"]["reason"]["code"]), (3, "UNITY_PROJECT_VERSION"), receipt)
        self.assertFalse((self.root / "c/project").exists())

        plan = grea("workflow", "analyze", "--source", package, "--remote", cache, "--project", project, "--output", self.root / "run", "--dry-run")
        self.assertEqual([row["id"] for row in plan["result"]["steps"]], ["scan", "captures", "gameplay", "animations", "report"])

    def test_samples_are_spread_over_folders(self):
        from grea.features.analyze.animations import folder_group, is_character, spread

        rows = [f"b/hero/{n:03d}/s" for n in range(100)] + [f"b/buff/{n}/s" for n in range(4)]
        order = spread(rows, folder_group)
        self.assertEqual(sorted(order), sorted(rows))
        first = order[:8]
        self.assertTrue(1 <= sum("/buff/" in row for row in first) <= 3, first)
        heroes = sorted(int(row.split("/")[2]) for row in first if "/hero/" in row)
        self.assertGreater(heroes[-1] - heroes[0], 50)
        self.assertTrue(is_character("xidle") and is_character("walk attack"))
        self.assertFalse(is_character("work hit") or is_character("play"))

    def test_price_rows_add_up_to_the_total(self):
        from grea.features.analyze.gameplay_report import price_tiers

        products = dict(total=1003, tiers=[dict(price=6.0, products=600), dict(price=30.0, products=400), dict(price=998.0, products=1),
                                           dict(price=50000.0, products=2)])
        rows = price_tiers(products)
        self.assertEqual(rows, [("¥6", 600), ("¥30", 400), ("¥50,000", 2), ("其他 1 档（最高 ¥998）", 1)])
        products["total"], products["tiers"][0]["products"] = 2003, 1600
        rows = price_tiers(products)
        self.assertEqual(rows[-1], ("其他 2 档（最高 ¥50,000）", 3))
        self.assertEqual(sum(count for _, count in rows), products["total"])

    def test_without_tables_the_interface_texts_hint_at_the_amount(self):
        package, cache, _, _ = samples.gameplay_game(self.root / "game")
        scan = grea("analyze", "scan-package", "--source", package, "--remote", cache, "--output", self.root / "scan")
        receipt = grea("analyze", "gameplay-evidence", "--source", package, "--analysis", scan["result"]["analysis"], "--output", self.root / "g")
        document = json.loads(Path(receipt["result"]["gameplay"]).read_text(encoding="utf-8"))
        rows = [row for row in document["content"]["counts"] if row.get("unit")]
        self.assertEqual([(row["unit"], row["count"], row["label"]) for row in rows], [("章", 12, "界面文字提到的最大编号")])

    def test_workflow_runs_the_gameplay_step(self):
        package, cache, screens, configs = samples.gameplay_game(self.root / "game")
        judgments = self.root / "judgments.json"
        # Pinned to the package, so the judgments stay valid when the flow extracts the evidence again.
        pinned = dict(JUDGMENTS, gameplayEvidence={"source": samples.digest(package) if package.is_file() else None})
        if not package.is_file():
            from grea.features.analyze.package_reader import Package
            from grea.features.analyze.scan import directory_digest
            with Package(package) as opened:
                pinned["gameplayEvidence"]["source"] = directory_digest(opened)
        judgments.write_text(json.dumps(pinned, ensure_ascii=False), encoding="utf-8")
        plan = grea("workflow", "analyze", "--source", package, "--remote", cache, "--screens", screens, "--judgments", judgments,
                    "--output", self.root / "run", "--dry-run")
        steps = {row["id"]: row["command"] for row in plan["result"]["steps"]}
        self.assertEqual(list(steps), ["scan", "gameplay", "report"])
        self.assertIn("--screens", steps["gameplay"])
        self.assertIn("--judgments", steps["report"])
        receipt = grea("workflow", "analyze", "--source", package, "--remote", cache, "--screens", screens, "--judgments", judgments,
                       "--output", self.root / "run")
        self.assertEqual((receipt["exit_code"], receipt["result"]["status"]), (0, "ok"), receipt)
        html = Path(receipt["result"]["product"]["path"]).read_text(encoding="utf-8")
        self.assertIn("游戏分析报告</div>", html)
        self.assertNotIn("玩法、美术、商业化与竞品的分析判断", " ".join(receipt["result"]["notVerified"]))


if __name__ == "__main__":
    unittest.main()
