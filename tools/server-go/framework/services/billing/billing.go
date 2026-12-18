// Package billing owns orders. Flow: CreateOrder prices the SKU through the
// game, stores a pending order and asks the provider for the client payload;
// the provider's signed callback (or the development sandbox) settles the
// order and, when paid, enqueues a grant in the same transaction; the
// dispatcher delivers the grant to the game until it is acknowledged. A
// player is never credited by anything the client says.
//
// Order states and the moves between them:
//
//	pending   → paid       verified paid statement (callback or provider query)
//	pending   → rejected   verified failed statement
//	pending   → cancelled  verified cancelled statement
//	pending   → expired    reconciliation: no conclusion within ExpireAfter
//	paid      → granted    the game acknowledged the grant
//	rejected, cancelled, expired → paid   a verified late payment (late=1):
//	                       money taken is always delivered
//
// Every verified callback is recorded once under (provider, callback key); a
// repeated callback replays the recorded answer without settling again.
//
// Money that does not buy anything is accepted, so that the provider stops
// resending it, but grants nothing: a second payment of an order already paid,
// and a payment whose amount or currency differs from the order. It is an
// anomaly recorded once per transaction in grea_payment_refunds as due for a
// refund. The order stays as it was: one still pending can be paid correctly
// with another transaction, and expires like any other without that.
package billing

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"os"
	"strconv"
	"strings"
	"time"

	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/structpb"
	"google.golang.org/protobuf/types/known/timestamppb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

const (
	Pending   = "pending"
	Paid      = "paid"
	Granted   = "granted"
	Rejected  = "rejected"
	Cancelled = "cancelled"
	Expired   = "expired"
)

// Statement outcomes a provider reports.
const (
	OutcomePaid      = "paid"
	OutcomeFailed    = "failed"
	OutcomeCancelled = "cancelled"
)

// Payment is a verified provider statement about one order.
type Payment struct {
	OrderID       string
	TransactionID string
	// paid, failed or cancelled
	Outcome     string
	AmountMinor int64
	Currency    string
	// ReceiptSHA256 is the SHA-256 of the provider's original signed statement.
	ReceiptSHA256 string
}

// Provider integrates one payment provider.
type Provider interface {
	Type() string
	// Prepare returns what the client needs to start paying (may be nil).
	Prepare(ctx context.Context, o *v1.Order) (*anypb.Any, error)
	// Verify authenticates a callback and returns its statement.
	Verify(ctx context.Context, q *v1.ProviderCallbackRequest) (Payment, error)
	// Acknowledge is the HTTP answer the provider expects.
	Acknowledge(accepted bool) *v1.ProviderCallbackReply
	// AutoPay reports whether orders are paid on creation (sandbox only).
	AutoPay() bool
}

// Querier is a provider that can look an order up on its side. found is false
// while the provider has no conclusion (not paid yet, still processing); the
// statement then is ignored. An error means the provider could not be asked.
// Where an order has several payments, answer the one that matches its amount.
type Querier interface {
	Query(ctx context.Context, o *v1.Order) (p Payment, found bool, err error)
}

// CallbackKeyer is a provider whose callbacks carry their own notification id.
// Without it a callback is identified by the SHA-256 of its body.
type CallbackKeyer interface {
	CallbackKey(q *v1.ProviderCallbackRequest, p Payment) string
}

type ProviderFactory func(c *config.Config, p config.BillingProvider) (Provider, error)

func Builtin() map[string]ProviderFactory { return map[string]ProviderFactory{"sandbox": newSandbox} }

