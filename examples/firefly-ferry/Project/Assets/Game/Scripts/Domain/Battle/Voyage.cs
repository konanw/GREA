using System;
using System.Collections.Generic;
using Ferry.Config;
using Grea.Game.Battle;
using Grea.Game.Contracts;

namespace Ferry.Battle
{
    // One crossing. The ferry moves between three lanes; its lamp strikes the first mist of its lane, the crew strike in their own ways, fallen mist gives
    // experience for boons and light for skills. Won when every wave is gone, lost when the hull is.
    // Inputs: "lane" 0..2, "skill" 0..2 (place in the crew), "boon" 0..2 (place in the offer), "revive" 1 or 0 (go on or give up after the hull is gone, when the
    // account brings "revives"). While an offer is open or the ferry is down the battle stands still.
    public sealed class Voyage : IBattle
    {
        public const int Lanes = 3, Far = 100000, BossStop = 52000, Second = 20;
        const int WarningTicks = 36, EliteHealth = 320, BurnTicks = 60, HasteReach = 30000, ReviveHull = 50, RevivePush = 45000;

        readonly GameTables tables; readonly BattleTable rules; readonly BattleRandom random; readonly BattleTrace trace;
        readonly BattleStats stats; readonly LevelRecord level; readonly int baseHull;
        readonly List<Arrival> arrivals = new List<Arrival>();
        readonly Dictionary<string, int> boons = new Dictionary<string, int>(StringComparer.Ordinal);
        readonly SortedSet<string> met = new SortedSet<string>(StringComparer.Ordinal);
        readonly int[] tags = new int[4];
        readonly List<MistUnit> mists = new List<MistUnit>();
        readonly List<Happening> now = new List<Happening>();
        int time, next, ids, lampWait, moveLeft, light, lightWait, experience, wanted, taken, pendingOffers, defeated, bosses, skills, wave, revives;
        long damage;

        struct Arrival { public int At, Lane, Power, Bite; public bool Elite; public MistRecord Mist; }

        public BattleOutcome Outcome { get; private set; } = BattleOutcome.Running;
        public IReadOnlyList<MistUnit> Mists => mists;
        public IReadOnlyList<CrewUnit> Crew { get; }
        public IReadOnlyList<Happening> Now => now;                          // Of the last step only.
        public IReadOnlyDictionary<string, int> Boons => boons;
        public IReadOnlyList<BoonRecord> Offer { get; private set; }        // null: no choice is open.
        public bool Down { get; private set; }                              // The hull is gone, but the ferry may go on.
        public bool Revived { get; private set; }
        public BattleStats Stats => stats;
        public int Hull { get; private set; }
        public int HullFull { get; private set; }
        public int Shield { get; private set; }
        public int Lane { get; private set; } = 1;
        public int Light => light / 100;
        public int LightShare => light % 100;                               // Percent of the next light.
        public int LightMost => rules.EnergyMax;
        public int ExperienceShare => Math.Min(100, experience * 100 / Math.Max(1, wanted));
        public IReadOnlyCollection<string> Met => met;                      // Ids of the mists that appeared.
        public int BoonsTaken => taken;
        public int Defeated => defeated;
        public int Wave => wave;                                            // Endless only: the wave under way.
        public bool IsEndless => level == null;
        public int Seconds => time / Second;
        // How far the ferry has come. The last hundredth needs the last mist to be gone.
        public int Progress => IsEndless ? 0 : Math.Min(99, time * 100 / (level.Seconds * Second));
        public int Cost(CrewUnit one) => Math.Max(1, one.Record.Cost - stats[Stat.skillCost]);
        public MistUnit Boss => mists.Find(one => one.IsBoss);

