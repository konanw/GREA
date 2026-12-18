// Package host supervises the roles of one process: it starts them in
// dependency order, waits for each to be ready, serves health endpoints, and
// stops everything in reverse order when the context ends or any role fails.
// A process never keeps running with a partial stack.
package host

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"sort"
	"sync"
	"time"

	healthpb "google.golang.org/grpc/health/grpc_health_v1"

	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
)

// Component implements one role.
type Component interface {
	Role() kernel.Role
	// Start registers gRPC services on server and starts background work.
	// It must not block on other roles; use Env.Clients for lazy connections.
	// The returned function (may be nil) stops background work.
	Start(ctx context.Context, env *Env, server *rpc.Server) (stop func(context.Context) error, err error)
}

// Requirer lists roles that must be serving before Start is called. In a
// single process they are started earlier anyway; in the distributed profile
// the supervisor waits for the remote roles' health.
type Requirer interface{ Requires() []kernel.Role }

// Readier reports readiness after Start (for example a listener bound).
type Readier interface {
	Ready(ctx context.Context) error
}

// Policier adds call policy entries for extension services the role serves.
type Policier interface{ Policy() rpc.Policy }

// Env is what a role receives from the host.
type Env struct {
	Config  *config.Config
	Log     *slog.Logger
	Clock   kernel.Clock
	Network rpc.Network

	mu      sync.Mutex
	clients map[kernel.Role]*rpc.Clients
	workers sync.WaitGroup
	closers []io.Closer
	facts   map[string]string
}

// Clients returns the outgoing connections a role uses.
func (e *Env) Clients(from kernel.Role) *rpc.Clients {
	e.mu.Lock()
	defer e.mu.Unlock()
	c := e.clients[from]
	if c == nil {
		c = rpc.NewClients(from, e.Network, e.Config.Limits.RPCTimeout.D(), e.Config.Limits.MaxMessageBytes)
		e.clients[from] = c
	}
	return c
}

// Go runs a background worker until ctx ends; the host waits for it on stop.
func (e *Env) Go(ctx context.Context, name string, fn func(context.Context)) {
	e.workers.Add(1)
	go func() {
		defer e.workers.Done()
		defer func() {
			if r := recover(); r != nil {
				e.Log.Error("worker panic", "worker", name, "panic", fmt.Sprint(r))
			}
		}()
		fn(ctx)
	}()
}

// Every runs fn at a fixed interval until ctx ends. Failures are logged and
// never stop the loop.
func (e *Env) Every(ctx context.Context, name string, interval time.Duration, fn func(context.Context) error) {
	e.Go(ctx, name, func(ctx context.Context) {
		t := time.NewTicker(interval)
		defer t.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-t.C:
				call, cancel := context.WithTimeout(ctx, 4*e.Config.Limits.RPCTimeout.D())
				if err := fn(call); err != nil && ctx.Err() == nil {
					e.Log.Warn("worker pass failed", "worker", name, "reason", err.Error())
				}
				cancel()
			}
		}
	})
}

// OnClose closes c after all roles stopped (databases, caches).
func (e *Env) OnClose(c io.Closer) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.closers = append(e.closers, c)
}

// Publish records a fact for the ready callback (for example the bound
// gateway address).
func (e *Env) Publish(key, value string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.facts[key] = value
}

// Ready is handed to the caller once every role of the process serves.
type Ready struct {
	Facts map[string]string
}

// Options configure Run.
type Options struct {
	Config     *config.Config
	Network    rpc.Network
	Log        *slog.Logger
	Clock      kernel.Clock
	Components []Component
	// OnReady is called once after all roles are ready. It must not block.
	OnReady func(Ready)
	// Prepare runs before any role starts (open shared resources); the host
	// passes its Env so resources can register closers.
	Prepare func(ctx context.Context, env *Env) error
}

type started struct {
	role   kernel.Role
	server *rpc.Server
	stop   func(context.Context) error
	served chan error
}

