// Package ledger reads the ledger the command pipeline writes: what a player
// got and lost, why, and what was left. It answers questions, checks the ledger
// against the states, exports days and deletes what is too old.
package ledger

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
	"time"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Entry is one row of the ledger.
type Entry struct {
	At        time.Time
	Player    string
	Operation string
	Revision  uint64
	Asset     command.Asset
	Delta     int64
	// Balance is what was left afterwards; not valid for modules that are no
	// command.Balancer and for rows older than that.
	Balance sql.NullInt64
	Reason  string
	Detail  string
}

// Filter selects entries of one realm. Empty fields select everything.
type Filter struct {
	Game, Realm string
	Player      string
	From, To    time.Time // From is included, To is not
	Asset       command.Asset
	Reason      string
	// Newest returns the newest Limit entries, newest first; otherwise the
	// entries come oldest first.
	Newest bool
	Limit  int
}

// Each calls fn for the selected entries. fn must not use the database: the
// connection is busy with the rows.
func Each(ctx context.Context, db *store.DB, f Filter, fn func(Entry) error) error {
	where, args := []string{"game_id=?", "realm_id=?"}, []any{f.Game, f.Realm}
	add := func(set bool, clause string, value any) {
		if set {
			where, args = append(where, clause), append(args, value)
		}
	}
	add(f.Player != "", "player_id=?", f.Player)
	add(!f.From.IsZero(), "created_ms>=?", f.From.UnixMilli())
	add(!f.To.IsZero(), "created_ms<?", f.To.UnixMilli())
	add(f.Asset.Kind != "", "asset_kind=?", f.Asset.Kind)
	add(f.Asset.ID != "", "asset_id=?", f.Asset.ID)
	add(f.Reason != "", "reason=?", f.Reason)
	order := ` ORDER BY created_ms, player_id, revision, seq`
	if f.Newest {
		order = ` ORDER BY created_ms DESC, player_id DESC, revision DESC, seq DESC`
	}
	if f.Limit > 0 {
		order += ` LIMIT ?`
		args = append(args, f.Limit)
	}
	rows, err := db.QueryContext(ctx, `SELECT created_ms, player_id, operation_id, revision, asset_kind, asset_id, delta, balance, reason, detail FROM grea_ledger WHERE `+
		strings.Join(where, " AND ")+order, args...)
	if err != nil {
		return err
	}
	defer rows.Close()
	for rows.Next() {
		var e Entry
		var at int64
		if err := rows.Scan(&at, &e.Player, &e.Operation, &e.Revision, &e.Asset.Kind, &e.Asset.ID, &e.Delta, &e.Balance, &e.Reason, &e.Detail); err != nil {
			return err
		}
		e.At = time.UnixMilli(at)
		if err := fn(e); err != nil {
			return err
		}
	}
	return rows.Err()
}

// ErrNoBalances is returned by Audit for a module that cannot count assets.
var ErrNoBalances = errors.New("the game module does not implement command.Balancer, so the ledger cannot be compared with the states")

// Kinds of findings.
const (
	// Unexplained: a command changed an asset without a ledger entry.
	Unexplained = "unexplained"
	// Gap: the balance does not continue the entry before it.
	Gap = "gap"
	// Differs: the state has another number than the last entry left.
	Differs = "differs"
)

// Finding is one place where the ledger and the states disagree.
type Finding struct {
	Kind   string
	Player string
	Asset  command.Asset
	// Off is how much is missing from the ledger: positive when the player has more than it explains.
	Off       int64
	Revision  uint64
	Operation string
	// Command is the kind of the command that forgot the entry (Unexplained only).
	Command string
	At      time.Time
}

// Report is the result of an audit.
type Report struct {
	Players, Entries int
	// Unchecked counts assets a player has that no entry with a balance names:
	// they were there before the module counted its assets, or all their
	// entries were deleted. The ledger alone cannot tell which.
	Unchecked int
	Findings  []Finding
}

