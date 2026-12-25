// Package game is the game's side of the server: cloud saves, what was bought
// and the ranking of the endless crossing. The game itself runs on the device;
// saves and results are what the client says, checked for shape and range only.
package game

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"slices"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	ferryv1 "example.com/firefly-ferry/api/ferryv1"
	"example.com/firefly-ferry/internal/ops"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
	"github.com/konanw/GREA/tools/server-go/framework/services/gateway"
	"github.com/konanw/GREA/tools/server-go/framework/stack"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

const (
	// Upload stores a save; Grant is the delivery of a paid order, Gift that of products an administrator gives.
	Upload = "save.upload"
	Grant  = "purchase.grant"
	Gift   = "gift.grant"

	// Conflict rejects a save that does not continue the one in the cloud,
	// Invalid one that cannot be a save of this game.
	Conflict = "SAVE_CONFLICT"
	Invalid  = "SAVE_INVALID"

	maxSave  = 32 << 10
	maxWaves = 999
	maxRank  = 50
)

// State is one player's aggregate.
type State struct {
	Number    uint64     `json:"number"`
	Save      string     `json:"save,omitempty"`
	Summary   Summary    `json:"summary"`
	Purchases []Purchase `json:"purchases,omitempty"`
}

// Summary is what is stored of ferryv1.Summary.
type Summary struct {
	Levels  int32 `json:"levels"`
	Stars   int32 `json:"stars"`
	Pearls  int64 `json:"pearls"`
	Endless int32 `json:"endless"`
	Saved   int64 `json:"saved"`
}

// Purchase is a delivered order. The client compares the list with the orders
// its save has received, so nothing that was paid for depends on the save.
type Purchase struct {
	Order   string `json:"order"`
	Product string `json:"product"`
}

// Product is one entry of the game's own table store.json.
type Product struct {
	ID    string `json:"id"`
	Price int64  `json:"price"`
	Once  bool   `json:"once"`
}

// Module is the rule set of the game.
type Module struct {
	game     string
	version  string
	currency string
	products map[string]Product
	commands stack.Commands
}

// Factory reads the product table named in the module section of the
// configuration.
func Factory(c *config.Config) (stack.Game[*State], error) {
	var none stack.Game[*State]
	var files struct {
		Store string `json:"store"`
	}
	if err := json.Unmarshal(c.Module, &files); err != nil {
		return none, fmt.Errorf("module section: %w", err)
	}
	raw, err := os.ReadFile(c.File(files.Store))
	if err != nil {
		return none, err
	}
	var table struct {
		Currency string    `json:"currency"`
		Products []Product `json:"products"`
	}
	if err := json.Unmarshal(raw, &table); err != nil {
		return none, fmt.Errorf("%s: %w", files.Store, err)
	}
	if table.Currency == "" || len(table.Products) == 0 {
		return none, errors.New(files.Store + " names no currency or no products")
	}
	digest := sha256.Sum256(raw)
	m := &Module{game: c.Game, version: hex.EncodeToString(digest[:8]), currency: table.Currency, products: map[string]Product{}}
	for _, p := range table.Products {
		m.products[p.ID] = p
	}
	g := stack.Game[*State]{Module: m, Purchases: m, Migrations: []store.Set{ranking()}, Adapters: []gateway.Adapter{ops.Adapter{Game: c.Game, Realm: c.Realm}}}
	// Quote has to know what a player already owns.
	g.AddExtension(kernel.Game, "quotes", stack.Extension{Register: func(_ context.Context, _ *host.Env, _ *rpc.Server, r *stack.Resources) error {
		m.commands = r.Commands
		return nil
	}})
	return g, nil
}

func (m *Module) GameID() string        { return m.game }
func (m *Module) ConfigVersion() string { return m.version }

func (m *Module) Kind(kind string) (command.KindSpec, bool) {
	switch kind {
	case Upload:
		// The number of the save is checked by Apply: a delivered order
		// also changes the aggregate, but it is no reason to refuse a save.
		return command.KindSpec{RevisionFree: true, Creates: true}, true
	case Grant, Gift:
		return command.KindSpec{RevisionFree: true}, true
	}
	return command.KindSpec{}, false
}

func (m *Module) NewPayload(kind string) proto.Message {
	switch kind {
	case Grant:
		return &v1.GrantPurchaseRequest{}
	case Gift:
		return &ferryv1.Purchases{}
	}
	return &ferryv1.Upload{}
}

func (m *Module) New(*command.Context) (*State, error) { return &State{}, nil }

func (m *Module) Decode(schema int, raw []byte) (*State, error) {
	if schema != 1 {
		return nil, errors.New("unknown state schema")
	}
	var s State
	return &s, json.Unmarshal(raw, &s)
}

func (m *Module) Encode(s *State) (int, []byte, error) {
	raw, err := json.Marshal(s)
	return 1, raw, err
}

func (m *Module) Apply(ctx *command.Context, s *State, in command.Input) (*State, command.Decision, error) {
	switch in.Kind {
	case Upload:
		return m.upload(ctx, s, in.Payload.(*ferryv1.Upload))
	case Grant:
		g := in.Payload.(*v1.GrantPurchaseRequest)
		return deliver(ctx, s, &ferryv1.Purchase{Order: g.OrderId, Product: g.Sku})
	case Gift:
		return deliver(ctx, s, in.Payload.(*ferryv1.Purchases).Purchases...)
	}
	return s, command.Decision{}, errors.New("unknown kind")
}

