package command

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/timestamppb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Migrations creates the framework tables of the game owner.
func Migrations() store.Set {
	return store.Set{Namespace: "grea.game", Migrations: []store.Migration{
		{Version: 1, Name: "aggregates", Statements: []string{`CREATE TABLE grea_aggregates (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 player_id CHAR(32) NOT NULL,
 account_id VARCHAR(160) NOT NULL,
 revision BIGINT NOT NULL,
 owner_epoch BIGINT NOT NULL,
 schema_version INT NOT NULL,
 config_version VARCHAR(128) NOT NULL,
 state {blob} NOT NULL,
 created_ms BIGINT NOT NULL,
 updated_ms BIGINT NOT NULL,
 PRIMARY KEY (game_id, realm_id, player_id)
){table}`, `CREATE INDEX grea_aggregates_account ON grea_aggregates (game_id, realm_id, account_id)`}},
		{Version: 2, Name: "receipts", Statements: []string{`CREATE TABLE grea_receipts (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 player_id CHAR(32) NOT NULL,
 operation_id CHAR(32) NOT NULL,
 fingerprint CHAR(64) NOT NULL,
 code VARCHAR(64) NOT NULL,
 committed INT NOT NULL,
 message VARCHAR(512) NOT NULL,
 revision BIGINT NOT NULL,
 revision_free INT NOT NULL,
 result {blob} NULL,
 created_ms BIGINT NOT NULL,
 PRIMARY KEY (game_id, realm_id, player_id, operation_id)
){table}`, `CREATE INDEX grea_receipts_age ON grea_receipts (game_id, realm_id, player_id, created_ms)`}},
		{Version: 3, Name: "ledger", Statements: []string{`CREATE TABLE grea_ledger (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 player_id CHAR(32) NOT NULL,
 operation_id CHAR(32) NOT NULL,
 seq INT NOT NULL,
 asset_kind VARCHAR(64) NOT NULL,
 asset_id VARCHAR(128) NOT NULL,
 delta BIGINT NOT NULL,
 revision BIGINT NOT NULL,
 created_ms BIGINT NOT NULL,
 PRIMARY KEY (game_id, realm_id, player_id, operation_id, seq)
){table}`, `CREATE INDEX grea_ledger_revision ON grea_ledger (game_id, realm_id, player_id, revision)`}},
		// The defaults let the previous release of a server keep writing after a rollback.
		{Version: 4, Name: "ledger reason", Statements: []string{`ALTER TABLE grea_ledger ADD COLUMN reason VARCHAR(128) NOT NULL DEFAULT ''`}},
		{Version: 5, Name: "ledger detail", Statements: []string{`ALTER TABLE grea_ledger ADD COLUMN detail VARCHAR(160) NOT NULL DEFAULT ''`}},
		{Version: 6, Name: "ledger balance", Statements: []string{`ALTER TABLE grea_ledger ADD COLUMN balance BIGINT NULL`}},
		{Version: 7, Name: "ledger age", Statements: []string{`CREATE INDEX grea_ledger_age ON grea_ledger (game_id, realm_id, created_ms)`}},
	}}
}

// Retention bounds the receipts of one aggregate.
type Retention struct {
	// Receipts younger than this are always kept.
	RetainFor time.Duration
	// The newest KeepLatest receipts are always kept, whatever their age.
	KeepLatest int
	// Prune runs on every PruneEvery-th committed revision.
	PruneEvery uint64
}

// Pipeline executes commands of one module against the game owner database.
type Pipeline[S any] struct {
	DB        *store.DB
	Clock     kernel.Clock
	Module    Module[S]
	Retention Retention
}

// Call identifies who issues a command.
type Call struct {
	Player    *v1.PlayerRef
	AccountID string
	// RouteEpoch is the owner fence from the world route (0 for system calls,
	// which never move ownership forward).
	RouteEpoch uint64
	System     bool
	// Detail is kept with the ledger entries that name none of their own.
	Detail string
	// OnResult runs at the end of the command's transaction with its outcome,
	// also for a refusal and a replay. An error undoes the command.
	OnResult func(ctx context.Context, tx *store.Tx, r *v1.CommandResult) error
}

