package gateway

import (
	"context"
	"strconv"
	"strings"

	"google.golang.org/protobuf/encoding/protowire"
	"google.golang.org/protobuf/types/known/anypb"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// WebSocketAdapter optionally extends an existing HTTP Adapter. It gets one
// session per authorized Hello. Returning nil keeps the standard handlers.
type WebSocketAdapter interface {
	OpenWebSocket(api *Service, caller Caller, peer string) WebSocketSession
}

type ExecuteFunc func(context.Context, *clientv1.ExecuteRequest) (*v1.CommandResult, error)

// WebSocketSession methods are serialized by the connection's reader. Execute
// can handle a compatibility command or delegate once to the standard path.
// Poll can return unsolicited pushes after a protocol Ping has been answered.
type WebSocketSession interface {
	Execute(context.Context, *clientv1.ExecuteRequest, ExecuteFunc) (*v1.CommandResult, error)
	ObserveRead(*clientv1.ReadRequest, *v1.ReadReply)
	Poll(context.Context) []*clientv1.Push
}

// LegacyCommandID recognizes the reserved legacy/<decimal cmd> namespace.
func LegacyCommandID(kind string) (cmd uint16, legacy bool, err error) {
	number, legacy := strings.CutPrefix(kind, "legacy/")
	if !legacy {
		return 0, false, nil
	}
	id, err := strconv.ParseUint(number, 10, 16)
	if err != nil || id == 0 || strconv.FormatUint(id, 10) != number {
		return 0, true, kernel.Invalid("invalid legacy command id")
	}
	return uint16(id), true, nil
}

// CheckLegacyPayload validates the Any identity and wire syntax when the old
// line deliberately ignored the body and has no server-side message parser.
func CheckLegacyPayload(payload *anypb.Any, typeURL string) error {
	if payload == nil || payload.TypeUrl != typeURL {
		return kernel.Invalid("unexpected legacy command payload type")
	}
	for raw := payload.Value; len(raw) > 0; {
		number, _, n := protowire.ConsumeField(raw)
		if n < 0 || !number.IsValid() {
			return kernel.Invalid("malformed legacy command payload")
		}
		raw = raw[n:]
	}
	return nil
}
