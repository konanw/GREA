using System;
using System.Collections.Generic;

namespace Grea.Game.Battle
{
    // The random numbers of one battle, all from one seed. Every purpose has a stream of its own ("crit", "drop"), so a new
    // draw in one place does not move the results of another. Integers only use integer arithmetic and are the same on every
    // runtime and processor.
    public sealed class BattleRandom
    {
        readonly ulong seed;
        readonly SortedDictionary<string, BattleRandomStream> streams = new SortedDictionary<string, BattleRandomStream>(StringComparer.Ordinal);

        public BattleRandom(ulong seed) { this.seed = seed; }

        public BattleRandomStream Stream(string name)
        {
            if (string.IsNullOrEmpty(name)) throw new ArgumentException("A stream needs a name", nameof(name));
            if (!streams.TryGetValue(name, out var stream)) streams[name] = stream = new BattleRandomStream(Mix(seed ^ BattleHash.Of(name)));
            return stream;
        }

        public IEnumerable<KeyValuePair<string, long>> Draws
        {
            get { foreach (var pair in streams) yield return new KeyValuePair<string, long>(pair.Key, pair.Value.Draws); }
        }

        // SplitMix64: neighbouring seeds give unrelated streams.
        public static ulong Mix(ulong value)
        {
            unchecked
            {
                value += 0x9E3779B97F4A7C15UL;
                value = (value ^ (value >> 30)) * 0xBF58476D1CE4E5B9UL;
                value = (value ^ (value >> 27)) * 0x94D049BB133111EBUL;
                return value ^ (value >> 31);
            }
        }
    }

    // PCG32 (XSH RR 64/32).
    public sealed class BattleRandomStream
    {
        ulong state;
        readonly ulong increment;

        internal BattleRandomStream(ulong start) { unchecked { state = start; increment = BattleRandom.Mix(start) | 1; } }

        // How often the stream was asked for a number. A replay that differs often differs here first.
        public long Draws { get; private set; }

        public uint Next()
        {
            unchecked
            {
                ulong old = state;
                state = old * 6364136223846793005UL + increment;
                uint word = (uint)(((old >> 18) ^ old) >> 27);
                int turn = (int)(old >> 59);
                Draws++;
                return (word >> turn) | (word << (-turn & 31));
            }
        }

        // From first up to, but not including, end; every value is equally likely.
        public int Range(int first, int end)
        {
            if (end <= first) throw new ArgumentOutOfRangeException(nameof(end));
            unchecked
            {
                uint size = (uint)(end - first), rest = (uint)-(int)size % size, word;
                do word = Next(); while (word < rest);
                return (int)((uint)first + word % size);
            }
        }

        // True in hits out of total cases, e.g. Chance(15, 100). It always draws once, also when the answer is certain.
        public bool Chance(int hits, int total) => Range(0, total) < hits;

        // An index into weights, chosen in proportion to them.
        public int Weighted(IReadOnlyList<int> weights)
        {
            int total = 0;
            foreach (int weight in weights) { if (weight < 0) throw new ArgumentOutOfRangeException(nameof(weights)); total = checked(total + weight); }
            int left = Range(0, total), index = 0;
            while (left >= weights[index]) left -= weights[index++];
            return index;
        }

        // From 0 up to, but not including, 1, in steps of 2^-53.
        public double Value() => ((Next() >> 5) * 67108864.0 + (Next() >> 6)) / 9007199254740992.0;
    }

    static class BattleHash
    {
        const ulong Prime = 1099511628211UL;
        public const ulong Start = 14695981039346656037UL;

        public static ulong Of(string text) => Add(Start, text);

        public static ulong Add(ulong hash, string text)
        {
            unchecked { foreach (char c in text) { hash = (hash ^ (byte)c) * Prime; hash = (hash ^ (byte)(c >> 8)) * Prime; } return hash; }
        }

        public static ulong Add(ulong hash, long value)
        {
            unchecked { for (int i = 0; i < 64; i += 8) hash = (hash ^ (byte)(value >> i)) * Prime; return hash; }
        }
    }
}
