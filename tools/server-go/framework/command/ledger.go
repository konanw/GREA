package command

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"time"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

const (
	// ReasonOpening books what a new player starts with.
	ReasonOpening = "opening"
	// ReasonUnexplained books a change of the state that the module put into
	// no ledger entry. Its detail is the command kind that made the change.
	ReasonUnexplained = "unexplained"

	maxDetail = 160
)

// Asset names something a player has a number of: a currency, an item.
type Asset struct{ Kind, ID string }

func (a Asset) String() string { return a.Kind + "/" + a.ID }

func compareAssets(a, b Asset) int {
	if c := strings.Compare(a.Kind, b.Kind); c != 0 {
		return c
	}
	return strings.Compare(a.ID, b.ID)
}

// SortedAssets lists the keys of balances in a fixed order.
func SortedAssets(balances map[Asset]int64) []Asset {
	return slices.SortedFunc(maps.Keys(balances), compareAssets)
}

// Balancer is implemented by modules that can count the assets of a state.
// The pipeline then keeps the balance with every ledger entry and books a
// change the module forgot as ReasonUnexplained, so a forgotten entry is found
// at the command that made it. Balances is called before and after every
// command: it must be cheap and must not change the state. Assets that are not
// listed count as 0.
type Balancer[S any] interface {
	Balances(state S) map[Asset]int64
}

// book watches the assets of one command.
type book[S any] struct {
	balancer Balancer[S]
	before   map[Asset]int64
	opening  []LedgerEntry
}

func openBook[S any](m Module[S], state S, exists bool) *book[S] {
	b := &book[S]{}
	b.balancer, _ = any(m).(Balancer[S])
	if b.balancer == nil {
		return b
	}
	b.before = maps.Clone(b.balancer.Balances(state)) // the module may change the state in place
	if !exists {
		for _, a := range SortedAssets(b.before) {
			if n := b.before[a]; n != 0 {
				b.opening = append(b.opening, LedgerEntry{Kind: a.Kind, ID: a.ID, Delta: n, Reason: ReasonOpening})
			}
		}
		b.before = nil
	}
	return b
}

type bookedEntry struct {
	LedgerEntry
	balance sql.NullInt64
	own     bool // written by the pipeline, not by the module
}

// settle returns the rows to write: the opening ones, the module's and the ones it forgot.
func (b *book[S]) settle(next S, entries []LedgerEntry) []bookedEntry {
	out := make([]bookedEntry, 0, len(b.opening)+len(entries))
	now := maps.Clone(b.before)
	if now == nil {
		now = map[Asset]int64{}
	}
	add := func(e LedgerEntry, own bool) {
		row := bookedEntry{LedgerEntry: e, own: own}
		if b.balancer != nil {
			a := Asset{e.Kind, e.ID}
			now[a] += e.Delta
			row.balance = sql.NullInt64{Int64: now[a], Valid: true}
		}
		out = append(out, row)
	}
	for _, e := range b.opening {
		add(e, true)
	}
	for _, e := range entries {
		add(e, false)
	}
	if b.balancer != nil {
		after := b.balancer.Balances(next)
		all := maps.Clone(now)
		maps.Copy(all, after)
		for _, a := range SortedAssets(all) {
			if missing := after[a] - now[a]; missing != 0 {
				add(LedgerEntry{Kind: a.Kind, ID: a.ID, Delta: missing, Reason: ReasonUnexplained}, true)
			}
		}
	}
	return out
}

func appendLedger(ctx context.Context, tx *store.Tx, ref *v1.PlayerRef, op string, revision uint64, kind, detail string, entries []bookedEntry) error {
	for i, e := range entries {
		if e.Reason == "" {
			e.Reason = kind
		}
		if e.Reason == ReasonUnexplained {
			e.Detail = kind
		} else if e.Detail == "" {
			e.Detail = detail
		}
		if !kernel.ValidKey(e.Kind, 64) || !kernel.ValidKey(e.ID, 128) || e.Delta == 0 || !kernel.ValidKey(e.Reason, 128) || len(e.Detail) > maxDetail ||
			!e.own && (e.Reason == ReasonUnexplained || e.Reason == ReasonOpening) {
			return kernel.Internal("invalid ledger entry")
		}
		if _, err := tx.ExecContext(ctx, `INSERT INTO grea_ledger(game_id, realm_id, player_id, operation_id, seq, asset_kind, asset_id, delta, revision, created_ms, reason, detail, balance)
 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)`, ref.GameId, ref.RealmId, ref.PlayerId, op, i, e.Kind, e.ID, e.Delta, revision, tx.NowMs(), e.Reason, e.Detail, e.balance); err != nil {
			return err
		}
	}
	return nil
}

// Stored describes a player's aggregate to tools that only read it.
type Stored struct {
	Account  string
	Revision uint64
	Config   string
	Created  time.Time
	Updated  time.Time
}

// Load reads a player's state without locking it; false when there is none.
func Load[S any](ctx context.Context, tx *store.Tx, m Module[S], ref *v1.PlayerRef) (S, Stored, bool, error) {
	var state S
	var s Stored
	var schema int
	var raw []byte
	var created, updated int64
	err := tx.QueryRowContext(ctx, `SELECT account_id, revision, config_version, schema_version, state, created_ms, updated_ms FROM grea_aggregates
 WHERE game_id=? AND realm_id=? AND player_id=?`, ref.GameId, ref.RealmId, ref.PlayerId).Scan(&s.Account, &s.Revision, &s.Config, &schema, &raw, &created, &updated)
	if errors.Is(err, sql.ErrNoRows) {
		return state, s, false, nil
	}
	if err != nil {
		return state, s, false, fmt.Errorf("read aggregate: %w", err)
	}
	s.Created, s.Updated = time.UnixMilli(created), time.UnixMilli(updated)
	if state, err = m.Decode(schema, raw); err != nil {
		return state, s, false, fmt.Errorf("state of player %s cannot be decoded: %w", ref.PlayerId, err)
	}
	return state, s, true, nil
}

// Players lists players with a state in the order of their ids, at most limit
// of them after the given one ("" for the first).
func Players(ctx context.Context, tx *store.Tx, game, realm, after string, limit int) ([]string, error) {
	rows, err := tx.QueryContext(ctx, `SELECT player_id FROM grea_aggregates WHERE game_id=? AND realm_id=? AND player_id>? ORDER BY player_id LIMIT ?`, game, realm, after, limit)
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