func Migrations() store.Set {
	return store.Set{Namespace: "grea.billing", Migrations: []store.Migration{
		{Version: 1, Name: "orders", Statements: []string{`CREATE TABLE grea_orders (
 order_id CHAR(32) NOT NULL,
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 player_id CHAR(32) NOT NULL,
 account_id VARCHAR(160) NOT NULL,
 intent_hash CHAR(64) NOT NULL,
 sku VARCHAR(160) NOT NULL,
 provider VARCHAR(64) NOT NULL,
 currency VARCHAR(16) NOT NULL,
 amount_minor BIGINT NOT NULL,
 catalog_version VARCHAR(128) NOT NULL,
 status VARCHAR(16) NOT NULL,
 transaction_id VARCHAR(160) NULL,
 created_ms BIGINT NOT NULL,
 updated_ms BIGINT NOT NULL,
 PRIMARY KEY (order_id)
){table}`, `CREATE UNIQUE INDEX grea_orders_intent ON grea_orders (intent_hash)`,
			`CREATE UNIQUE INDEX grea_orders_transaction ON grea_orders (provider, transaction_id)`,
			`CREATE INDEX grea_orders_player ON grea_orders (game_id, realm_id, player_id, created_ms)`}},
		{Version: 2, Name: "settlement", Statements: []string{
			`ALTER TABLE grea_orders ADD COLUMN receipt_sha256 CHAR(64) NULL`,
			`ALTER TABLE grea_orders ADD COLUMN paid_ms BIGINT NOT NULL DEFAULT 0`}},
		{Version: 3, Name: "reconciliation", Statements: []string{
			`ALTER TABLE grea_orders ADD COLUMN query_attempts INT NOT NULL DEFAULT 0`,
			`ALTER TABLE grea_orders ADD COLUMN next_query_ms BIGINT NOT NULL DEFAULT 0`,
			`ALTER TABLE grea_orders ADD COLUMN late INT NOT NULL DEFAULT 0`,
			`CREATE INDEX grea_orders_reconcile ON grea_orders (status, next_query_ms)`}},
		{Version: 4, Name: "callbacks", Statements: []string{`CREATE TABLE grea_payment_callbacks (
 provider VARCHAR(64) NOT NULL,
 callback_key VARCHAR(160) NOT NULL,
 order_id CHAR(32) NOT NULL,
 transaction_id VARCHAR(160) NOT NULL,
 outcome VARCHAR(16) NOT NULL,
 result VARCHAR(16) NOT NULL,
 reason VARCHAR(80) NOT NULL,
 accepted INT NOT NULL,
 attempts INT NOT NULL,
 first_ms BIGINT NOT NULL,
 last_ms BIGINT NOT NULL,
 PRIMARY KEY (provider, callback_key)
){table}`, `CREATE INDEX grea_payment_callbacks_order ON grea_payment_callbacks (order_id)`}},
		{Version: 5, Name: "refunds", Statements: []string{`CREATE TABLE grea_payment_refunds (
 provider VARCHAR(64) NOT NULL,
 transaction_id VARCHAR(160) NOT NULL,
 order_id CHAR(32) NOT NULL,
 amount_minor BIGINT NOT NULL,
 currency VARCHAR(16) NOT NULL,
 receipt_sha256 CHAR(64) NULL,
 reason VARCHAR(80) NOT NULL,
 status VARCHAR(16) NOT NULL,
 created_ms BIGINT NOT NULL,
 PRIMARY KEY (provider, transaction_id)
){table}`, `CREATE INDEX grea_payment_refunds_status ON grea_payment_refunds (status, created_ms)`,
			`ALTER TABLE grea_orders ADD COLUMN asked_ms BIGINT NOT NULL DEFAULT 0`}},
	}}
}

// Reconciliation bounds the provider queries of orders left pending.
type Reconciliation struct {
	// Time between two passes (config billing.reconcileEvery).
	Every time.Duration
	// An order is first queried this long after its creation.
	QueryAfter time.Duration
	// A pending order with no conclusion this long after its creation expires
	// (config billing.expireAfter).
	ExpireAfter time.Duration
	// Queries back off 1, 2, 4 ... minutes up to this.
	MaxBackoff time.Duration
	// Orders looked at per pass.
	Batch int
}

// DefaultReconciliation is what New sets where the configuration says nothing.
var DefaultReconciliation = Reconciliation{Every: 30 * time.Second, QueryAfter: time.Minute, ExpireAfter: 24 * time.Hour, MaxBackoff: time.Hour, Batch: 50}

// ClientQueries bounds the provider queries QueryOrder causes. Past a limit
// QueryOrder answers the recorded state; it is never refused for it.
type ClientQueries struct {
	// The provider is asked about one order at most this often.
	Interval time.Duration
	// Orders of one player asked about within a minute; calls at the same
	// moment may exceed it slightly.
	PerPlayer int
	// QueryOrder waits this long for the provider.
	Timeout time.Duration
}

// DefaultClientQueries is what New sets.
var DefaultClientQueries = ClientQueries{Interval: 10 * time.Second, PerPlayer: 10, Timeout: 2 * time.Second}

type Service struct {
	v1.UnimplementedBillingServer
	cfg      *config.Config
	db       *store.DB
	clock    kernel.Clock
	provider Provider
	game     v1.GameClient
	// These may be changed before the service starts.
	Reconciliation Reconciliation
	ClientQueries  ClientQueries
	Log            *slog.Logger
}

// New creates the billing role. A nil provider makes every call Unavailable.
func New(c *config.Config, db *store.DB, clock kernel.Clock, game v1.GameClient, factories map[string]ProviderFactory) (*Service, error) {
	s := &Service{cfg: c, db: db, clock: clock, game: game, Reconciliation: DefaultReconciliation, ClientQueries: DefaultClientQueries,
		Log: slog.New(slog.DiscardHandler)}
	if d := c.Billing.ReconcileEvery.D(); d > 0 {
		s.Reconciliation.Every = d
	}
	if d := c.Billing.ExpireAfter.D(); d > 0 {
		s.Reconciliation.ExpireAfter = d
	}
	if p := c.Billing.Provider; p != nil {
		f := factories[p.Type]
		if f == nil {
			return nil, errors.New("no implementation for billing provider " + p.Type)
		}
		prov, err := f(c, *p)
		if err != nil {
			return nil, err
		}
		s.provider = prov
	}
	return s, nil
}