// deliver adds what an order or an administrator gives; the client then puts it into the save.
func deliver(ctx *command.Context, s *State, given ...*ferryv1.Purchase) (*State, command.Decision, error) {
	if !ctx.System {
		return s, command.Decision{Code: "NOT_ALLOWED", Message: "only a paid order delivers"}, nil
	}
	next, d := *s, command.Decision{Commit: true}
	next.Purchases = slices.Clone(s.Purchases)
	for _, g := range given {
		if slices.ContainsFunc(next.Purchases, func(p Purchase) bool { return p.Order == g.Order }) {
			continue
		}
		next.Purchases = append(next.Purchases, Purchase{Order: g.Order, Product: g.Product})
		d.Ledger = append(d.Ledger, command.LedgerEntry{Kind: product, ID: g.Product, Delta: 1, Detail: g.Order})
	}
	if len(d.Ledger) == 0 {
		return s, command.Decision{Code: command.AlreadyApplied}, nil
	}
	return &next, d, nil
}

func (m *Module) upload(ctx *command.Context, s *State, up *ferryv1.Upload) (*State, command.Decision, error) {
	sum := up.GetSummary()
	if sum == nil || len(up.Save) > maxSave || !json.Valid([]byte(up.Save)) ||
		sum.Levels < 0 || sum.Stars < 0 || sum.Stars > 3*sum.Levels || sum.Pearls < 0 || sum.Endless < 0 || sum.Endless > maxWaves {
		return s, command.Decision{Code: Invalid, Message: "this is no save of the game"}, nil
	}
	if up.Base != s.Number {
		return s, command.Decision{Code: Conflict, Message: "the cloud has another save"}, nil
	}
	next := *s
	next.Number++
	next.Save = up.Save
	next.Summary = Summary{Levels: sum.Levels, Stars: sum.Stars, Pearls: sum.Pearls, Endless: sum.Endless, Saved: sum.Saved}
	if err := rank(ctx, sum.Endless); err != nil {
		return s, command.Decision{}, err
	}
	d := command.Decision{Commit: true, Result: &ferryv1.Uploaded{Number: next.Number}}
	for _, c := range []struct {
		command.Asset
		change int64
	}{{pearls, sum.Pearls - s.Summary.Pearls}, {levels, int64(sum.Levels - s.Summary.Levels)}} {
		if c.change != 0 {
			d.Ledger = append(d.Ledger, command.LedgerEntry{Kind: c.Kind, ID: c.ID, Delta: c.change})
		}
	}
	return &next, d, nil
}

// ViewsInTransaction lists the views that read the ranking table.
func (m *Module) ViewsInTransaction(view string) bool { return view == "ranking" }

func (m *Module) View(ctx *command.Context, s *State, view string, query *anypb.Any) (proto.Message, error) {
	switch view {
	case "save", "summary", "":
		out := &ferryv1.CloudSave{Number: s.Number}
		if s.Number > 0 {
			out.Summary = &ferryv1.Summary{Levels: s.Summary.Levels, Stars: s.Summary.Stars, Pearls: s.Summary.Pearls, Endless: s.Summary.Endless, Saved: s.Summary.Saved}
		}
		if view == "save" {
			out.Save = s.Save
		}
		return out, nil
	case "purchases":
		out := &ferryv1.Purchases{}
		for _, p := range s.Purchases {
			out.Purchases = append(out.Purchases, &ferryv1.Purchase{Order: p.Order, Product: p.Product})
		}
		return out, nil
	case "ranking":
		q := &ferryv1.RankRequest{}
		if query != nil {
			if err := query.UnmarshalTo(q); err != nil {
				return nil, kernel.Invalid("RankRequest expected")
			}
		}
		if q.Most <= 0 || q.Most > maxRank {
			q.Most = maxRank
		}
		return places(ctx, int(q.Most))
	}
	return nil, kernel.Invalid("unknown view")
}

// Quote prices a product. One that can be bought once is refused while the
// player owns it; an order that was made before and is paid late is delivered
// all the same, and the game then gives something else.
func (m *Module) Quote(ctx context.Context, player *v1.PlayerRef, sku string) (*v1.QuotePurchaseReply, error) {
	p, ok := m.products[sku]
	if !ok {
		return nil, kernel.Invalid("unknown product")
	}
	if p.Once {
		if m.commands == nil {
			return nil, kernel.Unavailable("the game role is starting")
		}
		reply, err := m.commands.Read(ctx, command.Call{Player: player, System: true, RouteEpoch: m.commands.Epoch()}, "purchases", nil)
		if err != nil {
			return nil, err
		}
		owned := &ferryv1.Purchases{}
		if reply.View != nil {
			if err := reply.View.UnmarshalTo(owned); err != nil {
				return nil, kernel.Internal("purchases cannot be read")
			}
		}
		if slices.ContainsFunc(owned.Purchases, func(o *ferryv1.Purchase) bool { return o.Product == sku }) {
			return nil, kernel.Precondition("the player has this product")
		}
	}
	return &v1.QuotePurchaseReply{Sku: sku, Currency: m.currency, AmountMinor: p.Price, CatalogVersion: m.version}, nil
}

// GrantKind is the delivery command.
func (m *Module) GrantKind() string { return Grant }

// name is how the ranking calls a player.
func name(player string) string {
	digest := sha256.Sum256([]byte("name:" + player))
	return fmt.Sprintf("%04d", binary.BigEndian.Uint32(digest[:4])%10000)
}
