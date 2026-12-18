package testkit

import (
	"context"
	"sync"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Opener returns a fresh, empty database of the given owner.
type Opener func(t testing.TB, o kernel.Owner) *store.DB

type harness struct {
	t     *testing.T
	db    *store.DB
	clock *Clock
	p     *command.Pipeline[*CounterState]
	ref   *v1.PlayerRef
}

func newHarness(t *testing.T, open Opener) *harness {
	db := open(t, kernel.GameData)
	ctx := context.Background()
	if _, err := store.Apply(ctx, db, 0, command.Migrations(), store.OutboxMigrations("grea.game.outbox")); err != nil {
		t.Fatal(err)
	}
	clock := NewClock(time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC))
	return &harness{t: t, db: db, clock: clock,
		p: &command.Pipeline[*CounterState]{DB: db, Clock: clock, Module: Counter{Game: "sample", Version: "v1"},
			Retention: command.Retention{RetainFor: time.Hour, KeepLatest: 3, PruneEvery: 1}},
		ref: &v1.PlayerRef{GameId: "sample", RealmId: "r1", PlayerId: kernel.NewID()}}
}

func rev(v uint64) *uint64 { return &v }

func (h *harness) cmd(op, kind string, expected *uint64, payload proto.Message) *v1.Command {
	a, err := anypb.New(payload)
	if err != nil {
		h.t.Fatal(err)
	}
	return &v1.Command{OperationId: op, Kind: kind, ExpectedRevision: expected, ConfigVersion: "v1", Payload: a}
}

func (h *harness) exec(account string, epoch uint64, c *v1.Command) (*v1.CommandResult, error) {
	return h.p.Execute(context.Background(), command.Call{Player: h.ref, AccountID: account, RouteEpoch: epoch}, c)
}

func (h *harness) must(account string, c *v1.Command) *v1.CommandResult {
	h.t.Helper()
	r, err := h.exec(account, 1, c)
	if err != nil {
		h.t.Fatalf("%s: %v", c.Kind, err)
	}
	return r
}

func total(t *testing.T, r *v1.CommandResult) int64 {
	t.Helper()
	var v wrapperspb.Int64Value
	if r.View == nil || r.View.UnmarshalTo(&v) != nil {
		t.Fatalf("no view in %v", r)
	}
	return v.Value
}

func (h *harness) count(table string) int {
	var n int
	if err := h.db.QueryRow("SELECT COUNT(*) FROM " + table).Scan(&n); err != nil {
		h.t.Fatal(err)
	}
	return n
}