func (s *Service) ready() error {
	if s.provider == nil {
		return kernel.Unavailable("no payment provider configured")
	}
	return nil
}

func intentHash(p *v1.PlayerRef, intent, sku, provider string) string {
	h := sha256.Sum256([]byte(p.GameId + "\x00" + p.RealmId + "\x00" + p.PlayerId + "\x00" + intent + "\x00" + sku + "\x00" + provider))
	return hex.EncodeToString(h[:])
}

func (s *Service) CreateOrder(ctx context.Context, q *v1.CreateOrderRequest) (*v1.Order, error) {
	if err := s.ready(); err != nil {
		return nil, err
	}
	c := q.GetContext()
	if c == nil || c.Player == nil || c.AccountId == "" || !kernel.ValidID(q.IntentId) || !kernel.ValidKey(q.Sku, 160) {
		return nil, kernel.Invalid("player, intent and SKU required")
	}
	hash := intentHash(c.Player, q.IntentId, q.Sku, s.provider.Type())
	if o, err := s.byIntent(ctx, hash, c.AccountId); err != nil || o != nil {
		return s.withPayload(ctx, o, err)
	}
	quote, err := s.game.QuotePurchase(ctx, &v1.QuotePurchaseRequest{Player: c.Player, Sku: q.Sku})
	if err != nil {
		return nil, err
	}
	if quote.Sku != q.Sku || quote.AmountMinor <= 0 || !kernel.ValidKey(quote.Currency, 16) || quote.CatalogVersion == "" {
		return nil, kernel.Internal("invalid quote from game")
	}
	order := &v1.Order{OrderId: kernel.NewID(), Player: c.Player, Sku: q.Sku, Provider: s.provider.Type(), Currency: quote.Currency,
		AmountMinor: quote.AmountMinor, CatalogVersion: quote.CatalogVersion, Status: Pending}
	err = s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		_, err := tx.ExecContext(ctx, tx.InsertIgnore()+` INTO grea_orders(order_id, game_id, realm_id, player_id, account_id, intent_hash, sku, provider, currency, amount_minor, catalog_version, status, created_ms, updated_ms)
 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)`, order.OrderId, c.Player.GameId, c.Player.RealmId, c.Player.PlayerId, c.AccountId, hash, q.Sku,
			order.Provider, order.Currency, order.AmountMinor, order.CatalogVersion, Pending, tx.NowMs(), tx.NowMs())
		return err
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	// A concurrent request with the same intent may have won the insert.
	stored, err := s.byIntent(ctx, hash, c.AccountId)
	if err != nil || stored == nil {
		return nil, kernel.Unavailable("order not stored")
	}
	if s.provider.AutoPay() && stored.Status == Pending {
		digest := sha256.Sum256([]byte("auto-pay\x00" + stored.OrderId))
		if _, err := s.apply(ctx, Payment{OrderID: stored.OrderId, TransactionID: "auto-" + stored.OrderId, Outcome: OutcomePaid,
			AmountMinor: stored.AmountMinor, Currency: stored.Currency, ReceiptSHA256: hex.EncodeToString(digest[:])}); err != nil {
			return nil, err
		}
		return s.load(ctx, stored.OrderId, c.AccountId)
	}
	return s.withPayload(ctx, stored, nil)
}

// withPayload adds the provider's client payload to an order still to be paid,
// so that a retried CreateOrder (its first reply lost) can pay as well.
func (s *Service) withPayload(ctx context.Context, o *v1.Order, err error) (*v1.Order, error) {
	if err != nil || o == nil || o.Status != Pending {
		return o, err
	}
	o.ClientPayload, err = s.provider.Prepare(ctx, o)
	if err != nil {
		return nil, kernel.Public(err)
	}
	return o, nil
}

func (s *Service) QueryOrder(ctx context.Context, q *v1.QueryOrderRequest) (*v1.Order, error) {
	if err := s.ready(); err != nil {
		return nil, err
	}
	c := q.GetContext()
	if c == nil || c.AccountId == "" || !kernel.ValidID(q.OrderId) {
		return nil, kernel.Invalid("order id required")
	}
	o, err := s.load(ctx, q.OrderId, c.AccountId)
	if err != nil || o.Status != Pending {
		return o, err
	}
	// The client may hurry the provider query, not decide it. Whatever goes
	// wrong here, the recorded state is the answer and reconciliation goes on.
	querier, ok := s.provider.(Querier)
	if !ok {
		return o, nil
	}
	if allowed, err := s.claimQuery(ctx, o); err != nil || !allowed {
		return o, nil
	}
	asking, cancel := context.WithTimeout(ctx, s.ClientQueries.Timeout)
	defer cancel()
	out, err := s.ask(asking, querier, o)
	if err != nil {
		s.Log.Warn("billing: provider query failed", "order", o.OrderId, "error", err)
		return o, nil
	}
	// A refused statement is left to reconciliation to report: clients ask often.
	if out.refundDue {
		s.report(o.OrderId, out)
	}
	return s.load(ctx, q.OrderId, c.AccountId)
}

