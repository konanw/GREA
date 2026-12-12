package kernel

import (
	"context"
	"errors"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// Errors crossing a role boundary are gRPC status errors with a fixed, small
// vocabulary. Messages are for operators; clients branch on the code only.
// Internal details (SQL, file paths, tokens) never go into a message.

func Invalid(msg string) error         { return status.Error(codes.InvalidArgument, msg) }
func Unauthenticated(msg string) error { return status.Error(codes.Unauthenticated, msg) }
func Denied(msg string) error          { return status.Error(codes.PermissionDenied, msg) }
func NotFound(msg string) error        { return status.Error(codes.NotFound, msg) }
func Conflict(msg string) error        { return status.Error(codes.Aborted, msg) }
func Precondition(msg string) error    { return status.Error(codes.FailedPrecondition, msg) }
func Exhausted(msg string) error       { return status.Error(codes.ResourceExhausted, msg) }

// Unavailable means "not done, safe to retry with the same operation id".
func Unavailable(msg string) error { return status.Error(codes.Unavailable, msg) }

// Unknown means the outcome cannot be known (for example a commit whose
// acknowledgement was lost). Callers must query or retry with the same id.
func Unknown(msg string) error { return status.Error(codes.Unknown, msg) }

func Internal(msg string) error { return status.Error(codes.Internal, msg) }

// FromContext converts a context failure into the matching status.
func FromContext(err error) error {
	switch {
	case errors.Is(err, context.DeadlineExceeded):
		return status.Error(codes.DeadlineExceeded, "deadline exceeded")
	case errors.Is(err, context.Canceled):
		return status.Error(codes.Canceled, "canceled")
	}
	return err
}

// Code returns the status code of err (OK for nil, Unknown for plain errors).
func Code(err error) codes.Code { return status.Code(err) }

// Public returns err if it is a status error and a generic Internal error
// otherwise, so that wrapped driver errors never leak across a boundary.
func Public(err error) error {
	if err == nil {
		return nil
	}
	if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) {
		return FromContext(err)
	}
	// status.FromError also unwraps fmt.Errorf("%w") chains.
	if s, ok := status.FromError(err); ok {
		return s.Err()
	}
	return Internal("internal service failure")
}
