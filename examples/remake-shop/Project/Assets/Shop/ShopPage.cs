using System;
using Grea.Foundation.Runtime;
using UnityEngine;
using UnityEngine.UI;

namespace Remake
{
    /// <summary>Shows the state of every offer on the converted window. All states are listed in 页面状态表.md.</summary>
    public sealed class ShopPage : MonoBehaviour
    {
        [Serializable]
        public sealed class Row
        {
            public Offer offer;
            public Button buy;
            public GameObject price;    // The label of the converted window.
            public Text caption;        // Takes its place in every state but Ready.
        }

        public Row[] rows;
        public Text wallet;
        public Text gained;
        public Sprite on;       // The green button of the converted window.
        public Sprite off;      // Its grey row, for a button that cannot be used.

        const float GainedSeconds = 2;

        FileSaveStore store;
        Account account;
        ShopRules rules;
        float gainedUntil;

        void Awake()
        {
            store = new FileSaveStore(Application.persistentDataPath, "player", "qa", false);
            store.Recover();    // The game may have ended while it was saving.
            var saved = store.Read();
            account = saved == null ? new Account() : JsonUtility.FromJson<Account>(saved);
            rules = new ShopRules(account);
            foreach (var row in rows) row.buy.onClick.AddListener(() => Tap(row.offer));
        }

        void Tap(Offer offer)
        {
            if (!rules.Tap(offer, Time.unscaledTimeAsDouble)) return;
            store.Write(JsonUtility.ToJson(account));
            gained.text = offer.coins > 0 ? $"+{offer.coins} coins" : $"+{offer.gems} gems";
            gainedUntil = Time.unscaledTime + GainedSeconds;
        }

        void Update()
        {
            wallet.text = $"Points {account.points}   Coins {account.coins}   Gems {account.gems}";
            gained.enabled = Time.unscaledTime < gainedUntil;
            foreach (var row in rows)
            {
                var state = rules.StateOf(row.offer, Time.unscaledTimeAsDouble);
                row.price.SetActive(state == OfferState.Ready);
                row.caption.enabled = state != OfferState.Ready;
                row.caption.text = state == OfferState.Bought ? "Sold" : state == OfferState.Asking ? "Buy?" : $"Need {rules.Missing(row.offer)}";
                row.buy.interactable = state == OfferState.Ready || state == OfferState.Asking;
                row.buy.image.sprite = row.buy.interactable ? on : off;
            }
        }
    }
}
