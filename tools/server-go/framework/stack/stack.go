// Package stack assembles the six framework roles around one game module.
// A game's main package calls stack.Main (or Run) with its Game definition;
// the same binary then serves any profile: local, single or one
// distributed role, chosen by configuration only.
package stack

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/admin"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/cache"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/ledger"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
	"github.com/konanw/GREA/tools/server-go/framework/services/billing"
	"github.com/konanw/GREA/tools/server-go/framework/services/chat"
	"github.com/konanw/GREA/tools/server-go/framework/services/game"
	"github.com/konanw/GREA/tools/server-go/framework/services/gateway"
	"github.com/konanw/GREA/tools/server-go/framework/services/login"
	"github.com/konanw/GREA/tools/server-go/framework/services/world"
	"github.com/konanw/GREA/tools/server-go/framework/store"

	"google.golang.org/protobuf/types/known/anypb"
)

// Game is everything a game contributes. Only Module is required.
type Game[S any] struct {
	Module command.Module[S]
	// Purchases enables billing for the game.
	Purchases game.Purchases
	// Migrations of the game's own tables in the game owner database
	// (mail, redeem codes). Namespace them "<game>.game".
	Migrations []store.Set
	// OwnerMigrations adds the game's tables to other owners' databases
	// (for example world-side rankings, namespace "<game>.world").
	OwnerMigrations map[kernel.Owner][]store.Set
	// Deliver handles game outbox events for destinations other than the
	// gateway (which the framework pushes).
	Deliver map[kernel.Role]func(context.Context, store.Event) error
	// ChatAuthorizer enables chat. Nil keeps chat Unavailable.
	ChatAuthorizer chat.Authorizer
	// Adapters add client protocols to the gateway.
	Adapters []gateway.Adapter
	// LoginProviders and BillingProviders add provider types.
	LoginProviders   map[string]login.ProviderFactory
	BillingProviders map[string]billing.ProviderFactory
	// Extend registers game-specific gRPC services on a role's server
	// (for example a world-side leaderboard). Policy lists their callers.
	Extend map[kernel.Role]Extension
	// Extensions are further role extensions, registered after Extend in
	// order; several parts of a game can each add their own without
	// composing a shared one.
	Extensions []RoleExtension
}

// RoleExtension is one named extension of a role.
type RoleExtension struct {
	Role kernel.Role
	Name string
	Extension
}

// AddExtension appends a role extension.
func (g *Game[S]) AddExtension(role kernel.Role, name string, e Extension) {
	g.Extensions = append(g.Extensions, RoleExtension{Role: role, Name: name, Extension: e})
}

func (g Game[S]) extensionsOf(role kernel.Role) []Extension {
	var out []Extension
	if e, ok := g.Extend[role]; ok {
		out = append(out, e)
	}
	for _, e := range g.Extensions {
		if e.Role == role {
			out = append(out, e.Extension)
		}
	}
	return out
}

// Factory builds the game from the loaded configuration (its Module section
// names the game's rule files). Main and RunCompanion call it once.
type Factory[S any] func(c *config.Config) (Game[S], error)

// Static returns a Factory for a game that needs no configuration.
func Static[S any](g Game[S]) Factory[S] {
	return func(*config.Config) (Game[S], error) { return g, nil }
}

// Extension adds services to one role.
type Extension struct {
	Register func(ctx context.Context, env *host.Env, server *rpc.Server, r *Resources) error
	Policy   rpc.Policy
}

// Commands executes commands through the game role's pipeline. It is set
// for extensions of the game role (for example a provider callback that
// grants a reward as a system command).
type Commands interface {
	Execute(ctx context.Context, call command.Call, cmd *v1.Command) (*v1.CommandResult, error)
	Read(ctx context.Context, call command.Call, view string, query *anypb.Any) (*v1.ReadReply, error)
	ConfigVersion() string
	// Epoch is the game node's current lease epoch; system commands pass it
	// as Call.RouteEpoch so the owner fence covers them.
	Epoch() uint64
}

type pipelineCommands[S any] struct {
	p   *command.Pipeline[S]
	svc *game.Service[S]
}

func (c pipelineCommands[S]) Epoch() uint64 { return c.svc.Epoch() }

func (c pipelineCommands[S]) Execute(ctx context.Context, call command.Call, cmd *v1.Command) (*v1.CommandResult, error) {
	return c.p.Execute(ctx, call, cmd)
}
func (c pipelineCommands[S]) Read(ctx context.Context, call command.Call, view string, query *anypb.Any) (*v1.ReadReply, error) {
	return c.p.Read(ctx, call, view, query)
}
func (c pipelineCommands[S]) ConfigVersion() string { return c.p.Module.ConfigVersion() }