        public Voyage(GameTables tables, BattleSetup setup, BattleRandom random, BattleTrace trace)
        {
            this.tables = tables; this.random = random; this.trace = trace; rules = tables.All.Rules;
            level = setup.Level == FerryGame.Endless ? null : tables.Level(int.Parse(setup.Level));
            stats = Loadout.Stats(tables, setup.Account);
            var crew = new List<CrewUnit>();
            foreach (JsonObject one in (List<object>)setup.Account["crew"])
            {
                var record = tables.Crew((string)one["id"]);
                crew.Add(new CrewUnit { Record = record, Index = crew.Count, Wait = record.Pace / 2 + crew.Count * 4,
                                        Attack = Loadout.CrewAttack(tables, record, Loadout.Number(one["level"]), Loadout.Number(one["star"])) });
            }
            Crew = crew;
            baseHull = rules.Hull;
            Hull = HullFull = stats.On(baseHull, Stat.hullMax);
            light = rules.EnergyStart * 100;
            wanted = rules.ExperienceFirst;
            revives = level == null ? 0 : Loadout.Number(setup.Account["revives"]);
            if (level != null)
                foreach (var one in level.Waves)
                    for (int i = 0; i < one.Count; i++)
                        arrivals.Add(new Arrival { At = one.At * Second + i * one.Gap, Lane = one.Lane - 1, Mist = tables.Mist(one.Mist), Elite = one.Elite, Power = level.Power, Bite = level.Bite });
            SortArrivals();
        }

        // List.Sort is not stable; equal times keep the order of the table through the index.
        void SortArrivals()
        {
            var keyed = new List<KeyValuePair<long, Arrival>>();
            for (int i = 0; i < arrivals.Count; i++) keyed.Add(new KeyValuePair<long, Arrival>(arrivals[i].At * 10000L + i, arrivals[i]));
            keyed.Sort((a, b) => a.Key.CompareTo(b.Key));
            for (int i = 0; i < keyed.Count; i++) arrivals[i] = keyed[i].Value;
        }

        public void Step(int tick, IReadOnlyList<BattleInput> inputs)
        {
            now.Clear();
            foreach (var input in inputs) Take(input);
            if (Offer != null || Down || Outcome != BattleOutcome.Running) return;
            time++;
            if (IsEndless && time % (rules.Endless.Every * Second) == 1) NextEndlessWave();
            while (next < arrivals.Count && arrivals[next].At <= time) { var one = arrivals[next++]; Appear(one.Mist, one.Lane < 0 ? random.Stream("lane").Range(0, Lanes) : one.Lane, Far, one.Power, one.Bite, one.Elite); }
            Shine();
            foreach (var one in Crew) if (--one.Wait <= 0) { one.Wait = stats.Pause(one.Record.Pace, Stat.crewHaste); Act(one); }
            Advance();
            Recover();
            mists.RemoveAll(one => !one.Alive);
            if (Hull <= 0 && revives > 0) { revives--; Down = true; }
            else if (Hull <= 0) Outcome = BattleOutcome.Loss;
            else if (!IsEndless && next == arrivals.Count && mists.Count == 0) Outcome = BattleOutcome.Win;
            else if (pendingOffers > 0) OpenOffer();
        }

        void Take(BattleInput input)
        {
            if (!int.TryParse(input.Argument, out int index) || index < 0) return;
            if (Down) { if (input.Command == "revive") { Down = false; if (index == 1) Revive(); else Outcome = BattleOutcome.Loss; } return; }
            if (input.Command == "boon" && Offer != null && index < Offer.Count) { Choose(Offer[index]); return; }
            if (Offer != null) return;
            if (input.Command == "lane" && index < Lanes && index != Lane) { moveLeft = rules.LaneTicks * Math.Abs(index - Lane); Lane = index; trace.Event("lane", index); }
            if (input.Command == "skill" && index < Crew.Count && Light >= Cost(Crew[index])) UseSkill(Crew[index]);
        }

        // Half of the hull is back and the mist falls back; what was announced or close to the ferry must not end the second chance at once.
        void Revive()
        {
            Revived = true; Hull = HullFull * ReviveHull / 100;
            foreach (var one in mists) { if (one.IsBoss) { one.Boss.Warning = one.Boss.Lanes = 0; one.Boss.Rest = 2 * Second; } else one.Distance = Math.Min(Far, one.Distance + RevivePush); }
            trace.Event("revive", Hull); now.Add(new Happening(Sight.Revive, 0, 0, Hull));
        }

