package stack

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"sync/atomic"
	"testing"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
)

func TestSeveralExtensionsOfOneRoleAllRegister(t *testing.T) {
	c := localConfig(t, t.TempDir())
	g := sample()
	var ran atomic.Int32
	register := func(context.Context, *host.Env, *rpc.Server, *Resources) error { ran.Add(1); return nil }
	g.Extend = map[kernel.Role]Extension{kernel.Game: {Register: register}}
	g.AddExtension(kernel.Game, "second", Extension{Register: register})
	g.AddExtension(kernel.World, "third", Extension{Register: register})
	ctx, cancel := context.WithCancel(context.Background())
	ready, done := make(chan struct{}), make(chan error, 1)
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
	cancel()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	if ran.Load() != 3 {
		t.Fatalf("extensions registered: %d", ran.Load())
	}
}

func TestStartupRetriesUnreachableDependenciesOnly(t *testing.T) {
	c := localConfig(t, t.TempDir())
	log := slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelError}))
	calls := 0
	err := retryStartup(context.Background(), c, log, "db", func() error {
		calls++
		if calls < 3 {
			return errors.New("connect game store: database unreachable")
		}
		return nil
	})
	if err != nil || calls != 3 {
		t.Fatalf("retry: %v after %d calls", err, calls)
	}
	calls = 0
	err = retryStartup(context.Background(), c, log, "db", func() error { calls++; return errors.New("parse game DSN: invalid format") })
	if err == nil || calls != 1 {
		t.Fatalf("configuration errors fail fast: %v after %d calls", err, calls)
	}
}
