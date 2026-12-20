using System;
using System.Collections.Generic;
using System.Linq;
using Ferry.Config;
using Ferry.Player;
using Ferry.Gameplay;
using Ferry.Presentation;
using Ferry.Services;
using GreaDevelopment.Steps;
using Grea.Game.Contracts;
using UnityEngine;

namespace Ferry.Tests
{
    // The game's side of GREA's step runner (added by create.py --tests): finds windows by name, reads the account, and plays levels through the same buttons
    // a player uses. FERRY_SPEED runs battles faster.
    sealed class FerrySteps : GreaStepExtension
    {
        App found;
        static FerryBootstrap Boot => UnityEngine.Object.FindFirstObjectByType<FerryBootstrap>();
        App App => found ??= Boot?.App;
        PlayerState State => App?.Session.State;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void Install()
        {
            if (string.IsNullOrEmpty(Environment.GetEnvironmentVariable("GREA_STEPS_SCENARIO"))) return;
            var steps = new FerrySteps();
            GreaStepRunner.Register(steps);
            BattleWindow.Tick = steps.Pilot;
        }

        static float Speed => float.TryParse(Environment.GetEnvironmentVariable("FERRY_SPEED"), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out float speed) ? speed : 1;

        // ---- windows ----

        // "Toast" is the short message while it is seen, "Failure" the words of a game that could not start.
        public override GameObject ResolveRoot(string name) => name == "Failure" ? Boot.failure.gameObject.activeInHierarchy ? Boot.failure.gameObject : null : name == "Toast" ? (App != null && App.Toast.group.alpha > .3f ? App.Toast.gameObject : null) : Windows().FirstOrDefault(one => one.name.StartsWith(name + "_", StringComparison.Ordinal) && one.name.EndsWith("_OPEN", StringComparison.Ordinal));

        IEnumerable<GameObject> Windows()
        {
            if (App == null) yield break;
            App.BattleSpeed = Speed;
            foreach (Transform child in UnityEngine.Object.FindFirstObjectByType<FerryBootstrap>().windowLayer) if (child.gameObject.activeInHierarchy && child.GetComponent<FerryWindow>()) yield return child.gameObject;
        }

        // Popups to close when no rule knows them; the flow "levels" works in the others itself.
        static readonly string[] Worked = { "HomeWindow", "BattleWindow", "PrepareWindow", "DockWindow", "CrewWindow" };
        public override IEnumerable<GameObject> OpenWindows() => Windows().Where(one => !Worked.Any(name => one.name.StartsWith(name + "_", StringComparison.Ordinal)));
        public override string Localize(string key) => App?.T(key);

        // ---- the account ----

        public override IEnumerable<string> StepKeys => new[] { "player", "otherDevice" };

        // "player": {"level": 10, "coins>": 100, "lamp": 1}: equal, or at least with a trailing ">".
        public override string CheckStep(GreaStep step, GameObject observed)
        {
            if (CutText(observed) is string cut) return "text cut off: " + cut;
            if (step.Raw.TryGetValue("otherDevice", out var other) && OtherDevice(step, (IDictionary<string, object>)other) is string waiting) return waiting;
            if (!step.Raw.TryGetValue("player", out var wanted)) return null;
            foreach (var pair in (IDictionary<string, object>)wanted)
            {
                bool least = pair.Key.EndsWith(">"); long now = Read(pair.Key.TrimEnd('>')), value = (long)Convert.ToDouble(pair.Value);
                if (least ? now < value : now != value) return pair.Key + "=" + now;
            }
            return null;
        }

        // "otherDevice": {"pearls": 500, "endless": 9, "account": "somebody"}: a second client of the same server logs in, takes the save, changes it and
        // uploads it. null: done.
#if FERRY_CLOUD
        readonly Dictionary<GreaStep, System.Threading.Tasks.Task> others = new Dictionary<GreaStep, System.Threading.Tasks.Task>();
        sealed class Memory : Grea.Foundation.Contracts.ISaveStore, IPlayerStore { string text; PlayerState state; public string Read() => text; public void Write(string value) => text = value; public PlayerState Load() => state; public void Save(PlayerState value) => state = PlayerStore.Copy(value); }

        string OtherDevice(GreaStep step, IDictionary<string, object> change)
        {
            if (!others.TryGetValue(step, out var work)) others[step] = work = Play(change);
            return work.IsFaulted ? "other device: " + work.Exception.InnerException : work.IsCompleted ? null : "the other device is not done";
        }

