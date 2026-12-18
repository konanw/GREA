package billing_test

import (
	"context"
	"errors"
	"fmt"
	"path/filepath"
	"slices"
	"testing"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/services/billing"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// game prices every SKU at 600 XTS and counts grants; failing > 0 makes the
// next grants fail as if the game role could not be reached.
type game struct {
	v1.GameClient
	grants  map[string]int
	failing int
}

func (g *game) QuotePurchase(_ context.Context, q *v1.QuotePurchaseRequest, _ ...grpc.CallOption) (*v1.QuotePurchaseReply, error) {
	return &v1.QuotePurchaseReply{Sku: q.Sku, Currency: "XTS", AmountMinor: 600, CatalogVersion: "catalog-1"}, nil
}

func (g *game) GrantPurchase(_ context.Context, q *v1.GrantPurchaseRequest, _ ...grpc.CallOption) (*v1.GrantPurchaseReply, error) {
	if g.failing > 0 {
		g.failing--
		return nil, kernel.Unavailable("game unreachable")
	}
	g.grants[q.OrderId]++
	return &v1.GrantPurchaseReply{GrantId: q.GrantId, Replayed: g.grants[q.OrderId] > 1}, nil
}

// ledger is the sandbox provider with a provider-side record it can be
// queried about, as real providers offer.
type ledger struct {
	*billing.Sandbox
	statements map[string]billing.Payment
	err        error
	queries    int
}

func (l *ledger) Query(_ context.Context, o *v1.Order) (billing.Payment, bool, error) {
	l.queries++
	if l.err != nil {
		return billing.Payment{}, false, l.err
	}
	p, ok := l.statements[o.OrderId]
	return p, ok, nil
}

type fixture struct {
	t        *testing.T
	ctx      context.Context
	now      time.Time
	db       *store.DB
	svc      *billing.Service
	game     *game
	provider *ledger
	outbox   *store.Dispatcher
	caller   *v1.CallContext
}

func newFixture(t *testing.T) *fixture {
	t.Helper()
	f := &fixture{t: t, ctx: context.Background(), now: time.Date(2026, 12, 18, 10, 0, 0, 0, time.UTC)}
	clock := kernel.ClockFunc(func() time.Time { return f.now })
	db, err := store.OpenSQLite(f.ctx, filepath.Join(t.TempDir(), "billing.sqlite3"), kernel.BillingData)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { db.Close() })
	if _, err := store.Apply(f.ctx, db, f.now.UnixMilli(), billing.Migrations(), store.OutboxMigrations("grea.billing.outbox")); err != nil {
		t.Fatal(err)
	}
	f.db = db
	f.game = &game{grants: map[string]int{}}
	f.provider = &ledger{Sandbox: billing.NewSandbox([]byte("0123456789abcdef0123456789abcdef"), false, clock), statements: map[string]billing.Payment{}}
	cfg := &config.Config{Billing: config.BillingConfig{Provider: &config.BillingProvider{Type: "sandbox"}}}
	factories := map[string]billing.ProviderFactory{"sandbox": func(*config.Config, config.BillingProvider) (billing.Provider, error) { return f.provider, nil }}
	f.svc, err = billing.New(cfg, db, clock, f.game, factories)
	if err != nil {
		t.Fatal(err)
	}
	f.outbox = &store.Dispatcher{DB: db, Clock: clock, Deliver: f.svc.Deliver, Batch: 20, Lease: 30 * time.Second, MaxBackoff: time.Minute}
	f.caller = &v1.CallContext{Player: &v1.PlayerRef{GameId: "game", RealmId: "realm", PlayerId: kernel.NewID()}, AccountId: "dev:player"}
	return f
}

func (f *fixture) order(intent string) *v1.Order {
	f.t.Helper()
	o, err := f.svc.CreateOrder(f.ctx, &v1.CreateOrderRequest{Context: f.caller, IntentId: intent, Sku: "gem_60"})
	if err != nil {
		f.t.Fatal(err)
	}
	return o
}

func (f *fixture) callbackRequest(order, transaction, outcome string, amount int64) *v1.ProviderCallbackRequest {
	body := []byte(fmt.Sprintf(`{"orderId":%q,"transactionId":%q,"outcome":%q,"amountMinor":"%d","currency":"XTS"}`, order, transaction, outcome, amount))
	q := &v1.ProviderCallbackRequest{Provider: "sandbox", Method: "POST", Target: "/billing/sandbox", Body: body}
	for name, value := range f.provider.Sign(q.Method, q.Target, body, f.now) {
		q.Headers = append(q.Headers, &v1.Header{Name: name, Values: []string{value}})
	}
	return q
}

