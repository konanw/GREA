package kernel

import (
	"testing"
	"time"
)

func TestCompanionClockShiftsAtNormalSpeed(t *testing.T) {
	t.Setenv(TestClockEnv, "offset:26h30m")
	clock, offset, err := CompanionClock()
	if err != nil || offset != 26*time.Hour+30*time.Minute {
		t.Fatal(offset, err)
	}
	if d := time.Until(clock.Now()) - offset; d > time.Second || d < -time.Second {
		t.Fatalf("shift off by %s", d)
	}
	first := clock.Now()
	time.Sleep(20 * time.Millisecond)
	if !clock.Now().After(first) {
		t.Fatal("the shifted clock does not run")
	}
	if RejectTestClock() == nil {
		t.Fatal("other commands must refuse a test clock")
	}
}

func TestCompanionClockDefaultsToTheWallClock(t *testing.T) {
	t.Setenv(TestClockEnv, "")
	clock, offset, err := CompanionClock()
	if err != nil || offset != 0 || clock != SystemClock || RejectTestClock() != nil {
		t.Fatal(offset, err)
	}
}

func TestParseTestClockRejectsOtherForms(t *testing.T) {
	for _, value := range []string{"26h", "freeze:2026-12-15T09:00:00Z", "offset:", "offset:soon", "offset:200000h"} {
		if _, err := ParseTestClock(value); err == nil {
			t.Errorf("%q was accepted", value)
		}
	}
}
