using System;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text;
using Grea.Game.Contracts;

namespace Grea.Game.Battle
{
    public enum BattleOutcome { Running, Win, Loss, Timeout, Error }

    // Everything a battle starts from. The same setup and the same inputs always give the same battle.
    public sealed class BattleSetup
    {
        public string Level { get; }
        public JsonObject Account { get; }  // The player's progress as the game defines it: heroes, equipment, levels.
        public ulong Seed { get; }

        public BattleSetup(string level, JsonObject account, ulong seed)
        {
            Level = level ?? throw new ArgumentNullException(nameof(level));
            Account = account ?? throw new ArgumentNullException(nameof(account));
            Seed = seed;
        }
    }

    // What the player did, at the tick it took effect.
    public readonly struct BattleInput
    {
        public readonly int Tick;
        public readonly string Command, Argument;
        public BattleInput(int tick, string command, string argument) { Tick = tick; Command = command; Argument = argument; }
    }

    // The rules of one game. An implementation reads its configuration once and keeps no state between battles.
    public interface IBattleGame
    {
        string Id { get; }
        int TicksPerSecond { get; }
        IBattle Start(BattleSetup setup, BattleRandom random, BattleTrace trace);
        // Plays in place of a person in a simulation. null: the battle needs no inputs.
        IBattlePilot Pilot(BattleSetup setup);
    }

    // One battle. It may only use what it was given: no engine, clock, system random numbers, files or static state.
    public interface IBattle
    {
        BattleOutcome Outcome { get; }
        // Advances by one tick. Inputs are in the order in which they were given.
        void Step(int tick, IReadOnlyList<BattleInput> inputs);
        // Called once at the end, for what was won and spent.
        void Finish(BattleTotals totals);
    }

    public interface IBattlePilot
    {
        // Looks at the battle before a tick and gives the inputs for it.
        void Decide(IBattle battle, int tick, Action<string, string> input);
    }

    public sealed class BattleTotals
    {
        public SortedDictionary<string, long> Gains { get; } = new SortedDictionary<string, long>(StringComparer.Ordinal);
        public SortedDictionary<string, long> Costs { get; } = new SortedDictionary<string, long>(StringComparer.Ordinal);
        // Anything else worth comparing, e.g. damage or remaining health.
        public SortedDictionary<string, long> Facts { get; } = new SortedDictionary<string, long>(StringComparer.Ordinal);
    }

    // The course of a battle: hits, deaths, waves, drops. A battle reports every event that matters; replays compare them.
    public sealed class BattleTrace
    {
        readonly List<string> log;
        readonly int limit;
        internal int Tick;
        internal ulong Hash { get; private set; } = BattleHash.Start;
        public long Events { get; private set; }

        internal BattleTrace(int limit) { this.limit = limit; log = new List<string>(Math.Min(limit, 256)); }

        internal IReadOnlyList<string> Log => log;

        public void Event(string name, params long[] values)
        {
            Events++;
            ulong hash = BattleHash.Add(BattleHash.Add(Hash, Tick), name);
            foreach (long value in values) hash = BattleHash.Add(hash, value);
            Hash = hash;
            if (log.Count < limit) log.Add(Tick + " " + name + (values.Length == 0 ? "" : " " + string.Join(" ", values)));
        }

        // For a number with a fraction: its exact bits, so the smallest difference is seen.
        public static long Bits(double value) => BitConverter.DoubleToInt64Bits(value);
    }

    // Runs one battle tick by tick and records it. The game calls Step at TicksPerSecond and draws what it sees; a simulation
    // calls it as fast as it can. Both run the same battle.
    public sealed class BattleSession
    {
        public const int LogEvents = 4096;
        readonly BattleRandom random;
        readonly BattleTrace trace;
        readonly List<BattleInput> inputs = new List<BattleInput>(), now = new List<BattleInput>();
        readonly List<KeyValuePair<int, ulong>> checkpoints = new List<KeyValuePair<int, ulong>>();
        readonly BattleTotals totals = new BattleTotals();
        int taken;
        BattleOutcome end;
        string error;

        public IBattleGame Game { get; }
        public BattleSetup Setup { get; }
        public IBattle Battle { get; }
        public int Tick { get; private set; }
        public BattleOutcome Outcome => end;
        public BattleTotals Totals => totals;

        public BattleSession(IBattleGame game, BattleSetup setup, int logEvents = LogEvents)
        {
            Game = game ?? throw new ArgumentNullException(nameof(game));
            Setup = setup ?? throw new ArgumentNullException(nameof(setup));
            random = new BattleRandom(setup.Seed);
            trace = new BattleTrace(logEvents);
            Battle = game.Start(setup, random, trace);
        }

        // Takes effect in the next tick.
        public void Input(string command, string argument = "")
        {
            if (end == BattleOutcome.Running) inputs.Add(new BattleInput(Tick + 1, command ?? throw new ArgumentNullException(nameof(command)), argument ?? ""));
        }

        // false once the battle is over.
        public bool Step()
        {
            if (end != BattleOutcome.Running) return false;
            trace.Tick = ++Tick;
            now.Clear();
            while (taken < inputs.Count && inputs[taken].Tick <= Tick) now.Add(inputs[taken++]);
            Battle.Step(Tick, now);
            if (Battle.Outcome != BattleOutcome.Running) Close(Battle.Outcome);
            else if (Tick % Game.TicksPerSecond == 0) checkpoints.Add(new KeyValuePair<int, ulong>(Tick, trace.Hash));
            return end == BattleOutcome.Running;
        }

        // Ends the battle when Step threw, so that the record says why and can be replayed.
        public void Fail(Exception exception) => Close(BattleOutcome.Error, Describe(exception));

        internal static string Describe(Exception exception) => exception.GetType().Name + ": " + exception.Message;

        internal string Error => error;

        internal void Close(BattleOutcome outcome, string message = null)
        {
            end = outcome;
            error = message;
            if (outcome != BattleOutcome.Error) Battle.Finish(totals);
            if (checkpoints.Count == 0 || checkpoints[checkpoints.Count - 1].Key != Tick) checkpoints.Add(new KeyValuePair<int, ulong>(Tick, trace.Hash));
        }

        internal ulong Hash => trace.Hash;
        internal IReadOnlyList<string> Log => trace.Log;

        // config: BattleConfig.Version of the texts the game was made from.
        public BattleRecord Record(string config)
        {
            return new BattleRecord(Game.Id, config, Setup, Game.TicksPerSecond, end, Tick, inputs.ToArray(), totals, checkpoints.ToArray(), trace.Events,
                                    new List<KeyValuePair<string, long>>(random.Draws), new List<string>(trace.Log), error);
        }
    }

    public static class BattleConfig
    {
        // Identifies the configuration a battle used: SHA-256 over every name and text, in the order of the names.
        public static string Version(IEnumerable<KeyValuePair<string, string>> texts)
        {
            var sorted = new SortedDictionary<string, string>(StringComparer.Ordinal);
            foreach (var pair in texts) sorted.Add(pair.Key, pair.Value);
            using (var sha = SHA256.Create())
            {
                var all = new StringBuilder();
                foreach (var pair in sorted) all.Append(pair.Key).Append('\0').Append(pair.Value).Append('\0');
                var text = new StringBuilder();
                foreach (byte b in sha.ComputeHash(Encoding.UTF8.GetBytes(all.ToString()))) text.Append(b.ToString("x2"));
                return text.ToString();
            }
        }
    }
}
