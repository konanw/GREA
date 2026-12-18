package login

import (
	"context"
	"encoding/json"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"google.golang.org/grpc/codes"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

type stepClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *stepClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *stepClock) add(d time.Duration) {
	c.mu.Lock()
	c.now = c.now.Add(d)
	c.mu.Unlock()
}

func passwordService(t *testing.T, env config.Environment, options string) (*Service, *store.DB, *stepClock) {
	t.Helper()
	ctx := context.Background()
	db, err := store.OpenSQLite(ctx, filepath.Join(t.TempDir(), "login.db"), kernel.LoginData)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { db.Close() })
	clock := &stepClock{now: time.Date(2026, 12, 1, 12, 0, 0, 0, time.UTC)}
	if _, err := store.Apply(ctx, db, clock.Now().UnixMilli(), Migrations()); err != nil {
		t.Fatal(err)
	}
	cfg := &config.Config{Game: "sample", Realm: "r1", Environment: env, Login: config.LoginConfig{
		SessionTTL: config.Duration(time.Hour), FailuresPerMinute: 3, MaxSessionsPerAccount: 2,
		Providers: []config.LoginProvider{{Type: "password", Options: json.RawMessage(options)}}}}
	svc, err := New(cfg, db, clock, Builtin())
	if err != nil {
		t.Fatal(err)
	}
	return svc, db, clock
}

func register(s *Service, account, secret string) (*v1.Session, error) {
	return s.Register(context.Background(), &v1.RegisterRequest{GameId: "sample", RealmId: "r1", Provider: "password", Account: account, Credential: []byte(secret)})
}

func signIn(s *Service, account, secret string) (*v1.Session, error) {
	return s.Authenticate(context.Background(), &v1.AuthenticateRequest{GameId: "sample", RealmId: "r1", Provider: "password", Account: account, Credential: []byte(secret)})
}

func TestPasswordAccountsRegisterSignInAndValidate(t *testing.T) {
	svc, db, _ := passwordService(t, config.Development, `{"iterations": 1000}`)
	sess, err := register(svc, "Player_One", "correct horse")
	if err != nil {
		t.Fatal(err)
	}
	if sess.AccountId != "password:player_one" || !validToken(sess.AccessToken) || !validToken(sess.RefreshToken) {
		t.Fatalf("register session %+v", sess)
	}
	var stored string
	if err := db.QueryRow(`SELECT password_hash FROM grea_password_accounts WHERE name_key='player_one'`).Scan(&stored); err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(stored, "pbkdf2-sha256$1000$") || strings.Contains(stored, "correct horse") {
		t.Fatalf("stored hash %q", stored)
	}
	if _, err := register(svc, "player_one", "another secret"); kernel.Code(err) != codes.AlreadyExists {
		t.Fatalf("duplicate name (case-insensitive): %v", err)
	}
	again, err := signIn(svc, "PLAYER_ONE", "correct horse")
	if err != nil || again.AccountId != sess.AccountId || again.AccessToken == sess.AccessToken {
		t.Fatalf("sign in: %+v %v", again, err)
	}
	valid, err := svc.ValidateSession(context.Background(), &v1.ValidateSessionRequest{AccessToken: again.AccessToken})
	if err != nil || valid.AccountId != sess.AccountId {
		t.Fatalf("validate: %+v %v", valid, err)
	}
	for _, bad := range []struct{ account, secret string }{{"ab", "long enough"}, {"has space", "long enough"}, {"name", "short"}, {"name", "        "}} {
		if _, err := register(svc, bad.account, bad.secret); kernel.Code(err) != codes.InvalidArgument {
			t.Fatalf("register %q/%q: %v", bad.account, bad.secret, err)
		}
	}
	if _, err := signIn(svc, "nobody", "whatever-secret"); kernel.Code(err) != codes.Unauthenticated {
		t.Fatalf("unknown account: %v", err)
	}
}

func TestPasswordFailuresLockTheAccountForAMinute(t *testing.T) {
	svc, _, clock := passwordService(t, config.Development, `{"iterations": 1000}`)
	if _, err := register(svc, "target", "the real password"); err != nil {
		t.Fatal(err)
	}
	// Different wrong passwords each time: the per-credential key alone would never trip.
	for i, guess := range []string{"guess-one", "guess-two", "guess-three"} {
		if _, err := signIn(svc, "target", guess); kernel.Code(err) != codes.Unauthenticated {
			t.Fatalf("guess %d: %v", i, err)
		}
	}
	if _, err := signIn(svc, "target", "guess-four"); kernel.Code(err) != codes.ResourceExhausted {
		t.Fatalf("fourth guess: %v", err)
	}
	if _, err := signIn(svc, "TARGET", "the real password"); kernel.Code(err) != codes.ResourceExhausted {
		t.Fatalf("the right password is also held during the lockout: %v", err)
	}
	if _, err := signIn(svc, "other", "anything-else"); kernel.Code(err) != codes.Unauthenticated {
		t.Fatalf("another account is not locked: %v", err)
	}
	clock.add(61 * time.Second)
	if _, err := signIn(svc, "target", "the real password"); err != nil {
		t.Fatalf("after the window: %v", err)
	}
}

func TestPasswordProviderCost(t *testing.T) {
	if _, _, err := passwordServiceErr(config.Production, `{"iterations": 1000}`); err == nil || !strings.Contains(err.Error(), "600000") {
		t.Fatalf("production with a low cost: %v", err)
	}
	if _, _, err := passwordServiceErr(config.Development, `{"iterations": 10}`); err == nil {
		t.Fatal("development below the floor")
	}
	if _, _, err := passwordServiceErr(config.Production, `{"cost": 1}`); err == nil {
		t.Fatal("unknown option")
	}
	svc, _, _ := passwordService(t, config.Production, ``)
	start := time.Now()
	if _, err := register(svc, "slow", "production cost"); err != nil {
		t.Fatal(err)
	}
	if _, err := signIn(svc, "slow", "production cost"); err != nil {
		t.Fatal(err)
	}
	t.Logf("register and sign-in at %d iterations: %v", PasswordIterations, time.Since(start))
	// Hashes keep their own cost: an account made at the development cost still verifies.
	stored := (&password{iterations: 1000})
	h, _ := stored.hash([]byte("legacy password"), []byte("0123456789abcdef"))
	if !matches(h, []byte("legacy password")) || matches(h, []byte("legacy passworD")) {
		t.Fatal("recorded cost")
	}
}

func passwordServiceErr(env config.Environment, options string) (*Service, *store.DB, error) {
	cfg := &config.Config{Game: "sample", Realm: "r1", Environment: env, Login: config.LoginConfig{
		Providers: []config.LoginProvider{{Type: "password", Options: json.RawMessage(options)}}}}
	svc, err := New(cfg, nil, kernel.ClockFunc(time.Now), Builtin())
	return svc, nil, err
}

func TestRegisterNeedsARegistrar(t *testing.T) {
	svc, _, _ := passwordService(t, config.Development, `{"iterations": 1000}`)
	svc.providers["fixed"] = fixedProvider{}
	_, err := svc.Register(context.Background(), &v1.RegisterRequest{GameId: "sample", RealmId: "r1", Provider: "fixed", Account: "abc", Credential: []byte("x")})
	if kernel.Code(err) != codes.FailedPrecondition {
		t.Fatalf("register with a verifying-only provider: %v", err)
	}
}

type fixedProvider struct{}

func (fixedProvider) Type() string { return "fixed" }
func (fixedProvider) Verify(context.Context, *v1.AuthenticateRequest) (string, error) {
	return "fixed:one", nil
}
