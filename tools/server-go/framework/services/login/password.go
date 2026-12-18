package login

import (
	"context"
	"crypto/pbkdf2"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"database/sql"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"unicode/utf8"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// The default account system: an account name and a password kept by the
// login role. Passwords are stored only as salted PBKDF2-HMAC-SHA256 with the
// iteration count recorded beside each hash, so the cost can be raised later
// without invalidating existing accounts.
const (
	// PasswordIterations is the production cost (OWASP 2023 recommendation).
	PasswordIterations       = 600_000
	minDevelopmentIterations = 1_000
	passwordSaltBytes        = 16
	passwordKeyBytes         = 32
	minPasswordBytes         = 8
	maxPasswordBytes         = 128
	minAccountName           = 3
	maxAccountName           = 32
	passwordScheme           = "pbkdf2-sha256"
)

// Registrar is implemented by providers that create their own accounts.
type Registrar interface {
	Register(ctx context.Context, account string, credential []byte) (string, error)
}

// accountScoped providers count failed sign-ins per account as well as per
// credential, so guessing different passwords for one account is limited.
type accountScoped interface {
	failureScope(account string) (string, bool)
}

// storeBound providers keep state in the login database.
type storeBound interface {
	bind(db *store.DB, clock kernel.Clock, game, realm string)
}

type passwordOptions struct {
	// Iterations overrides the PBKDF2 cost; below PasswordIterations it is
	// accepted only in the development environment (fast tests).
	Iterations int `json:"iterations,omitempty"`
}

type password struct {
	db          *store.DB
	clock       kernel.Clock
	game, realm string
	iterations  int
	dummy       string // hash of a random password, verified for unknown accounts
}

func newPassword(c *config.Config, p config.LoginProvider) (Provider, error) {
	var o passwordOptions
	if len(p.Options) > 0 {
		d := json.NewDecoder(strings.NewReader(string(p.Options)))
		d.DisallowUnknownFields()
		if err := d.Decode(&o); err != nil {
			return nil, fmt.Errorf("password provider options: %w", err)
		}
	}
	if o.Iterations == 0 {
		o.Iterations = PasswordIterations
	}
	if o.Iterations < PasswordIterations && (c.Environment != config.Development || o.Iterations < minDevelopmentIterations) {
		return nil, fmt.Errorf("password provider iterations must be at least %d (development: %d)", PasswordIterations, minDevelopmentIterations)
	}
	pw := &password{iterations: o.Iterations}
	salt := make([]byte, passwordSaltBytes)
	_, _ = rand.Read(salt)
	dummy, err := pw.hash(salt, salt)
	if err != nil {
		return nil, err
	}
	pw.dummy = dummy
	return pw, nil
}

func (p *password) Type() string { return "password" }

func (p *password) bind(db *store.DB, clock kernel.Clock, game, realm string) {
	p.db, p.clock, p.game, p.realm = db, clock, game, realm
}

// AccountName validates a password account name and returns its unique key:
// 3 to 32 ASCII letters, digits, '_', '-' or '.', compared without case.
func AccountName(name string) (string, error) {
	if len(name) < minAccountName || len(name) > maxAccountName {
		return "", kernel.Invalid(fmt.Sprintf("account name must have %d to %d characters", minAccountName, maxAccountName))
	}
	for i := 0; i < len(name); i++ {
		c := name[i]
		if !(c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '_' || c == '-' || c == '.') {
			return "", kernel.Invalid("account name may only use letters, digits, '_', '-' and '.'")
		}
	}
	return strings.ToLower(name), nil
}

func validPassword(secret []byte) error {
	if len(secret) < minPasswordBytes || len(secret) > maxPasswordBytes || !utf8.Valid(secret) || strings.TrimSpace(string(secret)) == "" {
		return kernel.Invalid(fmt.Sprintf("password must be %d to %d bytes of UTF-8 text", minPasswordBytes, maxPasswordBytes))
	}
	return nil
}

func (p *password) hash(secret, salt []byte) (string, error) {
	key, err := pbkdf2.Key(sha256.New, string(secret), salt, p.iterations, passwordKeyBytes)
	if err != nil {
		return "", err
	}
	enc := base64.RawStdEncoding
	return passwordScheme + "$" + strconv.Itoa(p.iterations) + "$" + enc.EncodeToString(salt) + "$" + enc.EncodeToString(key), nil
}

// matches recomputes a stored hash with its own recorded cost.
func matches(stored string, secret []byte) bool {
	parts := strings.Split(stored, "$")
	if len(parts) != 4 || parts[0] != passwordScheme {
		return false
	}
	iterations, err := strconv.Atoi(parts[1])
	if err != nil || iterations < minDevelopmentIterations || iterations > 10*PasswordIterations {
		return false
	}
	enc := base64.RawStdEncoding
	salt, err1 := enc.DecodeString(parts[2])
	want, err2 := enc.DecodeString(parts[3])
	if err1 != nil || err2 != nil || len(want) != passwordKeyBytes {
		return false
	}
	got, err := pbkdf2.Key(sha256.New, string(secret), salt, iterations, passwordKeyBytes)
	return err == nil && subtle.ConstantTimeCompare(got, want) == 1
}

func passwordAccount(key string) string { return "password:" + key }

func (p *password) failureScope(account string) (string, bool) {
	key, err := AccountName(account)
	if err != nil {
		return "", false
	}
	return "password\x00account\x00" + key, true
}

func (p *password) Verify(ctx context.Context, q *v1.AuthenticateRequest) (string, error) {
	if p.db == nil {
		return "", kernel.Unavailable("password accounts are not bound to a store")
	}
	key, err := AccountName(q.Account)
	if err != nil {
		return "", err
	}
	if err := validPassword(q.Credential); err != nil {
		// A malformed password never matches; answer like a wrong one.
		matches(p.dummy, q.Credential)
		return "", kernel.Unauthenticated("invalid account name or password")
	}
	var stored string
	err = p.db.QueryRowContext(ctx, `SELECT password_hash FROM grea_password_accounts WHERE game_id=? AND realm_id=? AND name_key=?`,
		p.game, p.realm, key).Scan(&stored)
	if errors.Is(err, sql.ErrNoRows) {
		matches(p.dummy, q.Credential) // same cost as an existing account
		return "", kernel.Unauthenticated("invalid account name or password")
	}
	if err != nil {
		return "", kernel.Unavailable("login storage unavailable")
	}
	if !matches(stored, q.Credential) {
		return "", kernel.Unauthenticated("invalid account name or password")
	}
	return passwordAccount(key), nil
}

var errNameTaken = status.Error(codes.AlreadyExists, "account name is taken")

func (p *password) Register(ctx context.Context, account string, credential []byte) (string, error) {
	if p.db == nil {
		return "", kernel.Unavailable("password accounts are not bound to a store")
	}
	key, err := AccountName(account)
	if err != nil {
		return "", err
	}
	if err := validPassword(credential); err != nil {
		return "", err
	}
	salt := make([]byte, passwordSaltBytes)
	if _, err := rand.Read(salt); err != nil {
		return "", kernel.Internal("no randomness for the password salt")
	}
	hashed, err := p.hash(credential, salt)
	if err != nil {
		return "", kernel.Internal("password hashing failed")
	}
	exists := func(tx *store.Tx) (bool, error) {
		var one int
		err := tx.QueryRowContext(ctx, `SELECT 1 FROM grea_password_accounts WHERE game_id=? AND realm_id=? AND name_key=?`+tx.ForUpdate(),
			p.game, p.realm, key).Scan(&one)
		if errors.Is(err, sql.ErrNoRows) {
			return false, nil
		}
		return err == nil, err
	}
	err = p.db.Transact(ctx, p.clock, func(tx *store.Tx) error {
		taken, err := exists(tx)
		if err != nil {
			return err
		}
		if taken {
			return errNameTaken
		}
		_, err = tx.ExecContext(ctx, `INSERT INTO grea_password_accounts(game_id, realm_id, name_key, name, password_hash, created_ms, updated_ms)
 VALUES(?,?,?,?,?,?,?)`, p.game, p.realm, key, account, hashed, tx.NowMs(), tx.NowMs())
		return err
	})
	if err != nil {
		if errors.Is(err, errNameTaken) {
			return "", errNameTaken
		}
		// A concurrent registration of the same name loses on the primary key.
		var one int
		if p.db.QueryRowContext(ctx, `SELECT 1 FROM grea_password_accounts WHERE game_id=? AND realm_id=? AND name_key=?`,
			p.game, p.realm, key).Scan(&one) == nil {
			return "", errNameTaken
		}
		return "", kernel.Public(err)
	}
	return passwordAccount(key), nil
}