// callback delivers a signed statement and reports whether it was accepted.
func (f *fixture) callback(q *v1.ProviderCallbackRequest) bool {
	f.t.Helper()
	reply, err := f.svc.HandleProviderCallback(f.ctx, q)
	if err != nil {
		f.t.Fatal(err)
	}
	return reply.HttpStatus == 200
}

func (f *fixture) state(order string) (status string, late int) {
	f.t.Helper()
	if err := f.db.QueryRowContext(f.ctx, `SELECT status, late FROM grea_orders WHERE order_id=?`, order).Scan(&status, &late); err != nil {
		f.t.Fatal(err)
	}
	return
}

func (f *fixture) deliver() int {
	f.t.Helper()
	n, _ := f.outbox.Pass(f.ctx)
	return n
}

func (f *fixture) callbacks(order string) (rows, attempts int, results []string) {
	f.t.Helper()
	r, err := f.db.QueryContext(f.ctx, `SELECT result, attempts FROM grea_payment_callbacks WHERE order_id=? ORDER BY first_ms, callback_key`, order)
	if err != nil {
		f.t.Fatal(err)
	}
	defer r.Close()
	for r.Next() {
		var result string
		var n int
		if err := r.Scan(&result, &n); err != nil {
			f.t.Fatal(err)
		}
		rows++
		attempts += n
		results = append(results, result)
	}
	return
}

func TestRepeatedCallbackIsAnsweredOnceAndGrantedOnce(t *testing.T) {
	f := newFixture(t)
	o := f.order(kernel.NewID())
	paid := f.callbackRequest(o.OrderId, "txn-1", "paid", 600)
	for i := 0; i < 3; i++ {
		if !f.callback(paid) {
			t.Fatalf("copy %d of the callback was refused", i+1)
		}
	}
	if status, _ := f.state(o.OrderId); status != billing.Paid {
		t.Fatalf("status %s, want paid", status)
	}
	if rows, attempts, results := f.callbacks(o.OrderId); rows != 1 || attempts != 3 || results[0] != "applied" {
		t.Fatalf("callback record: %d rows, %d attempts, %v", rows, attempts, results)
	}
	if n := f.deliver(); n != 1 {
		t.Fatalf("%d grants delivered, want one", n)
	}
	// The provider sends it again a minute later: new signature headers, same
	// body, so the same callback key and the recorded answer.
	f.now = f.now.Add(time.Minute)
	if !f.callback(f.callbackRequest(o.OrderId, "txn-1", "paid", 600)) {
		t.Fatal("a repeated settlement was refused")
	}
	f.deliver()
	if status, _ := f.state(o.OrderId); status != billing.Granted || f.game.grants[o.OrderId] != 1 {
		t.Fatalf("status %s, grants %d; want granted once", status, f.game.grants[o.OrderId])
	}
}

func TestCancelledPaymentIsKeptApartAndALatePaymentIsStillGranted(t *testing.T) {
	f := newFixture(t)
	o := f.order(kernel.NewID())
	if !f.callback(f.callbackRequest(o.OrderId, "txn-cancel", "cancelled", 600)) {
		t.Fatal("cancellation refused")
	}
	if status, _ := f.state(o.OrderId); status != billing.Cancelled {
		t.Fatalf("status %s, want cancelled", status)
	}
	if n := f.deliver(); n != 0 {
		t.Fatal("a cancelled order was granted")
	}
	// The player paid after all: money taken is delivered.
	if !f.callback(f.callbackRequest(o.OrderId, "txn-late", "paid", 600)) {
		t.Fatal("late payment refused")
	}
	f.deliver()
	if status, late := f.state(o.OrderId); status != billing.Granted || late != 1 || f.game.grants[o.OrderId] != 1 {
		t.Fatalf("status %s late %d grants %d", status, late, f.game.grants[o.OrderId])
	}

	failed := f.order(kernel.NewID())
	f.callback(f.callbackRequest(failed.OrderId, "txn-failed", "failed", 600))
	if status, _ := f.state(failed.OrderId); status != billing.Rejected {
		t.Fatalf("status %s, want rejected", status)
	}
	// A further refusal changes nothing and is accepted.
	if !f.callback(f.callbackRequest(failed.OrderId, "txn-failed-2", "cancelled", 600)) {
		t.Fatal("a repeated refusal was not accepted")
	}
	if status, _ := f.state(failed.OrderId); status != billing.Rejected {
		t.Fatalf("status %s, want rejected", status)
	}
}