        async System.Threading.Tasks.Task Play(IDictionary<string, object> change)
        {
            var server = JsonUtility.FromJson<LocalServer>(Environment.GetEnvironmentVariable("GREA_SERVER_READY_JSON")); long Number(string key) => change.TryGetValue(key, out var value) ? Convert.ToInt64(value) : 0;
            var platform = new Grea.Game.Platform.SimulatedPlatform { LoginProvider = "companion", LoginCode = server.credential, LoginAccount = change.TryGetValue("account", out var account) ? (string)account : "ferryman" };
            var session = new Ferry.Gameplay.GameSession(App.Session.Tables, new Memory(), new SystemClock(), PlayerStore.Copy);
            var cloud = new Ferry.Cloud.CloudAccount(server.url, session, platform, platform, new SystemClock(), new KeyValueStore(new Memory()), new Memory());
            await cloud.Enable(); Expect(cloud);
            session.State.pearls += Number("pearls"); session.State.endlessBest = Math.Max(session.State.endlessBest, (int)Number("endless"));
            await cloud.Sync(); Expect(cloud);
        }
        static void Expect(ICloud cloud) { if (cloud.State != CloudState.Synced) throw new InvalidOperationException("it is " + cloud.State); }
#else
        static string OtherDevice(GreaStep step, IDictionary<string, object> change) => "this project has no server client";
#endif

        // A text that does not fit its place loses its end without any error; every step looks for one.
        static string CutText(GameObject window)
        {
            if (!window) return null;
            foreach (var text in window.GetComponentsInChildren<UnityEngine.UI.Text>())
            {
                if (text.verticalOverflow != VerticalWrapMode.Truncate || text.text.Length == 0 || text.canvasRenderer.cull) continue;
                string plain = System.Text.RegularExpressions.Regex.Replace(text.text, "<[^>]+>", "");
                int shown = 0; var settings = text.GetGenerationSettings(text.rectTransform.rect.size); settings.richText = false; var lines = new TextGenerator(); if (lines.Populate(plain, settings)) shown = lines.characterCountVisible;
                if (shown < plain.Length) return text.name + " \"" + plain + "\"";
            }
            return null;
        }

        long Read(string name) => name switch
        {
            "level" => State.LevelsWon, "coins" => State.coins, "parts" => State.parts, "pearls" => State.pearls, "lamp" => State.lamp, "hull" => State.hull, "deck" => State.deck, "crew" => State.crew.Count, "gear" => State.gear.Count,
            "stars" => State.StarsTotal, "battles" => State.battles, "signin" => State.signinDays, "achievements" => State.achievements.Count, "endless" => State.endlessBest, "crewLevels" => State.crew.Sum(one => one.level), "daily" => State.daily.claimed.Count,
            "bought" => State.shop.bought.Sum(), "orders" => State.receipts.Count, "owned" => State.owned.Count, "waiting" => App.Offers.Store.Waiting, "cloud" => App.Cloud == null ? -1 : (int)App.Cloud.State, "backup" => System.IO.File.Exists(System.IO.Path.Combine(FerryBootstrap.Home, "save/player-backup/save.v1")) ? 1 : 0, "ads" => State.daily.ads.Sum(one => one.count), "worn" => State.worn.Count, _ => throw new ArgumentException("player has no " + name),
        };

        public override string ProgressToken() => App == null ? "" : State.battles + "/" + State.LevelsWon + "/" + State.coins + "/" + State.crew.Sum(one => one.level) + "/" + Battle?.Battle?.Tick / 100;
        public override string StateSummary() => App == null ? "starting" : "level=" + State.LevelsWon + " battles=" + State.battles + " coins=" + State.coins + " parts=" + State.parts + " lamp=" + State.lamp + " hull=" + State.hull + " deck=" + State.deck + " crew=" + string.Join(",", State.crew.Select(one => one.id + ":" + one.level));
        public override bool StartupPending() => App == null && !Boot.failure.gameObject.activeInHierarchy;

        // ---- playing ----

        static BattleWindow Battle => UnityEngine.Object.FindFirstObjectByType<BattleWindow>();
        int lastTick = -100;
        static readonly bool Astray = Environment.GetEnvironmentVariable("FERRY_PILOT") == "astray";   // Steers where no mist is and uses no skill: loses.

