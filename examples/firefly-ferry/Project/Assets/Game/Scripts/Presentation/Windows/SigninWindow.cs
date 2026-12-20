using System.Collections.Generic;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class SigninWindow : FerryWindow
    {
        public Button close, take; public UiCell[] days; public UiCell last; public Text takeText;

        protected override void Build() { Bind(close, Close); Bind(take, () => { List<Reward> got = null; if (App.Try(() => got = App.Session.Signin())) App.Open(WindowName.Reward, got); }, ""); }

        protected override void Refresh()
        {
            var session = App.Session; int step = session.SigninStep; bool ready = session.SigninReady, full = !ready && step == 0 && session.State.signinDays > 0;
            for (int i = 0; i < days.Length; i++)
            {
                var record = session.Tables.All.Goals.Signin[i]; bool done = i < step || full;
                days[i].SetReward(App, record.Rewards[0]); days[i].title.text = App.T("signin.day", i + 1);
                days[i].mark.gameObject.SetActive(done); days[i].frame.color = done ? new Color(.7f, .7f, .74f) : ready && i == step ? new Color(1, .86f, .5f) : Color.white;
            }
            last.SetReward(App, session.Tables.All.Goals.Signin[days.Length - 1].Rewards[1]);
            take.interactable = ready; takeText.text = App.T(ready ? "signin.take" : "signin.done");
        }
    }
}
