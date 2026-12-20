using System.Collections.Generic;
using System.Linq;
using Ferry.Services;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // The best endless crossings of all players.
    public sealed class RankWindow : FerryWindow
    {
        public Button close; public UiCell row; public Text mine, note; public ScrollRect scroll; Copies<UiCell> rows; IReadOnlyList<RankRow> best; RankRow own; string state;

        protected override void Build() { rows = new Copies<UiCell>(row); Bind(close, Close); }
        protected override void Opened() { best = null; own = null; state = "cloud.syncing"; Refresh(); App.Watch(Load()); }

        async System.Threading.Tasks.Task Load()
        {
            try { (best, own) = await App.Cloud.Ranking(); state = best.Count == 0 ? "rank.empty" : ""; }
            catch (System.Exception error) { Debug.LogWarning("Ranking: " + error.Message); state = "cloud.failed"; }
            if (App.IsOpen(Id)) { Refresh(); scroll.verticalNormalizedPosition = 1; }
        }

        static readonly Color[] Medals = { new Color(1, .82f, .3f), new Color(.82f, .86f, .95f), new Color(.9f, .6f, .38f) };

        protected override void Refresh()
        {
            note.text = string.IsNullOrEmpty(state) ? "" : App.T(state);
            mine.text = own != null ? App.T("rank.mine", own.Place) + "    " + App.T("battle.wave", own.Waves) : best != null ? App.T("rank.none") : "";
            rows.Show(best ?? new RankRow[0], (cell, one) =>
            {
                cell.count.text = one.Place.ToString(); cell.mark.gameObject.SetActive(one.Place <= 3); if (one.Place <= 3) cell.mark.color = Medals[one.Place - 1];
                cell.title.text = App.T("cloud.name", one.Name); cell.detail.text = App.T("battle.wave", one.Waves); cell.frame.color = one.Mine ? new Color(1, .9f, .62f) : Color.white;
            });
        }
    }
}