        // Steers and uses skills like the pilot of the simulation, but through the methods the buttons call; boons and menus are clicked by the scenario.
        void Pilot(BattleWindow window)
        {
            int tick = window.Battle.Tick;
            if (tick < lastTick) lastTick = -100;
            if (tick - lastTick < 10) return;
            lastTick = tick;
            if (Astray) { window.Steer(Enumerable.Range(0, 3).OrderBy(lane => window.Voyage.Mists.Count(one => one.Alive && one.Lane == lane)).First()); return; }
            new Ferry.Battle.FerryPilot().Decide(window.Voyage, tick / 10 * 10, (command, argument) => { if (command == "lane") window.Steer(int.Parse(argument)); else if (command == "skill") window.UseSkill(int.Parse(argument)); });
        }

        public override bool? AutoplayCheck(string name, IDictionary<string, object> args)
        {
            switch (name)
            {
                case "level-at-least": return State != null && State.LevelsWon >= Convert.ToInt32(args["level"]);
                case "best-boon": var offer = Battle?.Battle != null ? Battle.Voyage.Offer : null; return offer != null && Ferry.Battle.FerryPilot.Pick(Battle.Voyage) == Convert.ToInt32(args["card"]);
                case "endless-at-least": return State != null && State.endlessBest >= Convert.ToInt32(args["wave"]);
                case "ads-watched": return State != null && args.All(one => (State.daily.ads.Find(ad => ad.id == one.Key)?.count ?? 0) >= Convert.ToInt32(one.Value));
                case "no-ads-yet": return State != null && State.daily.ads.Count == 0;
                case "no-endless-yet": return State != null && State.endlessBest == 0;
                default: return null;
            }
        }

        // Flow "levels": from home, spend what there is, then sail until level "target" is won.
        public override GreaFlowResult AdvanceFlow(GreaStepRunner runner, GreaFlowState state)
        {
            if (state.Flow.Kind != "levels") return null;
            if (App == null) return GreaFlowResult.Running();
            int target = Convert.ToInt32(state.Flow.Raw["target"]), seen = state.Values.TryGetValue("won", out var value) ? (int)value : State.LevelsWon;
            if (State.LevelsWon > seen) state.Records.Add("level " + State.LevelsWon + " won after " + State.battles + " battles, stars " + State.stars[State.LevelsWon - 1]);
            state.Values["won"] = State.LevelsWon;
            // Two pictures of every battle: early, and when it is full.
            if (Battle?.Battle is Grea.Game.Battle.BattleSession battle)
                foreach (int second in new[] { 14, 50 }) { string shot = "battle-" + battle.Setup.Level + "-" + second; if (battle.Tick >= second * 20 && state.Values.TryAdd(shot, true)) runner.RequestCapture(shot); }
            if (State.LevelsWon >= target && ResolveRoot("HomeWindow")) return GreaFlowResult.Done("level=" + State.LevelsWon);
            if (runner.ClosableWindowOpen()) return GreaFlowResult.Running();
            GreaFlowResult Click(string root, string button) => GreaFlowResult.Apply(new GreaStep { Root = root, Click = button, Label = root + " " + button });
            if (ResolveRoot("DockWindow"))
                foreach (PartId part in Enum.GetValues(typeof(PartId))) if (App.Session.CanPay(App.Session.PartCost(part)) && App.Session.PartCost(part).Coins <= State.coins / 2 + 60) return Click("DockWindow", "Part" + (int)part + "/RaiseButton");
            if (ResolveRoot("DockWindow")) return Click("DockWindow", "BackButton");
            if (ResolveRoot("CrewWindow"))
            {
                for (int i = 0; i < App.Session.Tables.All.Crew.Count; i++)
                {
                    var one = App.Session.Tables.All.Crew[i]; if (!State.lineup.Contains(one.Id) || !App.Session.CanRaiseCrew(one.Id)) continue;
                    var chosen = (string)state.Values.GetValueOrDefault("crew");
                    if (chosen != one.Id) { state.Values["crew"] = one.Id; return Click("CrewWindow", "Member" + (i + 1)); }
                    return Click("CrewWindow", App.Session.CanRaiseStar(one.Id) ? "StarButton" : "RaiseButton");
                }
                state.Values.Remove("crew"); return Click("CrewWindow", "BackButton");
            }
            if (ResolveRoot("PrepareWindow")) return Click("PrepareWindow", "GoButton");
            if (!ResolveRoot("HomeWindow")) return GreaFlowResult.Running();
            if (Enum.GetValues(typeof(PartId)).Cast<PartId>().Any(part => App.Session.CanPay(App.Session.PartCost(part)) && App.Session.PartCost(part).Coins <= State.coins / 2 + 60)) return Click("HomeWindow", "DockButton");
            if (State.lineup.Any(App.Session.CanRaiseCrew)) return Click("HomeWindow", "CrewButton");
            return Click("HomeWindow", "SailButton");
        }
    }
}
