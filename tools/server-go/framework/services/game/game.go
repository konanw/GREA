// Package game hosts a game module on the game role: it exposes the command
// pipeline over gRPC, holds the node lease from world, converts purchase
// grants into system commands and delivers the module's outbox events.
package game

import (
	"context"
	"errors"
	"google.golang.org/grpc/codes"
	"sync"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Purchases is implemented by modules that sell products through billing.
type Purchases interface {
	// Quote prices a SKU for a player from the server config bundle.
	Quote(ctx context.Context, player *v1.PlayerRef, sku string) (*v1.QuotePurchaseReply, error)
	// GrantKind is the revision-free command kind whose payload is a
	// *v1.GrantPurchaseRequest.
	GrantKind() string
}

// Deliverer delivers outbox events whose destination is not the gateway.
type Deliverer func(ctx context.Context, e store.Event) error

type Service[S any] struct {
	v1.UnimplementedGameServer
	Pipeline  *command.Pipeline[S]
	Purchases Purchases
	World     v1.WorldClient
	Instance  string
	Endpoint  string
	Capacity  uint32

	mu     sync.RWMutex
	lease  *v1.NodeLease
	fenced bool
}

// ErrFenced reports that a newer registration of this instance took over; the
// node stops serving and never registers again.
var ErrFenced = kernel.Precondition("game node fenced: a newer registration of this instance took over")

// Fenced reports whether a newer registration of this instance took over.
func (s *Service[S]) Fenced() bool {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return s.fenced
}

// LeaseMargin is how long before its expiry a lease stops authorizing writes,
// covering clock drift between world and this node.
const LeaseMargin = time.Second

// Epoch is the node's current owner epoch. It is 0 before registration, once
// fenced, and from LeaseMargin before the lease expires until a heartbeat
// renews it: a node whose lease may have lapsed accepts no command.
func (s *Service[S]) Epoch() uint64 {
	s.mu.RLock()
	defer s.mu.RUnlock()
	if s.lease == nil {
		return 0
	}
	if at := s.lease.GetExpiresAt(); at != nil && !s.now().Before(at.AsTime().Add(-LeaseMargin)) {
		return 0
	}
	return s.lease.Epoch
}

func (s *Service[S]) now() time.Time {
	if s.Pipeline != nil && s.Pipeline.Clock != nil {
		return s.Pipeline.Clock.Now()
	}
	return time.Now()
}

// SetLeaseForTest installs a lease without world (tests only).
func (s *Service[S]) SetLeaseForTest(l *v1.NodeLease) {
	s.mu.Lock()
	s.lease = l
	s.mu.Unlock()
}

// Register obtains a lease from world.
func (s *Service[S]) Register(ctx context.Context) error {
	lease, err := s.World.RegisterNode(ctx, &v1.NodeRegistration{Role: string(kernel.Game), InstanceId: s.Instance, Endpoint: s.Endpoint, Capacity: s.Capacity})
	if err != nil {
		return err
	}
	s.mu.Lock()
	s.lease = lease
	s.mu.Unlock()
	return nil
}

// Heartbeat renews the lease. When it expired, the node reacquires with the
// lease as proof and receives a new epoch; when a newer registration of the
// instance replaced it, the node is fenced: it drops its epoch (so it accepts
// no command) and stays out.
func (s *Service[S]) Heartbeat(ctx context.Context) error {
	s.mu.RLock()
	lease, fenced := s.lease, s.fenced
	s.mu.RUnlock()
	if fenced {
		return ErrFenced
	}
	if lease == nil {
		return s.Register(ctx)
	}
	next, err := s.World.Heartbeat(ctx, &v1.HeartbeatRequest{InstanceId: lease.InstanceId, LeaseId: lease.LeaseId})
	if kernel.Code(err) == codes.FailedPrecondition {
		next, err = s.World.ReacquireNode(ctx, &v1.NodeReacquisition{PreviousLeaseId: lease.LeaseId, Node: &v1.NodeRegistration{
			Role: string(kernel.Game), InstanceId: s.Instance, Endpoint: s.Endpoint, Capacity: s.Capacity}})
		// A world without ReacquireNode (Unimplemented) is never asked for a
		// fresh registration instead: the node stays without an epoch and
		// retries on the next tick.
		if kernel.Code(err) == codes.FailedPrecondition {
			s.mu.Lock()
			s.lease, s.fenced = nil, true
			s.mu.Unlock()
			return ErrFenced
		}
	}
	if err != nil {
		return err
	}
	s.mu.Lock()
	s.lease = next
	s.mu.Unlock()
	return nil
}

func callFrom(c *v1.CallContext) (command.Call, error) {
	if c == nil || c.Player == nil || c.AccountId == "" {
		return command.Call{}, kernel.Invalid("call context with account required")
	}
	return command.Call{Player: c.Player, AccountID: c.AccountId}, nil
}

func (s *Service[S]) Execute(ctx context.Context, q *v1.ExecuteRequest) (*v1.CommandResult, error) {
	call, err := callFrom(q.GetContext())
	if err != nil {
		return nil, err
	}
	epoch := s.Epoch()
	if epoch == 0 || q.RouteEpoch != epoch {
		return nil, kernel.Precondition("stale route; resolve the player again")
	}
	call.RouteEpoch = epoch
	return s.Pipeline.Execute(ctx, call, q.Command)
}

func (s *Service[S]) Read(ctx context.Context, q *v1.ReadRequest) (*v1.ReadReply, error) {
	call, err := callFrom(q.GetContext())
	if err != nil {
		return nil, err
	}
	return s.Pipeline.Read(ctx, call, q.Kind, q.Payload)
}

func (s *Service[S]) QuotePurchase(ctx context.Context, q *v1.QuotePurchaseRequest) (*v1.QuotePurchaseReply, error) {
	if s.Purchases == nil {
		return nil, kernel.Unavailable("this game sells no products")
	}
	if q.Player == nil || !kernel.ValidKey(q.Sku, 160) {
		return nil, kernel.Invalid("player and SKU required")
	}
	return s.Purchases.Quote(ctx, q.Player, q.Sku)
}

func (s *Service[S]) GrantPurchase(ctx context.Context, q *v1.GrantPurchaseRequest) (*v1.GrantPurchaseReply, error) {
	if s.Purchases == nil {
		return nil, kernel.Unavailable("this game sells no products")
	}
	if q.Player == nil || !kernel.ValidKey(q.GrantId, 64) {
		return nil, kernel.Invalid("grant identity required")
	}
	payload, err := anypb.New(q)
	if err != nil {
		return nil, kernel.Internal("grant cannot be encoded")
	}
	epoch := s.Epoch()
	if epoch == 0 {
		return nil, kernel.Unavailable("game node holds no lease")
	}
	res, err := s.Pipeline.Execute(ctx, command.Call{Player: q.Player, System: true, RouteEpoch: epoch}, &v1.Command{
		OperationId: command.DerivedID("grant", q.GrantId), Kind: s.Purchases.GrantKind(),
		ConfigVersion: s.Pipeline.Module.ConfigVersion(), Payload: payload,
	})
	if err != nil {
		return nil, err
	}
	if res.Code == command.AlreadyApplied {
		return &v1.GrantPurchaseReply{GrantId: q.GrantId, Revision: res.Revision, Replayed: true}, nil
	}
	if res.Code != command.Applied {
		// A grant the module refuses stays pending in billing and is retried;
		// the refusal is logged by the caller with this code.
		return nil, kernel.Precondition("grant refused: " + res.Code)
	}
	return &v1.GrantPurchaseReply{GrantId: q.GrantId, Revision: res.Revision, Replayed: res.Replayed}, nil
}

// GatewayDeliverer hands events to the gateway. Such events carry a
// *v1.PushRequest (see PushEvent) or a *v1.DisconnectRequest.
func GatewayDeliverer(gateway v1.GatewayClient) func(ctx context.Context, e store.Event) error {
	return func(ctx context.Context, e store.Event) error {
		if e.Payload.MessageIs(&v1.DisconnectRequest{}) {
			var leave v1.DisconnectRequest
			if err := e.Payload.UnmarshalTo(&leave); err != nil {
				return err
			}
			_, err := gateway.Disconnect(ctx, &leave)
			return err
		}
		var push v1.PushRequest
		if err := e.Payload.UnmarshalTo(&push); err != nil {
			return errors.New("gateway event payload must be a PushRequest")
		}
		_, err := gateway.Push(ctx, &push)
		return err
	}
}

// PushEvent builds an outbox event that pushes msg to a player's sockets.
func PushEvent(player *v1.PlayerRef, topic string, msg proto.Message) (store.Event, error) {
	payload, err := anypb.New(msg)
	if err != nil {
		return store.Event{}, err
	}
	wrapped, err := anypb.New(&v1.PushRequest{Player: player, Topic: topic, Payload: payload})
	if err != nil {
		return store.Event{}, err
	}
	return store.Event{Destination: kernel.Gateway, Topic: topic, Payload: wrapped}, nil
}

// Route returns a deliver function dispatching by destination.
func Route(byRole map[kernel.Role]func(context.Context, store.Event) error) store.Deliver {
	return func(ctx context.Context, e store.Event) error {
		d := byRole[e.Destination]
		if d == nil {
			return errors.New("no deliverer for destination " + string(e.Destination))
		}
		return d(ctx, e)
	}
}

// HeartbeatInterval is a third of the lease TTL.
const HeartbeatInterval = 5 * time.Second
