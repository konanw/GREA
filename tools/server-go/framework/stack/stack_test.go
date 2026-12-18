package stack

import (
	"context"
	"encoding/json"
	"errors"
	"strings"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
	"github.com/konanw/GREA/tools/server-go/framework/store"
	"log/slog"
	"os"
	"path/filepath"
	"testing"
	"time"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/services/chat"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

func localConfig(t *testing.T, dir string) *config.Config {
	t.Helper()
	write := func(name, content string) {
		if _, err := os.Stat(filepath.Join(dir, name)); err == nil {
			return
		}
		if err := os.WriteFile(filepath.Join(dir, name), []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	write("companion.credential", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
	write("sandbox.key", "fedcba9876543210fedcba9876543210")
	raw, _ := json.Marshal(map[string]any{
		"schemaVersion": 1, "game": "sample", "realm": "local", "profile": "local", "instance": "local-1",
		"gateway": map[string]any{"listen": "127.0.0.1:0"},
		"storage": map[string]any{"driver": "sqlite", "sqlite": map[string]any{"path": "data"}, "autoMigrate": true},
		"cache":   map[string]any{"driver": "memory"},
		"login":   map[string]any{"providers": []any{map[string]any{"type": "companion", "credentialFile": "companion.credential"}}},
		"billing": map[string]any{"provider": map[string]any{"type": "sandbox", "keyFile": "sandbox.key", "options": map[string]any{"autoPay": true}}},
	})
	c, err := config.Parse(raw, dir)
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func sample() Game[*testkit.CounterState] {
	m := testkit.Counter{Game: "sample", Version: "v1"}
	return Game[*testkit.CounterState]{Module: m, Purchases: m, ChatAuthorizer: chat.RealmChannel{}}
}

func start(t *testing.T, c *config.Config) (string, func()) {
	t.Helper()
	facts, stop := startWithFacts(t, c, sample())
	return facts["gateway.url"], stop
}

func startWithFacts(t *testing.T, c *config.Config, g Game[*testkit.CounterState]) (map[string]string, func()) {
	t.Helper()
	ctx, cancel := context.WithCancel(context.Background())
	ready := make(chan host.Ready, 1)
	done := make(chan error, 1)
	go func() {
		done <- Run(ctx, c, g, Options{Log: slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelWarn})),
			OnReady: func(r host.Ready) { ready <- r }})
	}()
	select {
	case r := <-ready:
		return r.Facts, func() {
			cancel()
			if err := <-done; err != nil {
				t.Errorf("stack stopped with %v", err)
			}
		}
	case err := <-done:
		t.Fatalf("stack failed: %v", err)
	case <-time.After(20 * time.Second):
		t.Fatal("stack not ready")
	}
	return nil, nil
}

func TestLocalProfileEndToEndAndRestart(t *testing.T) {
	dir := t.TempDir()
	c := localConfig(t, dir)
	base, stop := start(t, c)
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	cred := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	signIn := &clientv1.SignInRequest{Provider: "companion", Credential: cred, Account: "profile-a"}
	other := &clientv1.SignInRequest{Provider: "companion", Credential: cred, Account: "profile-b"}
	player, err := testkit.Scenario(ctx, base, signIn, other)
	if err != nil {
		t.Fatal(err)
	}
	// Wrong credential is refused.
	bad := testkit.NewClient(base)
	if err := bad.Call(ctx, "SignIn", &clientv1.SignInRequest{Provider: "companion", Credential: "wrong-credential-wrong-credential", Account: "x"}, &clientv1.SignInReply{}); testkit.Code(err) != "UNAUTHENTICATED" {
		t.Fatalf("bad credential: %v", err)
	}
	stop()

	// Cold start on the same data directory: the player and its state remain.
	base, stop = start(t, localConfig(t, dir))
	defer stop()
	if err := testkit.ScenarioAfterRestart(ctx, base, signIn, player, 105); err != nil {
		t.Fatal(err)
	}
	if _, err := testkit.Scenario(ctx, base, signIn, nil); err != nil {
		t.Fatalf("second run on the same player: %v", err)
	}
}

func TestOwnerMigrationsAndGameExtensionCommands(t *testing.T) {
	dir := t.TempDir()
	c := localConfig(t, dir)
	g := sample()
	g.OwnerMigrations = map[kernel.Owner][]store.Set{kernel.WorldData: {{Namespace: "sample.world", Migrations: []store.Migration{
		{Version: 1, Name: "ranks", Statements: []string{"CREATE TABLE sample_ranks (id INT NOT NULL, PRIMARY KEY (id)){table}"}}}}}}
	executed := make(chan *v1.CommandResult, 1)
	g.Extend = map[kernel.Role]Extension{kernel.Game: {Register: func(ctx context.Context, _ *host.Env, _ *rpc.Server, r *Resources) error {
		if r.Commands == nil {
			return errors.New("game extensions need Commands")
		}
		go func() {
			payload, _ := anypb.New(wrapperspb.Int64(7))
			res, err := r.Commands.Execute(ctx, command.Call{Player: &v1.PlayerRef{GameId: "sample", RealmId: "local", PlayerId: strings.Repeat("c", 32)}, AccountID: "ext", RouteEpoch: 1 << 40},
				&v1.Command{OperationId: kernel.NewID(), Kind: "add", ExpectedRevision: proto.Uint64(0), ConfigVersion: r.Commands.ConfigVersion(), Payload: payload})
			if err != nil {
				res = &v1.CommandResult{Code: err.Error()}
			}
			executed <- res
		}()
		world, err := r.DB(kernel.GameData)
		_ = world
		return err
	}}}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	ready := make(chan struct{})
	go func() {
		done <- Run(ctx, c, g, Options{Log: slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelWarn})),
			OnReady: func(host.Ready) { close(ready) }})
	}()
	select {
	case <-ready:
	case err := <-done:
		t.Fatal(err)
	case <-time.After(20 * time.Second):
		t.Fatal("not ready")
	}
	select {
	case res := <-executed:
		if res.Code != command.Applied {
			t.Fatalf("extension command: %v", res)
		}
	case err := <-done:
		t.Fatal(err)
	case <-time.After(20 * time.Second):
		t.Fatal("extension did not run")
	}
	cancel()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	db, err := store.OpenSQLite(context.Background(), filepath.Join(dir, "data", "world.sqlite3"), kernel.WorldData)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	if ok, err := store.Exists(context.Background(), db, "SELECT 1 FROM sqlite_master WHERE name='sample_ranks'"); !ok || err != nil {
		t.Fatalf("world table missing: %v", err)
	}
}