// Resources are the shared handles of a process.
type Resources struct {
	Cache cache.Cache
	// Commands is set while the game role starts (nil for other roles' extensions).
	Commands Commands
	mu       sync.Mutex
	dbs      map[kernel.Owner]*store.DB
	cfg      *config.Config
}

// DB returns the database of an owner this process serves.
func (r *Resources) DB(o kernel.Owner) (*store.DB, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if db := r.dbs[o]; db != nil {
		return db, nil
	}
	return nil, fmt.Errorf("owner %s is not served by this process", o)
}

// OwnerSets lists the migrations of every owner.
func (g Game[S]) OwnerSets() map[kernel.Owner][]store.Set {
	gameSets := append([]store.Set{command.Migrations(), store.OutboxMigrations("grea.game.outbox"), admin.Migrations()}, g.Migrations...)
	sets := map[kernel.Owner][]store.Set{
		kernel.LoginData:   {login.Migrations()},
		kernel.WorldData:   {world.Migrations()},
		kernel.GameData:    gameSets,
		kernel.BillingData: {billing.Migrations(), store.OutboxMigrations("grea.billing.outbox")},
		kernel.ChatData:    {chat.Migrations()},
	}
	for o, extra := range g.OwnerMigrations {
		sets[o] = append(sets[o], extra...)
	}
	return sets
}

// Options for Run.
type Options struct {
	Log   *slog.Logger
	Clock kernel.Clock
	// OnReady receives facts once the process serves. "gateway.url" is the
	// client base URL and "gateway.tcpAddress" is present when TCP is enabled.
	OnReady func(host.Ready)
}

// Run serves the roles of c until ctx ends.
func Run[S any](ctx context.Context, c *config.Config, g Game[S], o Options) error {
	if g.Module == nil || g.Module.GameID() != c.Game {
		return errors.New("the game module must serve the configured game")
	}
	if o.Log == nil {
		o.Log = slog.Default()
	}
	if o.Clock == nil {
		// A test clock asked for but not applied would pass tests on the wrong time.
		if err := kernel.RejectTestClock(); err != nil {
			return err
		}
		o.Clock = kernel.SystemClock
	}
	network, err := rpc.NewNetwork(c)
	if err != nil {
		return err
	}
	res := &Resources{dbs: map[kernel.Owner]*store.DB{}, cfg: c}
	sets := g.OwnerSets()
	prepare := func(ctx context.Context, env *host.Env) error {
		for _, r := range c.Roles {
			o, ok := kernel.OwnerOf(r)
			if !ok {
				continue
			}
			db, err := openWithRetry(ctx, c, o, env.Log)
			if err != nil {
				return err
			}
			env.OnClose(db)
			if c.Storage.AutoMigrate {
				applied, err := store.Apply(ctx, db, env.Clock.Now().UnixMilli(), sets[o]...)
				if err != nil {
					return fmt.Errorf("migrate %s: %w", o, err)
				}
				for _, p := range applied {
					env.Log.Info("migration applied", "owner", string(o), "namespace", p.Namespace, "version", p.Version, "name", p.Name)
				}
			} else if err := store.Check(ctx, db, sets[o]...); err != nil {
				return err
			}
			res.dbs[o] = db
		}
		var cc cache.Cache
		err := retryStartup(ctx, c, env.Log, "cache", func() error {
			var e error
			cc, e = cache.Open(ctx, c, env.Clock)
			return e
		})
		if err != nil {
			return err
		}
		env.OnClose(cc)
		res.Cache = cc
		return nil
	}
	var comps []host.Component
	for _, r := range c.Roles {
		comps = append(comps, &component[S]{role: r, game: g, res: res})
	}
	return host.Run(ctx, host.Options{Config: c, Network: network, Log: o.Log, Clock: o.Clock, Components: comps, Prepare: prepare, OnReady: o.OnReady})
}

// Migrate applies pending migrations of the owners this configuration's
// roles use. Servers run it as an explicit deployment step.
func Migrate[S any](ctx context.Context, c *config.Config, g Game[S], log *slog.Logger) error {
	sets := g.OwnerSets()
	for _, r := range c.Roles {
		o, ok := kernel.OwnerOf(r)
		if !ok {
			continue
		}
		db, err := store.Open(ctx, c, o)
		if err != nil {
			return err
		}
		applied, err := store.Apply(ctx, db, time.Now().UnixMilli(), sets[o]...)
		db.Close()
		if err != nil {
			return fmt.Errorf("migrate %s: %w", o, err)
		}
		log.Info("migrations applied", "owner", string(o), "count", len(applied))
	}
	return nil
}

// component adapts one framework role to the host.
type component[S any] struct {
	role kernel.Role
	game Game[S]
	res  *Resources
}

