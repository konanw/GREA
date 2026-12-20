using System.Linq;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class PauseWindow : FerryWindow
    {
        public Button resume, quit; public UiCell boonCell; public Text none; Copies<UiCell> boons; BattleWindow battle;

        protected override void Build() { boons = new Copies<UiCell>(boonCell); Bind(resume, () => { battle.Paused = false; Close(); }); Bind(quit, () => { Close(); battle.Leave(); }); }
        protected override void Opened() { battle.Paused = true; App.Guide.Hide(); }

        protected override void Refresh()
        {
            battle = (BattleWindow)Data;
            var taken = battle.Voyage.Boons.ToList(); none.gameObject.SetActive(taken.Count == 0);
            boons.Show(taken, (cell, pair) => { var boon = App.Session.Tables.Boon(pair.Key); cell.picture.sprite = App.Content.Picture("Boons/" + boon.Icon); cell.count.text = pair.Value > 1 ? "×" + pair.Value : ""; cell.title.text = App.T("boon." + boon.Id); });
        }
    }
}
