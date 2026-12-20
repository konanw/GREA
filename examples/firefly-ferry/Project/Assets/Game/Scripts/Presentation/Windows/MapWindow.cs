using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // Choosing a level on the river.
    public sealed class MapWindow : FerryWindow
    {
        public Button back; public UiCell[] levels; public UiCell endless; public RectTransform ferry;

        protected override void Build()
        {
            Bind(back, Close);
            for (int i = 0; i < levels.Length; i++)
            {
                int level = i + 1;
                Bind(levels[i].button, () => { if (App.Session.IsOpen(level)) App.Open(WindowName.Prepare, level); else { App.Sounds.Play("refuse"); App.Toast.Show(App.T("map.locked", level - 1)); } });
            }
            Bind(endless.button, () => { if (App.Session.EndlessOpen) App.Open(WindowName.Prepare, 0); else { App.Sounds.Play("refuse"); App.Toast.Show(App.T("refused.endless")); } });
        }

        protected override void Refresh()
        {
            var state = App.Session.State;
            for (int i = 0; i < levels.Length; i++)
            {
                bool won = i < state.LevelsWon, open = App.Session.IsOpen(i + 1);
                levels[i].title.text = open ? (i + 1).ToString() : ""; levels[i].mark.gameObject.SetActive(!open);
                levels[i].frame.color = open ? Color.white : new Color(.55f, .55f, .68f);
                foreach (var star in levels[i].stars) star.gameObject.SetActive(won);
                if (won) levels[i].SetStars(App, state.stars[i]);
            }
            endless.mark.gameObject.SetActive(!App.Session.EndlessOpen); endless.detail.text = state.endlessBest > 0 ? App.T("battle.wave", state.endlessBest) : "";
            var next = (RectTransform)levels[App.Session.NextLevel - 1].transform; ferry.anchorMin = ferry.anchorMax = next.anchorMin; ferry.anchoredPosition = new Vector2(0, 74);
        }

        void Update() => ferry.localScale = Vector3.one * (1 + .05f * Mathf.Sin(Time.unscaledTime * 4));
    }
}
