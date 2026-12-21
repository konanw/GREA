using Ferry.Config;
using Ferry.Gameplay;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // After the battle.
    public sealed class SettleWindow : FerryWindow
    {
        public Text title, subtitle, coins, hint, joined; public Image[] stars; public UiCell rewardCell; public Button home, again, share, twice; public Text againText, twiceLeft; public GameObject adMark; public GameObject starRow; public Image banner; public Image rays;
        Copies<UiCell> rewards; SettleData data;

        protected override void Build()
        {
            rewards = new Copies<UiCell>(rewardCell);
            Bind(home, () => { Close(); data.Window.Leave(); });
            Bind(again, () => { int next = data.Result.Won && data.Result.Level < App.Session.Tables.LastLevel ? data.Result.Level + 1 : data.Result.Level; Close(); data.Window.Begin(next); });
            Bind(share, () => App.Watch(Share())); Bind(twice, () => App.Watch(Twice()));
        }

        async System.Threading.Tasks.Task Twice()
        {
            var result = data.Result;
            if (!await App.Offers.Watch(AdId.settle) || !App.IsOpen(Id) || data.Result != result) return;
            if (!App.Try(() => App.Session.DoubleCoins(result))) return;
            App.Sounds.Play("coins"); App.Toast.Show(App.T("ad.doubled")); Refresh(); Motion.Bump(coins.rectTransform, 1.3f); App.Shine.Loot(coins.rectTransform);
        }

        async System.Threading.Tasks.Task Share()
        {
            var reply = await App.Platform.Share.ShareAsync(new Grea.Game.Platform.ShareContent(App.T("share.text", App.Session.State.LevelsWon)));
            App.Toast.Show(App.T(reply.IsOk ? "share.done" : "share.failed"));
        }

        protected override void Opened()
        {
            var result = data.Result; bool good = result.Won || result.Level == 0;
            App.Sounds.Play(good ? "victory" : "defeat");
            Motion.Run(title, .42f, t => title.rectTransform.localScale = Vector3.one * Mathf.LerpUnclamped(1.9f, 1, Motion.Back(t)));
            if (good) { App.Shine.Party(result.Stars == 3 || result.Best ? 2.6f : 1.6f); App.Shine.Loot(coins.rectTransform, false, .8f); CountUp(result.Coins); }
            for (int i = 0; i < stars.Length; i++)
            {
                var star = stars[i]; bool lit = i < result.Stars; float wait = .35f + i * .28f; bool rung = false;
                star.sprite = App.Content.Picture("Ui/star-off");
                Motion.Run(star, wait + .3f, t => { float own = (t * (wait + .3f) - wait) / .3f; if (!lit || own < 0) return; if (!rung) { rung = true; star.sprite = App.Content.Picture("Ui/star"); App.Sounds.Play("star"); App.Shine.Star(star.rectTransform); } star.rectTransform.localScale = Vector3.one * Mathf.Lerp(1.9f, 1, Motion.Out(own)); });
            }
        }

        void CountUp(long most) => Motion.Run(coins, .9f, t => coins.text = "+" + App.Number((long)(most * Motion.Out(t))));

        protected override void Refresh()
        {
            data = (SettleData)Data; var result = data.Result; bool endless = result.Level == 0;
            title.text = endless ? App.T("settle.endless", result.Wave) : App.T(result.Won ? "settle.win" : "settle.lose");
            subtitle.text = endless ? (result.Best ? App.T("settle.best") : "") : result.First ? App.T("home.level", result.Level) + " · " + App.T("settle.first") : App.T("home.level", result.Level);
            banner.color = result.Won || endless ? Color.white : new Color(.6f, .6f, .75f); rays.gameObject.SetActive(result.Won || result.Best);
            coins.text = "+" + App.Number(result.Doubled ? result.Coins * 2 : result.Coins); starRow.SetActive(!endless); hint.gameObject.SetActive(!result.Won && !endless);
            joined.text = endless ? App.T("settle.defeated", result.Defeated) : result.NewCrew.Count == 0 ? "" : App.T("settle.crew", string.Join("、", result.NewCrew.ConvertAll(id => App.T("crew." + id))));
            rewards.Show(RewardSum.Of(result.Rewards), (cell, reward) => cell.SetReward(App, reward));
            twice.gameObject.SetActive(!result.Doubled && result.Coins > 0 && App.Offers.Has(AdId.settle)); adMark.SetActive(!App.Session.AdsRemoved); twiceLeft.text = App.T("ad.left", App.Session.AdsLeft(AdId.settle));
            share.gameObject.SetActive(result.Won); againText.text = App.T(result.Won && result.Level < App.Session.Tables.LastLevel ? "settle.next" : "settle.retry");
        }

        void Update() => rays.rectTransform.Rotate(0, 0, Time.unscaledDeltaTime * 14);
    }
}