type aggregate struct {
	exists   bool
	account  string
	revision uint64
	epoch    uint64
	schema   int
	state    []byte
}

// Execute runs one command. Business outcomes (applied, rejected, conflicts)
// are returned as a CommandResult; errors are reserved for "not done" or
// "unknown" conditions the caller handles by retrying with the same id.
func (p *Pipeline[S]) Execute(ctx context.Context, call Call, cmd *v1.Command) (*v1.CommandResult, error) {
	m := p.Module
	if call.Player == nil || call.Player.GameId != m.GameID() || !kernel.ValidKey(call.Player.RealmId, 64) || !kernel.ValidID(call.Player.PlayerId) {
		return nil, kernel.Invalid("player reference required")
	}
	if !call.System && call.AccountID == "" {
		return nil, kernel.Unauthenticated("account required")
	}
	if cmd == nil || !kernel.ValidID(cmd.OperationId) || !kernel.ValidKey(cmd.Kind, 128) {
		return nil, kernel.Invalid("operation id and kind required")
	}
	spec, ok := m.Kind(cmd.Kind)
	if !ok {
		return nil, kernel.Invalid("unknown command kind")
	}
	if spec.RevisionFree != (cmd.ExpectedRevision == nil) {
		return nil, kernel.Invalid("expected revision presence does not match the command kind")
	}
	payload := m.NewPayload(cmd.Kind)
	if payload == nil || cmd.Payload == nil || cmd.Payload.MessageIs(payload) == false {
		return nil, kernel.Invalid("payload type does not match the command kind")
	}
	if err := cmd.Payload.UnmarshalTo(payload); err != nil {
		return nil, kernel.Invalid("payload cannot be decoded")
	}
	fingerprint, err := Fingerprint(cmd.Kind, cmd.ExpectedRevision, payload)
	if err != nil {
		return nil, kernel.Invalid("payload cannot be encoded")
	}
	now := p.Clock.Now()
	if cmd.ConfigVersion != m.ConfigVersion() {
		// No receipt: once the client loads the current config the same
		// operation id runs normally (or replays, if it had committed).
		replayed, err := p.replayOnly(ctx, call, cmd.OperationId, fingerprint)
		if err != nil || replayed != nil {
			return replayed, err
		}
		return &v1.CommandResult{OperationId: cmd.OperationId, Code: ConfigMismatch, Outcome: v1.Outcome_OUTCOME_NOT_COMMITTED,
			Message: "config version differs from the server", ServerTime: timestamppb.New(now)}, nil
	}

	var prepared any
	if prep, ok := any(m).(Preparer); ok && prep.Prepares(cmd.Kind) {
		var replayed *v1.CommandResult
		if call.OnResult == nil { // it needs the transaction, which finds the receipt itself
			replayed, err = p.replayOnly(ctx, call, cmd.OperationId, fingerprint)
		}
		if err != nil || replayed != nil {
			if replayed != nil {
				// Return the view through the normal path below.
				return p.withView(ctx, call, replayed)
			}
			return nil, err
		}
		prepared, err = prep.Prepare(ctx, call.Player, call.AccountID, Input{OperationID: cmd.OperationId, Kind: cmd.Kind, Payload: payload})
		if err != nil {
			return nil, kernel.Public(err)
		}
	}

	var result *v1.CommandResult
	var finalState S
	var haveState bool
	var view string
	var reply proto.Message
	work := func(tx *store.Tx) error {
		result, view, haveState, reply = nil, "", false, nil
		ref := call.Player
		agg, err := lockAggregate(ctx, tx, ref)
		if err != nil {
			return err
		}
		// Ownership and the route fence come before anything is revealed,
		// including a stored receipt.
		if agg.exists && !call.System && agg.account != call.AccountID {
			return kernel.Denied("player belongs to another account")
		}
		// The owner fence applies to every caller that names an epoch; system
		// calls made by a node that holds a lease pass its epoch too.
		if agg.exists && (!call.System || call.RouteEpoch > 0) && agg.epoch > call.RouteEpoch {
			return kernel.Precondition("stale route; resolve the player again")
		}
		r, found, err := findReceipt(ctx, tx, ref, cmd.OperationId)
		if err != nil {
			return err
		}
		mctx := &Context{Context: ctx, Player: ref, AccountID: call.AccountID, Now: tx.Now, Tx: tx, System: call.System, Prepared: prepared}
		if found {
			if r.fingerprint != fingerprint {
				result = &v1.CommandResult{OperationId: cmd.OperationId, Code: OperationConflict, Outcome: v1.Outcome_OUTCOME_NOT_COMMITTED,
					Message: "operation id was used for another command", Revision: agg.revision}
				return nil
			}
			result = r.toResult(cmd.OperationId)
			if agg.exists {
				finalState, err = m.Decode(agg.schema, agg.state)
				if err != nil {
					return kernel.Internal("stored state cannot be decoded")
				}
				haveState = true
			}
			view = "\x00replay"
			return nil
		}
		var state S
		if !agg.exists {
			if !spec.Creates || call.System {
				result = &v1.CommandResult{OperationId: cmd.OperationId, Code: PlayerNotFound, Outcome: v1.Outcome_OUTCOME_NOT_COMMITTED,
					Message: "player does not exist yet"}
				return nil
			}
			state, err = m.New(mctx)
			if err != nil {
				return err
			}
		} else {
			state, err = m.Decode(agg.schema, agg.state)
			if err != nil {
				return kernel.Internal("stored state cannot be decoded")
			}
		}
		if cmd.ExpectedRevision != nil && *cmd.ExpectedRevision != agg.revision {
			result = &v1.CommandResult{OperationId: cmd.OperationId, Code: RevisionConflict, Outcome: v1.Outcome_OUTCOME_NOT_COMMITTED,
				Message: "state changed; resynchronize", Revision: agg.revision}
			finalState, view, haveState = state, "", agg.exists
			return nil
		}
		book := openBook(m, state, agg.exists)
		next, decision, err := m.Apply(mctx, state, Input{OperationID: cmd.OperationId, Kind: cmd.Kind, Payload: payload, Revision: agg.revision})
		if err != nil {
			return err
		}
		code := decision.Code
		if code == "" {
			if decision.Commit {
				code = Applied
			} else {
				code = Rejected
			}
		}
		if decision.Commit != (code == Applied) {
			return kernel.Internal("module decision code does not match commit")
		}
		resultAny, err := pack(decision.Result)
		if err != nil {
			return kernel.Internal("module result cannot be encoded")
		}
		revision := agg.revision
		if decision.Commit {
			revision++
			schema, raw, err := m.Encode(next)
			if err != nil {
				return kernel.Internal("state cannot be encoded")
			}
			account := agg.account
			if !agg.exists {
				account = call.AccountID
			}
			epoch := max(agg.epoch, call.RouteEpoch)
			if err := saveAggregate(ctx, tx, ref, agg, account, revision, epoch, schema, m.ConfigVersion(), raw); err != nil {
				return err
			}
			if err := appendLedger(ctx, tx, ref, cmd.OperationId, revision, cmd.Kind, call.Detail, book.settle(next, decision.Ledger)); err != nil {
				return err
			}
			for i := range decision.Events {
				if decision.Events[i].ID == "" {
					decision.Events[i].ID = EventID(ref.GameId, ref.RealmId, ref.PlayerId, cmd.OperationId, i)
				}
			}
			if err := tx.Enqueue(ctx, decision.Events...); err != nil {
				return err
			}
			finalState, haveState = next, true
		} else {
			if len(decision.Ledger) > 0 || len(decision.Events) > 0 {
				return kernel.Internal("a rejected command cannot change assets or emit events")
			}
			finalState, haveState = state, agg.exists
		}
		result = &v1.CommandResult{OperationId: cmd.OperationId, Code: code, Message: decision.Message, Revision: revision, Result: resultAny,
			Outcome: map[bool]v1.Outcome{true: v1.Outcome_OUTCOME_COMMITTED, false: v1.Outcome_OUTCOME_NOT_COMMITTED}[decision.Commit]}
		view, reply = decision.View, decision.Reply
		if agg.exists || decision.Commit {
			// A rejection of a never-created player leaves no trace.
			if err := saveReceipt(ctx, tx, ref, cmd.OperationId, fingerprint, result, spec.RevisionFree); err != nil {
				return err
			}
		}
		if decision.Commit && p.Retention.PruneEvery > 0 && revision%p.Retention.PruneEvery == 0 {
			return pruneReceipts(ctx, tx, ref, p.Retention)
		}
		return nil
	}
	err = p.DB.Transact(ctx, p.Clock, func(tx *store.Tx) error {
		if err := work(tx); err != nil || call.OnResult == nil {
			return err
		}
		return call.OnResult(ctx, tx, result)
	})
	if err != nil {
		if errors.Is(err, store.ErrCommitUnknown) {
			return nil, kernel.Unknown("commit outcome unknown; retry with the same operation id")
		}
		return nil, kernel.Public(err)
	}
	result.ServerTime = timestamppb.New(now)
	if view == "\x00replay" {
		result.Replayed = true
		view = ""
	}
	if reply != nil {
		if result.View, err = pack(reply); err != nil {
			return nil, kernel.Internal("reply cannot be encoded")
		}
	} else if haveState && result.Code != OperationConflict {
		viewMsg, err := m.View(&Context{Context: ctx, Player: call.Player, AccountID: call.AccountID, Now: now}, finalState, view, nil)
		if err != nil {
			return nil, kernel.Public(err)
		}
		if result.View, err = pack(viewMsg); err != nil {
			return nil, kernel.Internal("view cannot be encoded")
		}
	}
	return result, nil
}