        // ---- the ferry ----

        void Shine()
        {
            if (moveLeft > 0) { moveLeft--; return; }
            if (--lampWait > 0) return;
            lampWait = stats.Pause(rules.LampPace, Stat.lampHaste);
            int hit = stats.On(rules.LampAttack, Stat.lampDamage);
            Beam(Lane, hit, 1 + stats[Stat.pierce]);
            if (stats[Stat.side] > 0)
                for (int lane = Math.Max(0, Lane - 1); lane <= Math.Min(Lanes - 1, Lane + 1); lane++) if (lane != Lane) Beam(lane, hit * stats[Stat.side] / 100, 1);
        }

        void Beam(int lane, int hit, int most)
        {
            var found = InLane(lane);
            if (found.Count == 0) return;
            for (int i = 0; i < Math.Min(most, found.Count); i++)
            {
                var one = found[i];
                now.Add(new Happening(Sight.Shot, -1, one.Id, lane));
                Strike(one, hit, true);
                if (!one.Alive) continue;
                if (stats[Stat.burn] > 0) Burn(one, hit * stats[Stat.burn] / 200);
                if (stats[Stat.slow] > 0) Slow(one, Math.Min(60, stats[Stat.slow]), Second);
                if (!one.IsBoss && stats[Stat.knock] > 0 && random.Stream("knock").Chance(Math.Min(60, stats[Stat.knock]), 100)) Push(one, 7000);
            }
            for (int i = 0, left = stats[Stat.chain]; i < mists.Count && left > 0; i++)
                if (mists[i].Alive && mists[i].Lane != lane) { now.Add(new Happening(Sight.Shot, found[0].Id, mists[i].Id, lane)); Strike(mists[i], hit / 2, true); left--; }
        }

        // ---- the crew ----

        void Act(CrewUnit one)
        {
            int hit = stats.On(one.Attack, Stat.crewDamage);
            switch (one.Record.Pattern)
            {
                case CrewPattern.beam: foreach (var mist in InLane(Lane)) CrewHit(one, mist, hit); break;
                case CrewPattern.net: if (First(InLane(Lane)) is MistUnit netted) { CrewHit(one, netted, hit); Slow(netted, 35, 2 * Second); } break;
                case CrewPattern.arrows: foreach (var mist in Nearest(2)) CrewHit(one, mist, hit); break;
                case CrewPattern.drum:
                    for (int lane = 0; lane < Lanes; lane++) if (First(InLane(lane)) is MistUnit drummed) { CrewHit(one, drummed, hit); Push(drummed, 4000); }
                    break;
                case CrewPattern.herbs: if (Hull < HullFull) Mend(hit); break;
                case CrewPattern.swarm: for (int i = 0; i < 3; i++) if (Any() is MistUnit stung) CrewHit(one, stung, hit); break;
                case CrewPattern.guard: if (Shield < HullFull / 5) Guard(hit); break;
                case CrewPattern.mark: if (Strongest() is MistUnit marked) { CrewHit(one, marked, hit); Mark(marked, 4 * Second); } break;
            }
        }

        void CrewHit(CrewUnit one, MistUnit mist, int hit)
        {
            now.Add(new Happening(Sight.Shot, one.Index, mist.Id, mist.Lane, one.Record.Id));
            Strike(mist, hit, false);
        }

