package game

import (
	"fmt"
	"strconv"

	"google.golang.org/protobuf/proto"

	ferryv1 "example.com/firefly-ferry/api/ferryv1"
	"github.com/konanw/GREA/tools/server-go/framework/admin"
	"github.com/konanw/GREA/tools/server-go/framework/command"
)

// What the ledger and the administrator commands (server admin help) need to
// know of the game. The server counts the products a player got, and the
// pearls and passed levels of the last save. Pearls are earned and spent on the device,
// so their entries say how many changed between two saves, not for what.

const (
	product  = "product"
	mostOnce = 5 // products of one kind in a grant, more only with --over
)

var (
	pearls = command.Asset{Kind: "currency", ID: "pearls"}
	// levels is how many levels a player has passed, for `admin progress` and grea server calibrate.
	levels = command.Asset{Kind: "progress", ID: "levels"}
)

// Balances makes Module a command.Balancer.
func (m *Module) Balances(s *State) map[command.Asset]int64 {
	out := map[command.Asset]int64{pearls: s.Summary.Pearls, levels: int64(s.Summary.Levels)}
	for _, p := range s.Purchases {
		out[command.Asset{Kind: product, ID: p.Product}]++
	}
	return out
}

// Grantable makes Module an admin.Granter: whatever the shop sells can be given.
func (m *Module) Grantable(a command.Asset) (string, int64, bool) {
	p, ok := m.products[a.ID]
	if a.Kind != product || !ok {
		return "", 0, false
	}
	if p.Once {
		return "", 1, true
	}
	return "", mostOnce, true
}

// GrantCommand delivers products like orders, so the client needs nothing new.
func (m *Module) GrantCommand(request string, items []admin.Item) (string, proto.Message, error) {
	out := &ferryv1.Purchases{}
	for _, i := range items {
		for n := range i.Count {
			out.Purchases = append(out.Purchases, &ferryv1.Purchase{Order: fmt.Sprintf("gift:%s:%s:%d", request, i.ID, n+1), Product: i.ID})
		}
	}
	return Gift, out, nil
}

// Describe makes Module an admin.Describer.
func (m *Module) Describe(s *State) []admin.Fact {
	return []admin.Fact{{Name: "云存档", Value: fmt.Sprintf("第 %d 份", s.Number)}, {Name: "通过的关卡", Value: strconv.Itoa(int(s.Summary.Levels))},
		{Name: "星星", Value: strconv.Itoa(int(s.Summary.Stars))}, {Name: "长夜", Value: fmt.Sprintf("%d 波", s.Summary.Endless)}}
}