// withView attaches the current view to a replayed result found before the
// transaction.
func (p *Pipeline[S]) withView(ctx context.Context, call Call, res *v1.CommandResult) (*v1.CommandResult, error) {
	if res.Code == OperationConflict {
		return res, nil
	}
	read, err := p.Read(ctx, call, "", nil)
	if err != nil {
		return nil, err
	}
	res.View = read.View
	return res, nil
}

// replayOnly returns the stored result for an operation that already ran,
// without locking, so a client with a stale config still learns the outcome.
func (p *Pipeline[S]) replayOnly(ctx context.Context, call Call, op, fingerprint string) (*v1.CommandResult, error) {
	var out *v1.CommandResult
	err := p.DB.Read(ctx, p.Clock, func(tx *store.Tx) error {
		r, found, err := findReceipt(ctx, tx, call.Player, op)
		if err != nil || !found {
			return err
		}
		if r.fingerprint != fingerprint {
			out = &v1.CommandResult{OperationId: op, Code: OperationConflict, Outcome: v1.Outcome_OUTCOME_NOT_COMMITTED,
				Message: "operation id was used for another command"}
			return nil
		}
		out = r.toResult(op)
		out.Replayed = true
		return nil
	})
	if out != nil {
		out.ServerTime = timestamppb.New(p.Clock.Now())
	}
	return out, kernel.Public(err)
}

