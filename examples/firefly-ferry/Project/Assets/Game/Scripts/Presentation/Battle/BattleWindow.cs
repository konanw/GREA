using System;
using System.Collections.Generic;
using Ferry.Battle;
using Ferry.Config;
using Ferry.Gameplay;
using Grea.Game.Battle;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // The battle screen: runs the rules at their fixed pace, shows them through RiverView, and turns taps into inputs of the battle.
    public sealed class BattleWindow : FerryWindow
    {
        public RiverView river; public Button[] lanes, skills; public Image[] skillPictures, skillShades, skillGlows; public Text[] skillCosts; public Image[] lights;
        public UiBar progress, hull, shield, experience, bossBar; public Text title, far, hullText, boonCount, bossName, banner; public CanvasGroup bannerGroup; public Button pause, speed; public Text speedText; public GameObject bossBox; public RectTransform ferryMark;
        float waiting; bool closing, offered, fallen; int level; float ended;

        public BattleSession Battle { get; private set; }
        public Voyage Voyage => (Voyage)Battle.Battle;
        public bool Paused { get; set; }
        // What plays instead of the player in the automatic tests; null in the game.
        public static Action<BattleWindow> Tick;

        protected override void Build()
        {
            for (int i = 0; i < lanes.Length; i++) { int lane = i; Bind(lanes[i], () => Steer(lane), ""); }
            for (int i = 0; i < skills.Length; i++) { int place = i; Bind(skills[i], () => UseSkill(place), ""); }
            Bind(pause, () => { if (Battle.Outcome == BattleOutcome.Running) App.Open(WindowName.Pause, this); });
            Bind(speed, () => App.Try(() => App.Session.Set(settings => settings.speed = settings.speed == 1 ? 2 : 1)));
        }

        protected override void Opened() => Begin((int)Data);
        protected override void Closed() { Battle = null; App.Guide.Hide(); }

        public void Begin(int number)
        {
            level = number;
            Battle = App.Session.StartBattle(number, App.Offers.Has(AdId.revive));
            waiting = ended = 0; Paused = closing = offered = fallen = false;
            bannerGroup.alpha = 0; bossBox.SetActive(false);
            river.Begin(App, Voyage, number == 0 ? 2 : App.Session.Tables.Level(number).Chapter);
            for (int i = 0; i < skills.Length; i++) skillPictures[i].sprite = App.Content.Picture("Crew/" + Voyage.Crew[i].Record.Id);
            App.Sounds.Music("music-battle");
            Refresh(); Hud(false);
            if (!App.Session.State.Seen("tip:lane")) App.Guide.Show(App.T("tip.lane"), (RectTransform)lanes[2].transform);
        }

        protected override void Refresh()
        {
            speedText.text = "×" + App.Session.State.settings.speed;
            title.text = level == 0 ? App.T("prepare.endless") : App.T("home.level", level);
        }

        public void Steer(int lane)
        {
            if (Battle == null || Battle.Outcome != BattleOutcome.Running || Voyage.Offer != null || Voyage.Down) return;
            if (lane != Voyage.Lane) App.Sounds.Play("lane");
            Battle.Input("lane", lane.ToString());
            if (!App.Session.State.Seen("tip:lane")) { App.Guide.Hide(); App.Session.See("tip:lane"); }
        }

        public void UseSkill(int place)
        {
            if (Battle == null || Battle.Outcome != BattleOutcome.Running || Voyage.Offer != null || Voyage.Down) return;
            if (Voyage.Light < Voyage.Cost(Voyage.Crew[place])) { App.Sounds.Play("refuse"); return; }
            Battle.Input("skill", place.ToString());
            Motion.Bump((RectTransform)skills[place].transform);
            if (!App.Session.State.Seen("tip:skill")) { App.Guide.Hide(); App.Session.See("tip:skill"); }
        }

        public void Choose(int index) { Battle.Input("boon", index.ToString()); offered = false; Step(); }

        // The ferry is down and may go on once.
        public void Revive() { App.Session.Revive(Battle); fallen = false; Step(); }
        public void GiveUp() { Battle.Input("revive", "0"); fallen = false; Step(); }

        void Update() => Advance(Mathf.Min(.1f, Time.unscaledDeltaTime));

        public void Advance(float seconds)
        {
            if (Battle == null) return;
            float pace = 0; bool held = App.BattleSpeed <= 1 && river.Hold(seconds);   // A heavy blow holds the picture for a blink; the rules wait with it.
            if (held) { river.Frame(seconds * .06f, 0); Hud(true); return; }
            if (!Paused && Voyage.Offer == null && !Voyage.Down && Battle.Outcome == BattleOutcome.Running)
            {
                pace = App.Session.State.settings.speed * App.BattleSpeed;
                Tick?.Invoke(this);
                waiting += seconds * pace * Battle.Game.TicksPerSecond;
                for (; waiting >= 1 && Battle.Outcome == BattleOutcome.Running && Voyage.Offer == null && !Voyage.Down; waiting--) Step();
            }
            river.Frame(seconds, Battle.Outcome == BattleOutcome.Win ? 1.5f : Mathf.Min(pace, 3));
            Hud(true);
            if (Battle.Outcome != BattleOutcome.Running && !closing && (ended += seconds) > (App.BattleSpeed > 1 ? .4f : 1.8f)) Settle();
        }

        void Step()
        {
            try { Battle.Step(); }
            catch (Exception error) { Debug.LogException(error); Battle.Fail(error); return; }
            river.Take(Voyage.Now);
            if (Battle.Outcome == BattleOutcome.Win) river.Cheers(); else if (Battle.Outcome == BattleOutcome.Loss) river.Sinks();
            foreach (var one in Voyage.Now)
            {
                if (one.Kind == Sight.Warn) { Banner(App.T("battle.warning")); if (!App.Session.State.Seen("tip:blow")) { App.Session.See("tip:blow"); App.Toast.Show(App.T("tip.blow")); } }
                if (one.Kind == Sight.Phase) Banner(App.T("battle.phase"));
                if (one.Kind == Sight.Resonance) Banner(App.T("battle.resonance") + " · " + App.T("tag." + one.Name));
                if (one.Kind == Sight.Appear && App.Session.Tables.Mist(one.Name).Trait == MistTrait.boss) Banner(App.T("mist." + one.Name));
                if (one.Kind == Sight.Bite) Motion.Bump((RectTransform)hull.transform, 1.06f);
            }
            if (Voyage.Down && !fallen) { fallen = true; App.Guide.Hide(); river.Sinks(); App.Open(WindowName.Revive, this); }
            if (Voyage.Offer != null && !offered) { offered = true; App.Sounds.Play("boon"); App.Open(WindowName.Boon, this); }
        }

        void Banner(string words)
        {
            banner.text = words;
            Motion.Run(banner, 1.5f, t => { bannerGroup.alpha = Mathf.Clamp01(Mathf.Min(t * 8, (1 - t) * 4)); banner.rectTransform.localScale = Vector3.one * Mathf.Lerp(1.5f, 1, Motion.Out(Mathf.Clamp01(t * 4))); });
        }

        void Hud(bool smooth)
        {
            var state = Voyage;
            hull.Set((float)state.Hull / state.HullFull, smooth); shield.Set((float)state.Shield / state.HullFull, smooth);
            hullText.text = state.Shield > 0 ? state.Hull + " +" + state.Shield : state.Hull.ToString();
            experience.Set(state.ExperienceShare / 100f, smooth); boonCount.text = state.BoonsTaken.ToString();
            float way = state.IsEndless ? state.Seconds % 11 / 11f : Battle.Outcome == BattleOutcome.Win ? 1 : state.Progress / 100f;
            progress.Set(way); ferryMark.anchorMin = ferryMark.anchorMax = new Vector2(way, .5f);
            far.text = state.IsEndless ? App.T("battle.wave", Mathf.Max(1, state.Wave)) : App.T("battle.far", Mathf.RoundToInt(way * 100));
            var boss = state.Boss;
            if (bossBox.activeSelf != (boss != null)) bossBox.SetActive(boss != null);
            if (boss != null) { bossName.text = App.T("mist." + boss.Record.Id); bossBar.Set((float)boss.Health / boss.Full, smooth); }
            for (int i = 0; i < lights.Length; i++) lights[i].color = i < state.Light ? Color.white : new Color(.5f, .55f, .8f, i == state.Light ? .4f + state.LightShare / 250f : .38f);
            for (int i = 0; i < skills.Length; i++)
            {
                int cost = state.Cost(state.Crew[i]); bool ready = state.Light >= cost;
                skillCosts[i].text = cost.ToString(); skillShades[i].fillAmount = ready ? 0 : 1 - Mathf.Clamp01((state.Light + state.LightShare / 100f) / cost);
                skillGlows[i].color = new Color(1, .82f, .4f, ready ? .55f + .3f * Mathf.Sin(Time.unscaledTime * 5) : 0);
                if (ready && Battle.Tick > 60 && state.Mists.Count > 1 && App.Session.State.Seen("tip:lane") && !App.Session.State.Seen("tip:skill") && !App.Guide.Showing && App.BattleSpeed <= 1)
                    App.Guide.Show(App.T("tip.skill"), (RectTransform)skills[i].transform);
            }
        }

        void Settle()
        {
            closing = true;
            Settlement result = null;
            if (!App.Try(() => result = App.Session.Settle(Battle))) { closing = false; ended = -2; return; }   // Saving failed: try again shortly.
            BattleRecords.Save(Battle.Record(BattleConfig.Version(App.Session.Tables.Texts)));
            App.Guide.Hide();
            App.Open(WindowName.Settle, new SettleData { Result = result, Window = this });
        }

        public void Leave() { App.Open(WindowName.Home); App.Close(WindowName.Battle); }

        void OnApplicationPause(bool paused) { if (paused && Battle != null && Battle.Outcome == BattleOutcome.Running && !Paused) { Paused = true; App.Open(WindowName.Pause, this); } }
    }

    public sealed class SettleData { public Settlement Result; public BattleWindow Window; }
}
