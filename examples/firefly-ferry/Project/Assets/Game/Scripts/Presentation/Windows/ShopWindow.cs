using System.Linq;
using Ferry.Config;
using Ferry.Gameplay;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // Stalls: goods for coins and pearls that change every day. Treasures: products for money, shown only where a channel takes payments.
    public sealed class ShopWindow : FerryWindow
    {
        public Button close, refresh, stallsTab, storeTab, check; public Purse purse; public UiCell goods, product; public Text refreshCost, waiting; public GameObject tabs, stallsPage, storePage; public RectTransform shelfArea;
        Copies<UiCell> shelf, products; bool store;

        protected override void Build()
        {
            shelf = new Copies<UiCell>(goods); products = new Copies<UiCell>(product);
            Bind(close, Close); Command(refresh, () => App.Session.RefreshShop(), null, "window");
            Bind(stallsTab, () => Show(false)); Bind(storeTab, () => Show(true)); Bind(check, () => App.Watch(App.Offers.Check(true)));
        }

        protected override void Opened() { App.Offers.Store.Changed += Refresh; App.Watch(App.Offers.Check()); }
        protected override void Closed() { App.Offers.Store.Changed -= Refresh; store = false; }
        void Show(bool money) { store = money; Refresh(); }

        protected override void Refresh()
        {
            bool open = App.Offers.Store.Open; store &= open;
            purse.Set(App); tabs.SetActive(open); stallsPage.SetActive(!store); storePage.SetActive(store);
            shelfArea.anchoredPosition = new Vector2(shelfArea.anchoredPosition.x, open ? 0 : 70);
            stallsTab.image.color = store ? Dim : Color.white; storeTab.image.color = store ? Color.white : Dim;
            if (store) Store(); else Stalls();
        }

        static readonly Color Dim = new Color(.62f, .6f, .72f);

        void Stalls()
        {
            var session = App.Session; refreshCost.text = session.Tables.All.Shop.RefreshPearls.ToString();
            shelf.Show(session.Goods().ToList(), (cell, one) =>
            {
                var item = one.goods; cell.SetReward(App, item.Rewards[0]); cell.title.text = item.Rewards[0].Kind == RewardKind.tokens ? App.RewardName(item.Rewards[0]) : App.T("goods." + item.Id);
                bool pearls = item.Pearls > 0, left = one.left > 0; cell.stars[0].sprite = App.Content.Picture(pearls ? "Icons/pearl" : "Icons/coin"); cell.stars[0].gameObject.SetActive(left);
                cell.actionText.text = left ? (pearls ? item.Pearls : item.Coins).ToString() : App.T("shop.soldout"); cell.action.interactable = left; cell.detail.text = App.T("shop.left", one.left);
                Command(cell.action, () => App.Session.Buy(item.Id), () => { Motion.Bump(cell.picture.rectTransform, 1.25f); App.Shine.Loot(cell.picture.rectTransform, false, .7f); }, "coins");
            });
        }

        void Store()
        {
            var offers = App.Offers; bool busy = offers.Store.Busy; int open = offers.Store.Waiting;
            products.Show(App.Session.Tables.All.Store.Products, (cell, one) =>
            {
                bool can = App.Session.CanBuy(one.Id);
                cell.picture.sprite = App.Content.Picture("Icons/" + one.Picture); cell.title.text = App.T("product." + one.Id); cell.count.text = one.Once ? App.T("store.once") : "";
                cell.detail.text = one.Rewards.Count == 0 ? App.T("product." + one.Id + ".about") : string.Join("  ", RewardSum.Of(one.Rewards).Select(reward => App.RewardName(reward) + "×" + App.Number(reward.Count)));
                cell.actionText.text = can ? offers.Price(one) : App.T("store.owned"); cell.action.interactable = can && !busy;
                Bind(cell.action, () => App.Watch(App.Offers.Buy(one.Id)));
            });
            waiting.text = busy ? App.T("store.paying") : open > 0 ? App.T("store.waiting", open) : App.T("store.note"); check.interactable = !busy;
        }
    }
}