// claimQuery reserves one provider query on behalf of a client. The order keeps
// the time, so the limits hold across processes.
func (s *Service) claimQuery(ctx context.Context, o *v1.Order) (bool, error) {
	allowed := false
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		allowed = false
		var recent int
		if err := tx.QueryRowContext(ctx, `SELECT COUNT(*) FROM grea_orders WHERE game_id=? AND realm_id=? AND player_id=? AND asked_ms>?`,
			o.Player.GameId, o.Player.RealmId, o.Player.PlayerId, tx.NowMs()-time.Minute.Milliseconds()).Scan(&recent); err != nil {
			return err
		}
		if recent >= s.ClientQueries.PerPlayer {
			return nil
		}
		res, err := tx.ExecContext(ctx, `UPDATE grea_orders SET asked_ms=? WHERE order_id=? AND status=? AND asked_ms<=?`,
			tx.NowMs(), o.OrderId, Pending, tx.NowMs()-s.ClientQueries.Interval.Milliseconds())
		if err != nil {
			return err
		}
		n, err := res.RowsAffected()
		allowed = n > 0
		return err
	})
	return allowed, err
}

const (
	defaultListed = 50
	maxListed     = 100
)

// ListOrders answers the player's orders that are not settled yet, newest
// first: what a client asks about after a restart instead of trusting its own
// record.
func (s *Service) ListOrders(ctx context.Context, q *v1.ListOrdersRequest) (*v1.ListOrdersReply, error) {
	if err := s.ready(); err != nil {
		return nil, err
	}
	c := q.GetContext()
	if c == nil || c.Player == nil || c.AccountId == "" {
		return nil, kernel.Invalid("player required")
	}
	limit := int(min(q.Limit, maxListed))
	if limit == 0 {
		limit = defaultListed
	}
	rows, err := s.db.QueryContext(ctx, `SELECT order_id, sku, provider, currency, amount_minor, catalog_version, status FROM grea_orders
 WHERE game_id=? AND realm_id=? AND player_id=? AND account_id=? AND status IN (?,?) ORDER BY created_ms DESC, order_id LIMIT ?`,
		c.Player.GameId, c.Player.RealmId, c.Player.PlayerId, c.AccountId, Pending, Paid, limit)
	if err != nil {
		return nil, kernel.Unavailable("order storage unavailable")
	}
	defer rows.Close()
	reply := &v1.ListOrdersReply{}
	for rows.Next() {
		o := &v1.Order{Player: c.Player}
		if err := rows.Scan(&o.OrderId, &o.Sku, &o.Provider, &o.Currency, &o.AmountMinor, &o.CatalogVersion, &o.Status); err != nil {
			return nil, kernel.Unavailable("order storage unavailable")
		}
		reply.Orders = append(reply.Orders, o)
	}
	if rows.Err() != nil {
		return nil, kernel.Unavailable("order storage unavailable")
	}
	return reply, nil
}

// What became of one verified statement.
const (
	// The order moved (or the statement repeats the one recorded).
	resultApplied = "applied"
	// The same callback came again; its recorded answer is replayed.
	resultRepeated = "repeated"
	// The statement contradicts the order; nothing moved. The provider is told
	// so, unless it is about money that arrived and is due for a refund.
	resultAnomaly = "anomaly"
)

// RefundDue is the state of a recorded refund until it is handled.
const RefundDue = "due"

// Why a payment is due for a refund.
const (
	RefundPaidTwice   = "order paid twice"
	RefundOtherAmount = "paid amount differs from the order"
)

type settlement struct {
	result    string
	reason    string
	refundDue bool
	// known: the refund was recorded (and reported) before.
	known bool
}

func (r settlement) accepted() bool { return r.result != resultAnomaly || r.refundDue }

// report logs what an operator has to look at, a refund only once.
func (s *Service) report(order string, r settlement) {
	if r.result == resultAnomaly && !r.known {
		s.Log.Warn("billing: payment statement contradicts the order", "order", order, "reason", r.reason, "refundDue", r.refundDue)
	}
}

