package stack

import (
	"bufio"
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

func TestCompanionReadyLineCredentialAndSingleInstance(t *testing.T) {
	bundle, data := t.TempDir(), t.TempDir()
	server := `{"schemaVersion":1,"game":"sample","realm":"local","profile":"local","instance":"local-1",
 "gateway":{"listen":"127.0.0.1:0","transports":["websocket","tcp"],"tcpListen":"127.0.0.1:0"},
 "storage":{"driver":"sqlite","sqlite":{"path":"unused"}},
 "cache":{"driver":"memory"},
 "login":{"providers":[{"type":"companion","credentialFile":"unused"}]},
 "billing":{"provider":{"type":"sandbox","keyFile":"unused","options":{"autoPay":true}}}}`
	if err := os.WriteFile(filepath.Join(bundle, "server.json"), []byte(server), 0o644); err != nil {
		t.Fatal(err)
	}
	pr, pw := io.Pipe()
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() {
		done <- RunCompanion(ctx, Static(sample()), CompanionOptions{Bundle: bundle, Data: data, Ready: pw})
	}()
	lines := bufio.NewScanner(pr)
	got := make(chan CompanionReady, 1)
	go func() {
		for lines.Scan() {
			if line, ok := strings.CutPrefix(lines.Text(), ReadyPrefix); ok {
				var r CompanionReady
				_ = json.Unmarshal([]byte(line), &r)
				got <- r
				return
			}
		}
	}()
	var ready CompanionReady
	select {
	case ready = <-got:
	case err := <-done:
		t.Fatalf("companion failed: %v", err)
	case <-time.After(20 * time.Second):
		t.Fatal("no ready line")
	}
	secret, err := os.ReadFile(ready.CredentialFile)
	if err != nil || len(secret) != 64 {
		t.Fatalf("credential file: %v", err)
	}
	if info, _ := os.Stat(ready.CredentialFile); info.Mode().Perm() != 0o600 {
		t.Fatalf("credential mode %v", info.Mode())
	}
	// A second companion on the same data directory is refused.
	if err := RunCompanion(context.Background(), Static(sample()), CompanionOptions{Bundle: bundle, Data: data, Ready: io.Discard}); err == nil || !strings.Contains(err.Error(), "already") {
		t.Fatalf("second companion: %v", err)
	}
	c, cancelCall := context.WithTimeout(context.Background(), time.Minute)
	defer cancelCall()
	signIn := &clientv1.SignInRequest{Provider: "companion", Credential: string(secret), Account: "me"}
	player, err := testkit.Scenario(c, ready.URL, signIn, nil)
	if err != nil {
		t.Fatal(err)
	}
	client := testkit.NewClient(ready.URL)
	var session clientv1.SignInReply
	if err := client.Call(c, "SignIn", signIn, &session); err != nil {
		t.Fatal(err)
	}
	client.Token = session.AccessToken
	sock, err := client.ConnectTCP(c, ready.TCPAddress, player)
	if err != nil {
		t.Fatalf("TCP at companion ready address %q: %v", ready.TCPAddress, err)
	}
	defer sock.Close()
	cancel()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	pw.Close()
}

func TestCompanionRunsOnTheTestClockAndOtherStartsRefuseIt(t *testing.T) {
	bundle, data := t.TempDir(), t.TempDir()
	server := `{"schemaVersion":1,"game":"sample","realm":"local","profile":"local","instance":"local-1",
 "gateway":{"listen":"127.0.0.1:0"},"storage":{"driver":"sqlite","sqlite":{"path":"unused"}},"cache":{"driver":"memory"},
 "login":{"providers":[{"type":"companion","credentialFile":"unused"}]},
 "billing":{"provider":{"type":"sandbox","keyFile":"unused","options":{"autoPay":true}}}}`
	if err := os.WriteFile(filepath.Join(bundle, "server.json"), []byte(server), 0o644); err != nil {
		t.Fatal(err)
	}
	t.Setenv(kernel.TestClockEnv, "offset:72h")
	if err := Run(context.Background(), &config.Config{Game: "sample"}, sample(), Options{}); err == nil ||
		!strings.Contains(err.Error(), kernel.TestClockEnv) {
		t.Fatalf("a start without the companion clock accepted the test clock: %v", err)
	}
	pr, pw := io.Pipe()
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() {
		done <- RunCompanion(ctx, Static(sample()), CompanionOptions{Bundle: bundle, Data: data, Ready: pw,
			Log: slog.New(slog.NewTextHandler(io.Discard, nil))})
	}()
	line, err := bufio.NewReader(pr).ReadString('\n')
	if err != nil {
		t.Fatal(err)
	}
	var ready CompanionReady
	if err := json.Unmarshal([]byte(strings.TrimPrefix(line, ReadyPrefix)), &ready); err != nil {
		t.Fatal(err)
	}
	if ready.ClockOffsetSeconds != (72 * time.Hour).Seconds() {
		t.Fatalf("ready line reports a shift of %v s", ready.ClockOffsetSeconds)
	}
	secret, err := os.ReadFile(ready.CredentialFile)
	if err != nil {
		t.Fatal(err)
	}
	c, cancelCall := context.WithTimeout(context.Background(), time.Minute)
	defer cancelCall()
	client := testkit.NewClient(ready.URL)
	signIn := &clientv1.SignInRequest{Provider: "companion", Credential: string(secret), Account: "me"}
	var session clientv1.SignInReply
	if err := client.Call(c, "SignIn", signIn, &session); err != nil {
		t.Fatal(err)
	}
	if left := time.Until(session.ExpiresAt.AsTime()); left < 72*time.Hour {
		t.Fatalf("session issued on the wall clock: expires in %s", left)
	}
	// A whole signed-in scenario works on shifted time.
	if _, err := testkit.Scenario(c, ready.URL, signIn, nil); err != nil {
		t.Fatal(err)
	}
	cancel()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	pw.Close()
}
