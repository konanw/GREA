// Package command is the single command pipeline of the game role. Every
// profile (local SQLite, single or distributed MySQL) runs exactly this code:
//
//	validate → fingerprint → transaction {
//	    lock aggregate → replay receipt? → ownership and route fence →
//	    expected revision → module.Apply → save state, ledger, outbox, receipt →
//	    prune old receipts
//	} → project view
//
// A game supplies a Module with its rules; it never touches transactions,
// receipts or revisions itself.
package command

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"strconv"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"

	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Business codes the pipeline itself produces. Modules add their own
// upper-case codes for rejections.
const (
	Applied           = "APPLIED"
	Rejected          = "REJECTED"
	RevisionConflict  = "REVISION_CONFLICT"
	OperationConflict = "OPERATION_CONFLICT"
	ConfigMismatch    = "CONFIG_MISMATCH"
	PlayerNotFound    = "PLAYER_NOT_FOUND"
	// AlreadyApplied is returned by a module for an idempotent system command
	// whose effect already exists although its receipt was pruned (for example
	// a purchase grant found in the module's own delivery inbox). Callers treat
	// it as success.
	AlreadyApplied = "ALREADY_APPLIED"
)

// TxViewer is implemented by modules whose views read their own tables and
// need the aggregate and those tables from one read snapshot. Views it
// accepts run inside the read transaction, with Context.Tx set (and so must
// not call other roles).
type TxViewer interface {
	ViewsInTransaction(view string) bool
}

// KindSpec declares how the pipeline treats one command kind.
type KindSpec struct {
	// RevisionFree commands carry no expected revision. They must be safe to
	// apply to whatever state is current (for example a purchase grant whose
	// idempotency comes from its operation id alone). Their receipts are the
	// only duplicate protection, so they are never pruned before RetainFor.
	RevisionFree bool
	// Creates allows the command to create the aggregate when it is absent.
	Creates bool
}

// Context is what a module sees while applying a command. Tx gives access to
// the module's own tables in the same transaction (mail, redeem codes).
type Context struct {
	context.Context
	Player    *v1.PlayerRef
	AccountID string
	Now       time.Time
	Tx        *store.Tx
	// System is true for commands issued by trusted roles (purchase grants),
	// not by a player.
	System bool
	// Prepared is what the module's Preparer returned for this command.
	Prepared any
}

// Input is one validated command.
type Input struct {
	OperationID string
	Kind        string
	Payload     proto.Message
	// Revision is the current aggregate revision (0 for a new aggregate).
	Revision uint64
}

// LedgerEntry is one asset change, appended for audit and reconciliation.
type LedgerEntry struct {
	Kind  string
	ID    string
	Delta int64
	// Reason says why the asset changed; the command kind when empty.
	Reason string
	// Detail names what the reason was about (an order, a level); Call.Detail
	// when empty. At most 160 bytes.
	Detail string
}

// Decision is a module's verdict on a command.
type Decision struct {
	// Commit stores the new state. A decision without Commit is a durable
	// rejection: its receipt is stored so a retry replays the same answer.
	Commit bool
	// Code is Applied for commits (default) or an upper-case rejection code.
	Code    string
	Message string
	// Result is kept in the receipt and returned on replay. Keep it small:
	// rewards and created ids, never a state snapshot.
	Result proto.Message
	Ledger []LedgerEntry
	Events []store.Event
	// View selects the projection returned to the caller ("" for the default).
	View string
	// Reply, when set, is returned to this caller instead of the view: data
	// computed for this execution only (a quote, an activity projection). It
	// is never stored; a replay returns the default view.
	Reply proto.Message
}

// Module is the game rule set for aggregates of type S. S is the in-memory
// state; its stored encoding is the module's choice (protobuf or JSON).
type Module[S any] interface {
	GameID() string
	// ConfigVersion is the content hash of the server config bundle the rules
	// run with. Commands carrying another version are refused.
	ConfigVersion() string
	Kind(kind string) (KindSpec, bool)
	// NewPayload returns an empty message of the payload type of kind, used
	// to decode and canonicalize the command payload.
	NewPayload(kind string) proto.Message
	New(ctx *Context) (S, error)
	Decode(schemaVersion int, raw []byte) (S, error)
	Encode(S) (schemaVersion int, raw []byte, err error)
	Apply(ctx *Context, state S, in Input) (S, Decision, error)
	// View projects state for a caller. view names the projection ("" is the
	// default); query carries its parameters (nil after a command).
	View(ctx *Context, state S, view string, query *anypb.Any) (proto.Message, error)
}

// Preparer is implemented by modules that need facts owned by other roles
// (world rankings, matchmaking) before deciding a command. Prepare runs
// before the transaction, so no row lock is held during the RPC; its result
// reaches Apply as Context.Prepared. A command that already has a receipt is
// replayed without calling Prepare.
type Preparer interface {
	// Prepares reports whether commands of kind need Prepare.
	Prepares(kind string) bool
	Prepare(ctx context.Context, player *v1.PlayerRef, account string, in Input) (any, error)
}

// Fingerprint binds an operation id to the command content. The config
// version is not part of it: a retry after a config update replays the
// committed result instead of conflicting.
func Fingerprint(kind string, expected *uint64, payload proto.Message) (string, error) {
	raw, err := proto.MarshalOptions{Deterministic: true}.Marshal(payload)
	if err != nil {
		return "", err
	}
	h := sha256.New()
	h.Write([]byte(kind))
	h.Write([]byte{0})
	if expected == nil {
		h.Write([]byte("free"))
	} else {
		var b [8]byte
		binary.BigEndian.PutUint64(b[:], *expected)
		h.Write(b[:])
	}
	h.Write([]byte{0})
	h.Write([]byte(proto.MessageName(payload)))
	h.Write([]byte{0})
	h.Write(raw)
	return hex.EncodeToString(h.Sum(nil)), nil
}

// DerivedID derives a stable 32-hex operation id from a parent identity and
// a position, for sub-operations and system commands (grants).
func DerivedID(parts ...string) string {
	h := sha256.New()
	for _, p := range parts {
		h.Write([]byte(p))
		h.Write([]byte{0})
	}
	return hex.EncodeToString(h.Sum(nil))[:32]
}

// EventID derives a deterministic outbox event id for the n-th event of an
// operation.
func EventID(game, realm, player, operation string, n int) string {
	h := sha256.Sum256([]byte(game + "\x00" + realm + "\x00" + player + "\x00" + operation + "\x00" + strconv.Itoa(n)))
	return hex.EncodeToString(h[:])
}

func pack(m proto.Message) (*anypb.Any, error) {
	if m == nil {
		return nil, nil
	}
	return anypb.New(m)
}
