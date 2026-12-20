using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // One entry of a grid or list: whatever of these parts its window uses.
    public sealed class UiCell : MonoBehaviour
    {
        public Button button; public Image frame, picture, mark; public Text title, detail, count; public UiBar bar; public Button action; public Text actionText; public Image[] stars;

        public void SetStars(App app, int lit)
        {
            for (int i = 0; i < stars.Length; i++) stars[i].sprite = app.Content.Picture(i < lit ? "Ui/star" : "Ui/star-off");
        }

        public void SetReward(App app, Gameplay.RewardSum reward)
        {
            picture.sprite = app.RewardPicture(reward); picture.preserveAspect = true;
            count.text = reward.Kind == RewardKind.gear ? "" : "×" + App.Number(reward.Count);
            if (mark) mark.gameObject.SetActive(reward.Kind == RewardKind.tokens);
            if (title) title.text = app.RewardName(reward);
        }
    }
}
