using System.Collections.Generic;
using Ferry.Config;
using Ferry.Player;

namespace Ferry.Gameplay
{
    // What was bought for money, and the advertisements a player may watch for a reward.
    public sealed partial class GameSession
    {
        // ---- products ----

        public bool Owns(string product) => State.owned.Contains(product);
        public bool Delivered(string order) => State.receipts.Contains(order);
        public bool CanBuy(string product) { var one = Tables.All.Store.Products.Find(p => p.Id == product); return one != null && !(one.Once && Owns(product)); }

        // Gives what a paid order is for. An order is delivered once, however often it is reported: its id is saved together with the goods.
        // null: this save has it already. A product of which a player can have only one gives something else the second time, since it was paid.
        public List<Reward> Deliver(string order, string product)
        {
            if (Delivered(order)) return null;
            var one = Tables.Product(product);
            var rewards = one.Once && Owns(product) ? one.Instead : one.Rewards;
            Do(() => { State.receipts.Add(order); if (one.Once && !Owns(product)) State.owned.Add(product); Grant(rewards); });
            return rewards;
        }

        // ---- advertisements ----

        public const string NoAds = "ads.remove";       // Whoever owns this product gets the rewards without watching, as often as everybody else.
        public bool AdsRemoved => Owns(NoAds);
        public int AdsLeft(AdId id) => System.Math.Max(0, Tables.AdsADay(id) - (int)(State.daily.ads.Find(one => one.id == id.ToString())?.count ?? 0));

        void CountAd(AdId id)
        {
            if (AdsLeft(id) <= 0) throw new RefusedException("refused.ads");
            Add(State.daily.ads, id.ToString(), 1);
        }

        // The coins of a battle a second time; rewards for the first crossing are not doubled.
        public void DoubleCoins(Settlement result)
        {
            if (result.Doubled) throw new RefusedException("refused.ads");
            Do(() => { CountAd(AdId.settle); State.coins += result.Coins; });
            result.Doubled = true;
        }

        public void Revive(Grea.Game.Battle.BattleSession battle) { Do(() => CountAd(AdId.revive)); battle.Input("revive", "1"); }
    }
}
