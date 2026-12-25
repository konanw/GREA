package testkit

import (
	"testing"

	_ "github.com/go-sql-driver/mysql"
)

func TestCommandSuiteSQLite(t *testing.T) { RunCommandSuite(t, SQLite) }

func TestCommandSuiteMySQL(t *testing.T) { RunCommandSuite(t, MySQL) }

func TestLedgerSuiteSQLite(t *testing.T) { RunLedgerSuite(t, SQLite) }

func TestLedgerSuiteMySQL(t *testing.T) { RunLedgerSuite(t, MySQL) }