func TestALostCreateReplyIsRetriedIntoTheSameOrderWithItsPayload(t *testing.T) {
	f := newFixture(t)
	intent := kernel.NewID()
	first := f.order(intent)
	again := f.order(intent)
	if again.OrderId != first.OrderId {
		t.Fatalf("the retry made a second order %s", again.OrderId)
	}
	if again.ClientPayload == nil {
		t.Fatal("the retried reply has no client payload to pay with")
	}
	var n int
	if err := f.db.QueryRowContext(f.ctx, `SELECT COUNT(*) FROM grea_orders`).Scan(&n); err != nil || n != 1 {
		t.Fatalf("%d orders (%v)", n, err)
	}
	// Once settled the same intent still names the order, without a payload.
	f.callback(f.callbackRequest(first.OrderId, "txn-1", "paid", 600))
	if settled := f.order(intent); settled.Status != billing.Paid || settled.ClientPayload != nil {
		t.Fatalf("status %s payload %v", settled.Status, settled.ClientPayload)
	}
}

func TestALostCallbackIsRecoveredByQueryingTheProvider(t *testing.T) {
	f := newFixture(t)
	o := f.order(kernel.NewID())
	// The provider took the payment; its callback never arrived.
	f.provider.statements[o.OrderId] = billing.Payment{OrderID: o.OrderId, TransactionID: "txn-1", Outcome: "paid", AmountMinor: 600, Currency: "XTS"}
	if err := f.svc.Reconcile(f.ctx); err != nil || f.provider.queries != 0 {
		t.Fatalf("a fresh order was queried (%v)", err)
	}
	// The provider cannot be reached at first: the order backs off.
	f.now = f.now.Add(2 * time.Minute)
	f.provider.err = errors.New("provider unreachable")
	if err := f.svc.Reconcile(f.ctx); err == nil || f.provider.queries != 1 {
		t.Fatalf("queries %d, err %v", f.provider.queries, err)
	}
	f.provider.err = nil
	if err := f.svc.Reconcile(f.ctx); err != nil || f.provider.queries != 1 {
		t.Fatalf("the backoff was not kept: queries %d (%v)", f.provider.queries, err)
	}
	f.now = f.now.Add(time.Minute)
	if err := f.svc.Reconcile(f.ctx); err != nil {
		t.Fatal(err)
	}
	if status, _ := f.state(o.OrderId); status != billing.Paid {
		t.Fatalf("status %s, want paid", status)
	}
	f.deliver()
	// The callback finally arrives: it repeats the settlement.
	if !f.callback(f.callbackRequest(o.OrderId, "txn-1", "paid", 600)) {
		t.Fatal("the late callback was refused")
	}
	f.deliver()
	if status, _ := f.state(o.OrderId); status != billing.Granted || f.game.grants[o.OrderId] != 1 {
		t.Fatalf("status %s grants %d", status, f.game.grants[o.OrderId])
	}
}

func TestAnOrderWithNoConclusionExpiresAndALatePaymentRevivesIt(t *testing.T) {
	f := newFixture(t)
	o := f.order(kernel.NewID())
	for i := 0; i < 30; i++ {
		f.now = f.now.Add(time.Hour)
		if err := f.svc.Reconcile(f.ctx); err != nil {
			t.Fatal(err)
		}
	}
	if status, _ := f.state(o.OrderId); status != billing.Expired {
		t.Fatalf("status %s, want expired", status)
	}
	if f.provider.queries == 0 || f.provider.queries > 30 {
		t.Fatalf("%d provider queries", f.provider.queries)
	}
	f.provider.queries = 0
	if err := f.svc.Reconcile(f.ctx); err != nil || f.provider.queries != 0 {
		t.Fatal("an expired order is still queried")
	}
	if !f.callback(f.callbackRequest(o.OrderId, "txn-late", "paid", 600)) {
		t.Fatal("late payment refused")
	}
	f.deliver()
	if status, late := f.state(o.OrderId); status != billing.Granted || late != 1 {
		t.Fatalf("status %s late %d", status, late)
	}
}

