package testkit

import (
	"context"
	"slices"
	"strings"
	"testing"
	"time"

	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/structpb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/ledger"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

type purse struct {
	t     *testing.T
	db    *store.DB
	clock *Clock
	p     *command.Pipeline[*PurseState]
	ref   *v1.PlayerRef
}

func newPurse(t *testing.T, open Opener) *purse {
	db := open(t, kernel.GameData)
	if _, err := store.Apply(context.Background(), db, 0, command.Migrations(), store.OutboxMigrations("grea.game.outbox")); err != nil {
		t.Fatal(err)
	}
	clock := NewClock(time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC))
	return &purse{t: t, db: db, clock: clock, p: &command.Pipeline[*PurseState]{DB: db, Clock: clock, Module: Purse{Game: "sample"}},
		ref: &v1.PlayerRef{GameId: "sample", RealmId: "r1", PlayerId: kernel.NewID()}}
}

func (h *purse) run(kind string, coins int64) *v1.CommandResult {
	h.t.Helper()
	payload, _ := anypb.New(wrapperspb.Int64(coins))
	r, err := h.p.Execute(context.Background(), command.Call{Player: h.ref, AccountID: "acct", RouteEpoch: 1},
		&v1.Command{OperationId: kernel.NewID(), Kind: kind, ConfigVersion: "v1", Payload: payload})
	if err != nil || r.Code != command.Applied {
		h.t.Fatalf("%s: %v %v", kind, r, err)
	}
	return r
}

func (h *purse) exec(query string, args ...any) {
	h.t.Helper()
	if _, err := h.db.Exec(query, args...); err != nil {
		h.t.Fatal(err)
	}
}

func (h *purse) entries(f ledger.Filter) []ledger.Entry {
	h.t.Helper()
	f.Game, f.Realm = "sample", "r1"
	var out []ledger.Entry
	if err := ledger.Each(context.Background(), h.db, f, func(e ledger.Entry) error { out = append(out, e); return nil }); err != nil {
		h.t.Fatal(err)
	}
	return out
}

func (h *purse) audit() ledger.Report {
	h.t.Helper()
	r, err := ledger.Audit(context.Background(), h.db, h.clock, h.p.Module, "r1", "")
	if err != nil {
		h.t.Fatal(err)
	}
	return r
}

func (h *purse) finding(kind string, off int64) ledger.Finding {
	h.t.Helper()
	r := h.audit()
	if len(r.Findings) != 1 || r.Findings[0].Kind != kind || r.Findings[0].Off != off {
		h.t.Fatalf("expected one %s of %d, got %+v", kind, off, r)
	}
	return r.Findings[0]
}