// Run blocks until ctx ends or a role fails, then stops everything.
// It returns nil on a requested shutdown (also one that arrives while the
// roles are still starting) and the first failure otherwise.
func Run(ctx context.Context, o Options) (err error) {
	defer func() {
		if err != nil && ctx.Err() != nil && o.Log != nil {
			o.Log.Info("shutdown requested during startup", "detail", err.Error())
			err = nil
		} else if err != nil && ctx.Err() != nil {
			err = nil
		}
	}()
	c := o.Config
	if o.Log == nil {
		o.Log = slog.New(slog.NewJSONHandler(io.Discard, nil))
	}
	if o.Clock == nil {
		o.Clock = kernel.SystemClock
	}
	byRole := map[kernel.Role]Component{}
	for _, comp := range o.Components {
		if comp == nil || byRole[comp.Role()] != nil {
			return errors.New("duplicate or nil component")
		}
		byRole[comp.Role()] = comp
	}
	var order []kernel.Role
	for _, r := range kernel.Roles {
		if c.Runs(r) {
			if byRole[r] == nil {
				return fmt.Errorf("no component for role %s", r)
			}
			order = append(order, r)
		}
	}
	if len(order) != len(byRole) {
		return errors.New("components given for roles this process does not run")
	}
	env := &Env{Config: c, Log: o.Log, Clock: o.Clock, Network: o.Network,
		clients: map[kernel.Role]*rpc.Clients{}, facts: map[string]string{}}
	runCtx, cancel := context.WithCancel(ctx)
	defer cancel()

	var running []*started
	failed := make(chan error, len(order)+1)
	defer func() {
		cancel()
		shutdown(o.Log, c.Limits.ShutdownTimeout.D(), running)
		env.workers.Wait()
		env.mu.Lock()
		for _, cl := range env.clients {
			_ = cl.Close()
		}
		for i := len(env.closers) - 1; i >= 0; i-- {
			if e := env.closers[i].Close(); e != nil {
				o.Log.Warn("close failed", "reason", e.Error())
			}
		}
		env.mu.Unlock()
	}()

	if o.Prepare != nil {
		if err := o.Prepare(runCtx, env); err != nil {
			return fmt.Errorf("prepare: %w", err)
		}
	}
	allReady := make(chan struct{})
	if c.HealthListen != "" {
		stopHealth, err := serveHealth(c.HealthListen, allReady)
		if err != nil {
			return err
		}
		defer stopHealth()
	}

	deadline := time.Now().Add(c.Limits.StartupTimeout.D())
	for _, r := range order {
		comp := byRole[r]
		startCtx, startCancel := context.WithDeadline(runCtx, deadline)
		if req, ok := comp.(Requirer); ok {
			for _, dep := range req.Requires() {
				if c.Runs(dep) {
					continue
				}
				if err := env.Clients(r).Ready(startCtx, dep); err != nil {
					startCancel()
					return fmt.Errorf("%s waits for %s: %w", r, dep, err)
				}
			}
		}
		policy := rpc.DefaultPolicy(r)
		if p, ok := comp.(Policier); ok {
			policy.Allow(p.Policy())
		}
		server := rpc.NewServer(rpc.ServerOptions{Role: r, Network: o.Network, Policy: policy, Log: o.Log.With("role", string(r)),
			MaxConcurrent: c.Limits.MaxConcurrentRPC, MaxMessage: c.Limits.MaxMessageBytes, Timeout: c.Limits.RPCTimeout.D()})
		stop, err := comp.Start(runCtx, env, server)
		if err != nil {
			startCancel()
			return fmt.Errorf("start %s: %w", r, err)
		}
		listener, err := o.Network.Listen(r)
		if err != nil {
			startCancel()
			if stop != nil {
				_ = stop(context.Background())
			}
			return fmt.Errorf("listen %s: %w", r, err)
		}
		s := &started{role: r, server: server, stop: stop, served: make(chan error, 1)}
		running = append(running, s)
		go func() {
			err := server.Serve(listener)
			s.served <- err
			if err != nil && !errors.Is(err, net.ErrClosed) {
				failed <- fmt.Errorf("%s stopped serving: %w", r, err)
			}
		}()
		if rd, ok := comp.(Readier); ok {
			if err := rd.Ready(startCtx); err != nil {
				startCancel()
				return fmt.Errorf("%s not ready: %w", r, err)
			}
		}
		server.Health.SetServingStatus("", healthpb.HealthCheckResponse_SERVING)
		if c.InProcess() {
			// Prove the role answers through the same path its callers use.
			if err := env.Clients(r).Ready(startCtx, r); err != nil {
				startCancel()
				return fmt.Errorf("%s health: %w", r, err)
			}
		}
		startCancel()
		o.Log.Info("role ready", "role", string(r))
	}
	close(allReady)
	if o.OnReady != nil {
		env.mu.Lock()
		facts := make(map[string]string, len(env.facts))
		for k, v := range env.facts {
			facts[k] = v
		}
		env.mu.Unlock()
		o.OnReady(Ready{Facts: facts})
	}
	select {
	case <-ctx.Done():
		o.Log.Info("shutdown requested")
		return nil
	case err := <-failed:
		o.Log.Error("role failed; stopping the process", "reason", err.Error())
		return err
	}
}

func shutdown(log *slog.Logger, timeout time.Duration, running []*started) {
	for _, s := range running {
		s.server.Health.SetServingStatus("", healthpb.HealthCheckResponse_NOT_SERVING)
	}
	for i := len(running) - 1; i >= 0; i-- {
		s := running[i]
		ctx, cancel := context.WithTimeout(context.Background(), timeout)
		if s.stop != nil {
			if err := s.stop(ctx); err != nil {
				log.Warn("role stop failed", "role", string(s.role), "reason", err.Error())
			}
		}
		done := make(chan struct{})
		go func() { s.server.GracefulStop(); close(done) }()
		select {
		case <-done:
		case <-ctx.Done():
			s.server.Stop()
		}
		cancel()
		log.Info("role stopped", "role", string(s.role))
	}
}

func serveHealth(addr string, ready <-chan struct{}) (func(), error) {
	l, err := net.Listen("tcp", addr)
	if err != nil {
		return nil, fmt.Errorf("health listener: %w", err)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusNoContent) })
	mux.HandleFunc("/readyz", func(w http.ResponseWriter, _ *http.Request) {
		select {
		case <-ready:
			w.WriteHeader(http.StatusNoContent)
		default:
			w.WriteHeader(http.StatusServiceUnavailable)
		}
	})
	srv := &http.Server{Handler: mux, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 5 * time.Second, WriteTimeout: 5 * time.Second}
	go func() { _ = srv.Serve(l) }()
	return func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = srv.Shutdown(ctx)
	}, nil
}

// SortedFacts returns fact keys in stable order (for logs).
func (r Ready) SortedFacts() []string {
	keys := make([]string, 0, len(r.Facts))
	for k := range r.Facts {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}