        void UseSkill(CrewUnit one)
        {
            light -= Cost(one) * 100; skills++;
            trace.Event("skill", one.Index, light);
            now.Add(new Happening(Sight.Skill, one.Index, Lane, 0, one.Record.Id));
            int power = stats.On(one.Record.Power, Stat.skillPower), hit = stats.On(one.Attack, Stat.crewDamage) * power / 100, ticks = one.Record.Seconds * Second;
            var all = mists.FindAll(mist => mist.Alive);
            switch (one.Record.Pattern)
            {
                case CrewPattern.beam: foreach (var mist in InLane(Lane)) Strike(mist, hit, false); break;
                case CrewPattern.net: foreach (var mist in all) { Strike(mist, hit, false); Slow(mist, 60, ticks); } break;
                case CrewPattern.arrows: for (int i = 0; i < 14; i++) if (Any() is MistUnit shot) { now.Add(new Happening(Sight.Shot, one.Index, shot.Id, shot.Lane, one.Record.Id)); Strike(shot, hit, false); } break;
                case CrewPattern.drum: foreach (var mist in all) { Strike(mist, hit, false); Push(mist, 26000); } break;
                case CrewPattern.herbs: Mend(HullFull * power / 100); break;
                case CrewPattern.swarm: foreach (var mist in all) { Strike(mist, hit, false); Burn(mist, hit / 2, ticks); } break;
                case CrewPattern.guard: Guard(HullFull * power / 100); break;
                case CrewPattern.mark: foreach (var mist in all) { Strike(mist, hit, false); Mark(mist, 2 * ticks); mist.StillLeft = Math.Max(mist.StillLeft, mist.IsBoss ? ticks / 3 : ticks); } break;
            }
        }

        // ---- effects ----

        void Strike(MistUnit one, int hit, bool lamp)
        {
            if (!one.Alive) return;
            if (one.Parries > 0) { one.Parries--; now.Add(new Happening(Sight.Parry, 0, one.Id, one.Parries)); return; }
            bool critical = random.Stream("critical").Chance(Math.Min(100, rules.Critical + stats[Stat.crit]), 100);
            if (critical) hit = hit * (rules.CriticalDamage + stats[Stat.critDamage]) / 100;
            if (one.IsBoss) hit = stats.On(hit, Stat.bossDamage);
            if (one.MarkLeft > 0) hit = hit * 125 / 100;
            hit = Math.Max(1, hit * random.Stream("hit").Range(92, 109) / 100 - one.Armor);
            Lose(one, hit, critical ? Sight.Critical : Sight.Hit);
            if (one.Alive && !one.IsBoss && one.Health * 100 < one.Full * stats[Stat.execute]) Lose(one, one.Health, Sight.Critical);
        }

        void Lose(MistUnit one, int hit, Sight sight)
        {
            hit = Math.Min(hit, one.Health);
            one.Health -= hit; damage += hit;
            now.Add(new Happening(sight, 0, one.Id, hit));
            if (one.Boss != null && !one.Boss.SecondPhase && one.Record.Phases > 1 && one.Alive && one.Health * 2 < one.Full)
            {
                one.Boss.SecondPhase = true; one.Boss.Rest = Second;
                trace.Event("phase", one.Id); now.Add(new Happening(Sight.Phase, 0, one.Id, 2));
            }
            if (!one.Alive) Fall(one);
        }

        void Fall(MistUnit one)
        {
            defeated++; if (one.IsBoss) bosses++;
            trace.Event("fall", one.Id, one.Distance);
            now.Add(new Happening(Sight.Fall, one.Lane, one.Id, one.Distance, one.Record.Id));
            light = Math.Min(rules.EnergyMax * 100, light + rules.EnergyKill);
            experience += stats.On(one.Experience, Stat.experience);
            while (experience >= wanted) { experience -= wanted; wanted += rules.ExperienceStep; pendingOffers++; }
            if (one.Record.Trait == MistTrait.split)
                for (int i = 0; i < one.Record.Amount; i++)
                    Appear(tables.Mist("wisp"), Math.Max(0, Math.Min(Lanes - 1, one.Lane + (i % 2 == 0 ? -1 : 1))), one.Distance, one.Full * 45 / Math.Max(1, tables.Mist("wisp").Health), one.Bite * 60 / Math.Max(1, tables.Mist("wisp").Bite), false, 1);
        }