func (s *Service) HandleProviderCallback(ctx context.Context, q *v1.ProviderCallbackRequest) (*v1.ProviderCallbackReply, error) {
	if err := s.ready(); err != nil {
		return nil, err
	}
	if q.Provider != s.provider.Type() || len(q.Body) == 0 || len(q.Body) > 64<<10 {
		return nil, kernel.Invalid("callback for an unknown provider")
	}
	payment, err := s.provider.Verify(ctx, q)
	if err != nil {
		return nil, kernel.Denied("provider callback verification failed")
	}
	key := callbackKey(s.provider, q, payment)
	var outcome settlement
	err = s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		// Claim the key first: a concurrent copy of this callback waits on it
		// and then finds the recorded answer.
		res, err := tx.ExecContext(ctx, tx.InsertIgnore()+` INTO grea_payment_callbacks(provider, callback_key, order_id, transaction_id, outcome, result, reason, accepted, attempts, first_ms, last_ms)
 VALUES(?,?,?,?,?,?,?,0,1,?,?)`, s.provider.Type(), key, clip(payment.OrderID, 32), clip(payment.TransactionID, 160), clip(payment.Outcome, 16),
			"pending", "", tx.NowMs(), tx.NowMs())
		if err != nil {
			return err
		}
		if n, err := res.RowsAffected(); err != nil {
			return err
		} else if n == 0 {
			var accepted int
			if err := tx.QueryRowContext(ctx, `SELECT accepted FROM grea_payment_callbacks WHERE provider=? AND callback_key=?`+tx.ForUpdate(),
				s.provider.Type(), key).Scan(&accepted); err != nil {
				return err
			}
			outcome = settlement{result: resultRepeated}
			if accepted == 0 {
				outcome.result, outcome.reason = resultAnomaly, repeatedAnomaly
			}
			_, err := tx.ExecContext(ctx, `UPDATE grea_payment_callbacks SET attempts=attempts+1, last_ms=? WHERE provider=? AND callback_key=?`,
				tx.NowMs(), s.provider.Type(), key)
			return err
		}
		outcome, err = s.settle(ctx, tx, payment)
		if err != nil {
			return err
		}
		accepted := 0
		if outcome.accepted() {
			accepted = 1
		}
		_, err = tx.ExecContext(ctx, `UPDATE grea_payment_callbacks SET result=?, reason=?, accepted=? WHERE provider=? AND callback_key=?`,
			outcome.result, clip(outcome.reason, 80), accepted, s.provider.Type(), key)
		return err
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	if outcome.reason != repeatedAnomaly {
		s.report(payment.OrderID, outcome)
	}
	return s.provider.Acknowledge(outcome.accepted()), nil
}

const repeatedAnomaly = "repeated anomaly"

func callbackKey(p Provider, q *v1.ProviderCallbackRequest, payment Payment) string {
	if k, ok := p.(CallbackKeyer); ok {
		if key := k.CallbackKey(q, payment); key != "" && kernel.ValidKey(key, 160) {
			return key
		}
	}
	digest := sha256.Sum256(q.Body)
	return hex.EncodeToString(digest[:])
}

func clip(s string, n int) string {
	if len(s) > n {
		return s[:n]
	}
	return s
}

// apply settles a verified statement in its own transaction.
func (s *Service) apply(ctx context.Context, p Payment) (settlement, error) {
	var out settlement
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		var err error
		out, err = s.settle(ctx, tx, p)
		return err
	})
	return out, kernel.Public(err)
}

// settle moves the order as a verified statement says and enqueues the grant
// of a payment, both in tx. Statements that contradict the order are
// anomalies: nothing moves and no error is returned, so the caller can record
// them.
func (s *Service) settle(ctx context.Context, tx *store.Tx, p Payment) (settlement, error) {
	if !kernel.ValidID(p.OrderID) || !kernel.ValidKey(p.TransactionID, 160) {
		return settlement{result: resultAnomaly, reason: "statement incomplete"}, nil
	}
	if p.Outcome != OutcomePaid && p.Outcome != OutcomeFailed && p.Outcome != OutcomeCancelled {
		return settlement{result: resultAnomaly, reason: "unknown outcome"}, nil
	}
	var o v1.Order
	o.Player = &v1.PlayerRef{}
	var txn sql.NullString
	var created int64
	err := tx.QueryRowContext(ctx, `SELECT game_id, realm_id, player_id, sku, provider, currency, amount_minor, catalog_version, status, transaction_id, created_ms FROM grea_orders WHERE order_id=?`+tx.ForUpdate(), p.OrderID).
		Scan(&o.Player.GameId, &o.Player.RealmId, &o.Player.PlayerId, &o.Sku, &o.Provider, &o.Currency, &o.AmountMinor, &o.CatalogVersion, &o.Status, &txn, &created)
	if errors.Is(err, sql.ErrNoRows) {
		return settlement{result: resultAnomaly, reason: "unknown order"}, nil
	}
	if err != nil {
		return settlement{}, err
	}
	same := txn.Valid && txn.String == p.TransactionID
	late := 0
	if same && (o.Status == Paid || o.Status == Granted) {
		return settlement{result: resultApplied, reason: "repeats the settlement"}, nil
	}
	if p.Outcome == OutcomePaid {
		if out, err := s.unusable(ctx, tx, &o, p); err != nil || out.result != "" {
			return out, err
		}
	}
	switch o.Status {
	case Paid, Granted:
		return settlement{result: resultAnomaly, reason: "order already paid"}, nil
	case Rejected, Cancelled, Expired:
		if p.Outcome != OutcomePaid {
			// A further refusal changes nothing.
			return settlement{result: resultApplied, reason: "already " + o.Status}, nil
		}
		late = 1
	case Pending:
	default:
		return settlement{}, kernel.Internal("order in an unknown state")
	}
	status := Rejected
	if p.Outcome == OutcomeCancelled {
		status = Cancelled
	}
	if p.Outcome == OutcomePaid {
		status = Paid
		grant, err := anypb.New(&v1.GrantPurchaseRequest{Player: o.Player, GrantId: command.DerivedID("grant", p.OrderID), OrderId: p.OrderID,
			Sku: o.Sku, Quantity: 1, CatalogVersion: o.CatalogVersion, Provider: o.Provider, Currency: o.Currency, AmountMinor: o.AmountMinor,
			TransactionId: p.TransactionID, ReceiptSha256: p.ReceiptSHA256,
			OrderedAt: timestamppb.New(time.UnixMilli(created)), PaidAt: timestamppb.New(tx.Now)})
		if err != nil {
			return settlement{}, err
		}
		if err := tx.Enqueue(ctx, store.Event{ID: "grant-" + p.OrderID, Destination: kernel.Game, Topic: "billing.grant", Payload: grant}); err != nil {
			return settlement{}, err
		}
	}
	var receipt any
	if p.ReceiptSHA256 != "" {
		receipt = p.ReceiptSHA256
	}
	paidMs := int64(0)
	if status == Paid {
		paidMs = tx.NowMs()
	}
	_, err = tx.ExecContext(ctx, `UPDATE grea_orders SET status=?, transaction_id=?, receipt_sha256=?, paid_ms=?, late=?, updated_ms=? WHERE order_id=?`,
		status, p.TransactionID, receipt, paidMs, late, tx.NowMs(), p.OrderID)
	if err != nil {
		return settlement{}, err
	}
	return settlement{result: resultApplied}, nil
}

