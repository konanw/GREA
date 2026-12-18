package gateway

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"

	"google.golang.org/protobuf/types/known/anypb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
)

func TestLegacyCommandIDAndPayload(t *testing.T) {
	for _, tc := range []struct {
		kind   string
		cmd    uint16
		legacy bool
		bad    bool
	}{
		{"enterWorld", 0, false, false},
		{"legacy/1", 1, true, false},
		{"legacy/65535", 65535, true, false},
		{"legacy/65536", 0, true, true},
		{"legacy/01", 0, true, true},
		{"legacy/0", 0, true, true},
		{"legacy/", 0, true, true},
		{"legacy/+5", 0, true, true},
	} {
		cmd, legacy, err := LegacyCommandID(tc.kind)
		if cmd != tc.cmd || legacy != tc.legacy || (err != nil) != tc.bad {
			t.Errorf("%q decoded as %d, %t, %v", tc.kind, cmd, legacy, err)
		}
	}
	const url = "type.googleapis.com/example.v1.Legacy"
	if err := CheckLegacyPayload(&anypb.Any{TypeUrl: url, Value: []byte{0x08, 0x01, 0x12, 0x00}}, url); err != nil {
		t.Fatal(err)
	}
	for _, data := range []*anypb.Any{
		nil, {TypeUrl: "other.example/example.v1.Legacy"},
		{TypeUrl: url, Value: []byte{0x00, 0x00}},
		{TypeUrl: url, Value: []byte{0x12, 0x02, 0x00}},
	} {
		if err := CheckLegacyPayload(data, url); err == nil {
			t.Fatalf("accepted invalid payload %v", data)
		}
	}
}

func TestCompatibilityMemoCoalescesAndRetainsOutcome(t *testing.T) {
	memo := NewCompatibilityMemo(2)
	op := &v1.Command{OperationId: "op", Kind: "legacy/42"}
	var invoked atomic.Int32
	started, release := make(chan struct{}), make(chan struct{})
	call := func() (*v1.CommandResult, error) {
		invoked.Add(1)
		close(started)
		<-release
		return &v1.CommandResult{OperationId: op.OperationId, Code: command.Applied,
			Result: &anypb.Any{TypeUrl: "outcome"}, View: &anypb.Any{TypeUrl: "packets"}}, nil
	}
	type answer struct {
		res *v1.CommandResult
		err error
	}
	answers := make(chan answer, 2)
	run := func() {
		res, err := memo.Run(t.Context(), "one", op, call)
		answers <- answer{res, err}
	}
	go run()
	<-started
	conflict, err := memo.Run(t.Context(), "one", &v1.Command{OperationId: "op", Kind: "legacy/43"}, nil)
	if err != nil || conflict.GetCode() != command.OperationConflict {
		t.Fatalf("overlapping operation conflict: %v %v", conflict, err)
	}
	go run()
	close(release)
	var fresh, replay int
	for range 2 {
		a := <-answers
		if a.err != nil || a.res.GetCode() != command.Applied || a.res.GetResult().GetTypeUrl() != "outcome" {
			t.Fatalf("memo answer: %v %v", a.res, a.err)
		}
		if a.res.Replayed {
			replay++
			if a.res.View != nil {
				t.Fatal("replay included original, possibly stale packets")
			}
		} else {
			fresh++
		}
	}
	if invoked.Load() != 1 || fresh != 1 || replay != 1 {
		t.Fatalf("invoked=%d, first=%d replay=%d", invoked.Load(), fresh, replay)
	}
}

func TestCompatibilityMemoAllowsRetryAndEvictsCompleted(t *testing.T) {
	memo := NewCompatibilityMemo(1)
	a := &v1.Command{OperationId: "A"}
	transient := errors.New("transient")
	if _, err := memo.Run(t.Context(), "scope", a, func() (*v1.CommandResult, error) {
		return nil, transient
	}); !errors.Is(err, transient) {
		t.Fatalf("transient error not returned: %v", err)
	}
	var calls int
	call := func() (*v1.CommandResult, error) {
		calls++
		return &v1.CommandResult{Code: command.Applied}, nil
	}
	for _, scope := range []string{"scope", "scope", "other", "scope"} {
		if _, err := memo.Run(context.Background(), scope, a, call); err != nil {
			t.Fatal(err)
		}
	}
	if calls != 3 {
		t.Fatalf("owner called %d times, want first, other scope, then evicted", calls)
	}
}