        void Slow(MistUnit one, int share, int ticks) { one.SlowShare = Math.Max(one.SlowLeft > 0 ? one.SlowShare : 0, one.IsBoss ? share / 2 : share); one.SlowLeft = Math.Max(one.SlowLeft, ticks); }
        void Mark(MistUnit one, int ticks) { one.MarkLeft = Math.Max(one.MarkLeft, ticks); now.Add(new Happening(Sight.Mark, 0, one.Id, ticks)); }
        void Burn(MistUnit one, int hit, int ticks = BurnTicks) { one.BurnHit = Math.Max(one.BurnLeft > 0 ? one.BurnHit : 0, Math.Max(1, hit)); one.BurnLeft = Math.Max(one.BurnLeft, ticks); }
        void Push(MistUnit one, int far) { if (one.IsBoss || !one.Alive) return; one.Distance = Math.Min(Far, one.Distance + far); now.Add(new Happening(Sight.Knock, 0, one.Id, far)); }

        void Mend(int amount)
        {
            amount = Math.Min(Math.Max(1, amount), HullFull - Hull);
            if (amount <= 0) return;
            Hull += amount; trace.Event("mend", Hull); now.Add(new Happening(Sight.Heal, 0, 0, amount));
        }

        void Guard(int amount) { Shield = Math.Min(HullFull, Shield + Math.Max(1, amount)); trace.Event("guard", Shield); now.Add(new Happening(Sight.Shield, 0, 0, amount)); }

        void Hurt(int amount, int lane)
        {
            amount = Math.Max(1, amount - stats[Stat.armor]);
            int kept = Math.Min(Shield, amount);
            Shield -= kept; Hull = Math.Max(0, Hull - (amount - kept));
            trace.Event("hurt", lane, amount, Hull); now.Add(new Happening(Sight.Bite, lane, 0, amount));
        }

        void Recover()
        {
            if (light < rules.EnergyMax * 100 && ++lightWait >= 2)
            {
                lightWait = 0;
                light = Math.Min(rules.EnergyMax * 100, light + stats.On(200, Stat.energyHaste) / rules.EnergyPace);
            }
            if (time % Second == 0 && stats[Stat.regen] > 0) Mend(HullFull * stats[Stat.regen] / 1000);
        }

        // ---- the mist ----

        void Appear(MistRecord record, int lane, int distance, int power, int bite, bool elite, int experienceMost = int.MaxValue)
        {
            int health = Math.Max(1, record.Health * power / 100 * (elite ? EliteHealth : 100) / 100);
            var one = new MistUnit
            {
                Id = ++ids, Record = record, Lane = lane, Distance = distance, Health = health, Full = health, Elite = elite, Speed = elite ? record.Speed * 7 / 10 : record.Speed,
                Armor = record.Armor * (200 + power) / 300, Bite = record.Bite * bite / 100 * (elite ? 2 : 1), Experience = Math.Min(experienceMost, elite ? record.Experience * 4 : record.Experience),
                Parries = record.Trait == MistTrait.parry ? record.Amount : 0, Boss = record.Trait == MistTrait.boss ? new BossState { Rest = 2 * Second } : null,
            };
            mists.Add(one); met.Add(record.Id);
            trace.Event("appear", one.Id, lane, health);
            now.Add(new Happening(Sight.Appear, lane, one.Id, elite ? 1 : 0, record.Id));
        }

        void Advance()
        {
            int count = mists.Count;
            for (int i = 0; i < count; i++)
            {
                var one = mists[i];
                if (!one.Alive) continue;
                if (one.BurnLeft > 0 && one.BurnLeft-- % 10 == 0) { Lose(one, Math.Min(one.BurnHit, one.Health), Sight.Burn); if (!one.Alive) continue; }
                if (one.MarkLeft > 0) one.MarkLeft--;
                if (one.HasteLeft > 0) one.HasteLeft--;
                if (one.StillLeft > 0) { one.StillLeft--; continue; }
                if (one.Record.Trait == MistTrait.haste && time % 10 == 0)
                    foreach (var other in mists) if (other != one && Math.Abs(other.Distance - one.Distance) < HasteReach) other.HasteLeft = 12;
                int speed = one.Speed * (one.HasteLeft > 0 ? 100 + 35 : 100) / 100;
                if (one.SlowLeft > 0) { one.SlowLeft--; speed = speed * (100 - one.SlowShare) / 100; }
                if (one.IsBoss && !one.Boss.Charging && one.Distance <= BossStop) { BossActs(one); continue; }
                one.Distance -= speed;
                if (one.Distance > 0) continue;
                one.Health = 0;
                Hurt(one.IsBoss ? HullFull * 2 + Shield : one.Bite, one.Lane);
                if (stats[Stat.thorns] > 0) foreach (var other in InLane(one.Lane)) if (other.Distance < 40000) Strike(other, one.Bite * stats[Stat.thorns] / 100, false);
            }
        }

