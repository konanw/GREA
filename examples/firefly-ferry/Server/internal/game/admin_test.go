package game

import (
	"bytes"
	"context"
	"io"
	"strings"
	"testing"

	"google.golang.org/protobuf/types/known/anypb"

	ferryv1 "example.com/firefly-ferry/api/ferryv1"
	"github.com/konanw/GREA/tools/server-go/framework/admin"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// admin runs `server admin <args>` beside the running server.
func (s *server) admin(args ...string) (string, error) {
	var out bytes.Buffer
	err := admin.Run(context.Background(), args, func(string, string) (admin.Game[*State], error) {
		return admin.Game[*State]{Config: s.config, Module: s.game.Module, Sets: s.game.OwnerSets()}, nil
	}, &out, io.Discard)
	return out.String(), err
}

func TestAGiftArrivesOnceAndTheLedgerAgrees(t *testing.T) {
	s := start(t)
	p := s.signIn("a")
	p.upload(0, 40, 0)
	p.upload(1, 25, 0)
	give := []string{"grant", p.id, "--id", "sorry-1", "--items", "product/pearls.60:2,product/pack.starter:1", "--note", "停服补偿", "--yes"}
	for range 3 {
		if out, err := s.admin(give...); err != nil {
			t.Fatal(out, err)
		}
	}
	if got := p.purchases(3); got[0].Product != "pack.starter" || got[1].Product != "pearls.60" || got[2].Product != "pearls.60" {
		t.Fatalf("given three times, arrived: %v", got)
	}
	for _, args := range [][]string{
		{"grant", p.id, "--id", "sorry-2", "--items", "product/ads.remove:2", "--note", "x", "--yes"}, // can be had once
		{"grant", p.id, "--id", "sorry-2", "--items", "currency/pearls:5", "--note", "x", "--yes"},    // only the save has pearls
	} {
		if out, err := s.admin(args...); err == nil {
			t.Fatalf("%v: %s", args, out)
		}
	}
	// A player cannot call the command that gives.
	if r := p.execute(Gift, &ferryv1.Purchases{Purchases: []*ferryv1.Purchase{{Order: "mine", Product: "pearls.700"}}}); r.Code != "NOT_ALLOWED" {
		t.Fatalf("%v", r)
	}
	if out, err := s.admin("find", p.id); err != nil || !strings.Contains(out, "product/pearls.60：2") || !strings.Contains(out, "currency/pearls：25") || !strings.Contains(out, "通过的关卡：6") {
		t.Fatal(out, err)
	}
	if out, err := s.admin("ledger", p.id); err != nil || strings.Count(out, "gift:sorry-1:") != 3 || !strings.Contains(out, "-15  剩 25  save.upload") {
		t.Fatal(out, err)
	}
	if out, err := s.admin("audit"); err != nil {
		t.Fatal(out, err)
	}
}

// forgetful is the module with a mistake: what changes is not written down.
type forgetful struct{ *Module }

func (f forgetful) Apply(ctx *command.Context, s *State, in command.Input) (*State, command.Decision, error) {
	next, d, err := f.Module.Apply(ctx, s, in)
	d.Ledger = nil
	return next, d, err
}

func TestAForgottenLedgerEntryIsFound(t *testing.T) {
	s := start(t)
	p := s.signIn("a")
	p.upload(0, 40, 0)
	db, err := store.Open(context.Background(), s.config, kernel.GameData)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	payload, _ := anypb.New(&ferryv1.Purchases{Purchases: []*ferryv1.Purchase{{Order: "gift:x", Product: "pearls.700"}}})
	pipeline := &command.Pipeline[*State]{DB: db, Clock: kernel.SystemClock, Module: forgetful{s.game.Module.(*Module)}}
	r, err := pipeline.Execute(context.Background(), command.Call{Player: &v1.PlayerRef{GameId: s.config.Game, RealmId: s.config.Realm, PlayerId: p.id}, System: true},
		&v1.Command{OperationId: kernel.NewID(), Kind: Gift, ConfigVersion: p.config, Payload: payload})
	if err != nil || r.Code != command.Applied {
		t.Fatal(r, err)
	}
	out, err := s.admin("audit")
	if err == nil || !strings.Contains(out, "product/pearls.700  差 +1：命令 gift.grant 改了它，没有记流水") {
		t.Fatal(out, err)
	}
}
