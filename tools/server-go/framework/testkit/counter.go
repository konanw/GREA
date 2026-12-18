package testkit

import (
	"context"
	"encoding/json"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/services/game"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// CounterState is the state of the conformance module.
type CounterState struct {
	Total  int64    `json:"total"`
	Grants []string `json:"grants,omitempty"`
}

// Counter is a minimal module exercising every pipeline path:
//
//	add   (Int64Value, creates, revision-checked): total += value; a result
//	      below zero is a durable REJECTED("NEGATIVE")
//	grant (GrantPurchaseRequest, revision-free): appends the grant id and
//	      pushes a "granted" event to the player; also the purchase grant kind
//	fail  (Int64Value): changes state then returns an Unavailable error
type Counter struct {
	Game    string
	Version string
}

func (c Counter) GameID() string        { return c.Game }
func (c Counter) ConfigVersion() string { return c.Version }

func (c Counter) Kind(kind string) (command.KindSpec, bool) {
	switch kind {
	case "add":
		return command.KindSpec{Creates: true}, true
	case "grant":
		return command.KindSpec{RevisionFree: true}, true
	case "fail":
		return command.KindSpec{}, true
	}
	return command.KindSpec{}, false
}

func (c Counter) NewPayload(kind string) proto.Message {
	if kind == "grant" {
		return &v1.GrantPurchaseRequest{}
	}
	return &wrapperspb.Int64Value{}
}

func (c Counter) New(*command.Context) (*CounterState, error) { return &CounterState{}, nil }

func (c Counter) Decode(schema int, raw []byte) (*CounterState, error) {
	var s CounterState
	if schema != 1 {
		return nil, kernel.Internal("unknown schema")
	}
	return &s, json.Unmarshal(raw, &s)
}

func (c Counter) Encode(s *CounterState) (int, []byte, error) {
	raw, err := json.Marshal(s)
	return 1, raw, err
}

func (c Counter) Apply(ctx *command.Context, s *CounterState, in command.Input) (*CounterState, command.Decision, error) {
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
			d.Ledger = []command.LedgerEntry{{Kind: "counter", ID: "total", Delta: v}}
		}
		return &next, d, nil
	case "grant":
		id := in.Payload.(*v1.GrantPurchaseRequest).GrantId
		next.Grants = append(append([]string(nil), s.Grants...), id)
		next.Total += 100
		event, err := game.PushEvent(ctx.Player, "granted", wrapperspb.String(id))
		if err != nil {
			return s, command.Decision{}, err
		}
		return &next, command.Decision{Commit: true, Result: wrapperspb.String(id), Events: []store.Event{event}}, nil
	case "fail":
		next.Total += 1000
		return &next, command.Decision{}, kernel.Unavailable("module dependency unavailable")
	}
	return s, command.Decision{}, kernel.Invalid("unknown kind")
}

func (c Counter) View(_ *command.Context, s *CounterState, _ string, _ *anypb.Any) (proto.Message, error) {
	return wrapperspb.Int64(s.Total), nil
}

// Quote prices every SKU at 600 minor units of "CNY" (billing tests).
func (c Counter) Quote(_ context.Context, _ *v1.PlayerRef, sku string) (*v1.QuotePurchaseReply, error) {
	return &v1.QuotePurchaseReply{Sku: sku, Currency: "CNY", AmountMinor: 600, CatalogVersion: c.Version}, nil
}

// GrantKind makes Counter a game.Purchases.
func (c Counter) GrantKind() string { return "grant" }