// RunCommandSuite verifies the command pipeline semantics on one dialect.
func RunCommandSuite(t *testing.T, open Opener) {
	t.Run("create, replay and operation conflict", func(t *testing.T) {
		h := newHarness(t, open)
		op := kernel.NewID()
		r := h.must("acct", h.cmd(op, "add", rev(0), wrapperspb.Int64(5)))
		if r.Code != command.Applied || r.Outcome != v1.Outcome_OUTCOME_COMMITTED || r.Revision != 1 || total(t, r) != 5 || r.Replayed {
			t.Fatalf("create: %v", r)
		}
		again := h.must("acct", h.cmd(op, "add", rev(0), wrapperspb.Int64(5)))
		if !again.Replayed || again.Code != command.Applied || again.Revision != 1 || total(t, again) != 5 || !proto.Equal(again.Result, r.Result) {
			t.Fatalf("replay: %v", again)
		}
		other := h.must("acct", h.cmd(op, "add", rev(0), wrapperspb.Int64(6)))
		if other.Code != command.OperationConflict || other.Outcome != v1.Outcome_OUTCOME_NOT_COMMITTED {
			t.Fatalf("conflict: %v", other)
		}
		if h.count("grea_ledger") != 1 || h.count("grea_receipts") != 1 {
			t.Fatal("replay must not write again")
		}
	})

	t.Run("revision conflict leaves no receipt", func(t *testing.T) {
		h := newHarness(t, open)
		h.must("acct", h.cmd(kernel.NewID(), "add", rev(0), wrapperspb.Int64(1)))
		op := kernel.NewID()
		r := h.must("acct", h.cmd(op, "add", rev(0), wrapperspb.Int64(1)))
		if r.Code != command.RevisionConflict || r.Revision != 1 || total(t, r) != 1 {
			t.Fatalf("stale: %v", r)
		}
		ok := h.must("acct", h.cmd(op, "add", rev(1), wrapperspb.Int64(1)))
		if ok.Code != command.Applied || ok.Revision != 2 || total(t, ok) != 2 {
			t.Fatalf("retry with current revision: %v", ok)
		}
	})

	t.Run("durable rejection replays", func(t *testing.T) {
		h := newHarness(t, open)
		h.must("acct", h.cmd(kernel.NewID(), "add", rev(0), wrapperspb.Int64(1)))
		op := kernel.NewID()
		r := h.must("acct", h.cmd(op, "add", rev(1), wrapperspb.Int64(-5)))
		if r.Code != "NEGATIVE" || r.Outcome != v1.Outcome_OUTCOME_NOT_COMMITTED || r.Revision != 1 {
			t.Fatalf("reject: %v", r)
		}
		h.must("acct", h.cmd(kernel.NewID(), "add", rev(1), wrapperspb.Int64(10)))
		again := h.must("acct", h.cmd(op, "add", rev(1), wrapperspb.Int64(-5)))
		if !again.Replayed || again.Code != "NEGATIVE" || total(t, again) != 11 {
			t.Fatalf("replayed rejection: %v", again)
		}
	})

	t.Run("module error rolls back", func(t *testing.T) {
		h := newHarness(t, open)
		h.must("acct", h.cmd(kernel.NewID(), "add", rev(0), wrapperspb.Int64(1)))
		_, err := h.exec("acct", 1, h.cmd(kernel.NewID(), "fail", rev(1), wrapperspb.Int64(0)))
		if status.Code(err) != codes.Unavailable {
			t.Fatalf("fail: %v", err)
		}
		r := h.must("acct", h.cmd(kernel.NewID(), "add", rev(1), wrapperspb.Int64(1)))
		if r.Revision != 2 || total(t, r) != 2 || h.count("grea_receipts") != 2 {
			t.Fatalf("after rollback: %v", r)
		}
	})

	t.Run("config mismatch, then replay with stale config", func(t *testing.T) {
		h := newHarness(t, open)
		c := h.cmd(kernel.NewID(), "add", rev(0), wrapperspb.Int64(1))
		c.ConfigVersion = "old"
		r := h.must("acct", c)
		if r.Code != command.ConfigMismatch || h.count("grea_aggregates") != 0 {
			t.Fatalf("mismatch: %v", r)
		}
		c.ConfigVersion = "v1"
		h.must("acct", c)
		c.ConfigVersion = "old"
		if again := h.must("acct", c); !again.Replayed || again.Code != command.Applied {
			t.Fatalf("stale config replay: %v", again)
		}
	})

	t.Run("ownership and route fence", func(t *testing.T) {
		h := newHarness(t, open)
		op := kernel.NewID()
		h.must("acct", h.cmd(op, "add", rev(0), wrapperspb.Int64(1)))
		if _, err := h.exec("intruder", 1, h.cmd(op, "add", rev(0), wrapperspb.Int64(1))); status.Code(err) != codes.PermissionDenied {
			t.Fatalf("other account must not even see the receipt: %v", err)
		}
		if _, err := h.exec("acct", 3, h.cmd(kernel.NewID(), "add", rev(1), wrapperspb.Int64(1))); err != nil {
			t.Fatal(err)
		}
		if _, err := h.exec("acct", 2, h.cmd(kernel.NewID(), "add", rev(2), wrapperspb.Int64(1))); status.Code(err) != codes.FailedPrecondition {
			t.Fatalf("older owner epoch must be fenced: %v", err)
		}
		if _, err := h.p.Read(context.Background(), command.Call{Player: h.ref, AccountID: "intruder"}, "", nil); status.Code(err) != codes.PermissionDenied {
			t.Fatalf("read by another account: %v", err)
		}
	})

	t.Run("revision-free command, events and shape checks", func(t *testing.T) {
		h := newHarness(t, open)
		h.must("acct", h.cmd(kernel.NewID(), "add", rev(0), wrapperspb.Int64(1)))
		if _, err := h.exec("acct", 1, h.cmd(kernel.NewID(), "grant", rev(1), &v1.GrantPurchaseRequest{GrantId: "g"})); status.Code(err) != codes.InvalidArgument {
			t.Fatalf("revision-free kind with a revision: %v", err)
		}
		if _, err := h.exec("acct", 1, h.cmd(kernel.NewID(), "add", rev(1), wrapperspb.String("x"))); status.Code(err) != codes.InvalidArgument {
			t.Fatalf("wrong payload type: %v", err)
		}
		grant := command.DerivedID("grant", "order-1")
		r, err := h.p.Execute(context.Background(), command.Call{Player: h.ref, System: true}, h.cmd(grant, "grant", nil, &v1.GrantPurchaseRequest{GrantId: "order-1"}))
		if err != nil || r.Code != command.Applied || h.count("grea_outbox") != 1 {
			t.Fatalf("grant: %v %v", r, err)
		}
		r, _ = h.p.Execute(context.Background(), command.Call{Player: h.ref, System: true}, h.cmd(grant, "grant", nil, &v1.GrantPurchaseRequest{GrantId: "order-1"}))
		if !r.Replayed || h.count("grea_outbox") != 1 {
			t.Fatalf("grant replay: %v", r)
		}
		missing := &v1.PlayerRef{GameId: "sample", RealmId: "r1", PlayerId: kernel.NewID()}
		r, _ = h.p.Execute(context.Background(), command.Call{Player: missing, System: true}, h.cmd(kernel.NewID(), "grant", nil, &v1.GrantPurchaseRequest{GrantId: "x"}))
		if r.Code != command.PlayerNotFound {
			t.Fatalf("grant to missing player: %v", r)
		}
	})

	t.Run("receipts are pruned by age and count", func(t *testing.T) {
		h := newHarness(t, open)
		for i := uint64(0); i < 10; i++ {
			h.must("acct", h.cmd(kernel.NewID(), "add", rev(i), wrapperspb.Int64(1)))
			h.clock.Advance(10 * time.Minute)
		}
		// Retain 1h at 10 minute steps keeps ~6; KeepLatest 3 is below that.
		if n := h.count("grea_receipts"); n < 3 || n > 7 {
			t.Fatalf("receipts kept: %d", n)
		}
		h.clock.Advance(24 * time.Hour)
		h.must("acct", h.cmd(kernel.NewID(), "add", rev(10), wrapperspb.Int64(1)))
		if n := h.count("grea_receipts"); n != 3 {
			t.Fatalf("after a day only the newest 3 remain, got %d", n)
		}
	})

	t.Run("concurrent revision-free commands serialize", func(t *testing.T) {
		h := newHarness(t, open)
		h.must("acct", h.cmd(kernel.NewID(), "add", rev(0), wrapperspb.Int64(0)))
		var wg sync.WaitGroup
		errs := make(chan error, 16)
		for i := 0; i < 16; i++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				_, err := h.p.Execute(context.Background(), command.Call{Player: h.ref, System: true}, h.cmd(kernel.NewID(), "grant", nil, &v1.GrantPurchaseRequest{GrantId: kernel.NewID()}))
				errs <- err
			}()
		}
		wg.Wait()
		close(errs)
		for err := range errs {
			if err != nil {
				t.Fatal(err)
			}
		}
		read, err := h.p.Read(context.Background(), command.Call{Player: h.ref, AccountID: "acct"}, "", nil)
		if err != nil || read.Revision != 17 {
			t.Fatalf("revision after 16 concurrent grants: %v %v", read, err)
		}
	})
}
