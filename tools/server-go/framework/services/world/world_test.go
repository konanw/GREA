package world_test

import (
	"context"
	"testing"
	"time"

	"google.golang.org/grpc/codes"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/services/world"
	"github.com/konanw/GREA/tools/server-go/framework/store"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

func TestReacquireNeedsTheCurrentExpiredLease(t *testing.T) {
	ctx := context.Background()
	db := testkit.SQLite(t, kernel.WorldData)
	if _, err := store.Apply(ctx, db, 0, world.Migrations()); err != nil {
		t.Fatal(err)
	}
	clock := testkit.NewClock(time.Unix(1_800_000_000, 0))
	w := world.New(nil, db, clock)
	register := func(previous string) (*v1.NodeLease, error) {
		node := &v1.NodeRegistration{Role: string(kernel.Game), InstanceId: "game-1", Endpoint: "e", Capacity: 1}
		if previous == "" {
			return w.RegisterNode(ctx, node)
		}
		return w.ReacquireNode(ctx, &v1.NodeReacquisition{Node: node, PreviousLeaseId: previous})
	}
	a, err := register("")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := register(a.LeaseId); kernel.Code(err) != codes.FailedPrecondition {
		t.Fatalf("an active lease must be renewed, not reacquired: %v", err)
	}
	clock.Advance(w.LeaseTTL + time.Second)
	b, err := register("") // a restarted process supersedes the expired registration
	if err != nil || b.Epoch <= a.Epoch {
		t.Fatalf("restart registration: %v %v", b, err)
	}
	if _, err := register(a.LeaseId); kernel.Code(err) != codes.FailedPrecondition {
		t.Fatalf("a superseded node took the instance back: %v", err)
	}
	if _, err := w.Heartbeat(ctx, &v1.HeartbeatRequest{InstanceId: "game-1", LeaseId: b.LeaseId}); err != nil {
		t.Fatalf("the newer registration lost its lease: %v", err)
	}
	clock.Advance(w.LeaseTTL + time.Second)
	c, err := register(b.LeaseId)
	if err != nil || c.Epoch <= b.Epoch {
		t.Fatalf("the holder of an expired lease reacquires with a new epoch: %v %v", c, err)
	}
}
