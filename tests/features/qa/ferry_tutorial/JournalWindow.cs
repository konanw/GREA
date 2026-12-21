using UnityEngine.UI;

namespace Ferry.Presentation
{
    // How far the player has come.
    public sealed class JournalWindow : FerryWindow
    {
        public Text text; public Button ok;

        protected override void Build() => Bind(ok, Close);

        protected override void Refresh()
        {
            var state = App.Session.State;
            text.text = App.T("journal.text", state.battles, state.LevelsWon, state.StarsTotal);
        }
    }
}
