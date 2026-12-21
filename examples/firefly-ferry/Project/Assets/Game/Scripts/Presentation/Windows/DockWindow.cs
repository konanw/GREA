using System.Linq;
using Ferry.Battle;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class DockWindow : FerryWindow
    {
        public Button back, partsTab, gearTab, wear, raise; public Purse purse; public GameObject partsPage, gearPage; public UiCell[] parts, slots; public UiCell piece, detail; public Text wearText, raiseCost, raiseParts;
        Copies<UiCell> pieces; bool gear; string chosen;

        protected override void Build()
        {
            Bind(back, Close); Bind(partsTab, () => { gear = false; Refresh(); }); Bind(gearTab, () => { gear = true; Refresh(); }); pieces = new Copies<UiCell>(piece);
            for (int i = 0; i < parts.Length; i++) { var id = (PartId)i; var cell = parts[i]; Command(cell.action, () => App.Session.RaisePart(id), () => { Motion.Bump(cell.picture.rectTransform, 1.3f); App.Shine.Raise(cell.picture.rectTransform, new Color(1, .75f, .3f)); Tip(); }); }
            for (int i = 0; i < slots.Length; i++) { var slot = (GearSlot)i; Bind(slots[i].button, () => { chosen = App.Session.Worn(slot) ?? chosen; Refresh(); }); }
            Command(wear, () => App.Session.Wear(chosen), () => App.Shine.Arrive(detail.picture.rectTransform, new Color(.55f, .8f, 1), 1), "shield"); Command(raise, () => App.Session.RaiseGear(chosen), () => { Motion.Bump(detail.picture.rectTransform, 1.3f); App.Shine.Raise(detail.picture.rectTransform, new Color(.45f, 1, .85f)); });
        }

        protected override void Opened() { App.Guide.Hide(); if (!App.Session.State.Seen("tip:dock")) App.Guide.Show(App.T("tip.upgrade"), (RectTransform)parts[0].action.transform, .87f); }
        protected override void Closed() => App.Guide.Hide();
        void Tip() { App.Guide.Hide(); App.Session.See("tip:dock"); }

        protected override void Refresh()
        {
            var session = App.Session; var tables = session.Tables; var state = session.State;
            purse.Set(App); partsPage.SetActive(!gear); gearPage.SetActive(gear);
            partsTab.image.color = gear ? new Color(.62f, .6f, .72f) : Color.white; gearTab.image.color = gear ? Color.white : new Color(.62f, .6f, .72f);
            for (int i = 0; i < parts.Length; i++)
            {
                var record = tables.Part((PartId)i); int level = session.PartLevel(record.Id); var cost = session.PartCost(record.Id); var cell = parts[i];
                cell.title.text = App.T("part." + record.Id); cell.count.text = App.T("dock.level", level); cell.bar.Set((float)level / session.PartMostLevel(record.Id));
                cell.detail.text = App.Effect(record.Stat, record.Amount * level) + (cost == null ? "" : "\n<color=#1E8A4A>" + App.T("dock.next", App.Effect(record.Stat, record.Amount * (level + 1))) + "</color>");
                cell.actionText.text = cost == null ? App.T("common.max") : App.Number(cost.Coins); cell.action.interactable = cost != null; cell.stars[0].gameObject.SetActive(cost != null); cell.stars[1].gameObject.SetActive(cost != null);
                cell.stars[1].GetComponentInChildren<Text>(true).text = cost == null ? "" : cost.Parts.ToString();
                cell.mark.gameObject.SetActive(session.CanPay(cost));
            }
            for (int i = 0; i < slots.Length; i++)
            {
                var id = session.Worn((GearSlot)i); slots[i].title.text = App.T("slot." + (GearSlot)i); slots[i].picture.gameObject.SetActive(id != null); slots[i].detail.text = id == null ? App.T("dock.empty") : App.T("dock.level", state.Gear(id).level);
                if (id != null) slots[i].picture.sprite = App.Content.Picture("Gear/" + id);
            }
            chosen ??= state.worn.FirstOrDefault() ?? tables.All.Growth.Gear[0].Id;
            pieces.Show(tables.All.Growth.Gear, (cell, one) =>
            {
                var have = state.Gear(one.Id); cell.picture.sprite = App.Content.Picture("Gear/" + one.Id); cell.picture.color = have != null ? Color.white : PrepareWindow.Dim;
                cell.frame.color = one.Id == chosen ? new Color(1, .84f, .45f) : Color.white; cell.mark.gameObject.SetActive(state.worn.Contains(one.Id)); cell.detail.text = have != null ? App.T("dock.level", have.level) : "";
                Bind(cell.button, () => { chosen = one.Id; Refresh(); });
            });
            var pick = tables.Gear(chosen); var mine = state.Gear(chosen); int rank = mine?.level ?? 1; var price = session.GearCost(chosen);
            detail.picture.sprite = App.Content.Picture("Gear/" + chosen); detail.picture.color = mine != null ? Color.white : PrepareWindow.Dim; detail.title.text = App.T("gear." + chosen); detail.SetStars(App, pick.Rarity);
            detail.detail.text = App.Effect(pick.Stat, Loadout.GearAmount(pick, rank)) + (price == null || mine == null ? "" : "\n<color=#1E8A4A>" + App.T("dock.next", App.Effect(pick.Stat, Loadout.GearAmount(pick, rank + 1))) + "</color>");
            detail.count.text = mine == null ? App.T("dock.none") : App.T("dock.level", rank); wear.gameObject.SetActive(mine != null); raise.gameObject.SetActive(mine != null);
            wearText.text = App.T(state.worn.Contains(chosen) ? "dock.off" : "dock.wear"); raiseCost.text = price == null ? App.T("common.max") : App.Number(price.Coins); raiseParts.text = price == null ? "" : price.Parts.ToString(); raise.interactable = price != null;
        }
    }
}
