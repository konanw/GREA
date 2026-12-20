using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class HomeWindow : FerryWindow
    {
        public Purse purse; public Image logo; public Button sail, map, crew, dock, shop, endless, tasks, signin, codex, settings, idle, cloud; public Text sailLevel, idleAmount; public UiBar idleBar; public GameObject tasksDot, signinDot, crewDot, dockDot, idleDot, endlessLock, cloudDot; public RectTransform logoMotion; public Image[] fireflies;
        float next; Vector2[] homes;

        protected override void Build()
        {
            Bind(sail, () => App.Open(WindowName.Prepare, App.Session.NextLevel)); Bind(map, () => App.Open(WindowName.Map)); Bind(crew, () => App.Open(WindowName.Crew)); Bind(dock, () => App.Open(WindowName.Dock));
            Bind(shop, () => App.Open(WindowName.Shop)); Bind(tasks, () => App.Open(WindowName.Tasks)); Bind(signin, () => App.Open(WindowName.Signin)); Bind(codex, () => App.Open(WindowName.Codex)); Bind(settings, () => App.Open(WindowName.Settings)); Bind(cloud, () => App.Open(WindowName.Cloud));
            Bind(endless, () => { if (App.Session.EndlessOpen) App.Open(WindowName.Prepare, 0); else { App.Sounds.Play("refuse"); App.Toast.Show(App.T("refused.endless")); } });
            Bind(idle, () => { if (App.Session.IdleCoins > 0) App.Open(WindowName.Idle); else App.Toast.Show(App.T("refused.idle")); });
            homes = System.Array.ConvertAll(fireflies, one => one.rectTransform.anchoredPosition);
        }

        protected override void Opened()
        {
            App.Sounds.Music("music-home");
            App.Try(App.Session.Refresh);
            if (App.Cloud != null) App.Cloud.Changed += CloudMark;
            var state = App.Session.State;
            if (!state.settings.privacy) App.Open(WindowName.Privacy);
            else if (state.LevelsWon > 0 && state.lamp == 0 && App.Session.CanPay(App.Session.PartCost(Config.PartId.lamp)) && !state.Seen("tip:dock")) App.Guide.Show(App.T("tip.dock"), (RectTransform)dock.transform);
        }

        protected override void Closed() { App.Guide.Hide(); if (App.Cloud != null) App.Cloud.Changed -= CloudMark; }

        // The dot asks for attention: the last try did not reach the server, or a choice is open.
        void CloudMark() { cloud.gameObject.SetActive(App.Cloud != null); cloudDot.SetActive(App.Cloud != null && App.Cloud.State is Services.CloudState.Offline or Services.CloudState.Refused or Services.CloudState.Choice); }

        protected override void Refresh()
        {
            var session = App.Session;
            purse.Set(App); CloudMark();
            logo.sprite = App.Content.Picture(App.Labels.Language == "zh" ? "Logo/logo-zh" : "Logo/logo-en"); logo.preserveAspect = true;
            sailLevel.text = session.State.LevelsWon >= session.Tables.LastLevel ? App.T("home.done") : App.T("home.level", session.NextLevel);
            tasksDot.SetActive(session.AnythingToTake); signinDot.SetActive(session.SigninReady);
            crewDot.SetActive(session.State.lineup.Exists(session.CanRaiseCrew));
            dockDot.SetActive(session.Tables.All.Growth.Parts.Exists(part => session.CanPay(session.PartCost(part.Id))));
            endlessLock.SetActive(!session.EndlessOpen);
            Idle();
        }

        void Idle()
        {
            idleAmount.text = App.Number(App.Session.IdleCoins);
            idleBar.Set(App.Session.IdleSeconds / (App.Session.Tables.All.Growth.Idle.CapHours * 3600f)); idleDot.SetActive(App.Session.IdleFull);
        }

        void Update()
        {
            float time = Time.unscaledTime;
            logoMotion.anchoredPosition = new Vector2(0, Mathf.Sin(time * 1.3f) * 7);
            for (int i = 0; i < fireflies.Length; i++)
            {
                float own = time * (.3f + i % 4 * .07f) + i * 2.4f;
                fireflies[i].rectTransform.anchoredPosition = homes[i] + new Vector2(Mathf.Sin(own) * 70, Mathf.Sin(own * 1.7f) * 46);
                fireflies[i].color = new Color(1, .92f, .5f, .35f + .5f * Mathf.Abs(Mathf.Sin(own * 2.2f)));
            }
            if (App != null && time > next) { next = time + 5; Idle(); }
        }
    }
}
