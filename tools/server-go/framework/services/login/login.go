// Package login owns identities, sessions and player ownership. It is the
// only role that verifies credentials; every other role asks it to validate
// an access token. Tokens are random 256-bit values stored only as SHA-256.
package login

import (
	"bufio"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"database/sql"
	"encoding/hex"
	"errors"
	"os"
	"strings"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/protobuf/types/known/emptypb"
	"google.golang.org/protobuf/types/known/timestamppb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Provider verifies one kind of credential and returns a stable account key.
// Platform SDK verification (store receipts, OAuth tokens) is a Provider the
// game registers by type name.
type Provider interface {
	Type() string
	Verify(ctx context.Context, req *v1.AuthenticateRequest) (account string, err error)
}

// ProviderFactory builds a provider from its configuration entry.
type ProviderFactory func(c *config.Config, p config.LoginProvider) (Provider, error)

// Builtin returns the framework's providers.
func Builtin() map[string]ProviderFactory {
	return map[string]ProviderFactory{"companion": newCompanion, "devtoken": newDevToken, "password": newPassword}
}

func Migrations() store.Set {
	return store.Set{Namespace: "grea.login", Migrations: []store.Migration{
		{Version: 1, Name: "sessions", Statements: []string{`CREATE TABLE grea_sessions (
 session_id CHAR(32) NOT NULL,
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 account_id VARCHAR(160) NOT NULL,
 access_hash CHAR(64) NOT NULL,
 refresh_hash CHAR(64) NOT NULL,
 version BIGINT NOT NULL,
 expires_ms BIGINT NOT NULL,
 created_ms BIGINT NOT NULL,
 PRIMARY KEY (session_id)
){table}`, `CREATE UNIQUE INDEX grea_sessions_access ON grea_sessions (access_hash)`,
			`CREATE UNIQUE INDEX grea_sessions_refresh ON grea_sessions (refresh_hash)`,
			`CREATE INDEX grea_sessions_account ON grea_sessions (game_id, realm_id, account_id, created_ms)`,
			`CREATE INDEX grea_sessions_expiry ON grea_sessions (expires_ms)`}},
		{Version: 2, Name: "roles", Statements: []string{`CREATE TABLE grea_roles (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 player_id CHAR(32) NOT NULL,
 account_id VARCHAR(160) NOT NULL,
 created_ms BIGINT NOT NULL,
 PRIMARY KEY (game_id, realm_id, player_id)
){table}`, `CREATE INDEX grea_roles_account ON grea_roles (game_id, realm_id, account_id)`}},
		{Version: 3, Name: "failures", Statements: []string{`CREATE TABLE grea_login_failures (
 failure_key CHAR(64) NOT NULL,
 window_ms BIGINT NOT NULL,
 failures INT NOT NULL,
 PRIMARY KEY (failure_key)
){table}`}},
		{Version: 4, Name: "account locks", Statements: []string{`CREATE TABLE grea_account_locks (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 account_id VARCHAR(160) NOT NULL,
 PRIMARY KEY (game_id, realm_id, account_id)
){table}`}},
		{Version: 5, Name: "password accounts", Statements: []string{`CREATE TABLE grea_password_accounts (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 name_key VARCHAR(64) NOT NULL,
 name VARCHAR(64) NOT NULL,
 password_hash VARCHAR(255) NOT NULL,
 created_ms BIGINT NOT NULL,
 updated_ms BIGINT NOT NULL,
 PRIMARY KEY (game_id, realm_id, name_key)
){table}`}},
		{Version: 6, Name: "account bans", Statements: []string{`CREATE TABLE grea_account_bans (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 account_id VARCHAR(160) NOT NULL,
 until_ms BIGINT NOT NULL,
 reason VARCHAR(512) NOT NULL,
 created_ms BIGINT NOT NULL,
 PRIMARY KEY (game_id, realm_id, account_id)
){table}`}},
	}}
}

// Service implements the Login role.
type Service struct {
	v1.UnimplementedLoginServer
	cfg       *config.Config
	db        *store.DB
	clock     kernel.Clock
	providers map[string]Provider
	// MaxPlayersPerAccount bounds the players one account may own per realm.
	MaxPlayersPerAccount int
}

func New(c *config.Config, db *store.DB, clock kernel.Clock, factories map[string]ProviderFactory) (*Service, error) {
	s := &Service{cfg: c, db: db, clock: clock, providers: map[string]Provider{}, MaxPlayersPerAccount: 1}
	for _, p := range c.Login.Providers {
		f := factories[p.Type]
		if f == nil {
			return nil, errors.New("no implementation for login provider " + p.Type)
		}
		prov, err := f(c, p)
		if err != nil {
			return nil, err
		}
		if b, ok := prov.(storeBound); ok {
			b.bind(db, clock, c.Game, c.Realm)
		}
		s.providers[p.Type] = prov
	}
	return s, nil
}

func newToken() string {
	var b [32]byte
	if _, err := rand.Read(b[:]); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b[:])
}