        void BossActs(MistUnit boss)
        {
            var state = boss.Boss;
            if (state.Warning > 0)
            {
                if (--state.Warning > 0) return;
                int strength = boss.Record.Attack * (level?.Bite ?? 100 + wave * 4) / 100 * (100 + 8 * state.Blows) / 100;
                state.Blows++;
                trace.Event("blow", boss.Id, state.Lanes);
                now.Add(new Happening(Sight.Blow, boss.Id, state.Lanes, strength));
                if ((state.Lanes >> Lane & 1) != 0) Hurt(strength, Lane);
                state.Lanes = 0;
                return;
            }
            if (--state.Rest > 0) return;
            state.Acts++;
            state.Rest = boss.Record.Rest * (state.SecondPhase ? 70 : 100) / 100;
            if (random.Stream("boss").Chance(60, 100))
            {
                // The blow aims at the ferry; in the second phase it covers a neighbouring lane too.
                state.Lanes = 1 << Lane;
                if (state.SecondPhase) state.Lanes |= 1 << (Lane == 1 ? random.Stream("boss").Range(0, 2) * 2 : 1);
                state.Warning = WarningTicks;
                now.Add(new Happening(Sight.Warn, boss.Id, state.Lanes, WarningTicks));
            }
            else
            {
                var called = tables.Mist(boss.Record.Calls);
                int power = level?.Power ?? EndlessPower(wave);
                for (int lane = 0; lane < Lanes; lane++) Appear(called, lane, boss.Distance + 16000, power, level?.Bite ?? 100 + wave * 4, false);
            }
        }

        // ---- endless ----

        int EndlessPower(int number) => 100 + rules.Endless.Growth * number + 2 * number * number;

        void NextEndlessWave()
        {
            wave++;
            trace.Event("wave", wave);
            var stream = random.Stream("endless");
            int power = EndlessPower(wave), bite = 100 + wave * 4;
            if (wave % rules.Endless.Boss == 0) Add(tables.Mist(rules.Endless.Bosses[wave / rules.Endless.Boss % rules.Endless.Bosses.Count]), 1, 0, 1, power * 45 / 100, bite, false);
            int kinds = wave < 4 ? 1 : 2;
            for (int i = 0; i < kinds; i++)
            {
                var mist = tables.Mist(rules.Endless.Pool[stream.Range(0, Math.Min(rules.Endless.Pool.Count, 1 + wave / 2))]);
                int count = Math.Max(1, (rules.Endless.Count + wave / 4) * 70 / Math.Max(70, mist.Health));
                Add(mist, count, 12 + stream.Range(0, 10), -1, power, bite, wave % 5 == 0 && i == 0);
            }
        }

        void Add(MistRecord mist, int count, int gap, int lane, int power, int bite, bool elite)
        {
            for (int i = 0; i < count; i++) arrivals.Add(new Arrival { At = time + i * gap, Lane = lane, Mist = mist, Elite = elite && i == 0, Power = power, Bite = bite });
            arrivals.RemoveRange(0, next); next = 0;
            SortArrivals();
        }

        // ---- boons ----