// unusable answers a paid statement that cannot pay the order: one without an
// amount, a transaction that belongs to another order, and money that arrived
// and is due for a refund. An empty result means the statement pays the order.
func (s *Service) unusable(ctx context.Context, tx *store.Tx, o *v1.Order, p Payment) (settlement, error) {
	if p.AmountMinor <= 0 || !kernel.ValidKey(p.Currency, 16) {
		return settlement{result: resultAnomaly, reason: "payment without a valid amount"}, nil
	}
	var other string
	err := tx.QueryRowContext(ctx, `SELECT order_id FROM grea_orders WHERE provider=? AND transaction_id=? AND order_id<>?`, o.Provider, p.TransactionID, p.OrderID).Scan(&other)
	if err == nil {
		return settlement{result: resultAnomaly, reason: "transaction belongs to another order"}, nil
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return settlement{}, err
	}
	// One transaction either pays an order or is refunded, never both, whatever
	// a later statement about it says.
	var reason string
	err = tx.QueryRowContext(ctx, `SELECT order_id, reason FROM grea_payment_refunds WHERE provider=? AND transaction_id=?`, o.Provider, p.TransactionID).Scan(&other, &reason)
	if err == nil {
		if other != p.OrderID {
			return settlement{result: resultAnomaly, reason: "transaction belongs to another order"}, nil
		}
		return settlement{result: resultAnomaly, reason: reason, refundDue: true, known: true}, nil
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return settlement{}, err
	}
	switch {
	case o.Status == Paid || o.Status == Granted:
		reason = RefundPaidTwice
	case p.AmountMinor != o.AmountMinor || p.Currency != o.Currency:
		reason = RefundOtherAmount
	default:
		return settlement{}, nil
	}
	var receipt any
	if p.ReceiptSHA256 != "" {
		receipt = p.ReceiptSHA256
	}
	_, err = tx.ExecContext(ctx, `INSERT INTO grea_payment_refunds(provider, transaction_id, order_id, amount_minor, currency, receipt_sha256, reason, status, created_ms)
 VALUES(?,?,?,?,?,?,?,?,?)`, o.Provider, p.TransactionID, p.OrderID, p.AmountMinor, p.Currency, receipt, reason, RefundDue, tx.NowMs())
	if err != nil {
		return settlement{}, err
	}
	return settlement{result: resultAnomaly, reason: reason, refundDue: true}, nil
}

// ask queries the provider about a pending order and settles what it says. The
// result is empty while the provider has no conclusion.
func (s *Service) ask(ctx context.Context, q Querier, o *v1.Order) (settlement, error) {
	p, found, err := q.Query(ctx, o)
	if err != nil || !found {
		return settlement{}, err
	}
	if p.OrderID != o.OrderId {
		return settlement{}, errors.New("provider answered for another order")
	}
	return s.apply(ctx, p)
}

