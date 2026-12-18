package game

import (
	"context"
	"encoding/json"
	"log/slog"
	"os"
	"path/filepath"
	"testing"
	"time"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/stack"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

// TestLocalProfileScenario runs the framework's end-to-end scenario against
// the example module on the local profile (SQLite, in-process roles).
func TestLocalProfileScenario(t *testing.T) {
	dir := t.TempDir()
	secret := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	for name, body := range map[string]string{"companion.credential": secret, "sandbox.key": secret} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	raw, _ := json.Marshal(map[string]any{
		"schemaVersion": 1, "game": "__GAME__", "realm": "local", "profile": "local", "instance": "local-1",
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
	g, err := Factory(c)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	ready, done := make(chan host.Ready, 1), make(chan error, 1)
	go func() {
		done <- stack.Run(ctx, c, g, stack.Options{Log: slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelWarn})),
			OnReady: func(r host.Ready) { ready <- r }})
	}()
	var r host.Ready
	select {
	case r = <-ready:
	case err := <-done:
		t.Fatal(err)
	case <-time.After(30 * time.Second):
		t.Fatal("not ready")
	}
	call, stop := context.WithTimeout(context.Background(), time.Minute)
	defer stop()
	if _, err := testkit.Scenario(call, r.Facts["gateway.url"], &clientv1.SignInRequest{Provider: "companion", Credential: secret, Account: "a"},
		&clientv1.SignInRequest{Provider: "companion", Credential: secret, Account: "b"}); err != nil {
		t.Fatal(err)
	}
	cancel()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
}