// TokenHash is the stored form of a token.
func TokenHash(token string) string {
	h := sha256.Sum256([]byte(token))
	return hex.EncodeToString(h[:])
}

func validToken(t string) bool { return len(t) == 64 && kernel.ValidKey(t, 64) }

func (s *Service) Authenticate(ctx context.Context, q *v1.AuthenticateRequest) (*v1.Session, error) {
	if q.GameId != s.cfg.Game || q.RealmId != s.cfg.Realm {
		return nil, kernel.Invalid("game or realm not served here")
	}
	prov := s.providers[q.Provider]
	if prov == nil {
		return nil, kernel.Unavailable("identity provider not configured")
	}
	if len(q.Credential) == 0 || len(q.Credential) > 8192 || len(q.Account) > 256 {
		return nil, kernel.Invalid("credential required")
	}
	failureKeys := []string{TokenHash(q.Provider + "\x00" + q.Account + "\x00" + hex.EncodeToString(q.Credential))}
	if scoped, ok := prov.(accountScoped); ok {
		if scope, ok := scoped.failureScope(q.Account); ok {
			failureKeys = append(failureKeys, TokenHash(scope))
		}
	}
	for _, key := range failureKeys {
		if err := s.checkFailures(ctx, key); err != nil {
			return nil, err
		}
	}
	account, err := prov.Verify(ctx, q)
	if err != nil {
		if kernel.Code(err) == codes.Unauthenticated {
			for _, key := range failureKeys {
				s.recordFailure(ctx, key)
			}
		}
		return nil, kernel.Public(err)
	}
	return s.open(ctx, account)
}

// Register creates an account with a provider that keeps its own accounts and
// opens a session for it.
func (s *Service) Register(ctx context.Context, q *v1.RegisterRequest) (*v1.Session, error) {
	if q.GameId != s.cfg.Game || q.RealmId != s.cfg.Realm {
		return nil, kernel.Invalid("game or realm not served here")
	}
	prov := s.providers[q.Provider]
	if prov == nil {
		return nil, kernel.Unavailable("identity provider not configured")
	}
	registrar, ok := prov.(Registrar)
	if !ok {
		return nil, kernel.Precondition("this identity provider does not create accounts")
	}
	if len(q.Credential) == 0 || len(q.Credential) > 8192 || len(q.Account) > 256 {
		return nil, kernel.Invalid("account and credential required")
	}
	account, err := registrar.Register(ctx, q.Account, q.Credential)
	if err != nil {
		return nil, kernel.Public(err)
	}
	return s.open(ctx, account)
}

// open issues a new session for a verified account.
func (s *Service) open(ctx context.Context, account string) (*v1.Session, error) {
	if !kernel.ValidKey(account, 160) {
		return nil, kernel.Internal("provider returned an invalid account")
	}
	access, refresh := newToken(), newToken()
	out := &v1.Session{SessionId: kernel.NewID(), AccountId: account, AccessToken: access, RefreshToken: refresh, Version: 1}
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		if err := refuseBanned(ctx, tx, s.cfg.Game, s.cfg.Realm, account); err != nil {
			return err
		}
		expires := tx.Now.Add(s.cfg.Login.SessionTTL.D())
		out.ExpiresAt = timestamppb.New(expires)
		if _, err := tx.ExecContext(ctx, `INSERT INTO grea_sessions(session_id, game_id, realm_id, account_id, access_hash, refresh_hash, version, expires_ms, created_ms)
 VALUES(?,?,?,?,?,?,1,?,?)`, out.SessionId, s.cfg.Game, s.cfg.Realm, account, TokenHash(access), TokenHash(refresh), expires.UnixMilli(), tx.NowMs()); err != nil {
			return err
		}
		// Keep the newest sessions of the account within the limit.
		if _, err := tx.ExecContext(ctx, `DELETE FROM grea_sessions WHERE game_id=? AND realm_id=? AND account_id=? AND session_id NOT IN (
 SELECT session_id FROM (SELECT session_id FROM grea_sessions WHERE game_id=? AND realm_id=? AND account_id=? ORDER BY created_ms DESC, session_id LIMIT ?) AS newest)`,
			s.cfg.Game, s.cfg.Realm, account, s.cfg.Game, s.cfg.Realm, account, s.cfg.Login.MaxSessionsPerAccount); err != nil {
			return err
		}
		player, err := s.firstPlayer(ctx, tx, account)
		out.PlayerId = player
		return err
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	return out, nil
}

