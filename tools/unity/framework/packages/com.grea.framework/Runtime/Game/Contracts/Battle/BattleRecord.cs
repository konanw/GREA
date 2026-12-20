using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using Grea.Game.Contracts;

namespace Grea.Game.Battle
{
    // One battle as it happened: where it started, what the player did, how it went. Enough to run it again anywhere.
    public sealed class BattleRecord
    {
        public const string Contract = "grea-battle-record/1";

        public string Game { get; }
        public string Config { get; }
        public BattleSetup Setup { get; }
        public int TicksPerSecond { get; }
        public BattleOutcome Outcome { get; }  // Running: recorded before the end.
        public int Ticks { get; }
        public IReadOnlyList<BattleInput> Inputs { get; }
        public BattleTotals Totals { get; }
        // The state of the trace once per second and at the end; the first one that differs tells where a replay went another way.
        public IReadOnlyList<KeyValuePair<int, ulong>> Checkpoints { get; }
        public long Events { get; }
        public IReadOnlyList<KeyValuePair<string, long>> Draws { get; }
        public IReadOnlyList<string> Log { get; }
        public string Error { get; }

        internal BattleRecord(string game, string config, BattleSetup setup, int ticksPerSecond, BattleOutcome outcome, int ticks, IReadOnlyList<BattleInput> inputs,
                              BattleTotals totals, IReadOnlyList<KeyValuePair<int, ulong>> checkpoints, long events, IReadOnlyList<KeyValuePair<string, long>> draws,
                              IReadOnlyList<string> log, string error)
        {
            Game = game; Config = config ?? ""; Setup = setup; TicksPerSecond = ticksPerSecond; Outcome = outcome; Ticks = ticks; Inputs = inputs; Totals = totals;
            Checkpoints = checkpoints; Events = events; Draws = draws; Log = log; Error = error;
        }

        public string ToJson()
        {
            var text = new StringBuilder("{");
            void Member(string name, object value) { if (text.Length > 1) text.Append(','); Write(text, name); text.Append(':'); Write(text, value); }
            Member("contract", Contract); Member("game", Game); Member("config", Config); Member("level", Setup.Level); Member("seed", Hex(Setup.Seed));
            Member("account", Setup.Account); Member("ticksPerSecond", TicksPerSecond); Member("outcome", Name(Outcome)); Member("ticks", Ticks);
            var inputs = new List<object>();
            foreach (var input in Inputs) inputs.Add(new List<object> { input.Tick, input.Command, input.Argument });
            Member("inputs", inputs);
            Member("gains", Totals.Gains); Member("costs", Totals.Costs); Member("facts", Totals.Facts);
            Member("events", Events); Member("draws", Draws);
            var points = new List<object>();
            foreach (var point in Checkpoints) points.Add(new List<object> { point.Key, Hex(point.Value) });
            Member("checkpoints", points);
            Member("log", Log);
            if (Error != null) Member("error", Error);
            return text.Append('}').ToString();
        }

        // Throws FormatException when the text is not a complete record.
        public static BattleRecord Parse(string json)
        {
            if (!(Json.Parse(json) is JsonObject root) || root["contract"] as string != Contract) throw new FormatException("Not a " + Contract + " document");
            try
            {
                var inputs = new List<BattleInput>();
                foreach (List<object> row in (List<object>)root["inputs"]) inputs.Add(new BattleInput((int)(double)row[0], (string)row[1], (string)row[2]));
                var points = new List<KeyValuePair<int, ulong>>();
                foreach (List<object> row in (List<object>)root["checkpoints"]) points.Add(new KeyValuePair<int, ulong>((int)(double)row[0], Number((string)row[1])));
                var log = new List<string>();
                foreach (string line in (List<object>)root["log"]) log.Add(line);
                var totals = new BattleTotals();
                foreach (var part in new[] { ("gains", totals.Gains), ("costs", totals.Costs), ("facts", totals.Facts) })
                    foreach (var pair in Counts((JsonObject)root[part.Item1])) part.Item2[pair.Key] = pair.Value;
                var setup = new BattleSetup((string)root["level"], (JsonObject)root["account"], Number((string)root["seed"]));
                return new BattleRecord((string)root["game"], (string)root["config"], setup, (int)(double)root["ticksPerSecond"],
                                        (BattleOutcome)Enum.Parse(typeof(BattleOutcome), (string)root["outcome"], true), (int)(double)root["ticks"], inputs, totals, points,
                                        (long)(double)root["events"], Counts((JsonObject)root["draws"]), log, root["error"] as string);
            }
            catch (Exception error) when (error is InvalidCastException || error is NullReferenceException || error is ArgumentException || error is OverflowException)
            {
                throw new FormatException("Incomplete battle record: " + error.Message, error);
            }
        }

