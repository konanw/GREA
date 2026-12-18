"""Gameplay evidence and judgments (#26 phase 3) on self-made samples."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.analysis_gameplay import ANIMATIONS_DOCUMENT, EVIDENCE_DOCUMENT, JUDGMENTS_DOCUMENT, TERMS_DOCUMENT
from grea.features.analyze.gameplay import TERMS, load_terms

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
    "notCovered": [{"item": "付费深度", "reason": "没有实玩数据", "need": "付费账号录屏"}],
}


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
        self.assertEqual(metadata_strings(b"not metadata" * 10), [])
        package = samples.unity_apk(self.root / "unity.apk")
        scan = grea("analyze", "scan-package", "--source", package, "--output", self.root / "scan")
        receipt = grea("analyze", "gameplay-evidence", "--source", package, "--analysis", scan["result"]["analysis"],
                       "--output", self.root / "unity")
        self.assertIn(receipt["exit_code"], (1, 3), receipt)
        self.assertIn("Unity 界面文字和图片", [row["item"] for row in receipt["result"].get("coverage", [])] or
                      [row["item"] for row in json.loads(Path(receipt["result"]["gameplay"]).read_text(encoding="utf-8"))["coverage"]])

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
        for anchor in ('id="gameplay"', 'id="progression"', 'id="monetization"', 'id="art"'):
            self.assertIn(anchor, html)
        self.assertNotIn('id="competitors"', html)
        self.assertIn("程序统计", html)
        self.assertNotIn("pill judged", html)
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
        for text in ("分析判断", "测试分析者 · 2026-01-05", "放置卡牌 RPG", "推关卡", "ornate gold-trimmed", "data-copy",
                     'id="competitors"', "https://example.org/rank", "2026-01-05", "畅销榜第 30 名", "付费深度"):
            self.assertIn(text, html)
        self.assertNotIn("没有给出 judgments.json", html)
        self.assertNotIn("示例游戏", html)  # names are only for checking prompts
        markdown = Path(report["result"]["markdown"]).read_text(encoding="utf-8")
        self.assertIn("## 竞品", markdown)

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
        for text in ("动画示例", "角色 Spine", "共 1 个 Spine，示例 1 个", "共 2 个 Spine、1 个粒子 Prefab，示例 2 个", "spine/knight",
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
        self.assertIn("分析判断", html)
        self.assertNotIn("玩法、美术、商业化与竞品的分析判断", " ".join(receipt["result"]["notVerified"]))


if __name__ == "__main__":
    unittest.main()
