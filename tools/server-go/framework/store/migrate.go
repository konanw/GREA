package store

import (
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
	"os"
	"sort"
	"strings"

	"github.com/konanw/GREA/tools/server-go/framework/config"
)

// Migration is one versioned schema step. Statements may use the
// placeholders {blob} (opaque bytes column) and {table} (CREATE TABLE
// suffix); everything else must be portable between SQLite and MySQL.
//
// MySQL commits DDL implicitly, so a step with several statements is not
// atomic there. Keep one table (with its indexes) per step.
type Migration struct {
	Version    int
	Name       string
	Statements []string
}

// Set is the ordered migrations of one namespace ("grea.game", or a game's
// own "<game>.game") inside one owner's database.
type Set struct {
	Namespace  string
	Migrations []Migration
}

func (m Migration) render(d Dialect) []string {
	out := make([]string, len(m.Statements))
	for i, s := range m.Statements {
		s = strings.ReplaceAll(s, "{blob}", d.Blob())
		s = strings.ReplaceAll(s, "{table}", d.TableSuffix())
		out[i] = s
	}
	return out
}

func (m Migration) checksum() string {
	h := sha256.New()
	fmt.Fprintf(h, "%d\x00%s", m.Version, m.Name)
	for _, s := range m.Statements {
		h.Write([]byte{0})
		h.Write([]byte(s))
	}
	return hex.EncodeToString(h.Sum(nil))
}

const migrationsTable = `CREATE TABLE IF NOT EXISTS grea_migrations (
 namespace VARCHAR(128) NOT NULL,
 version INT NOT NULL,
 name VARCHAR(256) NOT NULL,
 checksum CHAR(64) NOT NULL,
 applied_ms BIGINT NOT NULL,
 PRIMARY KEY (namespace, version)
){table}`

// Pending describes migrations not applied yet.
type Pending struct {
	Namespace string
	Version   int
	Name      string
}

// Status returns the pending migrations and fails when an applied migration
// differs from its definition (an edited migration is never re-run).
func Status(ctx context.Context, db *DB, sets ...Set) ([]Pending, error) {
	if _, err := db.ExecContext(ctx, Migration{Statements: []string{migrationsTable}}.render(db.Dialect)[0]); err != nil {
		return nil, fmt.Errorf("prepare migrations table: %w", err)
	}
	applied := map[string]string{}
	rows, err := db.QueryContext(ctx, `SELECT namespace, version, checksum FROM grea_migrations`)
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var ns, sum string
		var v int
		if err := rows.Scan(&ns, &v, &sum); err != nil {
			rows.Close()
			return nil, err
		}
		applied[fmt.Sprintf("%s#%d", ns, v)] = sum
	}
	rows.Close()
	if err := rows.Err(); err != nil {
		return nil, err
	}
	var pending []Pending
	for _, set := range sets {
		ms := append([]Migration(nil), set.Migrations...)
		sort.Slice(ms, func(i, j int) bool { return ms[i].Version < ms[j].Version })
		for i, m := range ms {
			if m.Version != i+1 {
				return nil, fmt.Errorf("migrations of %s must be numbered 1..n without gaps", set.Namespace)
			}
			sum, ok := applied[fmt.Sprintf("%s#%d", set.Namespace, m.Version)]
			if ok && sum != m.checksum() {
				return nil, fmt.Errorf("applied migration %s #%d (%s) differs from its definition", set.Namespace, m.Version, m.Name)
			}
			if !ok {
				pending = append(pending, Pending{set.Namespace, m.Version, m.Name})
			}
		}
	}
	return pending, nil
}

// Check fails when any migration is pending. Servers call it on start.
func Check(ctx context.Context, db *DB, sets ...Set) error {
	pending, err := Status(ctx, db, sets...)
	if err != nil {
		return err
	}
	if len(pending) > 0 {
		names := make([]string, len(pending))
		for i, p := range pending {
			names[i] = fmt.Sprintf("%s#%d", p.Namespace, p.Version)
		}
		return fmt.Errorf("%s database has pending migrations (%s); run the server binary with `migrate -config <file>`", db.Owner, strings.Join(names, ", "))
	}
	return nil
}

// Apply runs pending migrations in order and returns what it applied.
func Apply(ctx context.Context, db *DB, nowMs int64, sets ...Set) ([]Pending, error) {
	pending, err := Status(ctx, db, sets...)
	if err != nil {
		return nil, err
	}
	bySet := map[string]map[int]Migration{}
	for _, set := range sets {
		bySet[set.Namespace] = map[int]Migration{}
		for _, m := range set.Migrations {
			bySet[set.Namespace][m.Version] = m
		}
	}
	for i, p := range pending {
		m := bySet[p.Namespace][p.Version]
		err := func() error {
			tx, err := db.BeginTx(ctx, nil)
			if err != nil {
				return err
			}
			defer tx.Rollback()
			for _, stmt := range m.render(db.Dialect) {
				if _, err := tx.ExecContext(ctx, stmt); err != nil {
					return fmt.Errorf("%s #%d %s: %w", p.Namespace, p.Version, p.Name, err)
				}
			}
			if _, err := tx.ExecContext(ctx, `INSERT INTO grea_migrations(namespace, version, name, checksum, applied_ms) VALUES(?,?,?,?,?)`,
				p.Namespace, p.Version, m.Name, m.checksum(), nowMs); err != nil {
				return err
			}
			return tx.Commit()
		}()
		if err != nil {
			return pending[:i], err
		}
	}
	return pending, nil
}

func mysqlTLS(c *config.Config, files *config.TLSFiles) (*tls.Config, error) {
	cfg := &tls.Config{MinVersion: tls.VersionTLS12}
	if files.CA != "" {
		pem, err := os.ReadFile(c.File(files.CA))
		if err != nil {
			return nil, err
		}
		pool := x509.NewCertPool()
		if !pool.AppendCertsFromPEM(pem) {
			return nil, errors.New("database CA contains no certificate")
		}
		cfg.RootCAs = pool
	}
	if files.Cert != "" || files.Key != "" {
		pair, err := tls.LoadX509KeyPair(c.File(files.Cert), c.File(files.Key))
		if err != nil {
			return nil, err
		}
		cfg.Certificates = []tls.Certificate{pair}
	}
	return cfg, nil
}

// Exists reports whether a query returns a row (helper for callers).
func Exists(ctx context.Context, q interface {
	QueryRowContext(context.Context, string, ...any) *sql.Row
}, query string, args ...any) (bool, error) {
	var one int
	err := q.QueryRowContext(ctx, query, args...).Scan(&one)
	if errors.Is(err, sql.ErrNoRows) {
		return false, nil
	}
	return err == nil, err
}