func (s *Service) firstPlayer(ctx context.Context, tx *store.Tx, account string) (string, error) {
	var player string
	err := tx.QueryRowContext(ctx, `SELECT player_id FROM grea_roles WHERE game_id=? AND realm_id=? AND account_id=? ORDER BY created_ms, player_id LIMIT 1`,
		s.cfg.Game, s.cfg.Realm, account).Scan(&player)
	if errors.Is(err, sql.ErrNoRows) {
		return "", nil
	}
	return player, err
}

func (s *Service) checkFailures(ctx context.Context, key string) error {
	var window int64
	var n int
	err := s.db.QueryRowContext(ctx, `SELECT window_ms, failures FROM grea_login_failures WHERE failure_key=?`, key).Scan(&window, &n)
	if errors.Is(err, sql.ErrNoRows) {
		return nil
	}
	if err != nil {
		return kernel.Unavailable("login storage unavailable")
	}
	if s.clock.Now().UnixMilli()-window < time.Minute.Milliseconds() && n >= s.cfg.Login.FailuresPerMinute {
		return kernel.Exhausted("too many failed sign-in attempts; wait a minute")
	}
	return nil
}

func (s *Service) recordFailure(ctx context.Context, key string) {
	_ = s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		var window int64
		var n int
		err := tx.QueryRowContext(ctx, `SELECT window_ms, failures FROM grea_login_failures WHERE failure_key=?`+tx.ForUpdate(), key).Scan(&window, &n)
		now := tx.NowMs()
		switch {
		case errors.Is(err, sql.ErrNoRows):
			_, err = tx.ExecContext(ctx, `INSERT INTO grea_login_failures(failure_key, window_ms, failures) VALUES(?,?,1)`, key, now)
		case err != nil:
		case now-window >= time.Minute.Milliseconds():
			_, err = tx.ExecContext(ctx, `UPDATE grea_login_failures SET window_ms=?, failures=1 WHERE failure_key=?`, now, key)
		default:
			_, err = tx.ExecContext(ctx, `UPDATE grea_login_failures SET failures=failures+1 WHERE failure_key=?`, key)
		}
		return err
	})
}

type session struct {
	id, account string
	version     uint64
	expires     int64
}

func lookup(ctx context.Context, tx *store.Tx, column, token, game, realm, lock string) (session, error) {
	var s session
	if !validToken(token) {
		return s, kernel.Unauthenticated("session expired or revoked")
	}
	err := tx.QueryRowContext(ctx, `SELECT session_id, account_id, version, expires_ms FROM grea_sessions WHERE `+column+`=? AND game_id=? AND realm_id=?`+lock,
		TokenHash(token), game, realm).Scan(&s.id, &s.account, &s.version, &s.expires)
	if errors.Is(err, sql.ErrNoRows) || err == nil && s.expires <= tx.NowMs() {
		return s, kernel.Unauthenticated("session expired or revoked")
	}
	return s, err
}

