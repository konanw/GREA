package stack

import (
	"context"
	"database/sql"
	"encoding/json"
	"log/slog"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	_ "github.com/go-sql-driver/mysql"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

// GREA_TEST_REDIS is host:port of a disposable Redis server.
const redisEnv = "GREA_TEST_REDIS"

type serverEnv struct {
	dir    string
	owners map[string]any
	redis  string
	token  string
}

// prepareServer creates one database per owner on the test MySQL server and
// writes the credential files a server profile needs.
func prepareServer(t *testing.T) serverEnv {
	admin, redis := os.Getenv(testkit.MySQLDSNEnv), os.Getenv(redisEnv)
	if admin == "" || redis == "" {
		t.Skip("set " + testkit.MySQLDSNEnv + " and " + redisEnv + " to run server profile tests")
	}
	dir := t.TempDir()
	root, err := sql.Open("mysql", admin)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	suffix := kernel.NewID()[:10]
	owners := map[string]any{}
	for _, o := range []string{"login", "world", "game", "billing", "chat"} {
		db := "grea_" + o + "_" + suffix
		if _, err := root.Exec("CREATE DATABASE " + db + " CHARACTER SET utf8mb4 COLLATE utf8mb4_bin"); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			r, err := sql.Open("mysql", admin)
			if err == nil {
				_, _ = r.Exec("DROP DATABASE " + db)
				r.Close()
			}
		})
		file := filepath.Join(dir, o+".dsn")
		if err := os.WriteFile(file, []byte(strings.TrimSuffix(admin, "/")+"/"+db), 0o600); err != nil {
			t.Fatal(err)
		}
		owners[o] = map[string]any{"dsnFile": file}
	}
	token := kernel.NewID() + kernel.NewID()
	tokens := token + " player-a\n" + strings.Repeat("b", 64) + " player-b\n"
	if err := os.WriteFile(filepath.Join(dir, "devtokens"), []byte(tokens), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "sandbox.key"), []byte(kernel.NewID()+kernel.NewID()), 0o600); err != nil {
		t.Fatal(err)
	}
	return serverEnv{dir: dir, owners: owners, redis: redis, token: token}
}

func (e serverEnv) base(profile, instance string) map[string]any {
	return map[string]any{
		"schemaVersion": 1, "game": "sample", "realm": "r1", "profile": profile, "environment": "development", "instance": instance,
		"gateway": map[string]any{"listen": "127.0.0.1:0"},
		"storage": map[string]any{"driver": "mysql", "mysql": e.owners},
		"cache":   map[string]any{"driver": "redis", "redis": map[string]any{"endpoint": e.redis, "prefix": "grea-test:" + kernel.NewID()[:8] + ":"}},
		"login":   map[string]any{"providers": []any{map[string]any{"type": "devtoken", "credentialFile": filepath.Join(e.dir, "devtokens")}}},
		"billing": map[string]any{"provider": map[string]any{"type": "sandbox", "keyFile": filepath.Join(e.dir, "sandbox.key"), "options": map[string]any{"autoPay": true}}},
	}
}

func parse(t *testing.T, v map[string]any, dir string) *config.Config {
	t.Helper()
	raw, _ := json.Marshal(v)
	c, err := config.Parse(raw, dir)
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func runStack(t *testing.T, c *config.Config) (chan host.Ready, func()) {
	ctx, cancel := context.WithCancel(context.Background())
	ready := make(chan host.Ready, 1)
	done := make(chan error, 1)
	go func() {
		done <- Run(ctx, c, sample(), Options{Log: slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelWarn})),
			OnReady: func(r host.Ready) { ready <- r }})
	}()
	return ready, func() {
		cancel()
		select {
		case err := <-done:
			if err != nil {
				t.Errorf("%s stopped with %v", c.Instance, err)
			}
		case <-time.After(20 * time.Second):
			t.Errorf("%s did not stop", c.Instance)
		}
	}
}

func (e serverEnv) signIns() (*clientv1.SignInRequest, *clientv1.SignInRequest) {
	return &clientv1.SignInRequest{Provider: "devtoken", Credential: e.token}, &clientv1.SignInRequest{Provider: "devtoken", Credential: strings.Repeat("b", 64)}
}

