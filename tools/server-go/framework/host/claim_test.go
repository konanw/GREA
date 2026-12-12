package host

import (
	"context"

	"google.golang.org/grpc/metadata"
)

// withClaim forges the in-process identity headers without the process secret.
func withClaim(ctx context.Context, role string) context.Context {
	return metadata.AppendToOutgoingContext(ctx, "grea-caller-role", role, "grea-caller-instance", "x", "grea-caller-secret", "guess")
}
