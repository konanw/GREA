package host

import (
	"context"
	"encoding/json"
	"log/slog"
	"net"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
	"google.golang.org/grpc/test/bufconn"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
)

type stub struct {
	role  kernel.Role
	log   *[]string
	mu    *sync.Mutex
	login bool
}

func (s stub) Role() kernel.Role { return s.role }
func (s stub) Start(ctx context.Context, env *Env, server *rpc.Server) (func(context.Context) error, error) {
	s.mu.Lock()
	*s.log = append(*s.log, "start "+string(s.role))
	s.mu.Unlock()
	if s.login {
		v1.RegisterLoginServer(server, v1.UnimplementedLoginServer{})
	}
	return func(context.Context) error {
		s.mu.Lock()
		*s.log = append(*s.log, "stop "+string(s.role))
		s.mu.Unlock()
		return nil
	}, nil
}

func localConfig(t *testing.T) *config.Config {
	raw, _ := json.Marshal(map[string]any{
		"schemaVersion": 1, "game": "sample", "realm": "local", "profile": "local", "instance": "local-1",
		"gateway": map[string]any{"listen": "127.0.0.1:0"},
		"storage": map[string]any{"driver": "sqlite", "sqlite": map[string]any{"path": "x.sqlite3"}},
		"cache":   map[string]any{"driver": "memory"},
		"login":   map[string]any{"providers": []any{map[string]any{"type": "companion", "credentialFile": "c"}}},
	})
	c, err := config.Parse(raw, t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func TestInProcessStackOrderPolicyAndShutdown(t *testing.T) {
	c := localConfig(t)
	network := rpc.NewInProcess(c.Instance)
	var events []string
	var mu sync.Mutex
	var comps []Component
	for _, r := range kernel.Roles {
		comps = append(comps, stub{role: r, log: &events, mu: &mu, login: r == kernel.Login})
	}
	ctx, cancel := context.WithCancel(context.Background())
	ready := make(chan *Env, 1)
	var env *Env
	done := make(chan error, 1)
	go func() {
		done <- Run(ctx, Options{Config: c, Network: network, Log: slog.New(slog.NewTextHandler(os.Stderr, nil)), Components: comps,
			Prepare: func(_ context.Context, e *Env) error { env = e; return nil },
			OnReady: func(Ready) { ready <- env }})
	}()
	var e *Env
	select {
	case e = <-ready:
	case err := <-done:
		t.Fatalf("stack failed: %v", err)
	case <-time.After(10 * time.Second):
		t.Fatal("stack not ready")
	}

	// The gateway may call login; the game may not call Authenticate.
	call := func(from kernel.Role) codes.Code {
		_, err := v1.NewLoginClient(e.Clients(from).MustConn(kernel.Login)).Authenticate(context.Background(), &v1.AuthenticateRequest{})
		return status.Code(err)
	}
	if got := call(kernel.Gateway); got != codes.Unimplemented {
		t.Fatalf("gateway → login: %v", got)
	}
	if got := call(kernel.Game); got != codes.PermissionDenied {
		t.Fatalf("game → login.Authenticate: %v", got)
	}

	// A connection that claims to be the gateway without the process secret is rejected.
	target, opts, _ := network.DialOptions(kernel.Login)
	_ = opts
	forged, err := grpc.NewClient(target, grpc.WithContextDialer(func(ctx context.Context, _ string) (net.Conn, error) {
		l, _ := network.Listen(kernel.Login)
		return l.(*bufconn.Listener).DialContext(ctx)
	}), grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		t.Fatal(err)
	}
	defer forged.Close()
	fctx := withClaim(context.Background(), "gateway")
	if _, err := v1.NewLoginClient(forged).Authenticate(fctx, &v1.AuthenticateRequest{}); status.Code(err) != codes.Unauthenticated {
		t.Fatalf("forged caller: %v", err)
	}

	cancel()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	want := []string{"start login", "start world", "start game", "start billing", "start chat", "start gateway",
		"stop gateway", "stop chat", "stop billing", "stop game", "stop world", "stop login"}
	mu.Lock()
	defer mu.Unlock()
	if len(events) != len(want) {
		t.Fatalf("events %v", events)
	}
	for i := range want {
		if events[i] != want[i] {
			t.Fatalf("events %v", events)
		}
	}
}

type failing struct{ stub }

func (f failing) Start(context.Context, *Env, *rpc.Server) (func(context.Context) error, error) {
	return nil, os.ErrPermission
}

func TestStartFailureStopsStartedRoles(t *testing.T) {
	c := localConfig(t)
	var events []string
	var mu sync.Mutex
	var comps []Component
	for _, r := range kernel.Roles {
		s := stub{role: r, log: &events, mu: &mu}
		if r == kernel.Billing {
			comps = append(comps, failing{s})
			continue
		}
		comps = append(comps, s)
	}
	err := Run(context.Background(), Options{Config: c, Network: rpc.NewInProcess(c.Instance), Components: comps})
	if err == nil {
		t.Fatal("expected failure")
	}
	mu.Lock()
	defer mu.Unlock()
	want := []string{"start login", "start world", "start game", "stop game", "stop world", "stop login"}
	if len(events) != len(want) {
		t.Fatalf("events %v", events)
	}
	for i := range want {
		if events[i] != want[i] {
			t.Fatalf("events %v", events)
		}
	}
}

func TestMutualTLSIdentityAndPolicy(t *testing.T) {
	dir := t.TempDir()
	if err := rpc.DevPKI(dir, map[kernel.Role]string{kernel.Login: "login-1", kernel.Gateway: "gateway-1", kernel.Game: "game-1"}, time.Hour); err != nil {
		t.Fatal(err)
	}
	free := func() string {
		l, _ := net.Listen("tcp", "127.0.0.1:0")
		defer l.Close()
		return l.Addr().String()
	}
	loginAddr := free()
	mk := func(role kernel.Role, listen string) *config.Config {
		c := &config.Config{SchemaVersion: 1, Game: "sample", Realm: "r", Profile: config.Distributed, Instance: string(role) + "-1",
			Roles: []kernel.Role{role}, Transport: config.Transport{Mode: "mtls", Listen: listen,
				TLS:   &config.TLSFiles{CA: filepath.Join(dir, "ca.pem"), Cert: filepath.Join(dir, string(role)+".pem"), Key: filepath.Join(dir, string(role)+"-key.pem")},
				Peers: map[kernel.Role]string{kernel.Login: loginAddr}},
			Limits: config.Limits{RPCTimeout: config.Duration(2 * time.Second), MaxConcurrentRPC: 8, MaxMessageBytes: 1 << 20}}
		return c
	}
	serverNet, err := rpc.NewMutualTLS(mk(kernel.Login, loginAddr))
	if err != nil {
		t.Fatal(err)
	}
	srv := rpc.NewServer(rpc.ServerOptions{Role: kernel.Login, Network: serverNet, Policy: rpc.DefaultPolicy(kernel.Login),
		Log: slog.New(slog.NewTextHandler(os.Stderr, nil)), MaxConcurrent: 8, MaxMessage: 1 << 20, Timeout: time.Second})
	v1.RegisterLoginServer(srv, v1.UnimplementedLoginServer{})
	l, err := serverNet.Listen(kernel.Login)
	if err != nil {
		t.Fatal(err)
	}
	go srv.Serve(l)
	defer srv.Stop()

	call := func(role kernel.Role) codes.Code {
		n, err := rpc.NewMutualTLS(mk(role, free()))
		if err != nil {
			t.Fatal(err)
		}
		clients := rpc.NewClients(role, n, 2*time.Second, 1<<20)
		defer clients.Close()
		_, err = v1.NewLoginClient(clients.MustConn(kernel.Login)).Authenticate(context.Background(), &v1.AuthenticateRequest{})
		return status.Code(err)
	}
	if got := call(kernel.Gateway); got != codes.Unimplemented {
		t.Fatalf("gateway over mTLS: %v", got)
	}
	if got := call(kernel.Game); got != codes.PermissionDenied {
		t.Fatalf("game over mTLS: %v", got)
	}
	// A client without a certificate cannot even connect.
	plain, _ := grpc.NewClient("passthrough:///"+loginAddr, grpc.WithTransportCredentials(insecure.NewCredentials()))
	defer plain.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	if _, err := v1.NewLoginClient(plain).Authenticate(withClaim(ctx, "gateway"), &v1.AuthenticateRequest{}); err == nil {
		t.Fatal("plaintext client must fail")
	}
}
