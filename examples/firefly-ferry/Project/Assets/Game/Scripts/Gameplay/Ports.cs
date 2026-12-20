using System;
using Ferry.Player;

namespace Ferry.Gameplay
{
    // What the use cases need from outside. Ferry.Services implements them; tests use their own.
    public interface IPlayerStore
    {
        // null: there is no save yet. Throws when a save exists but cannot be read; it is then left alone.
        PlayerState Load();
        void Save(PlayerState state);
    }

    public interface IClock
    {
        long Now { get; }       // Unix seconds.
        long Today { get; }     // Number of the player's local day; daily content changes with it.
    }

    // A use case that the rules refuse, e.g. for want of coins. Code is a text key: "refused.coins".
    public sealed class RefusedException : Exception
    {
        public string Code { get; }
        public RefusedException(string code) : base(code) { Code = code; }
    }
}
