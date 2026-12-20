using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class IdleWindow : FerryWindow
    {
        public Button take; public Text text, coins, parts, full;
        protected override void Build() => Command(take, () => App.Session.TakeIdle(), Close, "coins");

        protected override void Refresh()
        {
            long seconds = App.Session.IdleSeconds; if (seconds == 0) return;
            text.text = App.T("idle.text", App.T("idle.hours", seconds / 3600, seconds / 60 % 60)); coins.text = "+" + App.Number(App.Session.IdleCoins); parts.text = "+" + App.Number(App.Session.IdleParts); full.gameObject.SetActive(App.Session.IdleFull);
        }
    }
}
