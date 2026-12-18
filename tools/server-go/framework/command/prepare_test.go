package command_test

import (
	"context"
	"errors"
	"testing"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

// preparing adds a Prepare step to the counter: the prepared value is added
// to every "add".
type preparing struct {
	testkit.Counter
	calls *int
	fail  bool
}

func (p preparing) Prepares(kind string) bool { return kind == "add" }

func (p preparing) Prepare(_ context.Context, _ *v1.PlayerRef, _ string, in command.Input) (any, error) {
	*p.calls++
	if p.fail {
		return nil, kernel.Unavailable("world unavailable")
	}
	return int64(100), nil
}

func (p preparing) Apply(ctx *command.Context, s *testkit.CounterState, in command.Input) (*testkit.CounterState, command.Decision, error) {
	bonus, ok := ctx.Prepared.(int64)
	if !ok {
		return s, command.Decision{}, errors.New("prepared value missing")
	}
	next := *s
	next.Total += in.Payload.(*wrapperspb.Int64Value).Value + bonus
	return &next, command.Decision{Commit: true}, nil
}

func TestPrepareRunsOutsideTheTransactionAndNotOnReplay(t *testing.T) {
	db := testkit.SQLite(t, kernel.GameData)
	if _, err := store.Apply(context.Background(), db, 0, command.Migrations(), store.OutboxMigrations("o")); err != nil {
		t.Fatal(err)
	}
	calls := 0
	p := &command.Pipeline[*testkit.CounterState]{DB: db, Clock: testkit.NewClock(time.Now()),
		Module: preparing{Counter: testkit.Counter{Game: "sample", Version: "v1"}, calls: &calls}, Retention: command.Retention{RetainFor: time.Hour, KeepLatest: 8}}
	ref := &v1.PlayerRef{GameId: "sample", RealmId: "r", PlayerId: kernel.NewID()}
	payload, _ := anypb.New(wrapperspb.Int64(1))
	cmd := &v1.Command{OperationId: kernel.NewID(), Kind: "add", ExpectedRevision: proto.Uint64(0), ConfigVersion: "v1", Payload: payload}
	call := command.Call{Player: ref, AccountID: "a", RouteEpoch: 1}
	r, err := p.Execute(context.Background(), call, cmd)
	if err != nil || r.Code != command.Applied || calls != 1 {
		t.Fatalf("first: %v %v calls=%d", r, err, calls)
	}
	var v wrapperspb.Int64Value
	if r.View.UnmarshalTo(&v); v.Value != 101 {
		t.Fatalf("prepared value not applied: %d", v.Value)
	}
	again, err := p.Execute(context.Background(), call, cmd)
	if err != nil || !again.Replayed || calls != 1 || again.View == nil {
		t.Fatalf("replay must not prepare again: %v %v calls=%d", again, err, calls)
	}
	failing := &command.Pipeline[*testkit.CounterState]{DB: db, Clock: p.Clock,
		Module: preparing{Counter: testkit.Counter{Game: "sample", Version: "v1"}, calls: &calls, fail: true}}
	cmd2 := &v1.Command{OperationId: kernel.NewID(), Kind: "add", ExpectedRevision: proto.Uint64(1), ConfigVersion: "v1", Payload: payload}
	if _, err := failing.Execute(context.Background(), call, cmd2); kernel.Code(err).String() != "Unavailable" {
		t.Fatalf("prepare failure must surface as not done: %v", err)
	}
}

type replying struct{ testkit.Counter }

func (r replying) Apply(ctx *command.Context, s *testkit.CounterState, in command.Input) (*testkit.CounterState, command.Decision, error) {
	next, d, err := r.Counter.Apply(ctx, s, in)
	d.Reply = wrapperspb.String("computed for this call")
	return next, d, err
}

func TestReplyIsReturnedOnceAndNeverStored(t *testing.T) {
	db := testkit.SQLite(t, kernel.GameData)
	if _, err := store.Apply(context.Background(), db, 0, command.Migrations(), store.OutboxMigrations("o")); err != nil {
		t.Fatal(err)
	}
	p := &command.Pipeline[*testkit.CounterState]{DB: db, Clock: testkit.NewClock(time.Now()),
		Module: replying{testkit.Counter{Game: "sample", Version: "v1"}}, Retention: command.Retention{RetainFor: time.Hour, KeepLatest: 8}}
	payload, _ := anypb.New(wrapperspb.Int64(3))
	cmd := &v1.Command{OperationId: kernel.NewID(), Kind: "add", ExpectedRevision: proto.Uint64(0), ConfigVersion: "v1", Payload: payload}
	call := command.Call{Player: &v1.PlayerRef{GameId: "sample", RealmId: "r", PlayerId: kernel.NewID()}, AccountID: "a", RouteEpoch: 1}
	first, err := p.Execute(context.Background(), call, cmd)
	var s wrapperspb.StringValue
	if err != nil || first.View.UnmarshalTo(&s) != nil || s.Value != "computed for this call" {
		t.Fatalf("first reply: %v %v", first, err)
	}
	again, err := p.Execute(context.Background(), call, cmd)
	var v wrapperspb.Int64Value
	if err != nil || !again.Replayed || again.View.UnmarshalTo(&v) != nil || v.Value != 3 {
		t.Fatalf("replay returns the default view: %v %v", again, err)
	}
}

type txViewing struct{ testkit.Counter }

func (txViewing) ViewsInTransaction(view string) bool { return view == "withTx" }

func (txViewing) View(ctx *command.Context, s *testkit.CounterState, view string, _ *anypb.Any) (proto.Message, error) {
	if view == "withTx" && ctx.Tx == nil {
		return nil, errors.New("transaction view without Tx")
	}
	if view == "" && ctx.Tx != nil {
		return nil, errors.New("default view must run outside the transaction")
	}
	return wrapperspb.Int64(s.Total), nil
}

func TestTransactionViewsGetTheReadTransaction(t *testing.T) {
	db := testkit.SQLite(t, kernel.GameData)
	if _, err := store.Apply(context.Background(), db, 0, command.Migrations(), store.OutboxMigrations("o")); err != nil {
		t.Fatal(err)
	}
	p := &command.Pipeline[*testkit.CounterState]{DB: db, Clock: testkit.NewClock(time.Now()), Module: txViewing{testkit.Counter{Game: "sample", Version: "v1"}}}
	payload, _ := anypb.New(wrapperspb.Int64(4))
	call := command.Call{Player: &v1.PlayerRef{GameId: "sample", RealmId: "r", PlayerId: kernel.NewID()}, AccountID: "a", RouteEpoch: 1}
	if _, err := p.Execute(context.Background(), call, &v1.Command{OperationId: kernel.NewID(), Kind: "add", ExpectedRevision: proto.Uint64(0), ConfigVersion: "v1", Payload: payload}); err != nil {
		t.Fatal(err)
	}
	for _, view := range []string{"withTx", ""} {
		r, err := p.Read(context.Background(), call, view, nil)
		var v wrapperspb.Int64Value
		if err != nil || r.View.UnmarshalTo(&v) != nil || v.Value != 4 || r.Revision != 1 {
			t.Fatalf("view %q: %v %v", view, r, err)
		}
	}
	if _, err := p.Read(context.Background(), command.Call{Player: call.Player, AccountID: "other"}, "withTx", nil); kernel.Code(err).String() != "PermissionDenied" {
		t.Fatalf("transaction view checks ownership: %v", err)
	}
}
