using System.Linq;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    public sealed class ShopWindow : FerryWindow
    {
        public Button close, refresh; public Purse purse; public UiCell goods; public Text refreshCost; Copies<UiCell> shelf;

        protected override void Build() { shelf = new Copies<UiCell>(goods); Bind(close, Close); Command(refresh, () => App.Session.RefreshShop(), null, "window"); }

        protected override void Refresh()
        {
            var session = App.Session; purse.Set(App); refreshCost.text = session.Tables.All.Shop.RefreshPearls.ToString();
            shelf.Show(session.Goods().ToList(), (cell, one) =>
            {
                var item = one.goods; cell.SetReward(App, item.Rewards[0]); cell.title.text = item.Rewards[0].Kind == RewardKind.tokens ? App.RewardName(item.Rewards[0]) : App.T("goods." + item.Id);
                bool pearls = item.Pearls > 0, left = one.left > 0; cell.stars[0].sprite = App.Content.Picture(pearls ? "Icons/pearl" : "Icons/coin"); cell.stars[0].gameObject.SetActive(left);
                cell.actionText.text = left ? (pearls ? item.Pearls : item.Coins).ToString() : App.T("shop.soldout"); cell.action.interactable = left; cell.detail.text = App.T("shop.left", one.left);
                Command(cell.action, () => App.Session.Buy(item.Id), () => Motion.Bump(cell.picture.rectTransform, 1.25f), "coins");
            });
        }
    }
}
