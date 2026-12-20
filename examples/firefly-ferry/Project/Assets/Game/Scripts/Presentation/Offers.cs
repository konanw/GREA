using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using Ferry.Config;
using Ferry.Services;
using Grea.Game.Platform;

namespace Ferry.Presentation
{
    // Purchases and advertisements as the player meets them: every way they can end has its own message.
    public sealed class Offers
    {
        readonly App app; readonly Store store;
        bool watching;

        public Offers(App app, Store store) { this.app = app; this.store = store; }
        public Store Store => store;

        // Whether a place for an advertisement is offered now. Without a channel there are none.
        public bool Has(AdId id) => store.Open && app.Session.AdsLeft(id) > 0;

        // True when the reward is earned: watched to the end, or the player bought the ticket.
        public async Task<bool> Watch(AdId id)
        {
            if (watching) return false;
            if (app.Session.AdsRemoved) return true;
            watching = true; app.Sounds.Pause(true);
            try
            {
                var reply = await app.Platform.Ads.ShowAsync(new AdRequest(AdFormat.Rewarded, id.ToString()));
                if (reply.IsOk && reply.Value.Completed) return true;
                app.Toast.Show(app.T(reply.Error switch { PlatformError.NoFill or PlatformError.NotSupported => "ad.none", PlatformError.Network => "ad.offline", PlatformError.TimedOut or PlatformError.ChannelError => "ad.silent", _ => "ad.closed" }));
                return false;
            }
            finally { watching = false; app.Sounds.Pause(false); }
        }

        public async Task Buy(string product)
        {
            Task<Purchase> buying = null;
            if (!app.Try(() => buying = store.Buy(product))) return;
            try { Tell(await buying, false); }
            catch (Gameplay.RefusedException refused) { app.Sounds.Play("refuse"); app.Toast.Show(app.T(refused.Code)); }
            catch (System.Exception error) { UnityEngine.Debug.LogException(error); app.Toast.Show(app.T("buy.pending")); }     // Paid, but not saved: Check tries again.
        }

        // Earlier purchases. asked: the player wants to know, so also say that there is nothing new.
        public async Task Check(bool asked = false)
        {
            var found = await store.Check();
            var arrived = found.Where(one => one.Rewards != null).ToList();
            if (arrived.Count > 0)
            {
                app.Toast.Show(app.T("buy.late"));
                var rewards = arrived.SelectMany(one => one.Rewards).ToList();
                if (rewards.Count > 0) app.Open(WindowName.Reward, rewards);
            }
            else if (found.FirstOrDefault(one => one.State != PurchaseState.Granted) is Purchase other) { if (asked || other.State != PurchaseState.Pending) Tell(other, true); }
            else if (asked) app.Toast.Show(app.T("store.nothing"));
        }

        void Tell(Purchase one, bool earlier)
        {
            if (one.State == PurchaseState.Granted)
            {
                app.Sounds.Play("coins");
                app.Toast.Show(app.T(one.Rewards != null && one.Rewards.Count == 0 ? "buy.ticket" : "buy.done"));
                if (one.Rewards != null && one.Rewards.Count > 0) app.Open(WindowName.Reward, one.Rewards);
                return;
            }
            app.Sounds.Play("refuse");
            app.Toast.Show(app.T(one.State switch
            {
                PurchaseState.Canceled => "buy.canceled",
                PurchaseState.Pending => one.Error == PlatformError.Network && !earlier && store.Waiting == 0 ? "buy.offline" : "buy.pending",
                _ => one.Error switch { PlatformError.Network or PlatformError.NotLoggedIn => "buy.offline", PlatformError.NotSupported => "buy.unavailable", PlatformError.TimedOut => "buy.expired", _ => "buy.failed" },
            }));
        }

        // "¥6" or "¥6.50"; another currency is named by its code.
        public string Price(ProductRecord product)
        {
            var amount = product.Price % 100 == 0 ? (product.Price / 100).ToString() : (product.Price / 100) + "." + (product.Price % 100).ToString("00");
            return app.Session.Tables.All.Store.Currency == "CNY" ? app.T("store.price", amount) : amount + " " + app.Session.Tables.All.Store.Currency;
        }
    }
}
