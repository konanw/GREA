// Runs the battles of a game project without Unity. GREA compiles it together with the project's battle code and the
// engine-free contracts of com.grea.framework. Arguments: the job file and the result file.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Grea.Game.Battle;
using Grea.Game.Contracts;

static class BattleHost
{
    sealed class Cell
    {
        public string Profile, Level;
        public JsonObject Account;
        public Run[] Runs;
    }

    readonly struct Run
    {
        public readonly BattleOutcome Outcome;
        public readonly int Ticks;
        public readonly BattleRecord Record;
        public Run(BattleRecord record) { Outcome = record.Outcome; Ticks = record.Ticks; Record = record; }
        public ulong Hash => Record.Checkpoints[Record.Checkpoints.Count - 1].Value;
    }

    static int Main(string[] args)
    {
        try { return Work(args); }
        catch (Exception error)
        {
            while (error is AggregateException && error.InnerException != null || error is System.Reflection.TargetInvocationException) error = error.InnerException;
            string at = error.StackTrace?.Split('\n').FirstOrDefault()?.Trim();
            Console.Error.WriteLine(error is StartException ? error.Message : error.GetType().Name + ": " + error.Message + (at == null ? "" : " " + at));
            return 1;
        }
    }

    sealed class StartException : Exception { public StartException(string message) : base(message) { } }

    static int Work(string[] args)
    {
        using var job = JsonDocument.Parse(File.ReadAllText(args[0]));
        var root = job.RootElement;
        var texts = root.GetProperty("config").EnumerateObject().ToDictionary(item => item.Name, item => File.ReadAllText(item.Value.GetString()));
        string version = BattleConfig.Version(texts);
        var game = Create(root.GetProperty("game").GetString(), texts);
        var result = new Dictionary<string, object> { ["game"] = game.Id, ["config"] = version, ["ticksPerSecond"] = game.TicksPerSecond };
        if (root.TryGetProperty("record", out var path)) Replay(game, version, path.GetString(), result);
        else Simulate(game, version, root, result);
        File.WriteAllText(args[1], JsonSerializer.Serialize(result));
        return 0;
    }

    static IBattleGame Create(string name, IReadOnlyDictionary<string, string> texts)
    {
        var type = typeof(BattleHost).Assembly.GetType(name) ?? throw new StartException("ENTRY No type " + name + " in the battle code");
        if (!typeof(IBattleGame).IsAssignableFrom(type)) throw new StartException("ENTRY " + name + " does not implement Grea.Game.Battle.IBattleGame");
        var make = type.GetConstructor(new[] { typeof(IReadOnlyDictionary<string, string>) })
            ?? throw new StartException("ENTRY " + name + " needs a public constructor that takes IReadOnlyDictionary<string, string>, the configuration texts by name");
        return (IBattleGame)make.Invoke(new object[] { texts });
    }

    static void Replay(IBattleGame game, string version, string path, Dictionary<string, object> result)
    {
        var replay = BattleRunner.Replay(game, BattleRecord.Parse(File.ReadAllText(path)), version);
        result["same"] = replay.Same; result["configChanged"] = replay.ConfigChanged; result["difference"] = replay.Difference; result["tick"] = replay.Tick;
        result["expected"] = replay.Expected; result["actual"] = replay.Actual; result["now"] = JsonDocument.Parse(replay.Now.ToJson()).RootElement.Clone();
    }

