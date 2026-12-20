using Ferry.Config;

namespace Ferry.Battle
{
    public sealed class MistUnit
    {
        public int Id, Lane, Distance, Health, Full, Armor, Speed, Bite, Experience, Parries;
        public int SlowLeft, SlowShare, StillLeft, MarkLeft, BurnLeft, BurnHit, HasteLeft;  // Ticks, percent, hit per half second.
        public bool Elite;
        public MistRecord Record;
        public BossState Boss;
        public bool Alive => Health > 0;
        public bool IsBoss => Boss != null;
    }

    // A boss stops in front of the ferry, then alternates between a blow on announced lanes and calling mist. After Patience acts it comes for the ferry.
    public sealed class BossState
    {
        public const int Patience = 14;
        public int Rest, Blows, Acts, Warning; // Ticks until the next act; blows struck; ticks until the announced blow lands, 0 when none.
        public int Lanes;                      // Bit set of the lanes the announced blow hits.
        public bool SecondPhase;
        public bool Charging => Acts >= Patience;
    }

    public sealed class CrewUnit
    {
        public CrewRecord Record;
        public int Attack, Wait, Index;
    }

    public enum Sight { Shot, Hit, Critical, Parry, Fall, Bite, Heal, Shield, Skill, Boon, Appear, Warn, Blow, Phase, Resonance, Knock, Mark, Burn, Revive }

    // Something the screen may show. The rules never read it back.
    public readonly struct Happening
    {
        public readonly Sight Kind; public readonly int Source, Target, Value; public readonly string Name;
        public Happening(Sight kind, int source, int target, int value, string name = null) { Kind = kind; Source = source; Target = target; Value = value; Name = name; }
    }
}
