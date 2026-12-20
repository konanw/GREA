using System;
using System.Collections.Generic;
using System.Linq;
using Ferry.Config;
using Ferry.Player;
using Grea.Game.Battle;

namespace Ferry.Gameplay
{
    // Idle income, daily tasks, achievements, sign-in and the shop.
    public sealed partial class GameSession
    {
        // ---- idle income ----

        public long IdleSeconds => Math.Max(0, Math.Min(clock.Now - State.idleSince, Tables.All.Growth.Idle.CapHours * 3600L));
        public long IdleCoins => IdleSeconds * (Tables.All.Growth.Idle.CoinsPerHour + (long)Tables.All.Growth.Idle.CoinsPerLevel * State.LevelsWon) / 3600;
        public long IdleParts => IdleSeconds * Tables.All.Growth.Idle.PartsPerHour / 3600;
        public bool IdleFull => IdleSeconds >= Tables.All.Growth.Idle.CapHours * 3600L;

        // doubled: an advertisement was watched to the end.
        public (long coins, long parts) TakeIdle(bool doubled = false)
        {
            long coins = IdleCoins, parts = IdleParts;
            if (coins <= 0) throw new RefusedException("refused.idle");
            if (doubled) { coins *= 2; parts *= 2; }
            Do(() => { if (doubled) CountAd(AdId.idle); State.coins += coins; State.parts += parts; State.idleSince = clock.Now; });
            return (coins, parts);
        }

        // ---- daily tasks ----

        public long DailyCount(DailyRecord task) => Math.Min(task.Count, State.daily.counters.Find(one => one.id == task.Goal.ToString())?.count ?? 0);
        public bool DailyTaken(DailyRecord task) => State.daily.claimed.Contains(task.Id);
        public bool DailyReady(DailyRecord task) => !DailyTaken(task) && DailyCount(task) >= task.Count;
        public int DailyPoints => Tables.All.Goals.Daily.Where(DailyTaken).Sum(task => task.Points);
        public bool ChestTaken(int index) => State.daily.chests.Contains(index);
        public bool ChestReady(int index) => !ChestTaken(index) && DailyPoints >= Tables.All.Goals.Chests[index].Points;

        public void TakeDaily(string id)
        {
            var task = Tables.All.Goals.Daily.Find(one => one.Id == id) ?? throw new RefusedException("refused.goal");
            if (!DailyReady(task)) throw new RefusedException("refused.goal");
            Do(() => State.daily.claimed.Add(id));
        }

        public List<Reward> TakeChest(int index)
        {
            if (!ChestReady(index)) throw new RefusedException("refused.goal");
            var rewards = Tables.All.Goals.Chests[index].Rewards;
            Do(() => { State.daily.chests.Add(index); Grant(rewards); });
            return rewards;
        }

        // ---- achievements ----

        public long GoalCount(AchievementRecord goal) => Math.Min(goal.Count, goal.Goal switch
        {
            GoalKind.stars => State.StarsTotal,
            GoalKind.level => State.LevelsWon,
            GoalKind.crew => State.crew.Count,
            GoalKind.endless => State.endlessBest,
            _ => State.Count(goal.Goal.ToString()),
        });
        public bool GoalTaken(AchievementRecord goal) => State.achievements.Contains(goal.Id);
        public bool GoalReady(AchievementRecord goal) => !GoalTaken(goal) && GoalCount(goal) >= goal.Count;

        public List<Reward> TakeAchievement(string id)
        {
            var goal = Tables.All.Goals.Achievements.Find(one => one.Id == id);
            if (goal == null || !GoalReady(goal)) throw new RefusedException("refused.goal");
            Do(() => { State.achievements.Add(id); Grant(goal.Rewards); });
            return goal.Rewards;
        }

        public bool AnythingToTake => Tables.All.Goals.Daily.Any(DailyReady) || Enumerable.Range(0, Tables.All.Goals.Chests.Count).Any(ChestReady) || Tables.All.Goals.Achievements.Any(GoalReady);

        // ---- sign-in: one step a day, starting over after the seventh; a missed day does not reset it ----

        public bool SigninReady => State.signinDay != clock.Today;
        public int SigninStep => State.signinDays % Tables.All.Goals.Signin.Count;   // The step to take next.

        public List<Reward> Signin()
        {
            if (!SigninReady) throw new RefusedException("refused.signin");
            var rewards = Tables.All.Goals.Signin[SigninStep].Rewards;
            Do(() => { State.signinDays++; State.signinDay = clock.Today; Grant(rewards); });
            return rewards;
        }

        // ---- shop ----

        public IEnumerable<(GoodsRecord goods, int left)> Goods() =>
            State.shop.goods.Select((id, index) => { var one = Tables.All.Shop.Goods.Find(g => g.Id == id); return (one, one.Daily - State.shop.bought[index]); });

        void StockShop()
        {
            // Goods follow from the day and the number of refreshes; only crew the player has are offered.
            var random = new BattleRandom((ulong)State.shop.day * 31UL + (ulong)State.shop.refreshes + (ulong)State.idleSince).Stream("shop");
            var open = Tables.All.Shop.Goods.Where(one => one.Rewards.All(r => r.Kind != RewardKind.tokens || State.Crew(r.Id) != null)).ToList();
            State.shop.goods.Clear(); State.shop.bought.Clear();
            while (State.shop.goods.Count < Tables.All.Shop.Shown && open.Count > 0)
            {
                int index = random.Weighted(open.Select(one => one.Weight).ToList());
                State.shop.goods.Add(open[index].Id); State.shop.bought.Add(0); open.RemoveAt(index);
            }
        }

        public void RefreshShop() => Do(() => { Pay(0, 0, Tables.All.Shop.RefreshPearls); State.shop.refreshes++; StockShop(); });

        public List<Reward> Buy(string id)
        {
            int index = State.shop.goods.IndexOf(id);
            if (index < 0) throw new RefusedException("refused.goods");
            var goods = Tables.All.Shop.Goods.Find(one => one.Id == id);
            if (State.shop.bought[index] >= goods.Daily) throw new RefusedException("refused.soldout");
            Do(() => { Pay(goods.Coins, 0, goods.Pearls); State.shop.bought[index]++; Grant(goods.Rewards); });
            return goods.Rewards;
        }
    }
}
