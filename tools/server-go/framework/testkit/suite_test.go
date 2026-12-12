package testkit

import (
	"testing"

	_ "github.com/go-sql-driver/mysql"
)

func TestCommandSuiteSQLite(t *testing.T) { RunCommandSuite(t, SQLite) }

func TestCommandSuiteMySQL(t *testing.T) { RunCommandSuite(t, MySQL) }