func TestSingleProfileMySQLRedis(t *testing.T) {
	e := prepareServer(t)
	c := parse(t, e.base("single", "single-1"), e.dir)
	// A server never migrates on start: it refuses to run with pending migrations.
	err := Run(context.Background(), c, sample(), Options{Log: slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelError}))})
	if err == nil || !strings.Contains(err.Error(), "pending migrations") {
		t.Fatalf("start with pending migrations: %v", err)
	}
	if err := Migrate(context.Background(), c, sample(), slog.Default()); err != nil {
		t.Fatal(err)
	}
	ready, stop := runStack(t, c)
	var r host.Ready
	select {
	case r = <-ready:
	case <-time.After(30 * time.Second):
		t.Fatal("single stack not ready")
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	a, b := e.signIns()
	player, err := testkit.Scenario(ctx, r.Facts["gateway.url"], a, b)
	if err != nil {
		t.Fatal(err)
	}
	stop()
	ready, stop = runStack(t, c)
	defer stop()
	select {
	case r = <-ready:
	case <-time.After(30 * time.Second):
		t.Fatal("single stack not ready after restart")
	}
	if err := testkit.ScenarioAfterRestart(ctx, r.Facts["gateway.url"], a, player, 105); err != nil {
		t.Fatal(err)
	}
}

func freeAddr(t *testing.T) string {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	return l.Addr().String()
}

func TestDistributedProfileMutualTLS(t *testing.T) {
	e := prepareServer(t)
	pki := filepath.Join(e.dir, "pki")
	instances := map[kernel.Role]string{}
	for _, r := range kernel.Roles {
		instances[r] = string(r) + "-1"
	}
	if err := rpc.DevPKI(pki, instances, time.Hour); err != nil {
		t.Fatal(err)
	}
	addrs := map[kernel.Role]string{}
	for _, r := range kernel.Roles {
		addrs[r] = freeAddr(t)
	}
	prefix := "grea-test:" + kernel.NewID()[:8] + ":"
	configs := map[kernel.Role]*config.Config{}
	for _, r := range kernel.Roles {
		v := e.base("distributed", instances[r])
		v["roles"] = []string{string(r)}
		v["cache"].(map[string]any)["redis"].(map[string]any)["prefix"] = prefix
		peers := map[string]any{}
		for _, other := range kernel.Roles {
			if other != r {
				peers[string(other)] = addrs[other]
			}
		}
		v["transport"] = map[string]any{"mode": "mtls", "listen": addrs[r], "peers": peers,
			"tls": map[string]any{"ca": filepath.Join(pki, "ca.pem"), "cert": filepath.Join(pki, string(r)+".pem"), "key": filepath.Join(pki, string(r)+"-key.pem")}}
		configs[r] = parse(t, v, e.dir)
		if err := Migrate(context.Background(), configs[r], sample(), slog.Default()); err != nil {
			t.Fatal(err)
		}
	}
	// Start the six processes in reverse order: each one waits for the
	// remote roles it requires.
	var gatewayURL string
	var stops []func()
	readies := map[kernel.Role]chan host.Ready{}
	for i := len(kernel.Roles) - 1; i >= 0; i-- {
		r := kernel.Roles[i]
		ready, stop := runStack(t, configs[r])
		readies[r], stops = ready, append(stops, stop)
	}
	defer func() {
		for _, stop := range stops {
			stop()
		}
	}()
	for _, r := range kernel.Roles {
		select {
		case got := <-readies[r]:
			if r == kernel.Gateway {
				gatewayURL = got.Facts["gateway.url"]
			}
		case <-time.After(45 * time.Second):
			t.Fatalf("%s not ready", r)
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	a, b := e.signIns()
	if _, err := testkit.Scenario(ctx, gatewayURL, a, b); err != nil {
		t.Fatal(err)
	}
	// From chat's identity every other listener refuses plaintext, a client without a certificate and a
	// method chat may not call (the `probe` subcommand runs this against a deployment).
	for _, target := range kernel.Roles {
		if target == kernel.Chat {
			continue
		}
		results, err := rpc.ProbeIsolation(ctx, configs[kernel.Chat], target)
		if err != nil {
			t.Fatalf("probe %s: %v %+v", target, err, results)
		}
		if target != kernel.Gateway && results[len(results)-1].Check != "unauthorized-method" {
			t.Fatalf("probe %s found no method chat may not call: %+v", target, results)
		}
	}
}
