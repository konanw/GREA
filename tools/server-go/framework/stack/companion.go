package stack

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"time"

	"github.com/gofrs/flock"

	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// ReadyPrefix starts the single stdout line a companion prints when it
// serves. The rest of the line is the JSON of CompanionReady.
const ReadyPrefix = "GREA_SERVER_READY "

// companionDatabases is where a companion keeps its databases in its data directory.
const companionDatabases = "db"

// CompanionReady tells the launching client how to connect.
type CompanionReady struct {
	URL            string `json:"url"`
	TCPAddress     string `json:"tcpAddress,omitempty"`
	ConfigVersion  string `json:"configVersion"`
	Realm          string `json:"realm"`
	CredentialFile string `json:"credentialFile"`
	// ClockOffsetSeconds is the applied test shift (kernel.TestClockEnv), so a
	// launcher can tell that the server really runs on the clock it asked for.
	ClockOffsetSeconds float64 `json:"clockOffsetSeconds,omitempty"`
}

// CompanionOptions locate the packaged bundle and the writable profile.
type CompanionOptions struct {
	// Bundle holds server.json (a local-profile configuration) and the
	// files it references (server config bundle). Read only.
	Bundle string
	// Data is the per-player writable directory (databases, credential).
	Data string
	// Ready receives the ready line (default: stdout).
	Ready io.Writer
	Log   *slog.Logger
}

// RunCompanion runs the local profile for a client on this machine: one
// process, all six roles, SQLite in Data, gateway on a random loopback port.
// Only one companion may run per Data directory.
func RunCompanion[S any](ctx context.Context, factory Factory[S], o CompanionOptions) error {
	if !filepath.IsAbs(o.Bundle) || !filepath.IsAbs(o.Data) {
		return errors.New("bundle and data must be absolute paths")
	}
	if o.Ready == nil {
		o.Ready = os.Stdout
	}
	if o.Log == nil {
		o.Log = slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelWarn}))
	}
	if err := os.MkdirAll(o.Data, 0o700); err != nil {
		return err
	}
	lock := flock.New(filepath.Join(o.Data, "server.lock"))
	locked, err := lock.TryLock()
	if err != nil {
		return err
	}
	if !locked {
		return errors.New("another local server already uses this data directory")
	}
	defer lock.Unlock()

	raw, err := os.ReadFile(filepath.Join(o.Bundle, "server.json"))
	if err != nil {
		return fmt.Errorf("read bundled server.json: %w", err)
	}
	c, err := config.Parse(raw, o.Bundle)
	if err != nil {
		return err
	}
	if c.Profile != config.Local {
		return errors.New("the bundled server.json must use the local profile")
	}
	clock, shift, err := kernel.CompanionClock()
	if err != nil {
		return err
	}
	if shift != 0 {
		o.Log.Warn("test clock is shifted", "offset", shift.String(), "now", clock.Now().Format(time.RFC3339))
	}
	credential := filepath.Join(o.Data, "companion.credential")
	if err := ensureSecret(credential); err != nil {
		return err
	}
	c.Gateway.Listen = "127.0.0.1:0"
	c.Storage.SQLite.Path = filepath.Join(o.Data, companionDatabases)
	c.Storage.AutoMigrate = true
	for i := range c.Login.Providers {
		if c.Login.Providers[i].Type == "companion" {
			c.Login.Providers[i].CredentialFile = credential
		}
	}
	if p := c.Billing.Provider; p != nil && p.Type == "sandbox" {
		key := filepath.Join(o.Data, "sandbox.key")
		if err := ensureSecret(key); err != nil {
			return err
		}
		p.KeyFile = key
	}
	if err := c.Validate(); err != nil {
		return err
	}
	g, err := factory(c)
	if err != nil {
		return err
	}
	return Run(ctx, c, g, Options{Log: o.Log, Clock: clock, OnReady: func(r host.Ready) {
		line, _ := json.Marshal(CompanionReady{URL: r.Facts["gateway.url"], TCPAddress: r.Facts["gateway.tcpAddress"],
			ConfigVersion: g.Module.ConfigVersion(), Realm: c.Realm, CredentialFile: credential,
			ClockOffsetSeconds: shift.Seconds()})
		fmt.Fprintln(o.Ready, ReadyPrefix+string(line))
	}})
}

// ensureSecret creates a 256-bit hex secret file (mode 0600) if missing.
func ensureSecret(path string) error {
	if _, err := os.Stat(path); err == nil {
		return nil
	} else if !errors.Is(err, os.ErrNotExist) {
		return err
	}
	var b [32]byte
	if _, err := rand.Read(b[:]); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(filepath.Dir(path), ".secret-*")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	if err := tmp.Chmod(0o600); err != nil {
		tmp.Close()
		return err
	}
	if _, err := tmp.WriteString(hex.EncodeToString(b[:])); err == nil {
		err = tmp.Sync()
	}
	if cerr := tmp.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		return err
	}
	return os.Rename(tmp.Name(), path)
}
