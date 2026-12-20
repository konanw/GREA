using System.Linq;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class CodexWindow : FerryWindow
    {
        public Button close, mistsTab, boonsTab; public UiCell cell, detail; Copies<UiCell> cells; bool boons; string chosen;

        protected override void Build() { cells = new Copies<UiCell>(cell); Bind(close, Close); Bind(mistsTab, () => { boons = false; chosen = null; Refresh(); }); Bind(boonsTab, () => { boons = true; chosen = null; Refresh(); }); }

        protected override void Refresh()
        {
            var state = App.Session.State; var tables = App.Session.Tables;
            mistsTab.image.color = boons ? new Color(.62f, .6f, .72f) : Color.white; boonsTab.image.color = boons ? Color.white : new Color(.62f, .6f, .72f);
            var list = boons ? tables.All.Boons.Select(one => one.Id).ToList() : tables.All.Mists.Select(one => one.Id).ToList();
            bool Known(string id) => state.Seen((boons ? "boon:" : "mist:") + id);
            string Picture(string id) => boons ? "Boons/" + tables.Boon(id).Icon : (tables.Mist(id).Trait == MistTrait.boss ? "Mists/boss-" : "Mists/") + id;
            cells.Show(list, (one, id) =>
            {
                one.picture.sprite = App.Content.Picture(Picture(id)); one.picture.preserveAspect = true; one.picture.color = Known(id) ? Color.white : PrepareWindow.Dim; one.frame.color = id == chosen ? new Color(1, .84f, .45f) : Color.white;
                Bind(one.button, () => { chosen = id; Refresh(); });
            });
            detail.picture.gameObject.SetActive(chosen != null);
            if (chosen == null) { detail.title.text = ""; detail.detail.text = App.T("codex.pick"); return; }
            bool known = Known(chosen); detail.picture.sprite = App.Content.Picture(Picture(chosen)); detail.picture.preserveAspect = true; detail.picture.color = known ? Color.white : PrepareWindow.Dim;
            detail.title.text = known ? App.T((boons ? "boon." : "mist.") + chosen) : "？"; detail.detail.text = !known ? App.T("codex.unknown") : boons ? App.Effects(tables.Boon(chosen).Effects) : App.T("mist." + chosen + ".about");
        }
    }
}