func (c *component[S]) Role() kernel.Role { return c.role }

func (c *component[S]) Requires() []kernel.Role {
	switch c.role {
	case kernel.Game:
		return []kernel.Role{kernel.World}
	case kernel.Gateway:
		return []kernel.Role{kernel.Login, kernel.World, kernel.Game}
	}
	return nil
}

func (c *component[S]) Policy() rpc.Policy {
	merged := rpc.Policy{}
	for _, ext := range c.game.extensionsOf(c.role) {
		merged.Allow(ext.Policy)
	}
	return merged
}

func (c *component[S]) Start(ctx context.Context, env *host.Env, server *rpc.Server) (func(context.Context) error, error) {
	cfg := env.Config
	clients := env.Clients(c.role)
	var stop func(context.Context) error
	switch c.role {
	case kernel.Login:
		db, _ := c.res.DB(kernel.LoginData)
		factories := login.Builtin()
		for k, f := range c.game.LoginProviders {
			factories[k] = f
		}
		svc, err := login.New(cfg, db, env.Clock, factories)
		if err != nil {
			return nil, err
		}
		v1.RegisterLoginServer(server, svc)
		env.Every(ctx, "login.prune", time.Minute, svc.Prune)
	case kernel.World:
		db, _ := c.res.DB(kernel.WorldData)
		svc := world.New(cfg, db, env.Clock)
		v1.RegisterWorldServer(server, svc)
		env.Every(ctx, "world.prune", time.Minute, svc.Prune)
	case kernel.Game:
		db, _ := c.res.DB(kernel.GameData)
		pipeline := &command.Pipeline[S]{DB: db, Clock: env.Clock, Module: c.game.Module,
			Retention: command.Retention{RetainFor: cfg.Storage.Receipts.RetainFor.D(), KeepLatest: cfg.Storage.Receipts.KeepLatest, PruneEvery: 16}}
		svc := &game.Service[S]{Pipeline: pipeline, Purchases: c.game.Purchases, World: v1.NewWorldClient(clients.MustConn(kernel.World)),
			Instance: cfg.Instance, Endpoint: cfg.Transport.Listen, Capacity: 100000}
		if err := svc.Register(ctx); err != nil {
			return nil, fmt.Errorf("register game node: %w", err)
		}
		v1.RegisterGameServer(server, svc)
		c.res.Commands = pipelineCommands[S]{p: pipeline, svc: svc}
		env.Every(ctx, "game.lease", game.HeartbeatInterval, svc.Heartbeat)
		deliver := map[kernel.Role]func(context.Context, store.Event) error{kernel.Gateway: game.GatewayDeliverer(v1.NewGatewayClient(clients.MustConn(kernel.Gateway)))}
		for r, d := range c.game.Deliver {
			deliver[r] = d
		}
		d := &store.Dispatcher{DB: db, Clock: env.Clock, Deliver: game.Route(deliver), Batch: 50, Lease: 30 * time.Second, MaxBackoff: 5 * time.Minute}
		env.Every(ctx, "game.outbox", time.Second, func(ctx context.Context) error { _, err := d.Pass(ctx); return err })
		env.Every(ctx, "game.outbox.prune", time.Hour, func(ctx context.Context) error {
			return store.PruneDelivered(ctx, db, env.Clock.Now().Add(-24*time.Hour))
		})
		if keep := cfg.Storage.Ledger.RetainFor.D(); keep > 0 {
			env.Every(ctx, "game.ledger.prune", time.Hour, func(ctx context.Context) error {
				_, err := ledger.Prune(ctx, db, cfg.Game, cfg.Realm, env.Clock.Now().Add(-keep))
				return err
			})
		}
	case kernel.Billing:
		db, _ := c.res.DB(kernel.BillingData)
		factories := billing.Builtin()
		for k, f := range c.game.BillingProviders {
			factories[k] = f
		}
		svc, err := billing.New(cfg, db, env.Clock, v1.NewGameClient(clients.MustConn(kernel.Game)), factories)
		if err != nil {
			return nil, err
		}
		svc.Log = env.Log
		v1.RegisterBillingServer(server, svc)
		d := &store.Dispatcher{DB: db, Clock: env.Clock, Deliver: svc.Deliver, Batch: 20, Lease: 30 * time.Second, MaxBackoff: 10 * time.Minute}
		env.Every(ctx, "billing.grants", time.Second, func(ctx context.Context) error { _, err := d.Pass(ctx); return err })
		env.Every(ctx, "billing.reconcile", svc.Reconciliation.Every, svc.Reconcile)
	case kernel.Chat:
		db, _ := c.res.DB(kernel.ChatData)
		v1.RegisterChatServer(server, chat.New(db, env.Clock, c.game.ChatAuthorizer, v1.NewGatewayClient(clients.MustConn(kernel.Gateway))))
	case kernel.Gateway:
		svc, err := gateway.New(gateway.Options{Config: cfg, Clock: env.Clock, Log: env.Log, Cache: c.res.Cache, ConfigVersion: c.game.Module.ConfigVersion(),
			Login: v1.NewLoginClient(clients.MustConn(kernel.Login)), World: v1.NewWorldClient(clients.MustConn(kernel.World)),
			Game: v1.NewGameClient(clients.MustConn(kernel.Game)), Billing: v1.NewBillingClient(clients.MustConn(kernel.Billing)),
			Chat: v1.NewChatClient(clients.MustConn(kernel.Chat)), Adapters: c.game.Adapters})
		if err != nil {
			return nil, err
		}
		v1.RegisterGatewayServer(server, svc)
		l, err := net.Listen("tcp", cfg.Gateway.Listen)
		if err != nil {
			return nil, fmt.Errorf("gateway listener: %w", err)
		}
		var tcp net.Listener
		if cfg.Gateway.AllowsTransport(config.TCP) {
			tcp, err = net.Listen("tcp", cfg.Gateway.TCPListen)
			if err != nil {
				_ = l.Close()
				return nil, fmt.Errorf("gateway TCP listener: %w", err)
			}
			env.Publish("gateway.tcpAddress", tcp.Addr().String())
			go func() {
				if err := svc.ServeTCP(ctx, tcp); err != nil && !errors.Is(err, net.ErrClosed) {
					env.Log.Error("gateway TCP stopped", "reason", err.Error())
				}
			}()
		}
		io := 2 * cfg.Limits.RPCTimeout.D()
		httpServer := &http.Server{Handler: svc.Handler(), ReadHeaderTimeout: 5 * time.Second, ReadTimeout: io + 5*time.Second,
			WriteTimeout: io + 5*time.Second, IdleTimeout: 2 * time.Minute, MaxHeaderBytes: 16 << 10}
		scheme := "http"
		if cfg.Gateway.TLS != nil {
			scheme = "https"
		}
		env.Publish("gateway.url", scheme+"://"+l.Addr().String())
		go func() {
			var err error
			if cfg.Gateway.TLS != nil {
				err = httpServer.ServeTLS(l, cfg.File(cfg.Gateway.TLS.Cert), cfg.File(cfg.Gateway.TLS.Key))
			} else {
				err = httpServer.Serve(l)
			}
			if err != nil && !errors.Is(err, http.ErrServerClosed) {
				env.Log.Error("gateway HTTP stopped", "reason", err.Error())
			}
		}()
		stop = func(ctx context.Context) error {
			if tcp != nil {
				_ = tcp.Close()
			}
			return errors.Join(svc.Shutdown(ctx), httpServer.Shutdown(ctx))
		}
	}
	for _, ext := range c.game.extensionsOf(c.role) {
		if ext.Register == nil {
			continue
		}
		if err := ext.Register(ctx, env, server, c.res); err != nil {
			if stop != nil {
				stopCtx, cancel := context.WithTimeout(context.Background(), cfg.Limits.ShutdownTimeout.D())
				defer cancel()
				_ = stop(stopCtx)
			}
			return nil, err
		}
	}
	return stop, nil
}