    static void Simulate(IBattleGame game, string version, JsonElement root, Dictionary<string, object> result)
    {
        int battles = root.GetProperty("battles").GetInt32(), limit = checked(root.GetProperty("maxSeconds").GetInt32() * game.TicksPerSecond);
        ulong first = root.GetProperty("seed").GetUInt64();
        // Battle number i has the same seed in every cell: profiles and levels are compared on the same luck.
        ulong Seed(int index) => BattleRandom.Mix(first + (ulong)index);
        var cells = new List<Cell>();
        foreach (var profile in root.GetProperty("profiles").EnumerateObject())
            foreach (var level in root.GetProperty("levels").EnumerateArray())
                cells.Add(new Cell { Profile = profile.Name, Level = level.GetString(), Account = (JsonObject)Json.Parse(profile.Value.GetRawText()), Runs = new Run[battles] });
        Run Play(Cell cell, int index, int log = 0)
        {
            var setup = new BattleSetup(cell.Level, cell.Account, Seed(index));
            BattleSession session;
            try { session = BattleRunner.Run(game, setup, limit, log); }
            catch (Exception error) { throw new StartException("START " + cell.Profile + " / " + cell.Level + ": " + error.GetType().Name + ": " + error.Message); }
            return new Run(session.Record(version));
        }

        long total = (long)cells.Count * battles;
        int workers = root.GetProperty("jobs").GetInt32();
        long done = 0, shown = 0;
        Parallel.For(0L, total, new ParallelOptions { MaxDegreeOfParallelism = workers }, at =>
        {
            var cell = cells[(int)(at / battles)];
            cell.Runs[at % battles] = Play(cell, (int)(at % battles));
            long now = Interlocked.Increment(ref done), part = now * 10 / total;
            if (part > Interlocked.Read(ref shown)) { Interlocked.Exchange(ref shown, part); Console.Error.WriteLine("PROGRESS " + now + " " + total); }
        });

        // The same battles again, alone and in the opposite order. They only agree when nothing outside the setup has a say.
        var unstable = new List<object>();
        long checks = Math.Min(total, root.GetProperty("checks").GetInt32());
        for (long i = checks - 1; i >= 0; i--)
        {
            long at = i * total / checks;
            var cell = cells[(int)(at / battles)]; int index = (int)(at % battles);
            Run before = cell.Runs[index], after = Play(cell, index);
            if (before.Outcome != after.Outcome || before.Ticks != after.Ticks || before.Hash != after.Hash || !Equal(before.Record.Totals, after.Record.Totals))
                unstable.Add(new { profile = cell.Profile, level = cell.Level, seed = BattleRecord.Hex(Seed(index)), before = Text(before), after = Text(after) });
        }

        string folder = root.GetProperty("records").GetString();
        var rows = new List<object>();
        foreach (var cell in cells)
        {
            int Count(BattleOutcome outcome) => cell.Runs.Count(run => run.Outcome == outcome);
            var seeds = new Dictionary<string, object>(); string record = null;
            foreach (var outcome in new[] { BattleOutcome.Error, BattleOutcome.Timeout, BattleOutcome.Loss })
            {
                var found = Enumerable.Range(0, battles).Where(i => cell.Runs[i].Outcome == outcome).Take(5).ToArray();
                if (found.Length == 0) continue;
                seeds[BattleRecord.Name(outcome)] = found.Select(i => BattleRecord.Hex(Seed(i))).ToArray();
                if (record != null) continue;
                // One battle that went wrong, with its full log, ready for battle-replay.
                record = string.Concat((cell.Profile + "-" + cell.Level).Select(c => char.IsLetterOrDigit(c) || c == '-' || c == '_' ? c : '_')) + "-" + BattleRecord.Hex(Seed(found[0])) + ".json";
                File.WriteAllText(Path.Combine(folder, record), Play(cell, found[0], BattleSession.LogEvents).Record.ToJson() + "\n");
            }
            rows.Add(new {
                profile = cell.Profile, level = cell.Level, battles, wins = Count(BattleOutcome.Win), losses = Count(BattleOutcome.Loss), timeouts = Count(BattleOutcome.Timeout), errors = Count(BattleOutcome.Error),
                ticks = cell.Runs.Select(run => run.Ticks).OrderBy(ticks => ticks).ToArray(),
                gains = Sum(cell, totals => totals.Gains), costs = Sum(cell, totals => totals.Costs), facts = Sum(cell, totals => totals.Facts),
                errorTexts = cell.Runs.Where(run => run.Record.Error != null).Select(run => run.Record.Error).Distinct().Take(3).ToArray(), seeds, record });
        }
        result["cells"] = rows; result["checks"] = checks; result["unstable"] = unstable.Take(20).ToArray(); result["unstableCount"] = unstable.Count;
    }

    static string Text(Run run) => BattleRecord.Name(run.Outcome) + " at " + run.Ticks + ", trace " + BattleRecord.Hex(run.Hash);

    static bool Equal(BattleTotals a, BattleTotals b) => a.Gains.SequenceEqual(b.Gains) && a.Costs.SequenceEqual(b.Costs) && a.Facts.SequenceEqual(b.Facts);

    static SortedDictionary<string, long> Sum(Cell cell, Func<BattleTotals, SortedDictionary<string, long>> part)
    {
        var sum = new SortedDictionary<string, long>(StringComparer.Ordinal);
        foreach (var run in cell.Runs) foreach (var pair in part(run.Record.Totals)) sum[pair.Key] = sum.GetValueOrDefault(pair.Key) + pair.Value;
        return sum;
    }
}
