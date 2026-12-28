using System;
using System.Collections.Generic;

namespace Remake
{
    /// <summary>What an account owns. This is the save.</summary>
    [Serializable]
    public sealed class Account
    {
        public int points = ShopRules.StartPoints;
        public int coins;
        public int gems;
        public List<string> bought = new List<string>();
    }

    [Serializable]
    public sealed class Offer
    {
        public string id;
        public int price;
        public int coins;
        public int gems;
    }

    public enum OfferState { Ready, Short, Asking, Bought }

    /// <summary>The rules of the shop, without Unity. The numbers R1 to R6 are those of 规则清单.md.</summary>
    public sealed class ShopRules
    {
        public const int StartPoints = 40;          // R3, our own
        public const double AskSeconds = 3;         // R5, our own

        readonly Account account;
        Offer asking;
        double askedAt;

        public ShopRules(Account account) => this.account = account;

        public OfferState StateOf(Offer offer, double now)
        {
            if (account.bought.Contains(offer.id)) return OfferState.Bought;                // R4
            if (account.points < offer.price) return OfferState.Short;
            return asking == offer && now - askedAt < AskSeconds ? OfferState.Asking : OfferState.Ready;
        }

        public int Missing(Offer offer) => Math.Max(0, offer.price - account.points);

        /// <summary>One touch of the player. The first asks, the second pays. True when something was bought.</summary>
        public bool Tap(Offer offer, double now)
        {
            switch (StateOf(offer, now))
            {
                case OfferState.Ready:
                    asking = offer;
                    askedAt = now;
                    return false;
                case OfferState.Asking:
                    asking = null;
                    account.points -= offer.price;
                    account.coins += offer.coins;
                    account.gems += offer.gems;
                    account.bought.Add(offer.id);
                    return true;
                default:
                    return false;
            }
        }
    }
}