// RunLedgerSuite verifies that the ledger says why and how much was left, and
// that everything missing from it is found, on one dialect.
func RunLedgerSuite(t *testing.T, open Opener) {
	t.Run("reason, detail and balance of every change", func(t *testing.T) {
		h := newPurse(t, open)
		h.run("earn", 5)
		h.clock.Advance(24 * time.Hour)
		h.run("earn", -3)
		all := h.entries(ledger.Filter{})
		if len(all) != 3 || all[0].Reason != command.ReasonOpening || all[0].Balance.Int64 != 10 ||
			all[1].Reason != "earn" || all[1].Detail != "第 1 关" || all[1].Balance.Int64 != 15 || all[2].Delta != -3 || all[2].Balance.Int64 != 12 {
			t.Fatalf("%+v", all)
		}
		second := time.Date(2026, 1, 2, 0, 0, 0, 0, time.UTC)
		if day := h.entries(ledger.Filter{From: second, To: second.AddDate(0, 0, 1)}); len(day) != 1 || day[0].Delta != -3 {
			t.Fatalf("one day: %+v", day)
		}
		if newest := h.entries(ledger.Filter{Player: h.ref.PlayerId, Asset: coins, Reason: "earn", Newest: true, Limit: 1}); len(newest) != 1 || newest[0].Delta != -3 {
			t.Fatalf("newest: %+v", newest)
		}
		if none := h.entries(ledger.Filter{Asset: command.Asset{Kind: "item"}}); len(none) != 0 {
			t.Fatalf("another asset: %+v", none)
		}
		if r := h.audit(); r.Players != 1 || r.Entries != 3 || r.Unchecked != 0 || len(r.Findings) != 0 {
			t.Fatalf("audit of a good ledger: %+v", r)
		}
	})

	t.Run("a forgotten entry is found at its command", func(t *testing.T) {
		h := newPurse(t, open)
		h.run("earn", 5)
		h.run("leak", 7)
		h.run("earn", 1)
		if f := h.finding(ledger.Unexplained, 7); f.Command != "leak" || f.Revision != 2 {
			t.Fatalf("%+v", f)
		}
	})

	t.Run("a removed entry and a changed state are found", func(t *testing.T) {
		h := newPurse(t, open)
		h.run("earn", 5)
		h.run("earn", 6)
		h.run("earn", 7)
		h.exec(`DELETE FROM grea_ledger WHERE revision=2`)
		if f := h.finding(ledger.Gap, 6); f.Revision != 3 {
			t.Fatalf("%+v", f)
		}
		h = newPurse(t, open)
		h.run("earn", 5)
		h.exec(`UPDATE grea_aggregates SET state=?`, []byte(`{"holds":{"currency/coins":100}}`))
		h.finding(ledger.Differs, 85)
		h.run("earn", 1) // the next command does not hide it
		h.finding(ledger.Gap, 85)
	})

	t.Run("deleting what is old is no finding", func(t *testing.T) {
		h := newPurse(t, open)
		for range 5 {
			h.run("earn", 5)
			h.clock.Advance(24 * time.Hour)
		}
		n, err := ledger.Prune(context.Background(), h.db, "sample", "r1", h.clock.Now().Add(-60*time.Hour))
		if left := h.entries(ledger.Filter{}); err != nil || n != 4 || len(left) != 2 {
			t.Fatalf("deleted %d, left %+v, %v", n, left, err)
		}
		if r := h.audit(); len(r.Findings) != 0 || r.Unchecked != 0 {
			t.Fatalf("%+v", r)
		}
		if _, err := ledger.Prune(context.Background(), h.db, "sample", "r1", h.clock.Now()); err != nil {
			t.Fatal(err)
		}
		if r := h.audit(); len(r.Findings) != 0 || r.Unchecked != 1 {
			t.Fatalf("without any entry: %+v", r)
		}
	})

	t.Run("many old entries are deleted in parts", func(t *testing.T) {
		h := newPurse(t, open)
		h.run("earn", 5)
		h.run("earn", 5)
		// 3 rows become 3 * 2^11, in pairs of the same millisecond.
		for i := range 11 {
			h.exec(`INSERT INTO grea_ledger(game_id, realm_id, player_id, operation_id, seq, asset_kind, asset_id, delta, revision, created_ms)
 SELECT game_id, realm_id, player_id, operation_id, seq+?, asset_kind, asset_id, delta, revision, created_ms-1-seq/2 FROM grea_ledger`, 10<<i)
		}
		n, err := ledger.Prune(context.Background(), h.db, "sample", "r1", h.clock.Now())
		if left := h.entries(ledger.Filter{}); err != nil || n != 3<<11-3 || len(left) != 3 {
			t.Fatalf("deleted %d, left %d, %v", n, len(left), err)
		}
	})

	t.Run("entries of an older release are not judged", func(t *testing.T) {
		h := newPurse(t, open)
		h.run("earn", 5)
		h.exec(`UPDATE grea_ledger SET reason='', detail='', balance=NULL`)
		h.run("earn", 5)
		if r := h.audit(); len(r.Findings) != 0 {
			t.Fatalf("%+v", r)
		}
	})

	t.Run("how far players got, without saying who", func(t *testing.T) {
		h := newPurse(t, open)
		lamps := func(n float64) {
			gift, _ := structpb.NewStruct(map[string]any{"item/lamp": n})
			payload, _ := anypb.New(gift)
			if _, err := h.p.Execute(context.Background(), command.Call{Player: h.ref, System: true}, &v1.Command{OperationId: kernel.NewID(), Kind: "gift", ConfigVersion: "v1", Payload: payload}); err != nil {
				h.t.Fatal(err)
			}
		}
		h.run("earn", 5)
		h.clock.Advance(5 * time.Minute)
		lamps(1)
		h.clock.Advance(10 * time.Hour) // away
		lamps(1)
		h.clock.Advance(4 * time.Minute)
		lamps(2) // two steps at once
		h.clock.Advance(time.Hour)
		o := ledger.ProgressOptions{Realm: "r1", Step: command.Asset{Kind: "item", ID: "lamp"}, Idle: 10 * time.Minute}
		progress := func() ([]ledger.Course, int) {
			h.t.Helper()
			courses, skipped, err := ledger.Progress(context.Background(), h.db, h.clock, h.p.Module, o)
			if err != nil {
				h.t.Fatal(err)
			}
			return courses, skipped
		}
		courses, skipped := progress()
		if len(courses) != 1 || skipped != 0 {
			t.Fatalf("%+v %d", courses, skipped)
		}
		c := courses[0]
		want := []ledger.Reached{{Step: 1, Played: 5, Elapsed: 5}, {Step: 2, Played: 5, Elapsed: 605}, {Step: 3, Played: 9, Elapsed: 609}, {Step: 4, Played: 9, Elapsed: 609}}
		if !slices.Equal(c.Steps, want) || c.Played != 9 || c.Elapsed != 609 || c.Quiet != 60 {
			t.Fatalf("%+v", c)
		}
		if again, _ := progress(); again[0].ID == c.ID || strings.Contains(h.ref.PlayerId, c.ID) {
			t.Fatal("the id of an export can be found again")
		}
		o.Wanted = func(account string) bool { return account != "acct" }
		if none, skipped := progress(); len(none) != 0 || skipped != 0 {
			t.Fatal("an unwanted account was counted")
		}
		// Whoever began before the ledger did is left out, not taken for quick.
		o.Wanted, o.Kept = nil, time.Hour
		if none, skipped := progress(); len(none) != 0 || skipped != 1 {
			t.Fatalf("%+v %d", none, skipped)
		}
		o.Kept = 0
		h.exec(`DELETE FROM grea_ledger WHERE revision<=2`)
		if none, skipped := progress(); len(none) != 0 || skipped != 1 {
			t.Fatalf("%+v %d", none, skipped)
		}
	})

	t.Run("the table of an older release is extended", func(t *testing.T) {
		db, old := open(t, kernel.GameData), command.Migrations()
		old.Migrations = old.Migrations[:3]
		if _, err := store.Apply(context.Background(), db, 0, old); err != nil {
			t.Fatal(err)
		}
		insert := `INSERT INTO grea_ledger(game_id, realm_id, player_id, operation_id, seq, asset_kind, asset_id, delta, revision, created_ms) VALUES('sample','r1','p',?,0,'currency','coins',5,1,1)`
		if _, err := db.Exec(insert, "before"); err != nil {
			t.Fatal(err)
		}
		if _, err := store.Apply(context.Background(), db, 0, command.Migrations()); err != nil {
			t.Fatal(err)
		}
		if _, err := db.Exec(insert, "after a rollback"); err != nil { // the older release still writes
			t.Fatal(err)
		}
		h := &purse{t: t, db: db}
		if all := h.entries(ledger.Filter{}); len(all) != 2 || all[0].Balance.Valid || all[0].Reason != "" || all[0].Delta != 5 {
			t.Fatalf("%+v", all)
		}
	})

	t.Run("what runs with the result succeeds or fails with it", func(t *testing.T) {
		h := newPurse(t, open)
		h.run("earn", 5)
		gift, _ := structpb.NewStruct(map[string]any{"currency/coins": 100})
		payload, _ := anypb.New(gift)
		cmd, calls := &v1.Command{OperationId: kernel.NewID(), Kind: "gift", ConfigVersion: "v1", Payload: payload}, 0
		give := func(result error) (*v1.CommandResult, error) {
			return h.p.Execute(context.Background(), command.Call{Player: h.ref, System: true, Detail: "admin:x",
				OnResult: func(context.Context, *store.Tx, *v1.CommandResult) error { calls++; return result }}, cmd)
		}
		if _, err := give(errPurse); err == nil || len(h.entries(ledger.Filter{})) != 2 {
			t.Fatalf("not undone: %v", err)
		}
		first, err := give(nil)
		again, err2 := give(nil)
		if err != nil || err2 != nil || first.Replayed || !again.Replayed || calls != 3 {
			t.Fatalf("%v %v %v %v, %d calls", first, err, again, err2, calls)
		}
		if got := h.entries(ledger.Filter{Reason: "gift"}); len(got) != 1 || got[0].Detail != "admin:x" || got[0].Balance.Int64 != 115 {
			t.Fatalf("%+v", got)
		}
	})
}