        static List<KeyValuePair<string, long>> Counts(JsonObject value)
        {
            var result = new List<KeyValuePair<string, long>>();
            foreach (string key in value.Keys) result.Add(new KeyValuePair<string, long>(key, (long)(double)value[key]));
            return result;
        }

        // Seeds and hashes are 64-bit: as hexadecimal text they survive every JSON reader.
        public static string Hex(ulong value) => value.ToString("x16", CultureInfo.InvariantCulture);
        public static ulong Number(string hex) => ulong.Parse(hex, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture);
        public static string Name(BattleOutcome outcome) => outcome.ToString().ToLowerInvariant();

        static void Write(StringBuilder text, object value)
        {
            switch (value)
            {
                case null: text.Append("null"); break;
                case string s: Quote(text, s); break;
                case bool b: text.Append(b ? "true" : "false"); break;
                case double d when d == Math.Floor(d) && Math.Abs(d) < 1e15: text.Append(((long)d).ToString(CultureInfo.InvariantCulture)); break;
                case double d: text.Append(d.ToString("R", CultureInfo.InvariantCulture)); break;
                case int _: case long _: text.Append(Convert.ToInt64(value).ToString(CultureInfo.InvariantCulture)); break;
                case JsonObject o: Members(text, o.Keys, key => o[key]); break;
                case IEnumerable<KeyValuePair<string, long>> counts:
                    var map = new Dictionary<string, long>(StringComparer.Ordinal); var names = new List<string>();
                    foreach (var pair in counts) { map[pair.Key] = pair.Value; names.Add(pair.Key); }
                    Members(text, names, key => map[key]); break;
                case System.Collections.IEnumerable items:
                    text.Append('['); bool first = true;
                    foreach (var item in items) { if (!first) text.Append(','); first = false; Write(text, item); }
                    text.Append(']'); break;
                default: throw new ArgumentException("Not a JSON value: " + value.GetType());
            }
        }

        static void Members(StringBuilder text, IEnumerable<string> keys, Func<string, object> get)
        {
            text.Append('{'); bool first = true;
            foreach (string key in keys) { if (!first) text.Append(','); first = false; Quote(text, key); text.Append(':'); Write(text, get(key)); }
            text.Append('}');
        }

        static void Quote(StringBuilder text, string value)
        {
            text.Append('"');
            foreach (char c in value)
                if (c == '"' || c == '\\') text.Append('\\').Append(c);
                else if (c < ' ') text.Append("\\u").Append(((int)c).ToString("x4"));
                else text.Append(c);
            text.Append('"');
        }
    }

    // Keeps the records of finished battles for a test run. Call Save after every battle: without a folder it does nothing, so
    // released games can keep the call.
    public static class BattleRecords
    {
        public const string Folder = "GREA_BATTLE_RECORDS";  // Set by grea qa progression-suite.

        // The path of the file, or null when nobody asked for records.
        public static string Save(BattleRecord record, string folder = null)
        {
            folder = folder ?? Environment.GetEnvironmentVariable(Folder);
            if (string.IsNullOrEmpty(folder)) return null;
            Directory.CreateDirectory(folder);
            for (int number = 1; ; number++)
            {
                string path = Path.Combine(folder, "battle-" + number.ToString("D4", CultureInfo.InvariantCulture) + ".json");
                if (File.Exists(path)) continue;
                string part = path + ".part";
                File.WriteAllText(part, record.ToJson() + "\n", new UTF8Encoding(false));
                File.Move(part, path);
                return path;
            }
        }
    }