func (s *Service) ValidateSession(ctx context.Context, q *v1.ValidateSessionRequest) (*v1.ValidateSessionReply, error) {
	if q.Player != nil && (q.Player.GameId != s.cfg.Game || q.Player.RealmId != s.cfg.Realm || !kernel.ValidID(q.Player.PlayerId)) {
		return nil, kernel.Denied("player outside this realm")
	}
	caller, _ := rpc.CallerFrom(ctx)
	if q.CreateRole && caller.Role != kernel.Gateway {
		return nil, kernel.Denied("only the gateway reserves players")
	}
	var reply *v1.ValidateSessionReply
	work := func(tx *store.Tx) error {
		sess, err := lookup(ctx, tx, "access_hash", q.AccessToken, s.cfg.Game, s.cfg.Realm, "")
		if err != nil {
			return err
		}
		// A sign-in that ran beside the ban may have left a session.
		if err := refuseBanned(ctx, tx, s.cfg.Game, s.cfg.Realm, sess.account); err != nil {
			return err
		}
		reply = &v1.ValidateSessionReply{SessionId: sess.id, AccountId: sess.account, Version: sess.version, ExpiresAt: timestamppb.New(time.UnixMilli(sess.expires))}
		if q.Player == nil {
			return nil
		}
		lock := ""
		if q.CreateRole {
			lock = tx.ForUpdate()
		}
		var owner string
		err = tx.QueryRowContext(ctx, `SELECT account_id FROM grea_roles WHERE game_id=? AND realm_id=? AND player_id=?`+lock,
			s.cfg.Game, s.cfg.Realm, q.Player.PlayerId).Scan(&owner)
		switch {
		case err == nil:
			if owner != sess.account {
				return kernel.Denied("player belongs to another account")
			}
			return nil
		case !errors.Is(err, sql.ErrNoRows):
			return err
		case !q.CreateRole:
			return kernel.Denied("player is not owned by this account")
		}
		// Serialize reservations of one account: READ COMMITTED takes no gap
		// locks, so counting alone would let two concurrent requests pass.
		if _, err := tx.ExecContext(ctx, tx.InsertIgnore()+` INTO grea_account_locks(game_id, realm_id, account_id) VALUES(?,?,?)`,
			s.cfg.Game, s.cfg.Realm, sess.account); err != nil {
			return err
		}
		if _, err := store.Exists(ctx, tx, `SELECT 1 FROM grea_account_locks WHERE game_id=? AND realm_id=? AND account_id=?`+tx.ForUpdate(),
			s.cfg.Game, s.cfg.Realm, sess.account); err != nil {
			return err
		}
		// A concurrent request may have reserved this same player meanwhile.
		if err := tx.QueryRowContext(ctx, `SELECT account_id FROM grea_roles WHERE game_id=? AND realm_id=? AND player_id=?`,
			s.cfg.Game, s.cfg.Realm, q.Player.PlayerId).Scan(&owner); err == nil {
			if owner != sess.account {
				return kernel.Denied("player belongs to another account")
			}
			return nil
		} else if !errors.Is(err, sql.ErrNoRows) {
			return err
		}
		var owned int
		if err := tx.QueryRowContext(ctx, `SELECT COUNT(*) FROM grea_roles WHERE game_id=? AND realm_id=? AND account_id=?`,
			s.cfg.Game, s.cfg.Realm, sess.account).Scan(&owned); err != nil {
			return err
		}
		if owned >= s.MaxPlayersPerAccount {
			return kernel.Denied("account already owns its players in this realm")
		}
		if _, err := tx.ExecContext(ctx, `INSERT INTO grea_roles(game_id, realm_id, player_id, account_id, created_ms) VALUES(?,?,?,?,?)`,
			s.cfg.Game, s.cfg.Realm, q.Player.PlayerId, sess.account, tx.NowMs()); err != nil {
			return err
		}
		reply.RoleCreated = true
		return nil
	}
	var err error
	if q.CreateRole {
		err = s.db.Transact(ctx, s.clock, work)
	} else {
		err = s.db.Read(ctx, s.clock, work)
	}
	if err != nil {
		return nil, kernel.Public(err)
	}
	return reply, nil
}

func (s *Service) Refresh(ctx context.Context, q *v1.RefreshRequest) (*v1.Session, error) {
	var out *v1.Session
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		sess, err := lookup(ctx, tx, "refresh_hash", q.RefreshToken, s.cfg.Game, s.cfg.Realm, tx.ForUpdate())
		if err != nil {
			return err
		}
		if err := refuseBanned(ctx, tx, s.cfg.Game, s.cfg.Realm, sess.account); err != nil {
			return err
		}
		access, refresh := newToken(), newToken()
		expires := tx.Now.Add(s.cfg.Login.SessionTTL.D())
		if _, err := tx.ExecContext(ctx, `UPDATE grea_sessions SET access_hash=?, refresh_hash=?, version=version+1, expires_ms=? WHERE session_id=?`,
			TokenHash(access), TokenHash(refresh), expires.UnixMilli(), sess.id); err != nil {
			return err
		}
		player, err := s.firstPlayer(ctx, tx, sess.account)
		out = &v1.Session{SessionId: sess.id, AccountId: sess.account, AccessToken: access, RefreshToken: refresh,
			Version: sess.version + 1, ExpiresAt: timestamppb.New(expires), PlayerId: player}
		return err
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	return out, nil
}