// retryStartup retries a dependency that may still be starting (a database
// container) with backoff until the startup timeout. Configuration errors
// fail fast: only connection failures are retried.
func retryStartup(ctx context.Context, c *config.Config, log *slog.Logger, what string, open func() error) error {
	deadline := time.Now().Add(c.Limits.StartupTimeout.D())
	wait := 500 * time.Millisecond
	for {
		err := open()
		if err == nil || !retryableStartup(err) || time.Now().Add(wait).After(deadline) {
			return err
		}
		log.Warn("dependency not reachable yet; retrying", "dependency", what, "reason", err.Error(), "waitMs", wait.Milliseconds())
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(wait):
		}
		wait = min(2*wait, 5*time.Second)
	}
}

func retryableStartup(err error) bool {
	msg := err.Error()
	for _, s := range []string{"unreachable", "connection refused", "i/o timeout", "no such host", "mysql error 2003"} {
		if strings.Contains(msg, s) {
			return true
		}
	}
	return false
}

func openWithRetry(ctx context.Context, c *config.Config, o kernel.Owner, log *slog.Logger) (*store.DB, error) {
	var db *store.DB
	err := retryStartup(ctx, c, log, string(o)+" store", func() error {
		var e error
		db, e = store.Open(ctx, c, o)
		return e
	})
	return db, err
}
