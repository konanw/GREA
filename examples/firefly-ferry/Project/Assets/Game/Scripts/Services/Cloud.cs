using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using Ferry.Player;

namespace Ferry.Services
{
    public enum CloudState { Off, Syncing, Synced, Offline, Refused, Choice }

    // What a player sees of a save when there are two.
    public sealed class SaveSummary
    {
        public int Levels, Stars, Endless; public long Pearls, Saved;
        public static SaveSummary Of(PlayerState state, long now) => new SaveSummary { Levels = state.LevelsWon, Stars = state.StarsTotal, Endless = state.endlessBest, Pearls = state.pearls, Saved = now };
    }

    public sealed class RankRow { public int Place, Waves; public string Name; public bool Mine; }

    // The player's account on a server, which the game can do without. Ferry.Cloud implements it in a project with the server client.
    public interface ICloud
    {
        bool Enabled { get; }
        CloudState State { get; }
        string Name { get; }                // Empty before the first login.
        long LastSync { get; }              // Unix seconds, 0: never.
        SaveSummary Here { get; }           // The two saves to choose from while State is Choice.
        SaveSummary There { get; }
        event Action Changed;

        Task Enable();
        void Disable();
        Task Sync();
        Task Choose(bool cloud);
        // Throws when the server cannot be asked.
        Task<(IReadOnlyList<RankRow> best, RankRow mine)> Ranking();
    }

    // The server of a developer on this machine, as examples/firefly-ferry/serve.py describes it.
    [Serializable]
    public sealed class LocalServer { public string url = "", credential = "", account = "", channel = ""; }
}