func (s *Service) Revoke(ctx context.Context, q *v1.RevokeRequest) (*emptypb.Empty, error) {
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		sess, err := lookup(ctx, tx, "access_hash", q.AccessToken, s.cfg.Game, s.cfg.Realm, tx.ForUpdate())
		if err != nil {
			return err
		}
		target := q.SessionId
		if target == "" {
			target = sess.id
		}
		res, err := tx.ExecContext(ctx, `DELETE FROM grea_sessions WHERE session_id=? AND account_id=?`, target, sess.account)
		if err != nil {
			return err
		}
		if n, _ := res.RowsAffected(); n == 0 {
			return kernel.NotFound("session not found for this account")
		}
		return nil
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	return &emptypb.Empty{}, nil
}

// Prune deletes expired sessions and stale failure counters.
func (s *Service) Prune(ctx context.Context) error {
	now := s.clock.Now().UnixMilli()
	if _, err := s.db.ExecContext(ctx, `DELETE FROM grea_sessions WHERE expires_ms < ?`, now); err != nil {
		return err
	}
	_, err := s.db.ExecContext(ctx, `DELETE FROM grea_login_failures WHERE window_ms < ?`, now-time.Hour.Milliseconds())
	return err
}

// ---------- built-in providers ----------

// companion: the local profile's launcher shares a random secret with the
// server; the client names its local profile as the account key.
type companion struct{ secret []byte }

func readSecret(c *config.Config, path string) ([]byte, error) {
	raw, err := os.ReadFile(c.File(path))
	if err != nil {
		return nil, err
	}
	s := []byte(strings.TrimSpace(string(raw)))
	if len(s) < 32 {
		return nil, errors.New("login credential file holds fewer than 32 characters")
	}
	return s, nil
}

func newCompanion(c *config.Config, p config.LoginProvider) (Provider, error) {
	secret, err := readSecret(c, p.CredentialFile)
	if err != nil {
		return nil, err
	}
	return &companion{secret: secret}, nil
}

func (p *companion) Type() string { return "companion" }

func (p *companion) Verify(_ context.Context, q *v1.AuthenticateRequest) (string, error) {
	if subtle.ConstantTimeCompare(q.Credential, p.secret) != 1 {
		return "", kernel.Unauthenticated("invalid companion credential")
	}
	name := strings.TrimSpace(q.Account)
	if name == "" {
		name = "default"
	}
	if len(name) > 128 {
		return "", kernel.Invalid("account key too long")
	}
	return "companion:" + TokenHash(name)[:40], nil
}

// devtoken: an allowlist file of "<token> <account>" lines for development
// stacks and tests. Rejected in production by config validation.
type devToken struct{ entries [][2]string }

func newDevToken(c *config.Config, p config.LoginProvider) (Provider, error) {
	f, err := os.Open(c.File(p.CredentialFile))
	if err != nil {
		return nil, err
	}
	defer f.Close()
	d := &devToken{}
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		fields := strings.Fields(line)
		if len(fields) != 2 || len(fields[0]) < 32 || !kernel.ValidKey(fields[1], 128) {
			return nil, errors.New("devtoken lines are \"<token of 32+ chars> <account>\"")
		}
		d.entries = append(d.entries, [2]string{fields[0], fields[1]})
	}
	if len(d.entries) == 0 {
		return nil, errors.New("devtoken allowlist is empty")
	}
	return d, sc.Err()
}

func (p *devToken) Type() string { return "devtoken" }

func (p *devToken) Verify(_ context.Context, q *v1.AuthenticateRequest) (string, error) {
	account := ""
	for _, e := range p.entries {
		if subtle.ConstantTimeCompare(q.Credential, []byte(e[0])) == 1 {
			account = e[1]
		}
	}
	if account == "" {
		return "", kernel.Unauthenticated("invalid development token")
	}
	return "dev:" + account, nil
}
