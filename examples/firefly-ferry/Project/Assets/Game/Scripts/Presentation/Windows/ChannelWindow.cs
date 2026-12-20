using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using Ferry.Services;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // The screen of the test channel: the person trying the game decides how a payment or an advertisement ends.
    public sealed class ChannelWindow : FerryWindow
    {
        public Text about; public Button answer; Copies<Button> answers;

        sealed class Question { public string About; public IReadOnlyList<TestAnswer> Answers; public TaskCompletionSource<TestAnswer> Reply = new TaskCompletionSource<TestAnswer>(); }

        protected override void Build() => answers = new Copies<Button>(answer);

        protected override void Refresh()
        {
            var question = (Question)Data; about.text = question.About;
            answers.Show(question.Answers, (button, one) =>
            {
                button.GetComponentInChildren<Text>().text = App.T("channel." + one);
                Bind(button, () => { Close(); question.Reply.TrySetResult(one); });
            });
        }

        public static Func<string, string, IReadOnlyList<TestAnswer>, Task<TestAnswer>> Asking(App app) => (what, about, answers) =>
        {
            var question = new Question { Answers = answers, About = what == "payment" ? app.T("channel.payment", app.T("product." + about), app.Offers.Price(app.Session.Tables.Product(about))) : app.T("channel.ad") };
            app.Open(WindowName.Channel, question);
            return question.Reply.Task;
        };
    }
}
