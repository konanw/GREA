package login

import (
	"context"
	"database/sql"
	"errors"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// What the administrator commands need from the login database. They run in a
// process of their own, so these are functions on a transaction, not methods
// of the serving Service.

// Ban keeps an account from signing in and from using the sessions it has.
type Ban struct {
	Account string
	// Until is zero for a ban without end.
	Until   time.Time
	Reason  string
	Created time.Time
}

func scanBan(row interface{ Scan(...any) error }) (Ban, error) {
	var b Ban
	var until, created int64
	err := row.Scan(&b.Account, &until, &b.Reason, &created)
	if until > 0 {
		b.Until = time.UnixMilli(until)
	}
	b.Created = time.UnixMilli(created)
	return b, err
}

// FindBan returns the ban of an account that is in force; false when there is none.
func FindBan(ctx context.Context, tx *store.Tx, game, realm, account string) (Ban, bool, error) {
	b, err := scanBan(tx.QueryRowContext(ctx, `SELECT account_id, until_ms, reason, created_ms FROM grea_account_bans
 WHERE game_id=? AND realm_id=? AND account_id=? AND (until_ms=0 OR until_ms>?)`, game, realm, account, tx.NowMs()))
	if errors.Is(err, sql.ErrNoRows) {
		return b, false, nil
	}
	return b, err == nil, err
}

// Bans lists the bans in force, newest first.
func Bans(ctx context.Context, tx *store.Tx, game, realm string) ([]Ban, error) {
	rows, err := tx.QueryContext(ctx, `SELECT account_id, until_ms, reason, created_ms FROM grea_account_bans
 WHERE game_id=? AND realm_id=? AND (until_ms=0 OR until_ms>?) ORDER BY created_ms DESC, account_id`, game, realm, tx.NowMs())
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []Ban
	for rows.Next() {
		b, err := scanBan(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, b)
	}
	return out, rows.Err()
}

// SetBan replaces the ban of an account and ends its sessions.
func SetBan(ctx context.Context, tx *store.Tx, game, realm string, b Ban) error {
	if err := LiftBan(ctx, tx, game, realm, b.Account); err != nil {
		return err
	}
	var until int64
	if !b.Until.IsZero() {
		until = b.Until.UnixMilli()
	}
	if _, err := tx.ExecContext(ctx, `INSERT INTO grea_account_bans(game_id, realm_id, account_id, until_ms, reason, created_ms) VALUES(?,?,?,?,?,?)`,
		game, realm, b.Account, until, b.Reason, tx.NowMs()); err != nil {
		return err
	}
	return EndSessions(ctx, tx, game, realm, b.Account)
}

// LiftBan removes the ban of an account.
func LiftBan(ctx context.Context, tx *store.Tx, game, realm, account string) error {
	_, err := tx.ExecContext(ctx, `DELETE FROM grea_account_bans WHERE game_id=? AND realm_id=? AND account_id=?`, game, realm, account)
	return err
}

// EndSessions signs an account out everywhere.
func EndSessions(ctx context.Context, tx *store.Tx, game, realm, account string) error {
	_, err := tx.ExecContext(ctx, `DELETE FROM grea_sessions WHERE game_id=? AND realm_id=? AND account_id=?`, game, realm, account)
	return err
}

// Sessions counts the sessions of an account that have not expired.
func Sessions(ctx context.Context, tx *store.Tx, game, realm, account string) (int, error) {
	var n int
	err := tx.QueryRowContext(ctx, `SELECT COUNT(*) FROM grea_sessions WHERE game_id=? AND realm_id=? AND account_id=? AND expires_ms>?`,
		game, realm, account, tx.NowMs()).Scan(&n)
	return n, err
}

// AccountOf returns the account a player belongs to, "" when there is no such player.
func AccountOf(ctx context.Context, tx *store.Tx, game, realm, player string) (string, error) {
	var account string
	err := tx.QueryRowContext(ctx, `SELECT account_id FROM grea_roles WHERE game_id=? AND realm_id=? AND player_id=?`, game, realm, player).Scan(&account)
	if errors.Is(err, sql.ErrNoRows) {
		return "", nil
	}
	return account, err
}

// PlayersOf lists the players of an account, oldest first.
func PlayersOf(ctx context.Context, tx *store.Tx, game, realm, account string) ([]string, error) {
	rows, err := tx.QueryContext(ctx, `SELECT player_id FROM grea_roles WHERE game_id=? AND realm_id=? AND account_id=? ORDER BY created_ms, player_id`, game, realm, account)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []string
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			return nil, err
		}
		out = append(out, id)
	}
	return out, rows.Err()
}

// PasswordAccount is the account behind a name of the password provider, ""
// when nobody registered it.
func PasswordAccount(ctx context.Context, tx *store.Tx, game, realm, name string) (string, error) {
	key, err := AccountName(name)
	if err != nil {
		return "", nil
	}
	found, err := store.Exists(ctx, tx, `SELECT 1 FROM grea_password_accounts WHERE game_id=? AND realm_id=? AND name_key=?`, game, realm, key)
	if err != nil || !found {
		return "", err
	}
	return passwordAccount(key), nil
}

// refuseBanned tells a banned player until when and why.
func refuseBanned(ctx context.Context, tx *store.Tx, game, realm, account string) error {
	b, banned, err := FindBan(ctx, tx, game, realm, account)
	if err != nil || !banned {
		return err
	}
	until := "forever"
	if !b.Until.IsZero() {
		until = b.Until.UTC().Format(time.RFC3339)
	}
	return kernel.Denied("account banned until " + until + ": " + b.Reason)
}
