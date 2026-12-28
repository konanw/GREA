// Several players in one scene: this Player with a picture and others without one, which the suite starts beside it
// ("players" of a case). Everybody writes one file of its own in the folder GREA_PLAYERS names and reads those of the
// others, so a player without a picture may be written in any language. One JSON object per line, "at" in seconds of the
// computer's clock:
//   {"at":…,"kind":"here","as":"Mia"}         it is in the game, under this name
//   {"at":…,"kind":"sees","names":["Ben"]}    everybody it sees now, written again whenever that changes
//   {"at":…,"kind":"did","name":"waved"}      something the others may wait for
//   {"at":…,"kind":"hit","target":"stone"}    it did its part on something they do together
//   {"at":…,"kind":"fell","target":"stone","owners":["Ben"]}   it was shown that this is done, and whose it is
//   {"at":…,"kind":"state","values":{"x":1}}  how it stands, before "away" and after "back"
//   {"at":…,"kind":"away"}, {"at":…,"kind":"back"}             it lost its connection, and has it again
//   {"at":…,"kind":"left"}                    it has finished and goes
// A step waits with "waitPlayer" and tells with "tell". Only grea judges who saw whom.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEngine;

namespace GreaDevelopment.Steps
{
    /// <summary>What a step waits for: that another player did something, or sees somebody.</summary>
    public sealed class GreaPlayerWait
    {
        public string Player, Did, Sees;
        public int Times = 1;
    }

    public sealed partial class GreaStepRunner
    {
        /// <summary>The folder all players of a scene write to. Unset in a scene with one player.</summary>
        public const string PlayersEnv = "GREA_PLAYERS";
        const string MainPlayer = "main", AllPlayers = "all";
        const float MeetEvery = 0.25f;
        static readonly string[] WaitPlayerKeys = { "player", "did", "sees", "times" };

        /// <summary>One other player, as far as its file has been read.</summary>
        sealed class Fellow
        {
            public string Id, Name, Last = "nothing yet";
            public bool HasGone;
            public long Read;
            public readonly Dictionary<string, int> Done = new Dictionary<string, int>();
            public HashSet<string> Seen = new HashSet<string>();
        }

        static StreamWriter ownFile;
        static string ownName, ownSight;
        readonly Dictionary<string, Fellow> fellows = new Dictionary<string, Fellow>();
        float meetAt;

        static string PlayersFolder => Environment.GetEnvironmentVariable(PlayersEnv);

        static GreaPlayerWait ParsePlayerWait(IDictionary<string, object> raw, string where)
        {
            if (!raw.TryGetValue("waitPlayer", out var value) || extensions.Any(extension => extension.StepKeys.Contains("waitPlayer")))
                return null;
            var map = value as IDictionary<string, object> ?? throw new InvalidDataException(where + "waitPlayer must be an object");
            Unknown(map, WaitPlayerKeys, where + "waitPlayer ");
            var wait = new GreaPlayerWait { Player = Str(map, "player"), Did = Str(map, "did"), Sees = Str(map, "sees"), Times = (int)Num(map, "times", 1f) };
            if (string.IsNullOrEmpty(wait.Player) || wait.Player == MainPlayer || string.IsNullOrEmpty(wait.Did) == string.IsNullOrEmpty(wait.Sees))
                throw new InvalidDataException(where + "waitPlayer needs another player, and either did or sees");
            if (wait.Times < 1 || wait.Times > 1 && wait.Sees != null)
                throw new InvalidDataException(where + "waitPlayer times counts what a player did, from 1");
            return wait;
        }

        /// <summary>For the project's test code: tell the other players that something was done.</summary>
        public static void Tell(string name) => WriteOwn("did", "name", name);

        /// <summary>For the project's test code: this player did its part on a target they work on together. A target's
        /// name stands for one of them, so a second one of its kind needs another name.</summary>
        public static void Hit(string target) => WriteOwn("hit", "target", target);

        /// <summary>For the project's test code: the game has shown that a target is done and to whom it belongs. Take the
        /// names from what is shown; nobody is an answer too.</summary>
        public static void Fell(string target, params string[] owners) =>
            WriteOwn("fell", "target", target, "owners", owners.Cast<object>().ToList());

        /// <summary>For the project's test code: the connection is lost.</summary>
        public static void Away()
        {
            WriteState();
            WriteOwn("away");
        }

        /// <summary>For the project's test code: the connection is there again and the game shows this player's own state.</summary>
        public static void Back()
        {
            WriteOwn("back");
            WriteState();
        }

        static void WriteState()
        {
            var state = extensions.Select(extension => extension.PlayerState()).FirstOrDefault(values => values != null);
            if (state != null)
                WriteOwn("state", "values", state.ToDictionary(pair => pair.Key, pair => (object)pair.Value));
        }

        static void WriteOwn(string kind, params object[] fields)
        {
            var folder = PlayersFolder;
            if (string.IsNullOrEmpty(folder))
                return;
            if (ownFile == null)
            {
                Directory.CreateDirectory(folder);
                ownFile = new StreamWriter(System.IO.Path.Combine(folder, MainPlayer + ".jsonl"), true, new UTF8Encoding(false)) { AutoFlush = true, NewLine = "\n" };
            }
            var row = new Dictionary<string, object> { ["at"] = Math.Round((DateTime.UtcNow - DateTime.UnixEpoch).TotalSeconds, 3), ["kind"] = kind };
            for (int at = 0; at < fields.Length; at += 2)
                row[(string)fields[at]] = fields[at + 1];
            ownFile.WriteLine(GreaStepJson.Write(row));
        }