// Reconcile asks the provider about orders left pending (a callback lost or
// not sent) and expires those with no conclusion within ExpireAfter. A
// provider without Querier only has orders expired. It runs periodically.
func (s *Service) Reconcile(ctx context.Context) error {
	if s.provider == nil {
		return nil
	}
	r := s.Reconciliation
	now := s.clock.Now()
	type due struct {
		order    *v1.Order
		created  int64
		attempts int
	}
	var batch []due
	rows, err := s.db.QueryContext(ctx, `SELECT order_id, game_id, realm_id, player_id, sku, provider, currency, amount_minor, catalog_version, status, created_ms, query_attempts
 FROM grea_orders WHERE status=? AND next_query_ms<=? AND created_ms<=? ORDER BY next_query_ms, created_ms LIMIT ?`,
		Pending, now.UnixMilli(), now.Add(-r.QueryAfter).UnixMilli(), max(r.Batch, 1))
	if err != nil {
		return err
	}
	for rows.Next() {
		d := due{order: &v1.Order{Player: &v1.PlayerRef{}}}
		o := d.order
		if err := rows.Scan(&o.OrderId, &o.Player.GameId, &o.Player.RealmId, &o.Player.PlayerId, &o.Sku, &o.Provider, &o.Currency, &o.AmountMinor,
			&o.CatalogVersion, &o.Status, &d.created, &d.attempts); err != nil {
			rows.Close()
			return err
		}
		batch = append(batch, d)
	}
	rows.Close()
	if err := rows.Err(); err != nil {
		return err
	}
	querier, _ := s.provider.(Querier)
	var failures []error
	for _, d := range batch {
		if querier != nil {
			out, err := s.ask(ctx, querier, d.order)
			if err != nil {
				failures = append(failures, err)
				if err := s.backoff(ctx, d.order.OrderId, d.attempts); err != nil {
					failures = append(failures, err)
				}
				continue
			}
			s.report(d.order.OrderId, out)
			if out.result == resultApplied {
				continue
			}
			// Money due for a refund leaves the order pending: it goes on
			// waiting for a correct payment and expires without one.
		}
		if now.UnixMilli()-d.created >= r.ExpireAfter.Milliseconds() {
			_, err := s.db.ExecContext(ctx, `UPDATE grea_orders SET status=?, updated_ms=? WHERE order_id=? AND status=?`, Expired, now.UnixMilli(), d.order.OrderId, Pending)
			if err != nil {
				failures = append(failures, err)
			}
			continue
		}
		if err := s.backoff(ctx, d.order.OrderId, d.attempts); err != nil {
			failures = append(failures, err)
		}
	}
	return errors.Join(failures...)
}

func (s *Service) backoff(ctx context.Context, order string, attempts int) error {
	wait := time.Minute << min(attempts, 16)
	if limit := s.Reconciliation.MaxBackoff; limit > 0 && wait > limit {
		wait = limit
	}
	now := s.clock.Now().UnixMilli()
	_, err := s.db.ExecContext(ctx, `UPDATE grea_orders SET query_attempts=query_attempts+1, next_query_ms=?, updated_ms=? WHERE order_id=? AND status=?`,
		now+wait.Milliseconds(), now, order, Pending)
	return err
}

// Deliver is the outbox deliverer of billing grants.
func (s *Service) Deliver(ctx context.Context, e store.Event) error {
	var g v1.GrantPurchaseRequest
	if err := e.Payload.UnmarshalTo(&g); err != nil {
		return err
	}
	if _, err := s.game.GrantPurchase(ctx, &g); err != nil {
		return err
	}
	_, err := s.db.ExecContext(ctx, `UPDATE grea_orders SET status=?, updated_ms=? WHERE order_id=? AND status=?`, Granted, s.clock.Now().UnixMilli(), g.OrderId, Paid)
	return err
}

func (s *Service) byIntent(ctx context.Context, hash, account string) (*v1.Order, error) {
	var id string
	err := s.db.QueryRowContext(ctx, `SELECT order_id FROM grea_orders WHERE intent_hash=?`, hash).Scan(&id)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, kernel.Unavailable("order storage unavailable")
	}
	return s.load(ctx, id, account)
}

func (s *Service) load(ctx context.Context, id, account string) (*v1.Order, error) {
	o := &v1.Order{OrderId: id, Player: &v1.PlayerRef{}}
	var owner string
	err := s.db.QueryRowContext(ctx, `SELECT game_id, realm_id, player_id, account_id, sku, provider, currency, amount_minor, catalog_version, status FROM grea_orders WHERE order_id=?`, id).
		Scan(&o.Player.GameId, &o.Player.RealmId, &o.Player.PlayerId, &owner, &o.Sku, &o.Provider, &o.Currency, &o.AmountMinor, &o.CatalogVersion, &o.Status)
	if errors.Is(err, sql.ErrNoRows) || err == nil && owner != account {
		return nil, kernel.NotFound("order not found")
	}
	if err != nil {
		return nil, kernel.Unavailable("order storage unavailable")
	}
	return o, nil
}

