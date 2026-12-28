package players

import (
	"bytes"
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
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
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
	return build(players.Run{Seed: 1, Clock: kernel.SystemClock})
}

const table = "../../../Project/Assets/Game/Content/Config/store.json"

func fast(t *testing.T, o players.FastOptions, args ...string) *players.Report {
	t.Helper()
	flags := flag.NewFlagSet("test", flag.ContinueOnError)
	build := Setup(flags)
	if err := flags.Parse(append(args, "-store", table)); err != nil {
		t.Fatal(err)
	}
	clock := players.NewVirtual(o)
	g, err := build(players.Run{Seed: o.Seed, Fast: true, Clock: clock})
	if err != nil {
		t.Fatal(err)
	}
	r, err := players.Fast(t.Context(), g, clock, o)
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestAWeekWithoutAServerIsTheSameTwice(t *testing.T) {
	o := players.FastOptions{Players: 30, For: 7 * 24 * time.Hour, Drop: 1, DropEvery: 5 * time.Hour, SampleEvery: 28 * time.Hour, Seed: 3}
	first, second := fast(t, o, "-sitting", "40m"), fast(t, o, "-sitting", "40m")
	if !bytes.Equal(first.JSON(), second.JSON()) {
		t.Error("one seed, two reports")
	}
	if last := first.Steps[len(first.Steps)-1]; last.Reached != 30 || len(first.Errors)+len(first.Refused) != 0 || first.Seconds != 7*24*3600 {
		t.Errorf("%+v, errors %v, refused %v", last, first.Errors, first.Refused)
	}
	// Everybody plays in the first hour of each day; four hours later nobody is there.
	if now := first.Samples[0]; now.Online != 0 || now.Seconds != 28*3600 || now.Acts < 1000 {
		t.Errorf("%+v", first.Samples)
	}
}

func TestTheReportFindsTheHarderCrossing(t *testing.T) {
	o := players.FastOptions{Players: 80, For: 8 * time.Hour, Seed: 1}
	before, after := fast(t, o), fast(t, o, "-harder", "7")
	for n := range crossings {
		was, is := before.Steps[n].Own.Did["渡河"].Middle, after.Steps[n].Own.Did["渡河"].Middle
		if harder := is >= was*1.5 && is >= was+1; harder != (n+1 == 7) {
			t.Errorf("crossing %d took %v attempts and now %v", n+1, was, is)
		}
	}
}

func TestFerrymenPlayOnARealServerAndGoOnAfterALostConnection(t *testing.T) {
	play := func(seconds time.Duration) (*players.Report, error) {
		url, credential := serve(t)
		g, err := ferrymen(t, "-url", url, "-credential-file", credential)
		if err != nil {
			t.Fatal(err)
		}
		return players.Live(t.Context(), g, players.LiveOptions{Players: 8, Group: 4, GroupEvery: time.Second, For: seconds * time.Second,
			Drop: 2, DropEvery: 2 * time.Second, SampleEvery: 2 * time.Second, Speed: 1200, Seed: 1})
	}
	r, err := play(12)
	if err == nil && (r.Steps[0].Reached < 8 || r.Steps[4].Reached < 6 || r.Rejoins < 4) {
		t.Logf("a slow computer: %d and %d got there and %d came back in 12 seconds, once more with 40", r.Steps[0].Reached, r.Steps[4].Reached, r.Rejoins)
		r, err = play(40)
	}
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
