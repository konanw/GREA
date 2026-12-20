using System;
using Ferry.Config;
using Grea.Game.Battle;

namespace Ferry.Battle
{
    // Plays in place of a person, about as well as someone who knows the rules but reacts twice a second: steers to the lane in most danger, leaves
    // announced blows, uses skills when they are worth it and prefers rare boons of a kind it already has.
    public sealed class FerryPilot : IBattlePilot
    {
        public void Decide(IBattle battle, int tick, Action<string, string> input)
        {
            var state = (Voyage)battle;
            if (state.Offer != null) { input("boon", Pick(state).ToString()); return; }
            if (state.Down) { input("revive", "1"); return; }
            if (tick % 10 != 0) return;
            int lane = Steer(state);
            if (lane != state.Lane) input("lane", lane.ToString());
            int skill = Skill(state);
            if (skill >= 0) input("skill", skill.ToString());
        }

        static int Steer(Voyage state)
        {
            int blow = state.Boss?.Boss.Warning > 0 ? state.Boss.Boss.Lanes : 0, best = state.Lane;
            long most = long.MinValue;
            for (int lane = 0; lane < Voyage.Lanes; lane++)
            {
                long danger = lane == state.Lane ? 60 : 0;
                foreach (var one in state.Mists)
                    if (one.Alive && one.Lane == lane) danger += one.IsBoss ? 900 : 4L * one.Bite * (Voyage.Far - one.Distance) / Voyage.Far * (one.Distance < 35000 ? 3 : 1) + 20;
                if ((blow >> lane & 1) != 0) danger -= 1000000;
                if (danger > most) { most = danger; best = lane; }
            }
            return best;
        }

        static int Skill(Voyage state)
        {
            int near = 0, inLane = 0;
            foreach (var one in state.Mists) if (one.Alive) { if (one.Distance < 60000) near++; if (one.Lane == state.Lane) inLane += one.IsBoss || one.Elite ? 4 : 1; }
            for (int i = 0; i < state.Crew.Count; i++)
            {
                var one = state.Crew[i];
                if (state.Light < state.Cost(one)) continue;
                bool worth = one.Record.Pattern switch
                {
                    CrewPattern.herbs => state.Hull * 100 < state.HullFull * 60,
                    CrewPattern.guard => state.Shield == 0 && (near >= 3 || state.Boss != null),
                    CrewPattern.beam => inLane >= 3,
                    _ => near >= 4 || state.Boss != null && state.Boss.Distance <= Voyage.BossStop,
                };
                if (worth) return i;
            }
            return -1;
        }

        public static int Pick(Voyage state)
        {
            int best = 0, most = int.MinValue;
            for (int i = 0; i < state.Offer.Count; i++)
            {
                var boon = state.Offer[i];
                int worth = boon.Rarity * 20 + state.TagCount(boon.Tag) * 4;
                foreach (var effect in boon.Effects)
                {
                    if (effect.Stat == Stat.heal) worth += state.Hull * 100 < state.HullFull * 55 ? 45 : -20;
                    if (effect.Stat == Stat.coins) worth -= 30;
                    if (effect.Stat == Stat.lampDamage || effect.Stat == Stat.lampHaste) worth += 16;
                }
                if (worth > most) { most = worth; best = i; }
            }
            return best;
        }
    }
}
