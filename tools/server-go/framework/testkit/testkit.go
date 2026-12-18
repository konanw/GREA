// Package testkit holds reusable test infrastructure: a controllable clock,
// database openers for SQLite and MySQL, and the conformance suite every
// storage dialect must pass. Games reuse it for their own module tests.
package testkit

import (
	"context"
	"database/sql"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Clock is a manual clock for tests.
type Clock struct {
	mu  sync.Mutex
	now time.Time
}

func NewClock(start time.Time) *Clock { return &Clock{now: start} }

func (c *Clock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *Clock) Advance(d time.Duration) {
	c.mu.Lock()
	c.now = c.now.Add(d)
	c.mu.Unlock()
}

// SQLite opens a fresh SQLite database of owner o in a temporary directory.
func SQLite(t testing.TB, o kernel.Owner) *store.DB {
	t.Helper()
	db, err := store.OpenSQLite(context.Background(), t.TempDir()+"/"+string(o)+".sqlite3", o)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { db.Close() })
	return db
}

// MySQLDSNEnv names the environment variable holding an admin DSN of a
// disposable MySQL server ("root:pw@tcp(127.0.0.1:3306)/"). Tests needing
// MySQL are skipped when it is unset.
const MySQLDSNEnv = "GREA_TEST_MYSQL_DSN"

// MySQL creates a fresh database on the test server for owner o and drops it
// when the test ends.
func MySQL(t testing.TB, o kernel.Owner) *store.DB {
	t.Helper()
	admin := os.Getenv(MySQLDSNEnv)
	if admin == "" {
		t.Skip("set " + MySQLDSNEnv + " to run MySQL conformance tests")
	}
	name := "grea_test_" + kernel.NewID()[:12]
	root, err := sql.Open("mysql", admin)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	if _, err := root.Exec("CREATE DATABASE " + name + " CHARACTER SET utf8mb4 COLLATE utf8mb4_bin"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		r, err := sql.Open("mysql", admin)
		if err == nil {
			_, _ = r.Exec("DROP DATABASE " + name)
			r.Close()
		}
	})
	dir := t.TempDir()
	dsn := strings.TrimSuffix(admin, "/") + "/" + name
	if i := strings.Index(admin, "/"); i >= 0 && strings.Contains(admin[i:], "?") {
		t.Fatal("admin DSN must not carry parameters")
	}
	if err := os.WriteFile(dir+"/dsn", []byte(dsn), 0o600); err != nil {
		t.Fatal(err)
	}
	c := mysqlTestConfig(dir)
	db, err := store.OpenMySQL(context.Background(), c, o, c.Storage.MySQL[o])
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { db.Close() })
	return db
}
