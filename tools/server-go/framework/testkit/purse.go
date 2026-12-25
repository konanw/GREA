package testkit

import (
	"encoding/json"
	"strings"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/structpb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	"github.com/konanw/GREA/tools/server-go/framework/admin"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// PurseState is the state of Purse.
type PurseState struct {
	Holds map[string]int64 `json:"holds"`
}

// PurseLimit is how many coins fit into a purse; a grant beyond is refused.
const PurseLimit = 1000

// Purse is a module that counts its assets, for the ledger and the
// administrator commands. A new player starts with 10 coins.
//
//	earn (Int64Value, creates): coins change, with a ledger entry
//	leak (Int64Value): coins change and the module forgets the entry
//	gift (Struct "kind/id": count, system only): FULL above PurseLimit
type Purse struct{ Game string }

var coins = command.Asset{Kind: "currency", ID: "coins"}

func (p Purse) GameID() string        { return p.Game }
func (p Purse) ConfigVersion() string { return "v1" }

func (p Purse) Kind(kind string) (command.KindSpec, bool) {
	return command.KindSpec{RevisionFree: true, Creates: kind == "earn"}, kind == "earn" || kind == "leak" || kind == "gift"
}

func (p Purse) NewPayload(kind string) proto.Message {
	if kind == "gift" {
		return &structpb.Struct{}
	}
	return &wrapperspb.Int64Value{}
}

func (p Purse) New(*command.Context) (*PurseState, error) {
	return &PurseState{Holds: map[string]int64{coins.String(): 10}}, nil
}

func (p Purse) Decode(_ int, raw []byte) (*PurseState, error) {
	s := &PurseState{}
	return s, json.Unmarshal(raw, s)
}

func (p Purse) Encode(s *PurseState) (int, []byte, error) {
	raw, err := json.Marshal(s)
	return 1, raw, err
}

// Apply changes the state in place, as modules with a large state do.
func (p Purse) Apply(ctx *command.Context, s *PurseState, in command.Input) (*PurseState, command.Decision, error) {
	d := command.Decision{Commit: true}
	if in.Kind == "gift" {
		if !ctx.System {
			return s, command.Decision{Code: "NOT_ALLOWED"}, nil
		}
		gifts := in.Payload.(*structpb.Struct).Fields
		if s.Holds[coins.String()]+int64(gifts[coins.String()].GetNumberValue()) > PurseLimit {
			return s, command.Decision{Code: "FULL", Message: "the purse is full"}, nil
		}
		for name, n := range gifts {
			kind, id, _ := strings.Cut(name, "/")
			s.Holds[name] += int64(n.GetNumberValue())
			d.Ledger = append(d.Ledger, command.LedgerEntry{Kind: kind, ID: id, Delta: int64(n.GetNumberValue())})
		}
		return s, d, nil
	}
	v := in.Payload.(*wrapperspb.Int64Value).Value
	s.Holds[coins.String()] += v
	if in.Kind == "earn" && v != 0 {
		d.Ledger = []command.LedgerEntry{{Kind: coins.Kind, ID: coins.ID, Delta: v, Detail: "第 1 关"}}
	}
	return s, d, nil
}

func (p Purse) View(_ *command.Context, s *PurseState, _ string, _ *anypb.Any) (proto.Message, error) {
	return wrapperspb.Int64(s.Holds[coins.String()]), nil
}

// Balances makes Purse a command.Balancer.
func (p Purse) Balances(s *PurseState) map[command.Asset]int64 {
	out := map[command.Asset]int64{}
	for name, n := range s.Holds {
		kind, id, _ := strings.Cut(name, "/")
		out[command.Asset{Kind: kind, ID: id}] = n
	}
	return out
}

// Grantable and GrantCommand make Purse an admin.Granter.
func (p Purse) Grantable(a command.Asset) (string, int64, bool) {
	switch a.String() {
	case "currency/coins":
		return "金币", 500, true
	case "item/lamp":
		return "灯", 5, true
	}
	return "", 0, false
}

func (p Purse) GrantCommand(_ string, items []admin.Item) (string, proto.Message, error) {
	out := &structpb.Struct{Fields: map[string]*structpb.Value{}}
	for _, i := range items {
		out.Fields[i.Asset.String()] = structpb.NewNumberValue(float64(i.Count))
	}
	return "gift", out, nil
}

// Describe makes Purse an admin.Describer.
func (p Purse) Describe(s *PurseState) []admin.Fact {
	if len(s.Holds) == 0 {
		return nil
	}
	return []admin.Fact{{Name: "钱包", Value: map[bool]string{true: "满了", false: "没有满"}[s.Holds[coins.String()] >= PurseLimit]}}
}

var _ admin.Granter = Purse{}
var _ command.Balancer[*PurseState] = Purse{}

// errPurse is what a test returns from command.Call.OnResult.
var errPurse = kernel.Unavailable("the log cannot be written")