        void OpenOffer()
        {
            pendingOffers--;
            var open = new List<BoonRecord>();
            var weights = new List<int>();
            foreach (var boon in tables.All.Boons)
                if (!boons.TryGetValue(boon.Id, out int count) || count < boon.Most) { open.Add(boon); weights.Add(boon.Weight); }
            var offer = new List<BoonRecord>();
            while (offer.Count < rules.OfferSize && open.Count > 0)
            {
                int index = random.Stream("boons").Weighted(weights);
                offer.Add(open[index]); open.RemoveAt(index); weights.RemoveAt(index);
            }
            if (offer.Count > 0) Offer = offer;
        }

        void Choose(BoonRecord boon)
        {
            Offer = null; taken++;
            boons[boon.Id] = boons.TryGetValue(boon.Id, out int count) ? count + 1 : 1;
            trace.Event("boon", tables.All.Boons.IndexOf(boon));
            now.Add(new Happening(Sight.Boon, 0, 0, boons[boon.Id], boon.Id));
            Apply(boon.Effects);
            if (++tags[(int)boon.Tag] == rules.Resonance)
                foreach (var bonus in rules.Resonances) if (bonus.Tag == boon.Tag) { stats.Add(bonus.Stat, bonus.Amount); now.Add(new Happening(Sight.Resonance, 0, 0, bonus.Amount, bonus.Tag.ToString())); }
            if (pendingOffers > 0) OpenOffer();
        }

        public int TagCount(BoonTag tag) => tags[(int)tag];

        void Apply(IEnumerable<BoonEffect> effects)
        {
            stats.Add(effects);
            foreach (var effect in effects)
            {
                if (effect.Stat == Stat.hullMax) { int full = stats.On(baseHull, Stat.hullMax); Hull += full - HullFull; HullFull = full; }
                if (effect.Stat == Stat.heal) Mend(HullFull * effect.Amount / 100);
                if (effect.Stat == Stat.shield) Guard(HullFull * effect.Amount / 100);
                if (effect.Stat == Stat.energyNow) light = Math.Min(rules.EnergyMax * 100, light + effect.Amount * 100);
            }
        }

        // ---- finding ----

        List<MistUnit> InLane(int lane)
        {
            var found = mists.FindAll(one => one.Alive && one.Lane == lane);
            found.Sort(ByDistance);
            return found;
        }

        static int ByDistance(MistUnit a, MistUnit b) => a.Distance != b.Distance ? a.Distance.CompareTo(b.Distance) : a.Id.CompareTo(b.Id);
        static MistUnit First(List<MistUnit> found) => found.Count > 0 ? found[0] : null;
        List<MistUnit> Nearest(int most) { var found = mists.FindAll(one => one.Alive); found.Sort(ByDistance); return found.Count > most ? found.GetRange(0, most) : found; }
        MistUnit Any() { var found = mists.FindAll(one => one.Alive); return found.Count == 0 ? null : found[random.Stream("target").Range(0, found.Count)]; }
        MistUnit Strongest() { MistUnit best = null; foreach (var one in mists) if (one.Alive && (best == null || one.Health > best.Health)) best = one; return best; }

        // ---- the end ----

        public int StarsEarned
        {
            get
            {
                int stars = 0;
                if (Outcome == BattleOutcome.Win) foreach (int share in rules.Stars) if (stars == 0 || !Revived && Hull * 100 >= HullFull * share) stars++; else break;
                return stars;
            }
        }

        public void Finish(BattleTotals totals)
        {
            totals.Gains["coins"] = Coins;
            totals.Facts["hullPercent"] = HullFull == 0 ? 0 : 100 * Hull / HullFull;
            totals.Facts["stars"] = StarsEarned;
            totals.Facts["boons"] = taken;
            totals.Facts["skills"] = skills;
            totals.Facts["defeated"] = defeated;
            totals.Facts["bosses"] = bosses;
            totals.Facts["damage"] = damage;
            totals.Facts["wave"] = wave;
        }

        // A lost crossing still pays for the way that was made.
        int Coins => stats.On(IsEndless ? wave * 40 : Outcome == BattleOutcome.Win ? level.Coins : level.Coins * Progress / 250, Stat.coins);
    }
}
