package rpc

import (
	"context"
	"errors"
	"sync"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/connectivity"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"
	"google.golang.org/grpc/metadata"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// Clients owns one lazily connected client connection per target role for a
// calling role. Outgoing calls carry the caller proof, the request id and a
// default deadline.
type Clients struct {
	from       kernel.Role
	network    Network
	timeout    time.Duration
	maxMessage int
	mu         sync.Mutex
	conns      map[kernel.Role]*grpc.ClientConn
}

func NewClients(from kernel.Role, n Network, timeout time.Duration, maxMessage int) *Clients {
	return &Clients{from: from, network: n, timeout: timeout, maxMessage: maxMessage, conns: map[kernel.Role]*grpc.ClientConn{}}
}

// Conn returns the connection to role r (created on first use).
func (c *Clients) Conn(r kernel.Role) (*grpc.ClientConn, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if conn := c.conns[r]; conn != nil {
		return conn, nil
	}
	target, opts, err := c.network.DialOptions(r)
	if err != nil {
		return nil, err
	}
	outgoing := func(ctx context.Context) (context.Context, context.CancelFunc) {
		ctx = c.network.Outgoing(ctx, c.from)
		if id := RequestID(ctx); id != "" {
			ctx = metadata.AppendToOutgoingContext(ctx, mdRequestID, id)
		}
		if _, ok := ctx.Deadline(); !ok {
			return context.WithTimeout(ctx, c.timeout)
		}
		return ctx, func() {}
	}
	opts = append(opts,
		grpc.WithDefaultCallOptions(grpc.MaxCallRecvMsgSize(c.maxMessage), grpc.MaxCallSendMsgSize(c.maxMessage)),
		grpc.WithChainUnaryInterceptor(func(ctx context.Context, method string, req, reply any, cc *grpc.ClientConn, invoker grpc.UnaryInvoker, o ...grpc.CallOption) error {
			ctx, cancel := outgoing(ctx)
			defer cancel()
			return invoker(ctx, method, req, reply, cc, o...)
		}),
		grpc.WithChainStreamInterceptor(func(ctx context.Context, desc *grpc.StreamDesc, cc *grpc.ClientConn, method string, streamer grpc.Streamer, o ...grpc.CallOption) (grpc.ClientStream, error) {
			ctx = c.network.Outgoing(ctx, c.from)
			if id := RequestID(ctx); id != "" {
				ctx = metadata.AppendToOutgoingContext(ctx, mdRequestID, id)
			}
			return streamer(ctx, desc, cc, method, o...)
		}),
	)
	conn, err := grpc.NewClient(target, opts...)
	if err != nil {
		return nil, err
	}
	c.conns[r] = conn
	return conn, nil
}

// MustConn is Conn for wiring code where the target set is fixed by config.
func (c *Clients) MustConn(r kernel.Role) *grpc.ClientConn {
	conn, err := c.Conn(r)
	if err != nil {
		panic(err)
	}
	return conn
}

// Ready waits until role r reports SERVING on its health service.
func (c *Clients) Ready(ctx context.Context, r kernel.Role) error {
	conn, err := c.Conn(r)
	if err != nil {
		return err
	}
	client := healthpb.NewHealthClient(conn)
	for {
		reply, err := client.Check(ctx, &healthpb.HealthCheckRequest{})
		if err == nil && reply.Status == healthpb.HealthCheckResponse_SERVING {
			return nil
		}
		if conn.GetState() == connectivity.Idle {
			conn.Connect()
		}
		select {
		case <-ctx.Done():
			if err == nil {
				err = errors.New("not serving")
			}
			return errors.Join(kernel.FromContext(ctx.Err()), err)
		case <-time.After(100 * time.Millisecond):
		}
	}
}

func (c *Clients) Close() error {
	c.mu.Lock()
	defer c.mu.Unlock()
	var errs []error
	for r, conn := range c.conns {
		errs = append(errs, conn.Close())
		delete(c.conns, r)
	}
	return errors.Join(errs...)
}
