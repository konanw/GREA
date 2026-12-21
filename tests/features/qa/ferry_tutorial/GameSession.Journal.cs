namespace Ferry.Gameplay
{
    public sealed partial class GameSession
    {
        public const int Welcome = 100;
        public bool WelcomeReady => !State.welcomed;

        public void TakeWelcome()
        {
            if (!WelcomeReady) throw new RefusedException("refused.owned");
            Do(() => { State.welcomed = true; State.coins += Welcome; });
        }
    }
}
