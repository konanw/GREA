using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using Ferry.Config;
using Ferry.Presentation;
using Ferry.Services;
using Grea.Game.Contracts;
using NUnit.Framework;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Tests
{
    // What the tables name exists: pictures, texts in both languages, letters in the fonts, and every field of every window.
    public sealed class ContentTests
    {
        readonly GameTables tables = Fixtures.Tables();
        static IContent Content => AssetDatabase.LoadAssetAtPath<ContentIndex>(Fixtures.Content + "ContentIndex.asset");
        static Dictionary<string, string> Labels(string language) { var table = (JsonObject)Json.Parse(Content.Text("Labels/" + language)); return table.Keys.ToDictionary(key => key, key => (string)table[key]); }

        [Test]
        public void Every_table_entry_has_its_pictures()
        {
            foreach (var one in tables.All.Crew) foreach (var key in new[] { "Crew/" + one.Id, "Crew/" + one.Id + "-back", "Skills/" + one.Id }) Assert.IsTrue(Content.Picture(key), key);
            foreach (var one in tables.All.Mists) Assert.IsTrue(Content.Picture((one.Trait == MistTrait.boss ? "Mists/boss-" : "Mists/") + one.Id), one.Id);
            foreach (var one in tables.All.Boons) Assert.IsTrue(Content.Picture("Boons/" + one.Icon), one.Id);
            foreach (var one in tables.All.Growth.Gear) Assert.IsTrue(Content.Picture("Gear/" + one.Id), one.Id);
            foreach (var one in tables.All.Store.Products) Assert.IsTrue(Content.Picture("Icons/" + one.Picture), one.Id);
        }

        [Test]
        public void Both_languages_have_every_text_with_the_same_places()
        {
            var zh = Labels("zh"); var en = Labels("en"); CollectionAssert.AreEquivalent(zh.Keys, en.Keys);
            foreach (var key in zh.Keys) CollectionAssert.AreEquivalent(Places(zh[key]), Places(en[key]), key);
            var needed = tables.All.Crew.SelectMany(one => new[] { "crew." + one.Id, "crew." + one.Id + ".about", "skill." + one.Id, "skill." + one.Id + ".about" }).Concat(tables.All.Mists.SelectMany(one => new[] { "mist." + one.Id, "mist." + one.Id + ".about" })).Concat(tables.All.Boons.Select(one => "boon." + one.Id)).Concat(tables.All.Growth.Gear.Select(one => "gear." + one.Id))
                .Concat(tables.All.Shop.Goods.Where(one => one.Rewards[0].Kind != RewardKind.tokens).Select(one => "goods." + one.Id)).Concat(tables.All.Store.Products.Select(one => "product." + one.Id)).Concat(Names<TestAnswer>("channel.")).Concat(Names<Stat>("stat.")).Concat(Names<GoalKind>("goal.")).Concat(Names<BoonTag>("tag.")).Concat(Names<PartId>("part.")).Concat(Names<GearSlot>("slot.")).Concat(Names<CrewRole>("role.")).Concat(new[] { "reward.coins", "reward.pearls", "reward.parts", "reward.tokens" });
            CollectionAssert.IsEmpty(needed.Where(key => !zh.ContainsKey(key)));
            foreach (var window in Enum.GetNames(typeof(WindowName))) foreach (var label in Content.Window(window + "Window").GetComponentsInChildren<UiLabel>(true)) Assert.IsTrue(zh.ContainsKey(label.key), window + " " + label.key);
        }
        static IEnumerable<string> Names<T>(string prefix) => Enum.GetNames(typeof(T)).Select(name => prefix + name);
        static string[] Places(string text) => Regex.Matches(text, @"\{\d\}").Cast<Match>().Select(one => one.Value).Distinct().ToArray();

        [Test]
        public void The_fonts_have_every_letter_of_the_texts([Values("FerrySans-Medium", "FerrySans-Heavy")] string name)
        {
            var font = AssetDatabase.LoadAssetAtPath<Font>(Fixtures.Content + "Fonts/" + name + ".ttf");
            // Unity falls back to fonts of the system, so ask for the glyphs of this file only.
            UnityEngine.TextCore.LowLevel.FontEngine.InitializeFontEngine(); Assert.AreEqual(UnityEngine.TextCore.LowLevel.FontEngineError.Success, UnityEngine.TextCore.LowLevel.FontEngine.LoadFontFace(font, 32));
            var missing = Labels("zh").Values.Concat(Labels("en").Values).SelectMany(text => text).Distinct().Where(letter => letter >= ' ' && (!UnityEngine.TextCore.LowLevel.FontEngine.TryGetGlyphIndex(letter, out uint glyph) || glyph == 0)).ToArray();
            CollectionAssert.IsEmpty(missing, "run examples/firefly-ferry/font.py");
        }

        [Test]
        public void Every_long_text_fits_its_place([Values("zh", "en")] string language)
        {
            var app = new App { Content = Content, Labels = new Localization(new[] { "zh", "en" }, one => Content.Text("Labels/" + one)) }; app.Labels.SetLanguage(language); app.Labels.Reload();
            var cut = new List<string>();
            void Fits(Text text, string words)
            {
                string plain = Regex.Replace(words, "<[^>]+>", ""); var settings = text.GetGenerationSettings(text.rectTransform.rect.size); settings.richText = false; settings.scaleFactor = 1; var lines = new TextGenerator();
                if (!lines.Populate(plain, settings) || lines.characterCountVisible < plain.Length) cut.Add(text.transform.root.name + "/" + text.name + ": " + plain);
            }
            T Window<T>(string name) where T : FerryWindow => Content.Window(name + "Window").GetComponent<T>();
            var card = Window<BoonWindow>("Boon").cards[0]; foreach (var one in tables.All.Boons) { Fits(card.title, app.T("boon." + one.Id)); Fits(card.detail, app.Effects(one.Effects)); }
            var dock = Window<DockWindow>("Dock"); foreach (var one in tables.All.Growth.Parts) Fits(dock.parts[0].detail, app.Effect(one.Stat, 130) + "\n" + app.T("dock.next", app.Effect(one.Stat, 140)));
            foreach (var one in tables.All.Growth.Gear) { Fits(dock.detail.title, app.T("gear." + one.Id)); Fits(dock.detail.detail, app.Effect(one.Stat, 88) + "\n" + app.T("dock.next", app.Effect(one.Stat, 88))); }
            var crew = Window<CrewWindow>("Crew"); foreach (var one in tables.All.Crew) { Fits(crew.about, app.T("crew." + one.Id + ".about")); Fits(crew.skillName, app.T("skill." + one.Id)); Fits(crew.skillText, app.T("skill." + one.Id + ".about", one.Power, one.Seconds)); Fits(crew.card.title, app.T("crew." + one.Id)); }
            var codex = Window<CodexWindow>("Codex"); foreach (var one in tables.All.Mists) Fits(codex.detail.detail, app.T("mist." + one.Id + ".about")); foreach (var one in tables.All.Boons) Fits(codex.detail.detail, app.Effects(one.Effects));
            var row = Window<TasksWindow>("Tasks").row; foreach (var one in tables.All.Goals.Achievements) { Fits(row.title, app.T("goal." + one.Goal, App.Number(one.Count))); Fits(row.detail, string.Join("  ", one.Rewards.Select(reward => app.RewardName(reward) + "×" + reward.Count))); }
            Fits(Window<PrivacyWindow>("Privacy").transform.Find("Safe/Body/Text").GetComponent<Text>(), app.T("privacy.text")); Fits(Window<SettleWindow>("Settle").hint, app.T("settle.hint")); Fits(Window<PrepareWindow>("Prepare").hint, app.T("prepare.endless.hint", 99));
            var product = Window<ShopWindow>("Shop").product; foreach (var one in tables.All.Store.Products) { Fits(product.title, app.T("product." + one.Id)); Fits(product.detail, one.Rewards.Count == 0 ? app.T("product." + one.Id + ".about") : string.Join("  ", one.Rewards.Select(reward => app.RewardName(reward) + "×" + App.Number(reward.Count)))); }
            Fits(product.count, app.T("store.once")); foreach (var key in new[] { "store.paying", "store.waiting", "store.note" }) Fits(Window<ShopWindow>("Shop").waiting, app.T(key, 12)); Fits(Window<ReviveWindow>("Revive").transform.Find("Safe/Body/Text").GetComponent<Text>(), app.T("revive.text"));
            Fits(Window<ChannelWindow>("Channel").transform.Find("Safe/Body/Note").GetComponent<Text>(), app.T("channel.note")); foreach (var one in Enum.GetNames(typeof(TestAnswer))) Fits(Window<ChannelWindow>("Channel").answer.GetComponentInChildren<Text>(), app.T("channel." + one));
            var cloud = Window<CloudWindow>("Cloud"); Fits(cloud.off.transform.Find("About").GetComponent<Text>(), app.T("cloud.about")); foreach (var key in new[] { "cloud.off", "cloud.on", "cloud.offline", "cloud.syncing", "cloud.refused" }) Fits(cloud.state, app.T(key)); Fits(cloud.saved, app.T("cloud.saved", "12-31 23:59"));
            var conflict = Window<ConflictWindow>("Conflict"); Fits(conflict.transform.Find("Safe/Body/Text").GetComponent<Text>(), app.T("conflict.text")); Fits(conflict.here.count, app.T("conflict.level", 10)); Fits(conflict.here.detail, app.T("conflict.stars", 30) + "\n" + app.T("reward.pearls") + " 99,999\n" + app.T("conflict.time", "12-31 23:59")); Fits(conflict.here.title, app.T("conflict.here"));
            var rank = Window<RankWindow>("Rank"); Fits(rank.mine, app.T("rank.mine", 12345) + "    " + app.T("battle.wave", 999)); Fits(rank.mine, app.T("rank.none")); Fits(rank.note, app.T("cloud.failed")); Fits(rank.row.title, app.T("cloud.name", "0000")); Fits(rank.row.detail, app.T("battle.wave", 999));
            CollectionAssert.IsEmpty(cut);
        }

        [Test]
        public void Every_window_is_complete([ValueSource(nameof(Windows))] string window)
        {
            var prefab = Content.Window(window + "Window"); foreach (var part in prefab.GetComponentsInChildren<MonoBehaviour>(true)) Assert.IsTrue(part, "a missing script in " + window);
            var view = prefab.GetComponent<FerryWindow>(); Assert.AreEqual(window + "Window", view.GetType().Name);
            foreach (var field in view.GetType().GetFields().Where(one => !one.IsStatic && one.Name != "body"))
            {
                var value = field.GetValue(view);
                if (value is UnityEngine.Object single) Assert.IsTrue(single, window + "." + field.Name); else if (value is UnityEngine.Object[] many) { Assert.IsNotEmpty(many, window + "." + field.Name); foreach (var one in many) Assert.IsTrue(one, window + "." + field.Name); } else Assert.IsNotNull(value, window + "." + field.Name);
            }
            foreach (var text in prefab.GetComponentsInChildren<Text>(true)) StringAssert.StartsWith("FerrySans", text.font.name, window + " " + text.name);
        }
        static string[] Windows => Enum.GetNames(typeof(WindowName));
    }
}
