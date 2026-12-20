using System.Collections.Generic;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class RewardWindow : FerryWindow
    {
        public Button ok; public UiCell cell; public Image rays; Copies<UiCell> cells;
        protected override void Build() { cells = new Copies<UiCell>(cell); Bind(ok, Close); }
        protected override void Opened() => App.Sounds.Play("coins");
        protected override void Refresh() => cells.Show(Gameplay.RewardSum.Of((List<Reward>)Data), (one, reward) => one.SetReward(App, reward));
        void Update() => rays.rectTransform.Rotate(0, 0, Time.unscaledDeltaTime * 14);
    }
}