        /// <summary>Write down who this player is and whom it sees, and read what the others wrote.</summary>
        void Meet()
        {
            if (string.IsNullOrEmpty(PlayersFolder) || Time.realtimeSinceStartup < meetAt)
                return;
            meetAt = Time.realtimeSinceStartup + MeetEvery;
            if (ownName == null && (ownName = extensions.Select(extension => extension.PlayerName()).FirstOrDefault(name => !string.IsNullOrEmpty(name))) != null)
                WriteOwn("here", "as", ownName);
            var told = ownName == null ? null : extensions.Select(extension => extension.SeenPlayers()).FirstOrDefault(names => names != null);
            if (told != null)
            {
                var names = told.Where(name => name != ownName).Distinct().OrderBy(name => name, StringComparer.Ordinal).ToList();
                var sight = string.Join("\n", names);
                if (sight != ownSight)
                    WriteOwn("sees", "names", names.Cast<object>().ToList());
                ownSight = sight;
            }
            foreach (var file in Directory.Exists(PlayersFolder) ? Directory.GetFiles(PlayersFolder, "*.jsonl") : Array.Empty<string>())
                if (System.IO.Path.GetFileNameWithoutExtension(file) is var id && id != MainPlayer && id != "server")
                    Read(FellowOf(id), file);
        }

        Fellow FellowOf(string id)
        {
            if (!fellows.TryGetValue(id, out var fellow))
                fellows[id] = fellow = new Fellow { Id = id };
            return fellow;
        }

        // The writer may be in the middle of a line, which is then read the next time.
        static void Read(Fellow fellow, string file)
        {
            byte[] fresh;
            using (var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                if (stream.Length <= fellow.Read)
                    return;
                stream.Position = fellow.Read;
                fresh = new byte[stream.Length - fellow.Read];
                int got = 0, count;
                while (got < fresh.Length && (count = stream.Read(fresh, got, fresh.Length - got)) > 0)
                    got += count;
                Array.Resize(ref fresh, got);
            }
            var end = Array.LastIndexOf(fresh, (byte)'\n') + 1;
            fellow.Read += end;
            foreach (var line in Encoding.UTF8.GetString(fresh, 0, end).Split('\n').Where(line => line.Trim().Length > 0))
                try
                {
                    Take(fellow, (IDictionary<string, object>)GreaStepJson.Parse(line));
                }
                catch (Exception error)
                {
                    instance?.Log($"player {fellow.Id} wrote a line nobody can read: {error.Message}");
                }
        }

        static void Take(Fellow fellow, IDictionary<string, object> row)
        {
            switch (Str(row, "kind"))
            {
                case "here":
                    fellow.Name = Str(row, "as");
                    fellow.Last = "it came";
                    break;
                case "did":
                    Count(fellow, Str(row, "name") ?? "");
                    break;
                case "hit": // a step waits for these as "hit stone", "fell stone", "away" and "back"
                    Count(fellow, "hit " + Str(row, "target"));
                    break;
                case "fell":
                    Count(fellow, "fell " + Str(row, "target"));
                    break;
                case "away":
                    Count(fellow, "away");
                    break;
                case "back":
                    Count(fellow, "back");
                    break;
                case "sees":
                    fellow.Seen = new HashSet<string>(Strings(row, "names") ?? Array.Empty<string>());
                    fellow.Last = "it sees " + (fellow.Seen.Count == 0 ? "nobody" : string.Join(", ", fellow.Seen));
                    break;
                case "left":
                    fellow.HasGone = true;
                    fellow.Last = "it left";
                    break;
                case "gone": // written by grea when the process ended without saying so
                    fellow.HasGone = true;
                    fellow.Last = $"its program ended with code {Num(row, "code", 0f)}";
                    break;
            }
        }

        static void Count(Fellow fellow, string deed)
        {
            fellow.Done.TryGetValue(deed, out var times);
            fellow.Done[deed] = times + 1;
            fellow.Last = "it did " + deed;
        }

        /// <summary>Why the other players are not there yet, or null. isLost: they never will be.</summary>
        string Awaited(GreaPlayerWait wait, out bool isLost)
        {
            isLost = false;
            if (wait == null)
                return null;
            if (string.IsNullOrEmpty(PlayersFolder))
            {
                isLost = true;
                return "waitPlayer needs a case with players";
            }
            var ids = wait.Player == AllPlayers
                ? (Environment.GetEnvironmentVariable("GREA_PLAYERS_ALL") ?? "").Split(',').Where(id => id.Length > 0 && id != MainPlayer)
                : new[] { wait.Player };
            foreach (var fellow in ids.Select(FellowOf))
            {
                fellow.Done.TryGetValue(wait.Did ?? "", out var times);
                if (wait.Did != null ? times >= wait.Times : fellow.Seen.Contains(wait.Sees == MainPlayer ? ownName ?? "" :
                        fellows.TryGetValue(wait.Sees, out var other) && other.Name != null ? other.Name : wait.Sees))
                    continue;
                isLost = fellow.HasGone;
                var what = wait.Did != null ? $"do {wait.Did}" + (wait.Times > 1 ? $" {wait.Times} times ({times} so far)" : "") : $"see {wait.Sees}";
                return $"waiting for player {fellow.Id} to {what}; last: {fellow.Last}";
            }
            return null;
        }
    }
}
