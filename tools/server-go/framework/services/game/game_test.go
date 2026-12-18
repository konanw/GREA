package game_test

import (
	"context"
	"errors"
	"slices"
	"testing"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/timestamppb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/services/game"
	"github.com/konanw/GREA/tools/server-go/framework/store"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

// inboxCounter answers ALREADY_APPLIED for a grant it has already delivered,
// as a module with its own delivery inbox does after the receipt was pruned.
type inboxCounter struct{ testkit.Counter }

func (m inboxCounter) Apply(ctx *command.Context, s *testkit.CounterState, in command.Input) (*testkit.CounterState, command.Decision, error) {
	if g, ok := in.Payload.(*v1.GrantPurchaseRequest); ok && slices.Contains(s.Grants, g.GrantId) {
		return s, command.Decision{Code: command.AlreadyApplied}, nil
	}
	return m.Counter.Apply(ctx, s, in)
}

func TestGrantAcknowledgesAnAlreadyDeliveredGrant(t *testing.T) {
	db := testkit.SQLite(t, kernel.GameData)
	if _, err := store.Apply(context.Background(), db, 0, command.Migrations(), store.OutboxMigrations("o")); err != nil {
		t.Fatal(err)
	}
	m := inboxCounter{testkit.Counter{Game: "sample", Version: "v1"}}
	p := &command.Pipeline[*testkit.CounterState]{DB: db, Clock: testkit.NewClock(time.Now()), Module: m}
	svc := &game.Service[*testkit.CounterState]{Pipeline: p, Purchases: m}
	svc.SetLeaseForTest(&v1.NodeLease{Epoch: 3})
	player := &v1.PlayerRef{GameId: "sample", RealmId: "r", PlayerId: kernel.NewID()}
	payload, _ := anypb.New(wrapperspb.Int64(1))
	if _, err := p.Execute(context.Background(), command.Call{Player: player, AccountID: "a", RouteEpoch: 3},
		&v1.Command{OperationId: kernel.NewID(), Kind: "add", ExpectedRevision: proto.Uint64(0), ConfigVersion: "v1", Payload: payload}); err != nil {
		t.Fatal(err)
	}
	first, err := svc.GrantPurchase(context.Background(), &v1.GrantPurchaseRequest{Player: player, GrantId: "g-1"})
	if err != nil || first.Replayed {
		t.Fatalf("first grant: %v %v", first, err)
	}
	// Simulate a pruned receipt: a second grant id that the module already delivered.
	if _, err := db.Exec(`DELETE FROM grea_receipts`); err != nil {
		t.Fatal(err)
	}
	again, err := svc.GrantPurchase(context.Background(), &v1.GrantPurchaseRequest{Player: player, GrantId: "g-1"})
	if err != nil || !again.Replayed {
		t.Fatalf("grant after receipt pruning must be acknowledged: %v %v", again, err)
	}
	stale := &game.Service[*testkit.CounterState]{Pipeline: p, Purchases: m}
	if _, err := stale.GrantPurchase(context.Background(), &v1.GrantPurchaseRequest{Player: player, GrantId: "g-2"}); kernel.Code(err).String() != "Unavailable" {
		t.Fatalf("a node without a lease must not grant: %v", err)
	}
}

// expiredWorld answers every heartbeat with an expired lease; reacquisition
// is refused (a newer registration exists) or, for an older world, missing.
type expiredWorld struct {
	v1.WorldClient
	missing        bool
	registrations  int
	reacquisitions int
}

func (w *expiredWorld) Heartbeat(context.Context, *v1.HeartbeatRequest, ...grpc.CallOption) (*v1.NodeLease, error) {
	return nil, kernel.Precondition("lease expired; register again")
}

func (w *expiredWorld) RegisterNode(context.Context, *v1.NodeRegistration, ...grpc.CallOption) (*v1.NodeLease, error) {
	w.registrations++
	return &v1.NodeLease{Epoch: 99}, nil
}

func (w *expiredWorld) ReacquireNode(_ context.Context, q *v1.NodeReacquisition, _ ...grpc.CallOption) (*v1.NodeLease, error) {
	w.reacquisitions++
	if w.missing {
		return nil, status.Error(codes.Unimplemented, "unknown method ReacquireNode")
	}
	if q.PreviousLeaseId != "old" || q.Node.GetInstanceId() != "game-1" {
		return nil, kernel.Invalid("reacquisition must carry the lease it held")
	}
	return nil, kernel.Precondition("lease superseded by a newer registration of this instance; the node must stop")
}

func TestSupersededNodeIsFencedAndStaysOut(t *testing.T) {
	w := &expiredWorld{}
	svc := &game.Service[*testkit.CounterState]{World: w, Instance: "game-1", Capacity: 1}
	svc.SetLeaseForTest(&v1.NodeLease{InstanceId: "game-1", LeaseId: "old", Epoch: 4})
	if err := svc.Heartbeat(context.Background()); !errors.Is(err, game.ErrFenced) || kernel.Code(err) != codes.FailedPrecondition {
		t.Fatalf("superseded heartbeat: %v", err)
	}
	if !svc.Fenced() || svc.Epoch() != 0 {
		t.Fatalf("a fenced node keeps serving with epoch %d", svc.Epoch())
	}
	if err := svc.Heartbeat(context.Background()); !errors.Is(err, game.ErrFenced) || w.reacquisitions != 1 || w.registrations != 0 {
		t.Fatalf("a fenced node asked world again: %v after %d/%d calls", err, w.reacquisitions, w.registrations)
	}
}

func TestOlderWorldWithoutReacquisitionFailsSafe(t *testing.T) {
	w := &expiredWorld{missing: true}
	svc := &game.Service[*testkit.CounterState]{World: w, Instance: "game-1", Capacity: 1}
	svc.SetLeaseForTest(&v1.NodeLease{InstanceId: "game-1", LeaseId: "old", Epoch: 4})
	if err := svc.Heartbeat(context.Background()); kernel.Code(err) != codes.Unimplemented {
		t.Fatalf("missing reacquisition: %v", err)
	}
	if w.registrations != 0 || svc.Fenced() {
		t.Fatalf("an older world was asked for a fresh registration (%d) or the node was fenced", w.registrations)
	}
}

func TestExpiredLeaseStopsWritesBeforeTheNextHeartbeat(t *testing.T) {
	db := testkit.SQLite(t, kernel.GameData)
	if _, err := store.Apply(context.Background(), db, 0, command.Migrations(), store.OutboxMigrations("o")); err != nil {
		t.Fatal(err)
	}
	clock := testkit.NewClock(time.Unix(1_800_000_000, 0))
	m := testkit.Counter{Game: "sample", Version: "v1"}
	svc := &game.Service[*testkit.CounterState]{Pipeline: &command.Pipeline[*testkit.CounterState]{DB: db, Clock: clock, Module: m}}
	svc.SetLeaseForTest(&v1.NodeLease{Epoch: 3, ExpiresAt: timestamppb.New(clock.Now().Add(15 * time.Second))})
	if svc.Epoch() != 3 {
		t.Fatalf("a live lease must authorize writes")
	}
	clock.Advance(15*time.Second - game.LeaseMargin)
	if svc.Epoch() != 0 {
		t.Fatalf("a lease within its margin of expiry still authorizes writes")
	}
	if _, err := svc.Execute(context.Background(), &v1.ExecuteRequest{RouteEpoch: 3}); kernel.Code(err) == codes.OK {
		t.Fatalf("an expired lease accepted a command")
	}
}