func TestAGrantTheGameMissedIsRedeliveredUntilAcknowledged(t *testing.T) {
	f := newFixture(t)
	o := f.order(kernel.NewID())
	f.callback(f.callbackRequest(o.OrderId, "txn-1", "paid", 600))
	f.game.failing = 2
	for i := 0; i < 2; i++ {
		if n := f.deliver(); n != 0 {
			t.Fatal("a failed delivery was counted")
		}
		if status, _ := f.state(o.OrderId); status != billing.Paid {
			t.Fatalf("status %s while the game is unreachable", status)
		}
		f.now = f.now.Add(time.Minute)
	}
	if n := f.deliver(); n != 1 {
		t.Fatalf("%d delivered after the game came back", n)
	}
	f.now = f.now.Add(time.Minute)
	f.deliver()
	if status, _ := f.state(o.OrderId); status != billing.Granted || f.game.grants[o.OrderId] != 1 {
		t.Fatalf("status %s grants %d", status, f.game.grants[o.OrderId])
	}
}

func TestContradictingStatementsAreRefusedAndRecorded(t *testing.T) {
	f := newFixture(t)
	o := f.order(kernel.NewID())
	if f.callback(f.callbackRequest(o.OrderId, "txn-1", "paid", 599)) {
		t.Fatal("a payment of another amount was accepted")
	}
	if status, _ := f.state(o.OrderId); status != billing.Pending {
		t.Fatalf("status %s after a wrong amount", status)
	}
	f.callback(f.callbackRequest(o.OrderId, "txn-1", "paid", 600))
	// Another transaction that did not pay a paid order contradicts it.
	second := f.callbackRequest(o.OrderId, "txn-2", "failed", 600)
	if f.callback(second) || f.callback(second) {
		t.Fatal("a refusal of a paid order was accepted")
	}
	f.deliver()
	if f.game.grants[o.OrderId] != 1 {
		t.Fatalf("%d grants", f.game.grants[o.OrderId])
	}
	rows, attempts, results := f.callbacks(o.OrderId)
	kinds := map[string]int{}
	for _, r := range results {
		kinds[r]++
	}
	// Wrong amount, the settlement, and the contradiction delivered twice.
	if rows != 3 || attempts != 4 || kinds["anomaly"] != 2 || kinds["applied"] != 1 {
		t.Fatalf("callback records: %d rows, %d attempts, %v", rows, attempts, results)
	}
	if f.callback(f.callbackRequest(kernel.NewID(), "txn-3", "paid", 600)) {
		t.Fatal("a statement about an unknown order was accepted")
	}
	// A forged callback is denied and leaves no record.
	forged := f.callbackRequest(o.OrderId, "txn-4", "paid", 600)
	forged.Body = append(forged.Body[:len(forged.Body)-1], ' ', '}')
	if _, err := f.svc.HandleProviderCallback(f.ctx, forged); kernel.Code(err) != codes.PermissionDenied {
		t.Fatalf("forged callback: %v", err)
	}
	if rows, _, _ := f.callbacks(o.OrderId); rows != 3 {
		t.Fatalf("%d callback records", rows)
	}
	if due := f.refunds(); len(due) != 0 {
		t.Fatalf("refunds due %v", due)
	}
}

// refunds lists "order transaction amount currency status" of every record.
func (f *fixture) refunds() (list []string) {
	f.t.Helper()
	r, err := f.db.QueryContext(f.ctx, `SELECT order_id, transaction_id, amount_minor, currency, status FROM grea_payment_refunds ORDER BY transaction_id`)
	if err != nil {
		f.t.Fatal(err)
	}
	defer r.Close()
	for r.Next() {
		var order, txn, currency, status string
		var amount int64
		if err := r.Scan(&order, &txn, &amount, &currency, &status); err != nil {
			f.t.Fatal(err)
		}
		list = append(list, fmt.Sprintf("%s %s %d %s %s", order, txn, amount, currency, status))
	}
	return
}

