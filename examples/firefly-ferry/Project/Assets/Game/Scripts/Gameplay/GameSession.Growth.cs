using System.Linq;
using Ferry.Config;
using Ferry.Player;

namespace Ferry.Gameplay
{
    // Crew, ferry parts and gear.
    public sealed partial class GameSession
    {
        public int CrewMostLevel => Tables.All.Growth.CrewCoins.Count + 1;
        public int CrewMostStar => Tables.All.Growth.StarTokens.Count + 1;
        public int PartMostLevel(PartId id) => Tables.Part(id).Costs.Count;
        public int GearMostLevel => Tables.All.Growth.GearCosts.Count + 1;

        // null: there is no higher level.
        public int? CrewCost(string id) { int level = State.Crew(id)?.level ?? 1; return level < CrewMostLevel ? Tables.All.Growth.CrewCoins[level - 1] : (int?)null; }
        public int? StarCost(string id) { int star = State.Crew(id)?.star ?? 1; return star < CrewMostStar ? Tables.All.Growth.StarTokens[star - 1] : (int?)null; }
        public Cost PartCost(PartId id) { int level = PartLevel(id); return level < PartMostLevel(id) ? Tables.Part(id).Costs[level] : null; }
        public Cost GearCost(string id) { int level = State.Gear(id)?.level ?? 1; return level < GearMostLevel ? Tables.All.Growth.GearCosts[level - 1] : null; }
        public int PartLevel(PartId id) => id == PartId.lamp ? State.lamp : id == PartId.hull ? State.hull : State.deck;

        public void RaiseCrew(string id)
        {
            var one = State.Crew(id) ?? throw new RefusedException("refused.crew");
            int cost = CrewCost(id) ?? throw new RefusedException("refused.most");
            Do(() => { Pay(cost); State.Crew(id).level++; Count(GoalKind.upgrade, 1); });
        }

        public void RaiseStar(string id)
        {
            if (State.Crew(id) == null) throw new RefusedException("refused.crew");
            int cost = StarCost(id) ?? throw new RefusedException("refused.most");
            if (State.TokensOf(id) < cost) throw new RefusedException("refused.tokens");
            Do(() => { State.tokens.Find(one => one.id == id).count -= cost; State.Crew(id).star++; Count(GoalKind.upgrade, 1); });
        }

        public void RaisePart(PartId id)
        {
            var cost = PartCost(id) ?? throw new RefusedException("refused.most");
            Do(() =>
            {
                Pay(cost.Coins, cost.Parts);
                if (id == PartId.lamp) State.lamp++; else if (id == PartId.hull) State.hull++; else State.deck++;
                Count(GoalKind.upgrade, 1);
            });
        }

        public void RaiseGear(string id)
        {
            if (State.Gear(id) == null) throw new RefusedException("refused.gear");
            var cost = GearCost(id) ?? throw new RefusedException("refused.most");
            Do(() => { Pay(cost.Coins, cost.Parts); State.Gear(id).level++; Count(GoalKind.upgrade, 1); });
        }

        // Puts a piece on in place of the one in its slot, or takes it off.
        public void Wear(string id)
        {
            if (State.Gear(id) == null) throw new RefusedException("refused.gear");
            var slot = Tables.Gear(id).Slot;
            Do(() => { bool off = State.worn.Remove(id); State.worn.RemoveAll(one => Tables.Gear(one).Slot == slot); if (!off) State.worn.Add(id); });
        }

        public string Worn(GearSlot slot) => State.worn.FirstOrDefault(one => Tables.Gear(one).Slot == slot);

        // Puts a crew member on a place; one who already has a place swaps with it.
        public void Assign(int place, string id)
        {
            if (State.Crew(id) == null) throw new RefusedException("refused.crew");
            Do(() =>
            {
                int old = State.lineup.IndexOf(id);
                if (old >= 0) State.lineup[old] = State.lineup[place];
                State.lineup[place] = id;
            });
        }

        public bool CanRaiseCrew(string id) => State.Crew(id) != null && (CrewCost(id) is int coins && State.coins >= coins || CanRaiseStar(id));
        public bool CanRaiseStar(string id) => State.Crew(id) != null && StarCost(id) is int tokens && State.TokensOf(id) >= tokens;
        public bool CanPay(Cost cost) => cost != null && State.coins >= cost.Coins && State.parts >= cost.Parts;
    }
}
