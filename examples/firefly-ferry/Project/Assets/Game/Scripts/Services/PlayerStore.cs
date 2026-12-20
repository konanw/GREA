using System;
using Ferry.Gameplay;
using Ferry.Player;
using Grea.Foundation.Contracts;
using UnityEngine;

namespace Ferry.Services
{
    // The save as one JSON text in the framework's FileSaveStore, which writes beside the old file and checks what it reads.
    public sealed class PlayerStore : IPlayerStore
    {
        readonly ISaveStore store;
        public PlayerStore(ISaveStore store) { this.store = store; }

        public PlayerState Load()
        {
            var text = store.Read();
            return text == null ? null : Parse(text);
        }

        public static PlayerState Parse(string text)
        {
            var state = JsonUtility.FromJson<PlayerState>(text);
            if (state == null || state.version < 1 || state.crew.Count == 0) throw new FormatException("The save has no player");
            return state;
        }

        public static string Text(PlayerState state) => JsonUtility.ToJson(state);
        public void Save(PlayerState state) => store.Write(Text(state));
        public static PlayerState Copy(PlayerState state) => JsonUtility.FromJson<PlayerState>(Text(state));
    }

    public sealed class SystemClock : IClock
    {
        public long Now => DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        public long Today => (long)(DateTime.Now.Date - new DateTime(1970, 1, 1)).TotalDays;
    }
}