func TestASecondPaymentIsAcceptedOnceGrantsNothingAndIsDueForARefund(t *testing.T) {
	for _, delivered := range []bool{false, true} {
		f := newFixture(t)
		o := f.order(kernel.NewID())
		f.callback(f.callbackRequest(o.OrderId, "txn-1", "paid", 600))
		if delivered {
			f.deliver()
		}
		before, _ := f.state(o.OrderId)
		second := f.callbackRequest(o.OrderId, "txn-2", "paid", 600)
		// The provider may resend it, also in another body: still one refund.
		if !f.callback(second) || !f.callback(second) || !f.callback(f.callbackRequest(o.OrderId, "txn-2", "paid", 600)) {
			t.Fatal("a second payment was refused: the provider keeps resending it")
		}
		if status, late := f.state(o.OrderId); status != before || late != 0 {
			t.Fatalf("status %s (was %s) late %d", status, before, late)
		}
		f.now = f.now.Add(time.Minute)
		f.deliver()
		f.deliver()
		if status, _ := f.state(o.OrderId); status != billing.Granted || f.game.grants[o.OrderId] != 1 {
			t.Fatalf("status %s grants %d", status, f.game.grants[o.OrderId])
		}
		if due := f.refunds(); len(due) != 1 || due[0] != o.OrderId+" txn-2 600 XTS "+billing.RefundDue {
			t.Fatalf("refunds due %v", due)
		}
		if _, _, results := f.callbacks(o.OrderId); !slices.Contains(results, "anomaly") {
			t.Fatalf("no anomaly recorded: %v", results)
		}
		var txn string
		if err := f.db.QueryRowContext(f.ctx, `SELECT transaction_id FROM grea_orders WHERE order_id=?`, o.OrderId).Scan(&txn); err != nil || txn != "txn-1" {
			t.Fatalf("the order names transaction %s (%v)", txn, err)
		}
		// The first payment again is no second payment.
		if !f.callback(f.callbackRequest(o.OrderId, "txn-1", "paid", 600)) || len(f.refunds()) != 1 {
			t.Fatal("the first payment was taken for another one")
		}
	}
}

func TestATransactionThatPaidAnotherOrderIsNotRefunded(t *testing.T) {
	f := newFixture(t)
	a, b := f.order(kernel.NewID()), f.order(kernel.NewID())
	f.callback(f.callbackRequest(a.OrderId, "txn-a", "paid", 600))
	f.callback(f.callbackRequest(b.OrderId, "txn-b", "paid", 600))
	if f.callback(f.callbackRequest(b.OrderId, "txn-a", "paid", 600)) {
		t.Fatal("the payment of one order was accepted for another")
	}
	if due := f.refunds(); len(due) != 0 {
		t.Fatalf("a payment that was delivered is due for a refund: %v", due)
	}
}

func TestExpiryAndPeriodComeFromTheConfiguration(t *testing.T) {
	f := newFixture(t)
	if r := f.svc.Reconciliation; r.ExpireAfter != 24*time.Hour || r.Every != 30*time.Second {
		t.Fatalf("defaults %+v", r)
	}
	svc, err := billing.New(&config.Config{Billing: config.BillingConfig{ExpireAfter: config.Duration(2 * time.Hour), ReconcileEvery: config.Duration(5 * time.Second)}},
		f.db, kernel.SystemClock, f.game, nil)
	if err != nil {
		t.Fatal(err)
	}
	if r := svc.Reconciliation; r.ExpireAfter != 2*time.Hour || r.Every != 5*time.Second {
		t.Fatalf("configured %+v", r)
	}
	f.svc.Reconciliation.ExpireAfter = 2 * time.Hour
	o := f.order(kernel.NewID())
	for _, step := range []struct {
		after time.Duration
		want  string
	}{{time.Hour, billing.Pending}, {90 * time.Minute, billing.Expired}} {
		f.now = f.now.Add(step.after)
		if err := f.svc.Reconcile(f.ctx); err != nil {
			t.Fatal(err)
		}
		if status, _ := f.state(o.OrderId); status != step.want {
			t.Fatalf("status %s, want %s", status, step.want)
		}
	}
}

func (f *fixture) query(order string) string {
	f.t.Helper()
	o, err := f.svc.QueryOrder(f.ctx, &v1.QueryOrderRequest{Context: f.caller, OrderId: order})
	if err != nil {
		f.t.Fatal(err)
	}
	return o.Status
}

