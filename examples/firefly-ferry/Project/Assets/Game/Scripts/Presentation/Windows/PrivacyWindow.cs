using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // First start: what happens with the player's data, then the platform's own consent and login.
    public sealed class PrivacyWindow : FerryWindow
    {
        public Button agree; bool busy;
        protected override void Build() => Bind(agree, () => App.Watch(Agree()));

        async System.Threading.Tasks.Task Agree()
        {
            if (busy) return;
            busy = true;
            try
            {
                var consent = await App.Platform.Privacy.RequestAsync();
                if (!consent.IsOk) return;
                await App.Platform.Login.LoginAsync();      // The game plays without an account too, so a failure is no obstacle.
                if (App.Try(() => App.Session.Set(settings => settings.privacy = true))) Close();
            }
            finally { busy = false; }
        }
    }
}
