using System.Collections.Generic;
using System.Linq;
using Ferry.Config;
using Ferry.Gameplay;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // What waits in a level, and who goes.
    public sealed class PrepareWindow : FerryWindow
    {
        public Button close, go; public Text title, hint, rewardTitle; public UiCell mistCell, rewardCell, crewCell; public UiCell[] places;
        // A silhouette: not in the crew yet.
        public static readonly Color Dim = new Color(.2f, .19f, .36f);
        Copies<UiCell> mists, rewards, crew; int level, place;

        protected override void Build()
        {
            Bind(close, Close);
            Bind(go, () => { int chosen = level; if (App.Try(() => { if (chosen > 0 && !App.Session.IsOpen(chosen)) throw new RefusedException("refused.level"); })) { App.Open(WindowName.Battle, chosen); App.Close(WindowName.Home); } });
            mists = new Copies<UiCell>(mistCell); rewards = new Copies<UiCell>(rewardCell); crew = new Copies<UiCell>(crewCell);
            for (int i = 0; i < places.Length; i++) { int index = i; Bind(places[i].button, () => { place = index; Refresh(); }); }
        }

        protected override void Refresh()
        {
            level = (int)Data;
            var tables = App.Session.Tables; var state = App.Session.State;
            var record = level > 0 ? tables.Level(level) : null;
            title.text = level > 0 ? App.T("prepare.title", level) : App.T("prepare.endless");
            hint.gameObject.SetActive(level == 0); hint.text = App.T("prepare.endless.hint", state.endlessBest);
            mists.Show(level > 0 ? record.Waves.Select(one => one.Mist).Distinct().ToList() : new List<string>(), (cell, id) => { cell.picture.sprite = App.Content.Picture((tables.Mist(id).Trait == MistTrait.boss ? "Mists/boss-" : "Mists/") + id); cell.picture.preserveAspect = true; });
            bool first = level > state.LevelsWon;
            rewardTitle.gameObject.SetActive(level > 0); rewardTitle.text = App.T(first ? "prepare.first" : "prepare.again");
            var list = new List<Reward>(); if (level > 0) { if (first) list.AddRange(record.First); list.AddRange(record.Again); }
            var sums = RewardSum.Of(list); int coins = sums.FindIndex(one => one.Kind == RewardKind.coins);
            if (level > 0) { if (coins < 0) sums.Insert(coins = 0, new RewardSum { Kind = RewardKind.coins, Id = "" }); sums[coins].Count += record.Coins; }
            rewards.Show(sums.Take(5).ToList(), (cell, reward) => cell.SetReward(App, reward));
            for (int i = 0; i < places.Length; i++)
            {
                var one = state.Crew(state.lineup[i]);
                places[i].picture.sprite = App.Content.Picture("Crew/" + one.id); places[i].title.text = App.T("crew." + one.id); places[i].detail.text = App.T("dock.level", one.level);
                places[i].mark.gameObject.SetActive(i == place);
            }
            crew.Show(tables.All.Crew, (cell, member) =>
            {
                var owned = state.Crew(member.Id);
                cell.picture.sprite = App.Content.Picture("Crew/" + member.Id); cell.picture.color = owned != null ? Color.white : Dim;
                cell.detail.text = owned != null ? App.T("dock.level", owned.level) : ""; cell.mark.gameObject.SetActive(state.lineup.Contains(member.Id));
                Bind(cell.button, () => { if (owned == null) { App.Sounds.Play("refuse"); App.Toast.Show(App.T("crew.locked", member.Unlock)); } else App.Try(() => App.Session.Assign(place, member.Id)); });
            });
        }
    }
}
