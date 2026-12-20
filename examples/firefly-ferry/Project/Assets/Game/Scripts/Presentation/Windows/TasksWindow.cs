using System.Collections.Generic;
using System.Linq;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class TasksWindow : FerryWindow
    {
        public Button close, dailyTab, goalsTab; public GameObject dailyDot, goalsDot, chestRow; public UiCell row; public UiCell[] chests; public Text points; public UiBar bar; public ScrollRect scroll; public RectTransform listArea;
        Copies<UiCell> rows; bool goals;

        protected override void Build()
        {
            rows = new Copies<UiCell>(row); Bind(close, Close); Bind(dailyTab, () => { goals = false; Refresh(); scroll.verticalNormalizedPosition = 1; }); Bind(goalsTab, () => { goals = true; Refresh(); scroll.verticalNormalizedPosition = 1; });
            for (int i = 0; i < chests.Length; i++) { int index = i; Bind(chests[i].button, () => { List<Reward> got = null; if (App.Try(() => got = App.Session.TakeChest(index))) App.Open(WindowName.Reward, got); }, ""); }
        }

        protected override void Refresh()
        {
            var session = App.Session; var all = session.Tables.All.Goals;
            dailyTab.image.color = goals ? new Color(.62f, .6f, .72f) : Color.white; goalsTab.image.color = goals ? Color.white : new Color(.62f, .6f, .72f);
            dailyDot.SetActive(all.Daily.Any(session.DailyReady) || Enumerable.Range(0, chests.Length).Any(session.ChestReady)); goalsDot.SetActive(all.Achievements.Any(session.GoalReady));
            chestRow.SetActive(!goals); listArea.offsetMax = new Vector2(listArea.offsetMax.x, goals ? -206 : -396);
            points.text = App.T("tasks.points", session.DailyPoints); bar.Set(session.DailyPoints / 100f);
            for (int i = 0; i < chests.Length; i++) { chests[i].title.text = all.Chests[i].Points.ToString(); chests[i].picture.color = session.ChestTaken(i) ? new Color(.45f, .45f, .5f, .7f) : Color.white; chests[i].mark.gameObject.SetActive(session.ChestReady(i)); }
            if (!goals) rows.Show(all.Daily.OrderBy(one => session.DailyTaken(one) ? 2 : session.DailyReady(one) ? 0 : 1).ToList(), (cell, task) =>
            {
                Fill(cell, task.Goal, task.Count, session.DailyCount(task), session.DailyReady(task), session.DailyTaken(task), App.T("tasks.point", task.Points), null);
                Command(cell.action, () => App.Session.TakeDaily(task.Id), null, "coins");
            });
            else rows.Show(all.Achievements.OrderBy(one => session.GoalTaken(one) ? 2 : session.GoalReady(one) ? 0 : 1).ToList(), (cell, goal) =>
            {
                Fill(cell, goal.Goal, goal.Count, session.GoalCount(goal), session.GoalReady(goal), session.GoalTaken(goal), string.Join("  ", goal.Rewards.Select(one => App.RewardName(one) + (one.Kind == RewardKind.gear ? "" : "×" + one.Count))), goal.Rewards[0]);
                Bind(cell.action, () => { List<Reward> got = null; if (App.Try(() => got = App.Session.TakeAchievement(goal.Id))) App.Open(WindowName.Reward, got); }, "");
            });
        }

        void Fill(UiCell cell, GoalKind goal, int count, long now, bool ready, bool taken, string prize, Reward reward)
        {
            cell.picture.sprite = reward != null ? App.RewardPicture(reward) : App.Content.Picture("Icons/" + (goal == GoalKind.win ? "wheel" : goal == GoalKind.defeat ? "endless" : goal == GoalKind.skill ? "firefly" : goal == GoalKind.boon ? "codex" : goal == GoalKind.upgrade ? "parts" : "signin"));
            cell.title.text = App.T("goal." + goal, App.Number(count)); cell.detail.text = prize; cell.count.text = App.Number(now) + "/" + App.Number(count); cell.bar.Set((float)now / count);
            cell.action.interactable = ready; cell.actionText.text = App.T(taken ? "tasks.taken" : ready ? "tasks.take" : "tasks.going"); cell.frame.color = taken ? new Color(.8f, .78f, .76f, .8f) : Color.white;
        }
    }
}
