using Ferry.Battle;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class CrewWindow : FerryWindow
    {
        public Button back, raise, starUp; public Purse purse; public Image portrait, skillPicture; public UiCell member, card; public Text attack, pace, about, skillName, skillText, skillCost, raiseCost, starCost, locked; public GameObject owned;
        Copies<UiCell> members; string chosen;

        protected override void Build()
        {
            Bind(back, Close); members = new Copies<UiCell>(member);
            Command(raise, () => App.Session.RaiseCrew(chosen), () => { Motion.Bump(portrait.rectTransform, 1.08f); App.Shine.Raise(portrait.rectTransform, new Color(1, .75f, .3f)); }); Command(starUp, () => App.Session.RaiseStar(chosen), () => { Motion.Bump(portrait.rectTransform, 1.16f); App.Shine.Raise(portrait.rectTransform, new Color(.8f, .6f, 1), true); }, "victory");
        }

        protected override void Refresh()
        {
            var session = App.Session; var state = session.State; var tables = session.Tables;
            chosen ??= state.lineup[0]; purse.Set(App);
            members.Show(tables.All.Crew, (cell, one) =>
            {
                var have = state.Crew(one.Id); cell.picture.sprite = App.Content.Picture("Crew/" + one.Id); cell.picture.color = have != null ? Color.white : PrepareWindow.Dim;
                cell.frame.color = one.Id == chosen ? new Color(1, .84f, .45f) : Color.white; cell.mark.gameObject.SetActive(session.CanRaiseCrew(one.Id)); cell.detail.text = have != null ? App.T("dock.level", have.level) : "";
                Bind(cell.button, () => { chosen = one.Id; Refresh(); Motion.Pop(portrait.rectTransform, .94f); });
            });
            var record = tables.Crew(chosen); var crew = state.Crew(chosen); int level = crew?.level ?? 1, star = crew?.star ?? 1;
            portrait.sprite = App.Content.Picture("Crew/" + chosen); portrait.preserveAspect = true; portrait.color = crew != null ? Color.white : PrepareWindow.Dim;
            card.title.text = App.T("crew." + chosen); card.detail.text = App.T("role." + record.Tag) + (state.lineup.Contains(chosen) ? " · " + App.T("crew.ondeck") : ""); card.count.text = App.T("crew.level", level); card.SetStars(App, star);
            int now = Loadout.CrewAttack(tables, record, level, star), then = Loadout.CrewAttack(tables, record, level + 1, star);
            attack.text = session.CrewCost(chosen) == null || crew == null ? App.Number(now) : App.Number(now) + "  <color=#8CF0A0>→ " + App.Number(then) + "</color>";
            pace.text = App.T("crew.seconds", (record.Pace / 20f).ToString("0.0", System.Globalization.CultureInfo.InvariantCulture)); about.text = App.T("crew." + chosen + ".about");
            skillPicture.sprite = App.Content.Picture("Skills/" + chosen); skillName.text = App.T("skill." + chosen); skillText.text = App.T("skill." + chosen + ".about", record.Power, record.Seconds); skillCost.text = record.Cost.ToString();
            owned.SetActive(crew != null); locked.gameObject.SetActive(crew == null); locked.text = App.T("crew.locked", record.Unlock);
            raiseCost.text = session.CrewCost(chosen) is int coins ? App.Number(coins) : App.T("common.max"); raise.interactable = session.CrewCost(chosen) != null; raiseCost.color = session.CrewCost(chosen) is int price && state.coins < price ? new Color(.75f, .12f, .1f) : new Color(.2f, .12f, .1f);
            starCost.text = session.StarCost(chosen) is int tokens ? App.T("crew.tokens", state.TokensOf(chosen), tokens) : App.T("crew.moststar"); starUp.interactable = session.CanRaiseStar(chosen);
        }
    }
}
