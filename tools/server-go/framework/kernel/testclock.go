package kernel

import (
	"fmt"
	"os"
	"strings"
	"time"
)

// TestClockEnv shifts the clock of a local companion for acceptance tests:
// "offset:<duration>" (for example "offset:26h30m" or "offset:-90m") runs at
// normal speed, shifted from the wall clock. Only RunCompanion honours it; a
// server started any other way refuses to start while it is set.
//
// There is no frozen form: rate limits, leases and retries use the same clock
// and would stop with it. Starting every run at the same shifted time of day
// is as repeatable.
const TestClockEnv = "GREA_QA_CLOCK"

// maxTestShift keeps a typing error from producing timestamps that saved data
// or clients cannot represent.
const maxTestShift = 10 * 366 * 24 * time.Hour

// Shifted runs at the speed of base, offset by a fixed duration.
func Shifted(base Clock, offset time.Duration) Clock {
	return ClockFunc(func() time.Time { return base.Now().Add(offset) })
}

// ParseTestClock reads the value of TestClockEnv.
func ParseTestClock(value string) (time.Duration, error) {
	raw, ok := strings.CutPrefix(value, "offset:")
	if !ok {
		return 0, fmt.Errorf("%s must be offset:<duration>, got %q", TestClockEnv, value)
	}
	offset, err := time.ParseDuration(raw)
	if err != nil {
		return 0, fmt.Errorf("%s: %w", TestClockEnv, err)
	}
	if offset > maxTestShift || offset < -maxTestShift {
		return 0, fmt.Errorf("%s shifts the clock by more than ten years", TestClockEnv)
	}
	return offset, nil
}

// CompanionClock returns the clock of a local companion and its shift from
// the wall clock: the system clock unless TestClockEnv is set. A client
// adapter that stamps its own times must use the same clock.
func CompanionClock() (Clock, time.Duration, error) {
	value := os.Getenv(TestClockEnv)
	if value == "" {
		return SystemClock, 0, nil
	}
	offset, err := ParseTestClock(value)
	if err != nil {
		return nil, 0, err
	}
	return Shifted(SystemClock, offset), offset, nil
}

// RejectTestClock fails while TestClockEnv is set, for commands that serve or
// change anything but a local companion.
func RejectTestClock() error {
	if os.Getenv(TestClockEnv) != "" {
		return fmt.Errorf("%s is only honoured by the local companion", TestClockEnv)
	}
	return nil
}
