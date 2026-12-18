package gateway

import (
	"container/list"
	"context"
	"crypto/sha256"
	"sync"

	"google.golang.org/protobuf/proto"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// CompatibilityMemo coalesces requests routed to a legacy owner and keeps a
// bounded replay window across gateway sockets. It is not a durable receipt
// store; an owner must still use the original operation ID in its transaction.
type CompatibilityMemo struct {
	mu        sync.Mutex
	entries   map[operationKey]*memoEntry
	completed list.List
	capacity  int
}

type operationKey struct{ scope, id string }

type memoEntry struct {
	fingerprint [sha256.Size]byte
	result      *v1.CommandResult
	done        chan struct{}
}

func NewCompatibilityMemo(capacity int) *CompatibilityMemo {
	if capacity < 1 {
		panic("compatibility memo capacity must be positive")
	}
	return &CompatibilityMemo{entries: make(map[operationKey]*memoEntry), capacity: capacity}
}

// Run invokes the owner at most once for a retained (scope, operation ID).
// Errors release the entry so the client may retry the same request.
func (m *CompatibilityMemo) Run(ctx context.Context, scope string, request *v1.Command, call func() (*v1.CommandResult, error)) (*v1.CommandResult, error) {
	encoded, err := proto.MarshalOptions{Deterministic: true}.Marshal(request)
	if err != nil {
		return nil, kernel.Invalid("legacy operation cannot be encoded")
	}
	fingerprint := sha256.Sum256(encoded)
	key := operationKey{scope, request.GetOperationId()}
	for {
		m.mu.Lock()
		entry := m.entries[key]
		if entry == nil {
			if len(m.entries) == m.capacity {
				oldest := m.completed.Front()
				if oldest == nil {
					m.mu.Unlock()
					return nil, kernel.Exhausted("legacy operation limit reached")
				}
				delete(m.entries, oldest.Value.(operationKey))
				m.completed.Remove(oldest)
			}
			entry = &memoEntry{fingerprint: fingerprint, done: make(chan struct{})}
			m.entries[key] = entry
			m.mu.Unlock()

			result, err := call()
			m.mu.Lock()
			if err != nil || result == nil {
				delete(m.entries, key)
			} else {
				entry.result = &v1.CommandResult{OperationId: result.OperationId, Code: result.Code,
					Outcome: result.Outcome, Message: result.Message, Revision: result.Revision, Result: result.Result,
					ServerTime: result.ServerTime, Replayed: true}
				entry.result = proto.CloneOf(entry.result)
				m.completed.PushBack(key)
			}
			close(entry.done)
			m.mu.Unlock()
			return result, err
		}
		if entry.fingerprint != fingerprint {
			m.mu.Unlock()
			return &v1.CommandResult{OperationId: key.id, Code: command.OperationConflict,
				Outcome: v1.Outcome_OUTCOME_NOT_COMMITTED}, nil
		}
		m.mu.Unlock()

		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-entry.done:
			if entry.result != nil {
				return proto.CloneOf(entry.result), nil
			}
		}
	}
}