    // The result of running a record again.
    public sealed class BattleReplay
    {
        public bool Same => Difference == null;
        // The first thing that went another way, or null: the tick, what the record says and what happened now.
        public string Difference { get; internal set; }
        public int Tick { get; internal set; }
        public string Expected { get; internal set; }
        public string Actual { get; internal set; }
        // The configuration is another one than when the battle was recorded, so a difference need not be a defect.
        public bool ConfigChanged { get; internal set; }
        public BattleRecord Now { get; internal set; }
    }

    public static class BattleRunner
    {
        // Plays a whole battle with the game's own pilot. Nothing escapes: an exception is the outcome Error.
        public static BattleSession Run(IBattleGame game, BattleSetup setup, int maxTicks, int logEvents = 0)
        {
            var session = new BattleSession(game, setup, logEvents);
            try
            {
                var pilot = game.Pilot(setup);
                Action<string, string> input = session.Input;
                while (session.Tick < maxTicks)
                {
                    pilot?.Decide(session.Battle, session.Tick + 1, input);
                    if (!session.Step()) return session;
                }
                session.Close(BattleOutcome.Timeout);
            }
            catch (Exception error) { session.Fail(error); }
            return session;
        }

        // Runs a record again with its recorded inputs and stops at the first difference in the course of the battle.
        public static BattleReplay Replay(IBattleGame game, BattleRecord record, string config)
        {
            var result = new BattleReplay { ConfigChanged = record.Config != config };
            var session = new BattleSession(game, record.Setup, Math.Max(record.Log.Count, BattleSession.LogEvents));
            int input = 0, line = 0, point = 0;
            try
            {
                if (game.Id != record.Game) Differ(result, 0, "game", record.Game, game.Id);
                else if (game.TicksPerSecond != record.TicksPerSecond) Differ(result, 0, "ticksPerSecond", record.TicksPerSecond, game.TicksPerSecond);
                while (result.Same && session.Tick < record.Ticks)
                {
                    for (; input < record.Inputs.Count && record.Inputs[input].Tick == session.Tick + 1; input++) session.Input(record.Inputs[input].Command, record.Inputs[input].Argument);
                    session.Step();
                    // The log names the event itself; the checkpoints go on where a long battle's log ends.
                    for (; result.Same && line < session.Log.Count && line < record.Log.Count; line++)
                        if (session.Log[line] != record.Log[line]) Differ(result, session.Tick, "event", record.Log[line], session.Log[line]);
                    if (result.Same && point < record.Checkpoints.Count && record.Checkpoints[point].Key == session.Tick)
                    {
                        if (record.Checkpoints[point].Value != session.Hash)
                            Differ(result, session.Tick, "event", line < record.Log.Count ? record.Log[line] : "other events up to here", line < session.Log.Count ? session.Log[line] : "no such event");
                        point++;
                    }
                    if (session.Outcome != BattleOutcome.Running) break;
                }
                if (session.Outcome == BattleOutcome.Running && record.Outcome == BattleOutcome.Timeout) session.Close(BattleOutcome.Timeout);
            }
            catch (Exception error)
            {
                session.Fail(error);
            }
            result.Now = session.Record(config);
            if (result.Same && (session.Outcome != record.Outcome || session.Tick != record.Ticks))
                Differ(result, session.Tick, "outcome", BattleRecord.Name(record.Outcome) + " at " + record.Ticks, BattleRecord.Name(session.Outcome) + " at " + session.Tick);
            if (result.Same && record.Error != session.Error) Differ(result, session.Tick, "error", record.Error ?? "none", session.Error ?? "none");
            foreach (var part in new[] { ("gains", record.Totals.Gains, session.Totals.Gains), ("costs", record.Totals.Costs, session.Totals.Costs), ("facts", record.Totals.Facts, session.Totals.Facts) })
                if (result.Same && Text(part.Item2) != Text(part.Item3)) Differ(result, session.Tick, part.Item1, Text(part.Item2), Text(part.Item3));
            return result;
        }

        static string Text(IEnumerable<KeyValuePair<string, long>> counts)
        {
            var parts = new List<string>();
            foreach (var pair in counts) parts.Add(pair.Key + "=" + pair.Value);
            return string.Join(" ", parts);
        }

        static void Differ(BattleReplay result, int tick, string what, object expected, object actual)
        {
            result.Tick = tick; result.Difference = what; result.Expected = expected.ToString(); result.Actual = actual.ToString();
        }
    }
}
