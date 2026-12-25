// Package game holds the rules of __GAME__. Replace the example commands
// with your own: define payload, result and view messages in your proto
// package (api/<game>/v1), keep Apply free of I/O, and let the framework own
// transactions, receipts and revisions.
package game

import (
	"context"
	"encoding/json"
	"errors"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/services/chat"
	"github.com/konanw/GREA/tools/server-go/framework/services/game"
	"github.com/konanw/GREA/tools/server-go/framework/stack"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// State is one player's aggregate.
type State struct {
	Total  int64    `json:"total"`
	Grants []string `json:"grants,omitempty"`
}

// Module is the example rule set:
//
//	add   (Int64Value, creates the player, revision-checked) total += value;
//	      a negative result is the durable rejection NEGATIVE
//	grant (GrantPurchaseRequest, revision-free) purchase delivery: +100 and a push
type Module struct {
	Game    string
	Version string
}

// Factory builds the game from the configuration. The module section is
// where your rule files are named; the example has none.
func Factory(c *config.Config) (stack.Game[*State], error) {
	m := Module{Game: c.Game, Version: "example-v1"}
	return stack.Game[*State]{Module: m, Purchases: m, ChatAuthorizer: chat.RealmChannel{}}, nil
}

func (m Module) GameID() string        { return m.Game }
func (m Module) ConfigVersion() string { return m.Version }

func (m Module) Kind(kind string) (command.KindSpec, bool) {
	switch kind {
	case "add":
		return command.KindSpec{Creates: true}, true
	case "grant":
		return command.KindSpec{RevisionFree: true}, true
	}
	return command.KindSpec{}, false
}

func (m Module) NewPayload(kind string) proto.Message {
	if kind == "grant" {
		return &v1.GrantPurchaseRequest{}
	}
	return &wrapperspb.Int64Value{}
}

func (m Module) New(*command.Context) (*State, error) { return &State{}, nil }

func (m Module) Decode(schema int, raw []byte) (*State, error) {
	if schema != 1 {
		return nil, errors.New("unknown state schema")
	}
	var s State
	return &s, json.Unmarshal(raw, &s)
}

func (m Module) Encode(s *State) (int, []byte, error) {
	raw, err := json.Marshal(s)
	return 1, raw, err
}

func (m Module) Apply(ctx *command.Context, s *State, in command.Input) (*State, command.Decision, error) {
	next := *s
	switch in.Kind {
	case "add":
		v := in.Payload.(*wrapperspb.Int64Value).Value
		if next.Total+v < 0 {
			return s, command.Decision{Code: "NEGATIVE", Message: "total would be negative"}, nil
		}
		next.Total += v
		d := command.Decision{Commit: true, Result: wrapperspb.Int64(next.Total)}
		if v != 0 {
			d.Ledger = []command.LedgerEntry{{Kind: "currency", ID: "total", Delta: v}}
		}
		return &next, d, nil
	case "grant":
		g := in.Payload.(*v1.GrantPurchaseRequest)
		next.Grants = append(append([]string(nil), s.Grants...), g.GrantId)
		next.Total += 100
		push, err := game.PushEvent(ctx.Player, "granted", wrapperspb.String(g.GrantId))
		if err != nil {
			return s, command.Decision{}, err
		}
		return &next, command.Decision{Commit: true, Result: wrapperspb.String(g.GrantId),
			Ledger: []command.LedgerEntry{{Kind: "currency", ID: "total", Delta: 100}}, Events: []store.Event{push}}, nil
	}
	return s, command.Decision{}, errors.New("unknown kind")
}

// Balances counts what the ledger books, so that `<binary> admin audit` can compare it with the states.
func (m Module) Balances(s *State) map[command.Asset]int64 {
	return map[command.Asset]int64{{Kind: "currency", ID: "total"}: s.Total}
}

func (m Module) View(_ *command.Context, s *State, _ string, _ *anypb.Any) (proto.Message, error) {
	return wrapperspb.Int64(s.Total), nil
}

// Quote prices every SKU from server configuration (example: 600 minor units).
func (m Module) Quote(_ context.Context, _ *v1.PlayerRef, sku string) (*v1.QuotePurchaseReply, error) {
	return &v1.QuotePurchaseReply{Sku: sku, Currency: "CNY", AmountMinor: 600, CatalogVersion: m.Version}, nil
}

// GrantKind is the purchase delivery command.
func (m Module) GrantKind() string { return "grant" }
