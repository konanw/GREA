using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // The player's money at the top of a window.
    public sealed class Purse : MonoBehaviour
    {
        public Text coins, parts, pearls;
        long shownCoins = -1;

        public void Set(App app)
        {
            var state = app.Session.State;
            parts.text = App.Number(state.parts); pearls.text = App.Number(state.pearls);
            long from = shownCoins < 0 ? state.coins : shownCoins, to = state.coins;
            shownCoins = to;
            Motion.Run(coins, from == to ? 0 : .5f, t => coins.text = App.Number(from + (long)((to - from) * Motion.Out(t))));
        }
    }
}
