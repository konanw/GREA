package rpc

import (
	"context"
	"log/slog"
	"runtime/debug"
	"strings"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/health"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"
	"google.golang.org/grpc/keepalive"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// Policy lists which caller roles may invoke which methods of a server.
// Keys are full method names ("/pkg.Service/Method") or service prefixes
// ("/pkg.Service/"). The most specific key wins; anything unlisted is denied.
// Health checks are always allowed.
type Policy map[string][]kernel.Role

// Allow merges another policy into p (games add their extension services).
func (p Policy) Allow(other Policy) {
	for k, v := range other {
		p[k] = append(p[k], v...)
	}
}

func (p Policy) allows(method string, caller kernel.Role) bool {
	if strings.HasPrefix(method, "/grpc.health.v1.Health/") {
		return true
	}
	roles, ok := p[method]
	if !ok {
		i := strings.LastIndex(method, "/")
		if i < 0 {
			return false
		}
		roles, ok = p[method[:i+1]]
	}
	if !ok {
		return false
	}
	for _, r := range roles {
		if r == caller {
			return true
		}
	}
	return false
}

type callerKey struct{}
type requestKey struct{}

// CallerFrom returns the authenticated caller of the current call.
func CallerFrom(ctx context.Context) (Caller, bool) {
	c, ok := ctx.Value(callerKey{}).(Caller)
	return c, ok
}

// RequestID returns the request id propagated across roles (or "").
func RequestID(ctx context.Context) string {
	if v, ok := ctx.Value(requestKey{}).(string); ok {
		return v
	}
	if md, ok := metadata.FromIncomingContext(ctx); ok {
		if v := md.Get(mdRequestID); len(v) == 1 && kernel.ValidID(v[0]) {
			return v[0]
		}
	}
	return ""
}

// WithRequestID attaches a request id for logs and outgoing calls.
func WithRequestID(ctx context.Context, id string) context.Context {
	return context.WithValue(ctx, requestKey{}, id)
}

// ServerOptions bound every role server.
type ServerOptions struct {
	Role          kernel.Role
	Network       Network
	Policy        Policy
	Log           *slog.Logger
	MaxConcurrent int
	MaxMessage    int
	Timeout       time.Duration
}

// Server is a role's gRPC server plus its health service.
type Server struct {
	*grpc.Server
	Health *health.Server
}

// NewServer creates a role server whose interceptors authenticate the caller,
// apply the policy, bound concurrency and deadlines, recover panics and log
// one line per call (method, code, duration, request id; never payloads).
func NewServer(o ServerOptions) *Server {
	slots := make(chan struct{}, o.MaxConcurrent)
	begin := func(ctx context.Context, method string) (context.Context, func(error), error) {
		caller, err := o.Network.Identify(ctx)
		if err != nil {
			if strings.HasPrefix(method, "/grpc.health.v1.Health/") {
				return ctx, func(error) {}, nil
			}
			return ctx, nil, err
		}
		if !o.Policy.allows(method, caller.Role) {
			return ctx, nil, kernel.Denied("role " + string(caller.Role) + " may not call " + method)
		}
		select {
		case slots <- struct{}{}:
		default:
			return ctx, nil, kernel.Exhausted("service concurrency limit")
		}
		ctx = context.WithValue(ctx, callerKey{}, caller)
		if id := RequestID(ctx); id != "" {
			ctx = WithRequestID(ctx, id)
		}
		start := time.Now()
		return ctx, func(err error) {
			<-slots
			code := status.Code(err)
			level := slog.LevelInfo
			if code == codes.Internal || code == codes.Unknown {
				level = slog.LevelError
			}
			o.Log.Log(ctx, level, "rpc", "method", method, "caller", string(caller.Role), "code", code.String(),
				"ms", time.Since(start).Milliseconds(), "request", RequestID(ctx))
		}, nil
	}
	recoverTo := func(method string, err *error) {
		if r := recover(); r != nil {
			o.Log.Error("rpc panic", "method", method, "panic", r, "stack", string(debug.Stack()))
			*err = kernel.Internal("internal service failure")
		}
	}
	unary := func(ctx context.Context, req any, info *grpc.UnaryServerInfo, next grpc.UnaryHandler) (reply any, err error) {
		ctx, done, err := begin(ctx, info.FullMethod)
		if err != nil {
			return nil, err
		}
		defer func() { done(err) }()
		defer recoverTo(info.FullMethod, &err)
		ctx, cancel := context.WithTimeout(ctx, o.Timeout)
		defer cancel()
		reply, err = next(ctx, req)
		return reply, kernel.Public(err)
	}
	stream := func(srv any, ss grpc.ServerStream, info *grpc.StreamServerInfo, next grpc.StreamHandler) (err error) {
		ctx, done, err := begin(ss.Context(), info.FullMethod)
		if err != nil {
			return err
		}
		defer func() { done(err) }()
		defer recoverTo(info.FullMethod, &err)
		return kernel.Public(next(srv, &wrappedStream{ServerStream: ss, ctx: ctx}))
	}
	opts := append([]grpc.ServerOption{
		grpc.ChainUnaryInterceptor(unary),
		grpc.ChainStreamInterceptor(stream),
		grpc.MaxRecvMsgSize(o.MaxMessage),
		grpc.MaxSendMsgSize(o.MaxMessage),
		grpc.MaxConcurrentStreams(uint32(o.MaxConcurrent)),
		grpc.KeepaliveEnforcementPolicy(keepalive.EnforcementPolicy{MinTime: 10 * time.Second, PermitWithoutStream: true}),
	}, o.Network.ServerOptions()...)
	s := grpc.NewServer(opts...)
	h := health.NewServer()
	h.SetServingStatus("", healthpb.HealthCheckResponse_NOT_SERVING)
	healthpb.RegisterHealthServer(s, h)
	return &Server{Server: s, Health: h}
}

type wrappedStream struct {
	grpc.ServerStream
	ctx context.Context
}

func (w *wrappedStream) Context() context.Context { return w.ctx }
