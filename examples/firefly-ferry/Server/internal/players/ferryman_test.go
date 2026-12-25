package players

import (
	"context"
	"flag"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/players"
	"github.com/konanw/GREA/tools/server-go/framework/stack"

	"example.com/firefly-ferry/internal/game"
)

// serve runs the whole server in this process and returns its address and the file with its secret.
func serve(t *testing.T) (url, credential string) {
	t.Helper()
	dir, secret := t.TempDir(), strings.Repeat("0123456789abcdef", 4)
	files := map[string][]byte{"companion.credential": []byte(secret), "sandbox.key": []byte(secret)}
	for name, from := range map[string]string{"server.json": "../../configs/local/server.json", "store.json": "../../../Project/Assets/Game/Content/Config/store.json"} {
		raw, err := os.ReadFile(from)
		if err != nil {
			t.Fatal(err)
		}
		files[name] = raw
	}
	for name, raw := range files {
		if err := os.WriteFile(filepath.Join(dir, name), raw, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	c, err := config.Parse(files["server.json"], dir)
	if err != nil {
		t.Fatal(err)
	}
	c.Storage.SQLite.Path, c.Storage.AutoMigrate = "data", true
	c.Login.Providers[0].CredentialFile, c.Billing.Provider.KeyFile = "companion.credential", "sandbox.key"
	c.Gateway.ClientRate, c.Gateway.ClientBurst = 1000, 4000 // all players come from one address
	g, err := game.Factory(c)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	ready, done := make(chan host.Ready, 1), make(chan error, 1)
	go func() {
		done <- stack.Run(ctx, c, g, stack.Options{Log: slog.New(slog.NewTextHandler(io.Discard, nil)), OnReady: func(r host.Ready) { ready <- r }})
	}()
	t.Cleanup(func() {
		cancel()
		if err := <-done; err != nil {
			t.Error(err)
		}
	})
	select {
	case r := <-ready:
		return r.Facts["gateway.url"], filepath.Join(dir, "companion.credential")
	case <-time.After(30 * time.Second):
		t.Fatal("not ready")
		return "", ""
	}
}

func ferrymen(t *testing.T, args ...string) (players.Game[players.Wire], error) {
	t.Helper()
	flags := flag.NewFlagSet("test", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	build := Setup(flags)
	if err := flags.Parse(args); err != nil {
		t.Fatal(err)
	}
	return build(players.Run{Seed: 1})
}

func TestFerrymenPlayOnARealServerAndGoOnAfterALostConnection(t *testing.T) {
	url, credential := serve(t)
	g, err := ferrymen(t, "-url", url, "-credential-file", credential)
	if err != nil {
		t.Fatal(err)
	}
	r, err := players.Live(t.Context(), g, players.LiveOptions{Players: 8, Group: 4, GroupEvery: time.Second, For: 12 * time.Second,
		Drop: 2, DropEvery: 2 * time.Second, SampleEvery: 2 * time.Second, Speed: 1200, Seed: 1})
	if err != nil {
		t.Fatal(err)
	}
	if len(r.Errors) != 0 || len(r.Refused) != 0 || r.Rejoins < 4 {
		t.Errorf("errors %v, refused %v, back %d", r.Errors, r.Refused, r.Rejoins)
	}
	if first := r.Steps[0]; first.Reached != 8 || first.Did["渡河"].Middle < 1 || first.Minutes.Middle < 1 {
		t.Errorf("%+v", first)
	}
	if far := r.Steps[4]; far.Reached < 6 || far.Did["渡河"].Middle < 5 {
		t.Errorf("%+v", far)
	}
	if !strings.Contains(r.Note, "不是战斗算出来的") {
		t.Error("the report does not say who decides about winning")
	}
}

func TestACrossingThatDoesNotExistCannotBecomeHarder(t *testing.T) {
	if _, err := ferrymen(t, "-harder", "11"); err == nil {
		t.Error("crossing 11")
	}
}