func TestAClientQueryHurriesTheProviderQueryWithinLimits(t *testing.T) {
	f := newFixture(t)
	o := f.order(kernel.NewID())
	// Nothing known yet: the recorded state, and no second query right away.
	for range 5 {
		if status := f.query(o.OrderId); status != billing.Pending {
			t.Fatalf("status %s", status)
		}
	}
	if f.provider.queries != 1 {
		t.Fatalf("%d provider queries within the interval", f.provider.queries)
	}
	// The provider cannot be reached: still an answer, not an error.
	f.now = f.now.Add(f.svc.ClientQueries.Interval)
	f.provider.err = errors.New("provider unreachable")
	if status := f.query(o.OrderId); status != billing.Pending || f.provider.queries != 2 {
		t.Fatalf("status %s after %d queries", status, f.provider.queries)
	}
	// The provider took the payment and its callback was lost.
	f.provider.err = nil
	f.provider.statements[o.OrderId] = billing.Payment{OrderID: o.OrderId, TransactionID: "txn-1", Outcome: "paid", AmountMinor: 600, Currency: "XTS"}
	f.now = f.now.Add(f.svc.ClientQueries.Interval)
	if status := f.query(o.OrderId); status != billing.Paid {
		t.Fatalf("status %s, want paid", status)
	}
	f.deliver()
	f.now = f.now.Add(f.svc.ClientQueries.Interval)
	if status := f.query(o.OrderId); status != billing.Granted || f.provider.queries != 3 || f.game.grants[o.OrderId] != 1 {
		t.Fatalf("status %s, %d queries, %d grants", status, f.provider.queries, f.game.grants[o.OrderId])
	}
}

func TestOnePlayerCannotExhaustTheProviderQueries(t *testing.T) {
	f := newFixture(t)
	f.svc.ClientQueries.PerPlayer = 3
	var orders []string
	for range 5 {
		orders = append(orders, f.order(kernel.NewID()).OrderId)
	}
	for _, o := range orders {
		f.query(o)
	}
	if f.provider.queries != 3 {
		t.Fatalf("%d provider queries in a minute", f.provider.queries)
	}
	// Another player has its own allowance.
	first := f.caller
	f.caller = &v1.CallContext{Player: &v1.PlayerRef{GameId: "game", RealmId: "realm", PlayerId: kernel.NewID()}, AccountId: "dev:other"}
	f.query(f.order(kernel.NewID()).OrderId)
	if f.provider.queries != 4 {
		t.Fatal("one player's queries used up another's")
	}
	f.caller = first
	f.now = f.now.Add(time.Minute)
	f.query(orders[4])
	if f.provider.queries != 5 {
		t.Fatal("the allowance did not return after a minute")
	}
}

func TestListOrdersAnswersOnlyThePlayersUnsettledOrders(t *testing.T) {
	f := newFixture(t)
	list := func(limit uint32) (ids []string) {
		t.Helper()
		r, err := f.svc.ListOrders(f.ctx, &v1.ListOrdersRequest{Context: f.caller, Limit: limit})
		if err != nil {
			t.Fatal(err)
		}
		for _, o := range r.Orders {
			if o.Sku != "gem_60" || o.AmountMinor != 600 || o.Player.PlayerId != f.caller.Player.PlayerId || o.ClientPayload != nil {
				t.Fatalf("listed %v", o)
			}
			ids = append(ids, o.OrderId+" "+o.Status)
		}
		return
	}
	if got := list(0); len(got) != 0 {
		t.Fatalf("a new player has orders %v", got)
	}
	var orders []string
	for range 4 {
		orders = append(orders, f.order(kernel.NewID()).OrderId)
		f.now = f.now.Add(time.Second)
	}
	f.callback(f.callbackRequest(orders[0], "txn-0", "paid", 600))
	f.deliver()
	f.callback(f.callbackRequest(orders[1], "txn-1", "paid", 600))
	f.callback(f.callbackRequest(orders[2], "txn-2", "cancelled", 600))
	want := []string{orders[3] + " pending", orders[1] + " paid"}
	if got := list(0); !slices.Equal(got, want) {
		t.Fatalf("listed %v, want %v", got, want)
	}
	if got := list(1); !slices.Equal(got, want[:1]) {
		t.Fatalf("listed %v", got)
	}
	if f.provider.queries != 0 {
		t.Fatal("listing asked the provider")
	}
	// The same player id under another account sees nothing.
	f.caller = &v1.CallContext{Player: f.caller.Player, AccountId: "dev:other"}
	if got := list(1000); len(got) != 0 {
		t.Fatalf("another account sees %v", got)
	}
	if _, err := f.svc.ListOrders(f.ctx, &v1.ListOrdersRequest{}); kernel.Code(err) != codes.InvalidArgument {
		t.Fatalf("without a player: %v", err)
	}
}