// Read projects the current state without changing it.
func (p *Pipeline[S]) Read(ctx context.Context, call Call, view string, query *anypb.Any) (*v1.ReadReply, error) {
	m := p.Module
	if call.Player == nil || call.Player.GameId != m.GameID() || !kernel.ValidID(call.Player.PlayerId) {
		return nil, kernel.Invalid("player reference required")
	}
	var agg aggregate
	var inTx proto.Message
	viewer, wantsTx := any(m).(TxViewer)
	wantsTx = wantsTx && viewer.ViewsInTransaction(view)
	err := p.DB.Read(ctx, p.Clock, func(tx *store.Tx) error {
		var err error
		agg, err = readAggregate(ctx, tx, call.Player, "")
		if err != nil || !wantsTx || !agg.exists {
			return err
		}
		if !call.System && agg.account != call.AccountID {
			return kernel.Denied("player belongs to another account")
		}
		state, err := m.Decode(agg.schema, agg.state)
		if err != nil {
			return kernel.Internal("stored state cannot be decoded")
		}
		inTx, err = m.View(&Context{Context: ctx, Player: call.Player, AccountID: call.AccountID, Now: tx.Now, Tx: tx}, state, view, query)
		return err
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	now := p.Clock.Now()
	reply := &v1.ReadReply{ConfigVersion: m.ConfigVersion(), ServerTime: timestamppb.New(now)}
	if !agg.exists {
		return reply, nil
	}
	if !call.System && agg.account != call.AccountID {
		return nil, kernel.Denied("player belongs to another account")
	}
	if wantsTx {
		reply.Exists, reply.Revision = true, agg.revision
		if reply.View, err = pack(inTx); err != nil {
			return nil, kernel.Internal("view cannot be encoded")
		}
		return reply, nil
	}
	state, err := m.Decode(agg.schema, agg.state)
	if err != nil {
		return nil, kernel.Internal("stored state cannot be decoded")
	}
	// The read transaction is closed here: a view may call other roles.
	msg, err := m.View(&Context{Context: ctx, Player: call.Player, AccountID: call.AccountID, Now: now}, state, view, query)
	if err != nil {
		return nil, kernel.Public(err)
	}
	reply.Exists, reply.Revision = true, agg.revision
	reply.View, err = pack(msg)
	if err != nil {
		return nil, kernel.Internal("view cannot be encoded")
	}
	return reply, nil
}

// ---------- SQL ----------

func lockAggregate(ctx context.Context, tx *store.Tx, ref *v1.PlayerRef) (aggregate, error) {
	return readAggregate(ctx, tx, ref, tx.ForUpdate())
}

func readAggregate(ctx context.Context, tx *store.Tx, ref *v1.PlayerRef, lock string) (aggregate, error) {
	a := aggregate{}
	err := tx.QueryRowContext(ctx, `SELECT account_id, revision, owner_epoch, schema_version, state FROM grea_aggregates
 WHERE game_id=? AND realm_id=? AND player_id=?`+lock, ref.GameId, ref.RealmId, ref.PlayerId).
		Scan(&a.account, &a.revision, &a.epoch, &a.schema, &a.state)
	if errors.Is(err, sql.ErrNoRows) {
		return a, nil
	}
	if err != nil {
		return a, fmt.Errorf("read aggregate: %w", err)
	}
	a.exists = true
	return a, nil
}

func saveAggregate(ctx context.Context, tx *store.Tx, ref *v1.PlayerRef, old aggregate, account string, revision, epoch uint64, schema int, config string, state []byte) error {
	if !old.exists {
		_, err := tx.ExecContext(ctx, `INSERT INTO grea_aggregates(game_id, realm_id, player_id, account_id, revision, owner_epoch, schema_version, config_version, state, created_ms, updated_ms)
 VALUES(?,?,?,?,?,?,?,?,?,?,?)`, ref.GameId, ref.RealmId, ref.PlayerId, account, revision, epoch, schema, config, state, tx.NowMs(), tx.NowMs())
		return err
	}
	res, err := tx.ExecContext(ctx, `UPDATE grea_aggregates SET revision=?, owner_epoch=?, schema_version=?, config_version=?, state=?, updated_ms=?
 WHERE game_id=? AND realm_id=? AND player_id=? AND revision=?`, revision, epoch, schema, config, state, tx.NowMs(),
		ref.GameId, ref.RealmId, ref.PlayerId, old.revision)
	if err != nil {
		return err
	}
	if n, err := res.RowsAffected(); err != nil || n != 1 {
		return kernel.Unavailable("aggregate changed concurrently; retry with the same operation id")
	}
	return nil
}

type receipt struct {
	fingerprint string
	code        string
	committed   bool
	message     string
	revision    uint64
	result      []byte
}

func (r receipt) toResult(op string) *v1.CommandResult {
	out := &v1.CommandResult{OperationId: op, Code: r.code, Message: r.message, Revision: r.revision,
		Outcome: v1.Outcome_OUTCOME_NOT_COMMITTED}
	if r.committed {
		out.Outcome = v1.Outcome_OUTCOME_COMMITTED
	}
	if len(r.result) > 0 {
		a := &anypb.Any{}
		if proto.Unmarshal(r.result, a) == nil {
			out.Result = a
		}
	}
	return out
}

func findReceipt(ctx context.Context, tx *store.Tx, ref *v1.PlayerRef, op string) (receipt, bool, error) {
	var r receipt
	var committed int
	err := tx.QueryRowContext(ctx, `SELECT fingerprint, code, committed, message, revision, result FROM grea_receipts
 WHERE game_id=? AND realm_id=? AND player_id=? AND operation_id=?`, ref.GameId, ref.RealmId, ref.PlayerId, op).
		Scan(&r.fingerprint, &r.code, &committed, &r.message, &r.revision, &r.result)
	if errors.Is(err, sql.ErrNoRows) {
		return r, false, nil
	}
	if err != nil {
		return r, false, fmt.Errorf("read receipt: %w", err)
	}
	r.committed = committed == 1
	return r, true, nil
}

func saveReceipt(ctx context.Context, tx *store.Tx, ref *v1.PlayerRef, op, fingerprint string, res *v1.CommandResult, free bool) error {
	var raw []byte
	if res.Result != nil {
		var err error
		if raw, err = proto.Marshal(res.Result); err != nil {
			return err
		}
	}
	msg := res.Message
	if len(msg) > 512 {
		msg = msg[:512]
	}
	b := func(v bool) int {
		if v {
			return 1
		}
		return 0
	}
	_, err := tx.ExecContext(ctx, `INSERT INTO grea_receipts(game_id, realm_id, player_id, operation_id, fingerprint, code, committed, message, revision, revision_free, result, created_ms)
 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)`, ref.GameId, ref.RealmId, ref.PlayerId, op, fingerprint, res.Code,
		b(res.Outcome == v1.Outcome_OUTCOME_COMMITTED), msg, res.Revision, b(free), raw, tx.NowMs())
	return err
}

// pruneReceipts deletes receipts that are both older than RetainFor and not
// among the newest KeepLatest of the aggregate.
func pruneReceipts(ctx context.Context, tx *store.Tx, ref *v1.PlayerRef, r Retention) error {
	var keepFrom int64
	err := tx.QueryRowContext(ctx, `SELECT created_ms FROM grea_receipts WHERE game_id=? AND realm_id=? AND player_id=?
 ORDER BY created_ms DESC LIMIT 1 OFFSET ?`, ref.GameId, ref.RealmId, ref.PlayerId, r.KeepLatest-1).Scan(&keepFrom)
	if errors.Is(err, sql.ErrNoRows) {
		return nil
	}
	if err != nil {
		return err
	}
	cutoff := min(keepFrom, tx.Now.Add(-r.RetainFor).UnixMilli())
	_, err = tx.ExecContext(ctx, `DELETE FROM grea_receipts WHERE game_id=? AND realm_id=? AND player_id=? AND created_ms < ?`,
		ref.GameId, ref.RealmId, ref.PlayerId, cutoff)
	return err
}
