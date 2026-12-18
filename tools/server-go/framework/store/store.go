// Package store is the durable storage layer shared by every role. One SQL
// implementation serves both SQLite (local profile) and MySQL (servers); the
// dialect only changes lock clauses, insert-ignore spelling and column types.
//
// Rules every caller follows:
//   - Each data owner (login, world, game, billing, chat) has its own database
//     (one SQLite file, or one MySQL database with its own account). No query
//     touches another owner's tables; owners cooperate through RPC.
//   - Times are stored as BIGINT unix milliseconds, never as SQL time types,
//     so both dialects and all time zones agree.
//   - A transaction holds row locks only for its own aggregate and never waits
//     on an RPC to another role while holding them, except where a module
//     documents it with a deadline.
package store

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"math/rand/v2"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"

	mysqldriver "github.com/go-sql-driver/mysql"
	_ "modernc.org/sqlite"

	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

type Dialect int

const (
	SQLite Dialect = iota + 1
	MySQL
)

func (d Dialect) String() string {
	if d == SQLite {
		return "sqlite"
	}
	return "mysql"
}

// DB is one owner's database.
type DB struct {
	*sql.DB
	Dialect Dialect
	Owner   kernel.Owner
}

// Open opens the database of owner o as configured.
func Open(ctx context.Context, c *config.Config, o kernel.Owner) (*DB, error) {
	switch c.Storage.Driver {
	case "sqlite":
		return OpenSQLite(ctx, filepath.Join(c.File(c.Storage.SQLite.Path), string(o)+".sqlite3"), o)
	case "mysql":
		m, ok := c.Storage.MySQL[o]
		if !ok {
			return nil, fmt.Errorf("no MySQL configuration for owner %s", o)
		}
		return OpenMySQL(ctx, c, o, m)
	}
	return nil, errors.New("unsupported storage driver")
}

// OpenSQLite opens (creating if needed) a WAL-mode SQLite file. A single
// connection serializes access: the local profile serves one player, and one
// writer avoids SQLITE_BUSY entirely.
func OpenSQLite(ctx context.Context, path string, o kernel.Owner) (*DB, error) {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return nil, err
	}
	// A file: URI: escape the path so "#", "?" and "%" in directory names stay part of it.
	dsn := (&url.URL{Scheme: "file", Opaque: (&url.URL{Path: path}).EscapedPath()}).String() + "?_pragma=busy_timeout(10000)&_pragma=journal_mode(WAL)&_pragma=synchronous(FULL)&_pragma=foreign_keys(1)&_txlock=immediate"
	db, err := sql.Open("sqlite", dsn)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	db.SetMaxIdleConns(1)
	db.SetConnMaxLifetime(0)
	if err := db.PingContext(ctx); err != nil {
		db.Close()
		return nil, fmt.Errorf("open %s store: %w", o, err)
	}
	return &DB{DB: db, Dialect: SQLite, Owner: o}, nil
}

// OpenMySQL opens one owner's MySQL database. The DSN comes from a file so it
// never appears in configuration or logs.
func OpenMySQL(ctx context.Context, c *config.Config, o kernel.Owner, m config.MySQLOwner) (*DB, error) {
	raw, err := os.ReadFile(c.File(m.DSNFile))
	if err != nil {
		return nil, fmt.Errorf("read %s DSN file: %w", o, err)
	}
	cfg, err := mysqldriver.ParseDSN(strings.TrimSpace(string(raw)))
	if err != nil {
		return nil, fmt.Errorf("parse %s DSN: invalid format", o)
	}
	cfg.ParseTime = false
	cfg.MultiStatements = false
	cfg.InterpolateParams = false
	cfg.Loc = time.UTC
	timeout := c.Limits.RPCTimeout.D()
	cfg.Timeout, cfg.ReadTimeout, cfg.WriteTimeout = timeout, 2*timeout, 2*timeout
	if cfg.Params == nil {
		cfg.Params = map[string]string{}
	}
	cfg.Params["transaction_isolation"] = "'READ-COMMITTED'"
	cfg.Params["sql_mode"] = "'STRICT_ALL_TABLES,NO_ZERO_DATE,NO_ENGINE_SUBSTITUTION'"
	cfg.Params["time_zone"] = "'+00:00'"
	if m.TLS != nil {
		name := "grea-" + string(o)
		tlsConfig, err := mysqlTLS(c, m.TLS)
		if err != nil {
			return nil, err
		}
		if err := mysqldriver.RegisterTLSConfig(name, tlsConfig); err != nil {
			return nil, err
		}
		cfg.TLSConfig = name
	}
	connector, err := mysqldriver.NewConnector(cfg)
	if err != nil {
		return nil, err
	}
	db := sql.OpenDB(connector)
	db.SetMaxOpenConns(m.MaxOpen)
	db.SetMaxIdleConns(m.MaxIdle)
	db.SetConnMaxLifetime(m.ConnMaxLifetime.D())
	if err := db.PingContext(ctx); err != nil {
		db.Close()
		return nil, fmt.Errorf("connect %s store: %w", o, mysqlSafe(err))
	}
	return &DB{DB: db, Dialect: MySQL, Owner: o}, nil
}