func TestPasswordAccountsOverTheClientProtocol(t *testing.T) {
	dir := t.TempDir()
	c := localConfig(t, dir)
	c.Login.Providers = append(c.Login.Providers, config.LoginProvider{Type: "password"})
	base, stop := start(t, c)
	defer stop()
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	client := testkit.NewClient(base)
	var registered clientv1.SignInReply
	if err := client.Call(ctx, "Register", &clientv1.RegisterRequest{Provider: "password", Account: "Hero.01", Credential: "s3cret-pass"}, &registered); err != nil {
		t.Fatal(err)
	}
	if registered.AccountId != "password:hero.01" || len(registered.AccessToken) != 64 || registered.RealmId != "local" {
		t.Fatalf("register reply %+v", &registered)
	}
	if err := client.Call(ctx, "Register", &clientv1.RegisterRequest{Provider: "password", Account: "hero.01", Credential: "other-pass"}, &clientv1.SignInReply{}); testkit.Code(err) != "ABORTED" {
		t.Fatalf("taken name: %v", err)
	}
	if err := client.Call(ctx, "SignIn", &clientv1.SignInRequest{Provider: "password", Account: "hero.01", Credential: "wrong-pass"}, &clientv1.SignInReply{}); testkit.Code(err) != "UNAUTHENTICATED" {
		t.Fatalf("wrong password: %v", err)
	}
	if err := client.Call(ctx, "Register", &clientv1.RegisterRequest{Provider: "companion", Account: "x", Credential: "y"}, &clientv1.SignInReply{}); testkit.Code(err) != "FAILED_PRECONDITION" {
		t.Fatalf("register with companion: %v", err)
	}
	// A password session drives the ordinary command path.
	if _, err := testkit.Scenario(ctx, base, &clientv1.SignInRequest{Provider: "password", Account: "HERO.01", Credential: "s3cret-pass"}, nil); err != nil {
		t.Fatal(err)
	}
}
