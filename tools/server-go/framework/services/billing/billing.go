// Package billing owns orders. Flow: CreateOrder prices the SKU through the
// game, stores a pending order and asks the provider for the client payload;
// the provider's signed callback (or the development sandbox) marks the
// order paid and enqueues a grant in the same transaction; the dispatcher
// delivers the grant to the game until it is acknowledged. A player is never
// credited by anything the client says.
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
	"google.golang.org/grpc/codes"
	"io"
	"os"
	"strconv"
	"strings"
	"time"

	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/structpb"
	"google.golang.org/protobuf/types/known/timestamppb"

	v1 "grea.dev/server/api/serverv1"
	"grea.dev/server/command"
	"grea.dev/server/config"
	"grea.dev/server/kernel"
	"grea.dev/server/store"
)

const (
	Pending  = "pending"
	Paid     = "paid"
	Granted  = "granted"
	Rejected = "rejected"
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
	}}
}

type Service struct {
	v1.UnimplementedBillingServer
	cfg      *config.Config
	db       *store.DB
	clock    kernel.Clock
	provider Provider
	game     v1.GameClient
}

// New creates the billing role. A nil provider makes every call Unavailable.
func New(c *config.Config, db *store.DB, clock kernel.Clock, game v1.GameClient, factories map[string]ProviderFactory) (*Service, error) {
	s := &Service{cfg: c, db: db, clock: clock, game: game}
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
		return o, err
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
		if err := s.apply(ctx, Payment{OrderID: stored.OrderId, TransactionID: "auto-" + stored.OrderId, Outcome: "paid",
			AmountMinor: stored.AmountMinor, Currency: stored.Currency, ReceiptSHA256: hex.EncodeToString(digest[:])}); err != nil {
			return nil, err
		}
		return s.load(ctx, stored.OrderId, c.AccountId)
	}
	stored.ClientPayload, err = s.provider.Prepare(ctx, stored)
	if err != nil {
		return nil, kernel.Public(err)
	}
	return stored, nil
}

func (s *Service) QueryOrder(ctx context.Context, q *v1.QueryOrderRequest) (*v1.Order, error) {
	if err := s.ready(); err != nil {
		return nil, err
	}
	c := q.GetContext()
	if c == nil || c.AccountId == "" || !kernel.ValidID(q.OrderId) {
		return nil, kernel.Invalid("order id required")
	}
	return s.load(ctx, q.OrderId, c.AccountId)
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
	if err := s.apply(ctx, payment); err != nil {
		if kernel.Code(err) == codes.FailedPrecondition {
			return s.provider.Acknowledge(false), nil
		}
		return nil, err
	}
	return s.provider.Acknowledge(true), nil
}

// apply records a verified payment and enqueues the grant atomically.
func (s *Service) apply(ctx context.Context, p Payment) error {
	if !kernel.ValidID(p.OrderID) || !kernel.ValidKey(p.TransactionID, 160) {
		return kernel.Invalid("payment statement incomplete")
	}
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		var o v1.Order
		o.Player = &v1.PlayerRef{}
		var account string
		var txn sql.NullString
		var created int64
		err := tx.QueryRowContext(ctx, `SELECT game_id, realm_id, player_id, account_id, sku, provider, currency, amount_minor, catalog_version, status, transaction_id, created_ms FROM grea_orders WHERE order_id=?`+tx.ForUpdate(), p.OrderID).
			Scan(&o.Player.GameId, &o.Player.RealmId, &o.Player.PlayerId, &account, &o.Sku, &o.Provider, &o.Currency, &o.AmountMinor, &o.CatalogVersion, &o.Status, &txn, &created)
		if errors.Is(err, sql.ErrNoRows) {
			return kernel.Precondition("unknown order")
		}
		if err != nil {
			return err
		}
		if o.Status != Pending {
			// Duplicate callback: accepted only if it repeats the recorded statement.
			if txn.Valid && txn.String == p.TransactionID {
				return nil
			}
			return kernel.Precondition("order already settled")
		}
		status := Rejected
		if p.Outcome == "paid" {
			if p.AmountMinor != o.AmountMinor || p.Currency != o.Currency {
				return kernel.Precondition("paid amount differs from the order")
			}
			status = Paid
			grant, err := anypb.New(&v1.GrantPurchaseRequest{Player: o.Player, GrantId: command.DerivedID("grant", p.OrderID), OrderId: p.OrderID,
				Sku: o.Sku, Quantity: 1, CatalogVersion: o.CatalogVersion, Provider: o.Provider, Currency: o.Currency, AmountMinor: o.AmountMinor,
				TransactionId: p.TransactionID, ReceiptSha256: p.ReceiptSHA256,
				OrderedAt: timestamppb.New(time.UnixMilli(created)), PaidAt: timestamppb.New(tx.Now)})
			if err != nil {
				return err
			}
			if err := tx.Enqueue(ctx, store.Event{ID: "grant-" + p.OrderID, Destination: kernel.Game, Topic: "billing.grant", Payload: grant}); err != nil {
				return err
			}
		}
		var receipt any
		if p.ReceiptSHA256 != "" {
			receipt = p.ReceiptSHA256
		}
		_, err = tx.ExecContext(ctx, `UPDATE grea_orders SET status=?, transaction_id=?, receipt_sha256=?, paid_ms=?, updated_ms=? WHERE order_id=?`,
			status, p.TransactionID, receipt, tx.NowMs(), tx.NowMs(), p.OrderID)
		return err
	})
	return kernel.Public(err)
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
