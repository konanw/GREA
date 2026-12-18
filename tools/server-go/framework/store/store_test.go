package store_test

import (
	"context"
	"os"
	"path/filepath"
	"testing"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

func TestSQLiteFileIsCreatedAtAPathWithURIMetacharacters(t *testing.T) {
	path := filepath.Join(t.TempDir(), "player # 测试 ?50%", "game.sqlite3")
	db, err := store.OpenSQLite(context.Background(), path, kernel.GameData)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	if _, err := db.ExecContext(context.Background(), `CREATE TABLE probe (id INTEGER)`); err != nil {
		t.Fatal(err)
	}
	if info, err := os.Stat(path); err != nil || info.Size() == 0 {
		t.Fatalf("the database is not at the requested path: %v", err)
	}
}
