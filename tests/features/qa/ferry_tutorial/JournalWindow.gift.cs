using UnityEngine.UI;

namespace Ferry.Presentation
{
    // How far the player has come, and a gift for whoever opens it the first time.
    public sealed class JournalWindow : FerryWindow
    {
        public Text text; public Button ok;

        protected override void Build() => Bind(ok, Press);

        void Press()
        {
            if (!App.Session.WelcomeReady) Close();
            else if (App.Try(App.Session.TakeWelcome)) App.Sounds.Play("coins");
        }

        protected override void Refresh()
        {
            var state = App.Session.State;
            text.text = App.T("journal.text", state.battles, state.LevelsWon, state.StarsTotal);
            ok.GetComponentInChildren<Text>().text = App.T(App.Session.WelcomeReady ? "journal.take" : "common.close");
        }
    }
}
