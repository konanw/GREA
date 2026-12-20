using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using Ferry.Config;
using Ferry.Gameplay;
using Grea.Game.Contracts;
using Grea.Game.Platform;

namespace Ferry.Services
{
    // Orders as the store needs them: the framework's backend for buying, and every order that was paid for, to be compared with what the save received.
    public interface IOrders
    {
        IOrderBackend Backend { get; }
        Task<IReadOnlyList<OrderView>> Granted();
    }

    // Orders of a game without a server. The simulated backend keeps them on this device; a real channel needs a server that checks the payment.
    public sealed class LocalOrders : IOrders
    {
        readonly SimulatedPlatform platform; readonly SimulatedOrderBackend orders;
        public LocalOrders(SimulatedPlatform platform, KeyValueStore save, StoreTable table)
        {
            this.platform = platform; orders = new SimulatedOrderBackend(platform, save);
            foreach (var one in table.Products) orders.SetPrice(one.Id, one.Price, table.Currency);
            // What an earlier start left unpaid will never be paid: the simulated channel does not remember it.
            foreach (var one in orders.Orders) if (one.Status == OrderStatus.Pending) orders.Settle(one.OrderId, OrderStatus.Expired);
        }
        public IOrderBackend Backend => orders;
        public Task<IReadOnlyList<OrderView>> Granted() => Task.FromResult<IReadOnlyList<OrderView>>(platform.Online ? orders.Orders.Where(one => one.Status == OrderStatus.Granted).ToArray() : Array.Empty<OrderView>());
    }

    // What became of one order: the goods it brought now, or nothing yet.
    public sealed class Purchase
    {
        public PurchaseState State; public PlatformError Error; public string Product;
        public List<Reward> Rewards;        // Only of goods that were delivered now.
    }

    // Buying for money. The framework's PurchaseFlow makes the order, lets the channel take the payment and asks for the result; the goods go into the save
    // only for an order that is granted, and once for each order. Whatever interrupts this, Check settles it later: at the next start, when the game comes
    // back to the foreground and when the player opens the store.
    public sealed class Store
    {
        readonly GameSession session; readonly IPlatform platform; readonly KeyValuePendingOrderStore pending;
        IOrders orders; PurchaseFlow flow; bool checking;

        // The channel takes payments. Without one the store is not shown.
        public bool Open { get; }
        public bool Busy { get; private set; }
        public int Waiting => pending.Load().Count(one => one.OrderId != null);
        public event Action Changed;

        public Store(GameSession session, IPlatform platform, KeyValueStore save, bool open)
        {
            this.session = session; this.platform = platform; pending = new KeyValuePendingOrderStore(save); Open = open;
        }

        // Orders move from this device to the server when the player goes online, and back.
        public void Use(IOrders source)
        {
            orders = source;
            flow = new PurchaseFlow(platform, source.Backend, pending, null, new PurchaseFlowOptions
            {
                QueryAttempts = 4, FirstRetryDelay = TimeSpan.FromSeconds(.5), MaxRetryDelay = TimeSpan.FromSeconds(2), Payment = new PlatformCallOptions(TimeSpan.FromMinutes(3)),
            });
        }

        public async Task<Purchase> Buy(string product)
        {
            if (!session.CanBuy(product)) throw new RefusedException("refused.owned");
            if (Busy) throw new RefusedException("refused.busy");
            Busy = true; Changed?.Invoke();
            try
            {
                var outcome = await flow.BuyAsync(product);
                return Take(outcome.State, outcome.Error, outcome.Order?.OrderId, product);
            }
            finally { Busy = false; Changed?.Invoke(); }
        }

        // What became of earlier purchases: those that ended since the last time, and those that still wait.
        public async Task<List<Purchase>> Check()
        {
            var found = new List<Purchase>();
            if (!Open || Busy || checking) return found;
            checking = true;
            try
            {
                foreach (var outcome in await flow.ResumeAsync())
                    if (outcome.Order != null || outcome.State == PurchaseState.Pending) found.Add(Take(outcome.State, outcome.Error, outcome.Order?.OrderId, outcome.Order?.Sku));
                // An order can be settled while the game is closed, or in a save that the player gave up for another one.
                foreach (var order in await orders.Granted())
                    if (!session.Delivered(order.OrderId) && Take(PurchaseState.Granted, PlatformError.None, order.OrderId, order.Sku) is var late && late.Rewards != null) found.Add(late);
                return found;
            }
            finally { checking = false; Changed?.Invoke(); }
        }

        Purchase Take(PurchaseState state, PlatformError error, string order, string product) => new Purchase
        {
            State = state, Error = error, Product = product, Rewards = state == PurchaseState.Granted ? session.Deliver(order, product) : null,
        };
    }
}
