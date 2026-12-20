using Ferry.Services;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // This device and the server both moved on: the player picks the save to go on with. It cannot be closed without a choice.
    public sealed class ConflictWindow : FerryWindow
    {
        public UiCell here, there;

        protected override void Build() { Bind(here.action, () => App.Watch(Choose(false))); Bind(there.action, () => App.Watch(Choose(true))); }

        async System.Threading.Tasks.Task Choose(bool cloud)
        {
            here.action.interactable = there.action.interactable = false;
            await App.Cloud.Choose(cloud);
            here.action.interactable = there.action.interactable = true;
            if (App.Cloud.State != CloudState.Choice) { Close(); App.Watch(App.Offers.Check()); } else App.Toast.Show(App.T("cloud.failed"));
        }

        protected override void Refresh() { Fill(here, App.Cloud.Here, "conflict.here"); Fill(there, App.Cloud.There, "conflict.cloud"); }

        void Fill(UiCell cell, SaveSummary one, string name)
        {
            if (one == null) return;
            cell.title.text = App.T(name); cell.count.text = App.T("conflict.level", one.Levels);
            cell.detail.text = App.T("conflict.stars", one.Stars) + "\n" + App.T("reward.pearls") + " " + App.Number(one.Pearls) + "\n" + App.T("conflict.time", App.Time(one.Saved)); cell.actionText.text = App.T("conflict.use");
        }
    }
}