// Audit compares the ledger with the state of one player ("" for all of the
// realm). Deleted old entries are no finding: every entry carries the balance.
func Audit[S any](ctx context.Context, db *store.DB, clock kernel.Clock, m command.Module[S], realm, player string) (Report, error) {
	var r Report
	balancer, ok := any(m).(command.Balancer[S])
	if !ok {
		return r, ErrNoBalances
	}
	for after, more := "", true; more; {
		players := []string{player}
		if player == "" {
			err := db.Read(ctx, clock, func(tx *store.Tx) (err error) {
				players, err = command.Players(ctx, tx, m.GameID(), realm, after, 200)
				return err
			})
			if err != nil {
				return r, err
			}
		}
		for _, id := range players {
			err := db.Read(ctx, clock, func(tx *store.Tx) error {
				state, stored, exists, err := command.Load(ctx, tx, m, &v1.PlayerRef{GameId: m.GameID(), RealmId: realm, PlayerId: id})
				if err != nil || !exists {
					return err
				}
				r.Players++
				return audit(ctx, tx, &r, m.GameID(), realm, id, stored, balancer.Balances(state))
			})
			if err != nil {
				return r, err
			}
			after = id
		}
		more = player == "" && len(players) > 0
	}
	return r, nil
}

func audit(ctx context.Context, tx *store.Tx, r *Report, game, realm, player string, stored command.Stored, holds map[command.Asset]int64) error {
	// Commands that commit meanwhile are newer than the state that was read.
	rows, err := tx.QueryContext(ctx, `SELECT created_ms, operation_id, revision, asset_kind, asset_id, delta, balance, reason, detail FROM grea_ledger
 WHERE game_id=? AND realm_id=? AND player_id=? AND revision<=? ORDER BY revision, seq`, game, realm, player, stored.Revision)
	if err != nil {
		return err
	}
	defer rows.Close()
	last := map[command.Asset]Entry{}
	found := func(kind string, e Entry, off int64) {
		f := Finding{Kind: kind, Player: player, Asset: e.Asset, Off: off, Revision: e.Revision, Operation: e.Operation, At: e.At}
		if kind == Unexplained {
			f.Command = e.Detail
		}
		r.Findings = append(r.Findings, f)
	}
	for rows.Next() {
		var e Entry
		var at int64
		if err := rows.Scan(&at, &e.Operation, &e.Revision, &e.Asset.Kind, &e.Asset.ID, &e.Delta, &e.Balance, &e.Reason, &e.Detail); err != nil {
			return err
		}
		e.At = time.UnixMilli(at)
		r.Entries++
		if !e.Balance.Valid {
			delete(last, e.Asset) // a release that kept no balances wrote it, for example after a rollback
			continue
		}
		if e.Reason == command.ReasonUnexplained {
			found(Unexplained, e, e.Delta)
		}
		if before, ok := last[e.Asset]; ok {
			if off := e.Balance.Int64 - e.Delta - before.Balance.Int64; off != 0 {
				found(Gap, e, off)
			}
		}
		last[e.Asset] = e
	}
	if err := rows.Err(); err != nil {
		return err
	}
	left := map[command.Asset]int64{}
	for asset := range last {
		left[asset] = 0
	}
	for _, asset := range command.SortedAssets(left) {
		if off := holds[asset] - last[asset].Balance.Int64; off != 0 {
			found(Differs, last[asset], off)
		}
	}
	for asset, n := range holds {
		if _, ok := last[asset]; !ok && n != 0 {
			r.Unchecked++
		}
	}
	return nil
}

// Prune deletes entries older than before, a few thousand at a time so that
// commands do not wait for it.
func Prune(ctx context.Context, db *store.DB, game, realm string, before time.Time) (int64, error) {
	const batch = 2000
	var deleted int64
	for {
		until := before.UnixMilli()
		var at int64
		err := db.QueryRowContext(ctx, `SELECT created_ms FROM grea_ledger WHERE game_id=? AND realm_id=? AND created_ms<? ORDER BY created_ms LIMIT 1 OFFSET ?`,
			game, realm, until, batch).Scan(&at)
		last := errors.Is(err, sql.ErrNoRows)
		if err != nil && !last {
			return deleted, fmt.Errorf("prune ledger: %w", err)
		}
		if !last {
			until = at + 1 // at least the entries of that millisecond, so every pass gets further
		}
		res, err := db.ExecContext(ctx, `DELETE FROM grea_ledger WHERE game_id=? AND realm_id=? AND created_ms<?`, game, realm, until)
		if err != nil {
			return deleted, fmt.Errorf("prune ledger: %w", err)
		}
		n, _ := res.RowsAffected()
		deleted += n
		if last {
			return deleted, nil
		}
	}
}
