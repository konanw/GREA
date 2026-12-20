using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // The hull is gone: go on once for an advertisement, or let the battle end.
    public sealed class ReviveWindow : FerryWindow
    {
        public Button go, no; public Text left; public GameObject adMark; BattleWindow battle;

        protected override void Build() { Bind(no, () => { Close(); battle.GiveUp(); }); Bind(go, () => App.Watch(Go())); }

        protected override void Refresh()
        {
            battle = (BattleWindow)Data;
            left.text = App.T("ad.left", App.Session.AdsLeft(AdId.revive)); adMark.SetActive(!App.Session.AdsRemoved); go.interactable = App.Offers.Has(AdId.revive);
        }

        async System.Threading.Tasks.Task Go()
        {
            if (!await App.Offers.Watch(AdId.revive) || !App.IsOpen(Id)) return;
            if (App.Try(battle.Revive)) Close();
        }
    }
}
