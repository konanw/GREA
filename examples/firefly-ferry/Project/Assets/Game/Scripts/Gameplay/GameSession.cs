using System;
using System.Collections.Generic;
using System.Linq;
using Ferry.Config;
using Ferry.Player;

namespace Ferry.Gameplay
{
    // The player's account and everything that can be done with it outside a battle. Every command works on the state, saves it and only then reports the
    // change; when saving fails the state is put back and the error goes to the caller. Split by subject into GameSession.*.cs.
    public sealed partial class GameSession
    {
        readonly IPlayerStore store;
        readonly IClock clock;
        readonly Func<PlayerState, PlayerState> copy;

        public GameTables Tables { get; }
        public PlayerState State { get; private set; }
        public event Action Changed;

        // copy: a deep copy of the state, kept while a command runs.
        public GameSession(GameTables tables, IPlayerStore store, IClock clock, Func<PlayerState, PlayerState> copy)
        {
            Tables = tables; this.store = store; this.clock = clock; this.copy = copy;
            State = store.Load() ?? NewPlayer();
            if (State.version > PlayerState.CurrentVersion) throw new InvalidOperationException("The save is from a newer version of the game");
            Do(() => { State.version = PlayerState.CurrentVersion; StartDay(); });
        }

        PlayerState NewPlayer()
        {
            var start = Tables.All.Growth.Start;
            var state = new PlayerState { coins = start.Coins, pearls = start.Pearls, parts = start.Parts, idleSince = clock.Now };
            foreach (var id in start.Crew) { state.crew.Add(new OwnedCrew { id = id }); state.lineup.Add(id); }
            return state;
        }

        void Do(Action change)
        {
            var before = copy(State);
            try { change(); store.Save(State); }
            catch { State = before; throw; }
            Changed?.Invoke();
        }

        // Goes on with another save of the same player, from the cloud. Language and volumes stay as they are on this device.
        public void Replace(PlayerState other) => Do(() => { other.settings = State.settings; other.version = PlayerState.CurrentVersion; State = other; StartDay(); });

        // ---- settings ----

        public void Set(Action<SettingsState> change) => Do(() => change(State.settings));
        public void See(string what) { if (!State.Seen(what)) Do(() => State.seen.Add(what)); }

        // Called when the game returns to the foreground or a menu opens: a new day brings new tasks and goods.
        public void Refresh() { if (State.daily.day != clock.Today) Do(StartDay); }

        void StartDay()
        {
            if (State.daily.day == clock.Today) return;
            State.daily = new DailyState { day = clock.Today };
            Count(GoalKind.login, 1);
            State.shop = new ShopState { day = clock.Today };
            StockShop();
        }

        // ---- money ----

        void Pay(long coins, long parts = 0, long pearls = 0)
        {
            if (State.coins < coins) throw new RefusedException("refused.coins");
            if (State.parts < parts) throw new RefusedException("refused.parts");
            if (State.pearls < pearls) throw new RefusedException("refused.pearls");
            State.coins -= coins; State.parts -= parts; State.pearls -= pearls;
            if (coins > 0) Count(GoalKind.spend, coins);
        }

        void Grant(IEnumerable<Reward> rewards) { foreach (var reward in rewards) Grant(reward.Kind, reward.Id, reward.Count); }

        void Grant(RewardKind kind, string id, int count)
        {
            switch (kind)
            {
                case RewardKind.coins: State.coins += count; break;
                case RewardKind.pearls: State.pearls += count; break;
                case RewardKind.parts: State.parts += count; break;
                case RewardKind.tokens:
                    var held = State.tokens.Find(one => one.id == id);
                    if (held == null) State.tokens.Add(held = new Tokens { id = id });
                    held.count += count;
                    break;
                case RewardKind.gear:
                    if (State.Gear(id) != null) { State.parts += 5 * Tables.Gear(id).Rarity; break; }   // A second piece is taken apart.
                    State.gear.Add(new OwnedGear { id = id });
                    var slot = Tables.Gear(id).Slot;
                    if (!State.worn.Any(one => Tables.Gear(one).Slot == slot)) State.worn.Add(id);
                    break;
            }
        }

        // ---- counting ----

        void Count(GoalKind goal, long amount)
        {
            if (amount <= 0) return;
            Add(State.counters, goal.ToString(), amount);
            Add(State.daily.counters, goal.ToString(), amount);
        }

        static void Add(List<Counter> counters, string id, long amount)
        {
            var found = counters.Find(one => one.id == id);
            if (found == null) counters.Add(found = new Counter { id = id });
            found.count += amount;
        }
    }
}
