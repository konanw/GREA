using System.Collections.Generic;
using System.IO;
using System.Linq;
using Ferry.Gameplay;
using Ferry.Player;
using Ferry.Services;
using Grea.Game.Battle;
using Grea.Game.Contracts;

namespace Ferry.Tests
{
    static class Fixtures
    {
        public const string Content = "Assets/Game/Content/";
        public static Dictionary<string, string> Texts() => GameTables.Names.ToDictionary(name => name, name => File.ReadAllText(Content + "Config/" + name + ".json"));
        public static GameTables Tables() => new GameTables(Texts());

        public static BattleSession Battle(GameTables tables, string level, string account, ulong seed = 1) =>
            new BattleSession(new Ferry.Battle.FerryGame(tables), new BattleSetup(level, (JsonObject)Json.Parse(account), seed));

        public const string Beginner = "{\"crew\":[{\"id\":\"lampkeeper\",\"level\":1,\"star\":1},{\"id\":\"netter\",\"level\":1,\"star\":1},{\"id\":\"archer\",\"level\":1,\"star\":1}],\"parts\":{},\"gear\":[]}";
        public const string Strong = "{\"crew\":[{\"id\":\"lampkeeper\",\"level\":20,\"star\":5},{\"id\":\"drummer\",\"level\":20,\"star\":5},{\"id\":\"archer\",\"level\":20,\"star\":5}],\"parts\":{\"lamp\":14,\"hull\":14,\"deck\":14},\"gear\":[]}";

        public static void Play(BattleSession battle)
        {
            var pilot = battle.Game.Pilot(battle.Setup);
            do pilot.Decide(battle.Battle, battle.Tick + 1, battle.Input); while (battle.Step() && battle.Tick < 8000);
        }
    }

    sealed class MemoryStore : IPlayerStore
    {
        public PlayerState Saved; public bool Fails; public int Writes;
        public PlayerState Load() => Saved == null ? null : PlayerStore.Copy(Saved);
        public void Save(PlayerState state) { if (Fails) throw new IOException("disk full"); Saved = PlayerStore.Copy(state); Writes++; }
    }

    sealed class TestClock : IClock
    {
        public long Seconds = 1000 * 86400L + 3600;
        public long Now => Seconds;
        public long Today => Seconds / 86400;
    }
}
