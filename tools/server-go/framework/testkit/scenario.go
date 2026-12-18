package testkit

import (
	"context"
	"fmt"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// Scenario is the end-to-end script every profile must pass against a
// running stack serving the Counter module. It returns the player id so a
// caller can verify the state after a restart (ScenarioAfterRestart).
//
//	sign in → create the player with a command → replay → operation conflict
//	→ revision conflict → read → open a socket → buy (sandbox autoPay) →
//	receive the grant push → read the granted total → no order left unsettled →
//	another account is denied
func Scenario(ctx context.Context, base string, signIn *clientv1.SignInRequest, otherSignIn *clientv1.SignInRequest) (string, error) {
	c := NewClient(base)
	var sess clientv1.SignInReply
	if err := c.Call(ctx, "SignIn", signIn, &sess); err != nil {
		return "", fmt.Errorf("sign in: %w", err)
	}
	c.Token = sess.AccessToken
	player := sess.PlayerId
	if player == "" {
		player = kernel.NewID()
	}
	add := func(op string, expected uint64, v int64) (*v1.CommandResult, error) {
		payload, _ := anypb.New(wrapperspb.Int64(v))
		res := &v1.CommandResult{}
		err := c.Call(ctx, "Execute", &clientv1.ExecuteRequest{PlayerId: player, Command: &v1.Command{OperationId: op, Kind: "add",
			ExpectedRevision: proto.Uint64(expected), ConfigVersion: sess.ConfigVersion, Payload: payload}}, res)
		return res, err
	}
	read := func() (*v1.ReadReply, int64, error) {
		res := &v1.ReadReply{}
		if err := c.Call(ctx, "Read", &clientv1.ReadRequest{PlayerId: player}, res); err != nil {
			return nil, 0, err
		}
		var v wrapperspb.Int64Value
		if res.View != nil {
			_ = res.View.UnmarshalTo(&v)
		}
		return res, v.Value, nil
	}
	before, start := &v1.ReadReply{}, int64(0)
	if sess.PlayerId != "" {
		var err error
		if before, start, err = read(); err != nil {
			return "", fmt.Errorf("initial read: %w", err)
		}
	} else if err := c.Call(ctx, "Read", &clientv1.ReadRequest{PlayerId: player}, &v1.ReadReply{}); Code(err) != "PERMISSION_DENIED" {
		// A player id nobody created yet is not readable: only a command reserves it.
		return "", fmt.Errorf("read before creation: %v", err)
	}
	op := kernel.NewID()
	r, err := add(op, before.Revision, 5)
	if err != nil || r.Code != command.Applied || r.Outcome != v1.Outcome_OUTCOME_COMMITTED {
		return "", fmt.Errorf("first command: %v %v", r, err)
	}
	rev := r.Revision
	again, err := add(op, before.Revision, 5)
	if err != nil || !again.Replayed || again.Revision != rev {
		return "", fmt.Errorf("replay: %v %v", again, err)
	}
	if conflict, err := add(op, before.Revision, 6); err != nil || conflict.Code != command.OperationConflict {
		return "", fmt.Errorf("operation conflict: %v %v", conflict, err)
	}
	if stale, err := add(kernel.NewID(), rev-1, 1); err != nil || stale.Code != command.RevisionConflict {
		return "", fmt.Errorf("revision conflict: %v %v", stale, err)
	}
	if _, total, err := read(); err != nil || total != start+5 {
		return "", fmt.Errorf("read after commands: total %d, %v", total, err)
	}

	sock, err := c.Connect(ctx, player, "granted")
	if err != nil {
		return "", fmt.Errorf("socket: %w", err)
	}
	defer sock.Close()
	order := &v1.Order{}
	if err := c.Call(ctx, "CreateOrder", &clientv1.CreateOrderRequest{PlayerId: player, IntentId: kernel.NewID(), Sku: "coins.100"}, order); err != nil {
		return "", fmt.Errorf("create order: %w", err)
	}
	deadline := time.Now().Add(15 * time.Second)
	for {
		f, err := sock.Next(time.Until(deadline))
		if err != nil {
			return "", fmt.Errorf("waiting for grant push: %w", err)
		}
		if p := f.GetPush(); p != nil && p.Topic == "granted" {
			break
		}
	}
	if _, total, err := read(); err != nil || total != start+105 {
		return "", fmt.Errorf("total after grant: %d, %v", total, err)
	}
	q := &v1.Order{}
	if err := c.Call(ctx, "QueryOrder", &clientv1.QueryOrderRequest{PlayerId: player, OrderId: order.OrderId}, q); err != nil || q.Status != "granted" {
		return "", fmt.Errorf("order status: %v %v", q, err)
	}

	open := &v1.ListOrdersReply{}
	if err := c.Call(ctx, "ListOrders", &clientv1.ListOrdersRequest{PlayerId: player}, open); err != nil || len(open.Orders) != 0 {
		return "", fmt.Errorf("unsettled orders after the grant: %v %v", open, err)
	}

	if otherSignIn != nil {
		o := NewClient(base)
		var os clientv1.SignInReply
		if err := o.Call(ctx, "SignIn", otherSignIn, &os); err != nil {
			return "", fmt.Errorf("second sign in: %w", err)
		}
		o.Token = os.AccessToken
		err := o.Call(ctx, "Read", &clientv1.ReadRequest{PlayerId: player}, &v1.ReadReply{})
		if Code(err) != "PERMISSION_DENIED" {
			return "", fmt.Errorf("another account reading the player: %v", err)
		}
	}
	return player, nil
}

// ScenarioAfterRestart signs in again and checks the player survived with
// the total the scenario produced (start + 105 per scenario run).
func ScenarioAfterRestart(ctx context.Context, base string, signIn *clientv1.SignInRequest, player string, wantAtLeast int64) error {
	c := NewClient(base)
	var sess clientv1.SignInReply
	if err := c.Call(ctx, "SignIn", signIn, &sess); err != nil {
		return err
	}
	if sess.PlayerId != player {
		return fmt.Errorf("sign in after restart returned player %q, want %q", sess.PlayerId, player)
	}
	c.Token = sess.AccessToken
	res := &v1.ReadReply{}
	if err := c.Call(ctx, "Read", &clientv1.ReadRequest{PlayerId: player}, res); err != nil {
		return err
	}
	var v wrapperspb.Int64Value
	if !res.Exists || res.View.UnmarshalTo(&v) != nil || v.Value < wantAtLeast {
		return fmt.Errorf("state after restart: %v", res)
	}
	return nil
}