// ---------- sandbox provider (development only) ----------

// Sandbox signs callbacks with HMAC-SHA256 over
// "<timestamp>\n<method>\n<target>\n<body>" using the key file, headers
// X-Grea-Sandbox-Timestamp and X-Grea-Sandbox-Signature. With option
// {"autoPay": true} orders are paid on creation (local test builds).
type Sandbox struct {
	key     []byte
	autoPay bool
	clock   kernel.Clock
}

func newSandbox(c *config.Config, p config.BillingProvider) (Provider, error) {
	raw, err := os.ReadFile(c.File(p.KeyFile))
	if err != nil {
		return nil, err
	}
	key := bytes.TrimSpace(raw)
	if len(key) < 32 {
		return nil, errors.New("sandbox key must hold at least 32 characters")
	}
	var opts struct {
		AutoPay bool `json:"autoPay"`
	}
	if len(p.Options) > 0 {
		d := json.NewDecoder(bytes.NewReader(p.Options))
		d.DisallowUnknownFields()
		if err := d.Decode(&opts); err != nil {
			return nil, errors.New("invalid sandbox options")
		}
	}
	return &Sandbox{key: key, autoPay: opts.AutoPay, clock: kernel.SystemClock}, nil
}

// NewSandbox builds the sandbox provider directly (tests and tools).
func NewSandbox(key []byte, autoPay bool, clock kernel.Clock) *Sandbox {
	return &Sandbox{key: key, autoPay: autoPay, clock: clock}
}

func (p *Sandbox) Type() string  { return "sandbox" }
func (p *Sandbox) AutoPay() bool { return p.autoPay }

func (p *Sandbox) Prepare(_ context.Context, o *v1.Order) (*anypb.Any, error) {
	st, err := structpb.NewStruct(map[string]any{"orderId": o.OrderId, "sandbox": true})
	if err != nil {
		return nil, err
	}
	return anypb.New(st)
}

// Sign returns the headers for a callback body.
func (p *Sandbox) Sign(method, target string, body []byte, at time.Time) map[string]string {
	ts := strconv.FormatInt(at.Unix(), 10)
	return map[string]string{"X-Grea-Sandbox-Timestamp": ts, "X-Grea-Sandbox-Signature": p.mac(ts, method, target, body)}
}

func (p *Sandbox) mac(ts, method, target string, body []byte) string {
	m := hmac.New(sha256.New, p.key)
	io.WriteString(m, ts+"\n"+method+"\n"+target+"\n")
	m.Write(body)
	return hex.EncodeToString(m.Sum(nil))
}

func (p *Sandbox) Verify(_ context.Context, q *v1.ProviderCallbackRequest) (Payment, error) {
	var ts, sig string
	for _, h := range q.Headers {
		if len(h.Values) != 1 {
			continue
		}
		switch strings.ToLower(h.Name) {
		case "x-grea-sandbox-timestamp":
			ts = h.Values[0]
		case "x-grea-sandbox-signature":
			sig = h.Values[0]
		}
	}
	at, err := strconv.ParseInt(ts, 10, 64)
	if err != nil || abs(p.clock.Now().Unix()-at) > 300 {
		return Payment{}, errors.New("stale or missing timestamp")
	}
	want, _ := hex.DecodeString(p.mac(ts, q.Method, q.Target, q.Body))
	got, err := hex.DecodeString(sig)
	if err != nil || !hmac.Equal(want, got) {
		return Payment{}, errors.New("bad signature")
	}
	var body struct {
		OrderID       string `json:"orderId"`
		TransactionID string `json:"transactionId"`
		Outcome       string `json:"outcome"`
		AmountMinor   int64  `json:"amountMinor,string"`
		Currency      string `json:"currency"`
	}
	d := json.NewDecoder(bytes.NewReader(q.Body))
	d.DisallowUnknownFields()
	if err := d.Decode(&body); err != nil || (body.Outcome != "paid" && body.Outcome != "failed" && body.Outcome != "cancelled") {
		return Payment{}, errors.New("invalid sandbox statement")
	}
	digest := sha256.Sum256(q.Body)
	return Payment{OrderID: body.OrderID, TransactionID: body.TransactionID, Outcome: body.Outcome, AmountMinor: body.AmountMinor,
		Currency: body.Currency, ReceiptSHA256: hex.EncodeToString(digest[:])}, nil
}

func (p *Sandbox) Acknowledge(accepted bool) *v1.ProviderCallbackReply {
	if accepted {
		return &v1.ProviderCallbackReply{HttpStatus: 200, ContentType: "application/json", Body: []byte(`{"accepted":true}`)}
	}
	return &v1.ProviderCallbackReply{HttpStatus: 409, ContentType: "application/json", Body: []byte(`{"accepted":false}`)}
}

func abs(v int64) int64 {
	if v < 0 {
		return -v
	}
	return v
}
