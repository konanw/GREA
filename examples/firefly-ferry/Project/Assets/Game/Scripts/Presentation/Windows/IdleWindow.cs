using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class IdleWindow : FerryWindow
    {
        public Button take, twice; public GameObject adMark; public Text text, twiceLeft, coins, parts, full;
        protected override void Build() { Command(take, () => App.Session.TakeIdle(), Close, "coins"); Bind(twice, () => App.Watch(Twice())); }

        async System.Threading.Tasks.Task Twice()
        {
            if (!await App.Offers.Watch(AdId.idle) || !App.IsOpen(Id)) return;
            if (App.Try(() => App.Session.TakeIdle(true))) { App.Sounds.Play("coins"); Close(); }
        }

        protected override void Refresh()
        {
            twice.gameObject.SetActive(App.Offers.Has(AdId.idle)); adMark.SetActive(!App.Session.AdsRemoved); twiceLeft.text = App.T("ad.left", App.Session.AdsLeft(AdId.idle));
            long seconds = App.Session.IdleSeconds; if (seconds == 0) return;
            text.text = App.T("idle.text", App.T("idle.hours", seconds / 3600, seconds / 60 % 60)); coins.text = "+" + App.Number(App.Session.IdleCoins); parts.text = "+" + App.Number(App.Session.IdleParts); full.gameObject.SetActive(App.Session.IdleFull);
        }
    }
}
