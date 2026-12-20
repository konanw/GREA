using Ferry.Services;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // The account on the server: on or off, what state it is in, and the way to the ranking.
    public sealed class CloudWindow : FerryWindow
    {
        public Button close, enable, disable, sync, rank; public Text state, who, saved; public GameObject on, off;

        protected override void Build()
        {
            Bind(close, Close); Bind(enable, () => App.Watch(Enable())); Bind(disable, () => App.Cloud.Disable()); Bind(sync, () => App.Watch(Sync())); Bind(rank, () => App.Open(WindowName.Rank));
        }

        protected override void Opened() => App.Cloud.Changed += Refresh;
        protected override void Closed() => App.Cloud.Changed -= Refresh;

        async System.Threading.Tasks.Task Enable() { await App.Cloud.Enable(); Tell(); }
        async System.Threading.Tasks.Task Sync() { await App.Cloud.Sync(); Tell(); }

        void Tell()
        {
            if (App.Cloud.State == CloudState.Offline) App.Toast.Show(App.T("cloud.failed"));
            if (App.Cloud.State == CloudState.Refused) App.Toast.Show(App.T("cloud.refused"));
        }

        protected override void Refresh()
        {
            var cloud = App.Cloud; bool busy = cloud.State == CloudState.Syncing;
            on.SetActive(cloud.Enabled); off.SetActive(!cloud.Enabled); state.text = StateText(App);
            who.text = cloud.Name.Length > 0 ? App.T("cloud.name", cloud.Name) : ""; saved.text = cloud.LastSync > 0 ? App.T("cloud.saved", App.Time(cloud.LastSync)) : App.T("cloud.never");
            enable.interactable = sync.interactable = disable.interactable = !busy; rank.interactable = !busy && cloud.Name.Length > 0;
        }

        public static string StateText(App app) => app.T(app.Cloud.State switch { CloudState.Off => "cloud.off", CloudState.Syncing => "cloud.syncing", CloudState.Synced => "cloud.on", CloudState.Choice => "conflict.title", CloudState.Refused => "cloud.refused", _ => "cloud.offline" });
    }
}
