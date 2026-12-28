package ledger

import (
	"cmp"
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"time"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// How far players got is booked in the ledger like an asset: a balance of 6
// "progress/levels" is a player who passed the sixth level.

// Reached is a step and how long the player needed for it, in minutes since
// the player was created: played, and by the calendar.
type Reached struct {
	Step    int64   `json:"step"`
	Played  float64 `json:"played"`
	Elapsed float64 `json:"elapsed"`
}

// Course is how far one player got. It holds numbers only: no name, account,
// player id or date.
type Course struct {
	// ID tells the lines of one export apart. It is made with a key that is
	// thrown away, so it leads back to nobody and differs in every export.
	ID    string    `json:"id"`
	Steps []Reached `json:"steps"`
	// Played and Elapsed are the minutes until the player was last seen, Quiet those since.
	Played  float64 `json:"played"`
	Elapsed float64 `json:"elapsed"`
	Quiet   float64 `json:"quiet"`
}

// ProgressOptions say what an export counts.
type ProgressOptions struct {
	Realm string
	// Step is the asset whose balance is the step.
	Step command.Asset
	// Idle is the longest pause between two changes that still counts as playing.
	Idle time.Duration
	// Kept is how long the ledger is kept (0: for good). Older players are
	// left out: the beginning of their course is gone.
	Kept time.Duration
	// Wanted selects accounts; nil takes all.
	Wanted func(account string) bool
}

// Progress returns the courses of the players of a realm, in no meaningful
// order, and how many were left out because the ledger does not have their
// beginning.
func Progress[S any](ctx context.Context, db *store.DB, clock kernel.Clock, m command.Module[S], o ProgressOptions) ([]Course, int, error) {
	balancer, ok := any(m).(command.Balancer[S])
	if !ok {
		return nil, 0, ErrNoBalances
	}
	key := make([]byte, 32)
	if _, err := rand.Read(key); err != nil {
		return nil, 0, err
	}
	now, courses, skipped := clock.Now(), []Course{}, 0
	for after := ""; ; {
		var players []string
		if err := db.Read(ctx, clock, func(tx *store.Tx) (err error) {
			players, err = command.Players(ctx, tx, m.GameID(), o.Realm, after, 200)
			return err
		}); err != nil {
			return nil, 0, err
		}
		if len(players) == 0 {
			break
		}
		for _, id := range players {
			after = id
			var course Course
			var whole, wanted bool
			if err := db.Read(ctx, clock, func(tx *store.Tx) error {
				state, stored, exists, err := command.Load(ctx, tx, m, &v1.PlayerRef{GameId: m.GameID(), RealmId: o.Realm, PlayerId: id})
				if err != nil || !exists || o.Wanted != nil && !o.Wanted(stored.Account) {
					return err
				}
				wanted = true
				if o.Kept > 0 && stored.Created.Before(now.Add(-o.Kept)) {
					return nil
				}
				course, whole, err = follow(ctx, tx, m.GameID(), id, o, stored, balancer.Balances(state)[o.Step])
				course.Quiet = max(minutes(now.Sub(stored.Updated)), 0)
				return err
			}); err != nil {
				return nil, 0, err
			}
			switch {
			case !wanted:
			case !whole:
				skipped++
			default:
				mac := hmac.New(sha256.New, key)
				mac.Write([]byte(id))
				course.ID = hex.EncodeToString(mac.Sum(nil))[:16]
				courses = append(courses, course)
			}
		}
	}
	slices.SortFunc(courses, func(a, b Course) int { return cmp.Compare(a.ID, b.ID) })
	return courses, skipped, nil
}

// follow reads one player's ledger. False: it does not begin where the player did.
func follow(ctx context.Context, tx *store.Tx, game, player string, o ProgressOptions, stored command.Stored, step int64) (Course, bool, error) {
	c := Course{Steps: []Reached{}}
	rows, err := tx.QueryContext(ctx, `SELECT created_ms, asset_kind, asset_id, delta, balance, reason FROM grea_ledger
 WHERE game_id=? AND realm_id=? AND player_id=? AND revision<=? ORDER BY revision, seq`, game, o.Realm, player, stored.Revision)
	if err != nil {
		return c, false, err
	}
	defer rows.Close()
	last, played, highest := stored.Created, time.Duration(0), int64(0)
	seen := func(at time.Time) {
		if gap := at.Sub(last); gap > 0 {
			if gap <= o.Idle {
				played += gap
			}
			last = at
		}
	}
	for rows.Next() {
		var e Entry
		var at int64
		if err := rows.Scan(&at, &e.Asset.Kind, &e.Asset.ID, &e.Delta, &e.Balance, &e.Reason); err != nil {
			return c, false, err
		}
		seen(time.UnixMilli(at))
		if e.Asset != o.Step {
			continue
		}
		if !e.Balance.Valid || highest == 0 && e.Balance.Int64 != e.Delta {
			return c, false, nil // from before the steps were booked
		}
		for highest < e.Balance.Int64 {
			highest++
			c.Steps = append(c.Steps, Reached{Step: highest, Played: minutes(played), Elapsed: minutes(last.Sub(stored.Created))})
		}
	}
	if err := rows.Err(); err != nil {
		return c, false, err
	}
	seen(stored.Updated)
	c.Played, c.Elapsed = minutes(played), minutes(last.Sub(stored.Created))
	return c, step <= highest, nil
}

// minutes keeps a tenth: enough for a report, too little to recognise a moment.
func minutes(d time.Duration) float64 { return float64(d.Round(6*time.Second)/(6*time.Second)) / 10 }