// mysqlSafe drops driver messages that may echo connection parameters.
func mysqlSafe(err error) error {
	var me *mysqldriver.MySQLError
	if errors.As(err, &me) {
		return fmt.Errorf("mysql error %d", me.Number)
	}
	return errors.New("database unreachable")
}

// Tx is a transaction on one owner's database.
type Tx struct {
	*sql.Tx
	Dialect Dialect
	Now     time.Time
}

// ForUpdate is the row-lock suffix for SELECT. SQLite transactions already
// hold the database write lock (BEGIN IMMEDIATE), so it is empty there.
func (t *Tx) ForUpdate() string {
	if t.Dialect == MySQL {
		return " FOR UPDATE"
	}
	return ""
}

// InsertIgnore is "INSERT IGNORE" / "INSERT OR IGNORE".
func (t *Tx) InsertIgnore() string {
	if t.Dialect == MySQL {
		return "INSERT IGNORE"
	}
	return "INSERT OR IGNORE"
}

// NowMs is the transaction's clock in unix milliseconds.
func (t *Tx) NowMs() int64 { return t.Now.UnixMilli() }

// ErrCommitUnknown means the commit was sent but its acknowledgement was lost;
// the transaction may or may not be durable.
var ErrCommitUnknown = errors.New("commit outcome unknown")

// Transact runs fn in a transaction, retrying the whole function on deadlocks
// and lock timeouts (at most 4 attempts). fn must be safe to run again: it
// may not have side effects outside the transaction. A returned error rolls
// back. now is fixed for the whole attempt.
func (db *DB) Transact(ctx context.Context, clock kernel.Clock, fn func(*Tx) error) error {
	var last error
	for attempt := 0; attempt < 4; attempt++ {
		if attempt > 0 {
			wait := time.Duration(10*(1<<attempt)+rand.IntN(20)) * time.Millisecond
			select {
			case <-ctx.Done():
				return kernel.FromContext(ctx.Err())
			case <-time.After(wait):
			}
		}
		last = db.attempt(ctx, clock, fn)
		if !retryable(last) {
			return last
		}
	}
	return kernel.Unavailable("storage contention; retry with the same operation id")
}

func (db *DB) attempt(ctx context.Context, clock kernel.Clock, fn func(*Tx) error) error {
	sqlTx, err := db.BeginTx(ctx, nil)
	if err != nil {
		if retryable(err) {
			return err
		}
		return kernel.Unavailable("storage unavailable")
	}
	tx := &Tx{Tx: sqlTx, Dialect: db.Dialect, Now: clock.Now()}
	if err := fn(tx); err != nil {
		_ = sqlTx.Rollback()
		return err
	}
	if err := sqlTx.Commit(); err != nil {
		if db.Dialect == MySQL && !retryable(err) {
			return fmt.Errorf("%w: %v", ErrCommitUnknown, mysqlSafe(err))
		}
		return err
	}
	return nil
}

func retryable(err error) bool {
	if err == nil {
		return false
	}
	var me *mysqldriver.MySQLError
	if errors.As(err, &me) {
		return me.Number == 1213 || me.Number == 1205 // deadlock, lock wait timeout
	}
	msg := err.Error()
	return strings.Contains(msg, "SQLITE_BUSY") || strings.Contains(msg, "database is locked")
}

// Read runs fn in a read-only snapshot without row locks.
func (db *DB) Read(ctx context.Context, clock kernel.Clock, fn func(*Tx) error) error {
	opts := &sql.TxOptions{ReadOnly: db.Dialect == MySQL}
	sqlTx, err := db.BeginTx(ctx, opts)
	if err != nil {
		return kernel.Unavailable("storage unavailable")
	}
	defer sqlTx.Rollback()
	return fn(&Tx{Tx: sqlTx, Dialect: db.Dialect, Now: clock.Now()})
}

// Blob is the column type for opaque payloads.
func (d Dialect) Blob() string {
	if d == MySQL {
		return "LONGBLOB"
	}
	return "BLOB"
}

// TableSuffix is appended to CREATE TABLE statements.
func (d Dialect) TableSuffix() string {
	if d == MySQL {
		return " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"
	}
	return ""
}
