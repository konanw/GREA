package players

import (
	"bytes"
	"context"
	"errors"
	"flag"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

// quickly runs the climbers of the live tests by the rules alone.
func quickly(t *testing.T, goal int64, o FastOptions) *Report {
	t.Helper()
	clock := NewVirtual(o)
	rules, err := NewRules(t.Context(), testkit.Counter{Game: "sample", Version: "v1"}, clock, o.Seed)
	if err != nil {
		t.Fatal(err)
	}
	g := climbing(t, &Door{}, goal)
	g.Connect, g.Close = rules.Connect, rules.Close
	r, err := Fast(t.Context(), g, clock, o)
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestTheSameBehaviourPlaysInVirtualTime(t *testing.T) {
	began := time.Now()
	r := quickly(t, 0, FastOptions{Players: 3, For: 30 * time.Minute, SampleEvery: 10 * time.Minute, Seed: 5})
	if took := time.Since(began); took > 20*time.Second {
		t.Errorf("half an hour took %v", took)
	}
	if s := r.Steps[1]; r.Kind != "fast" || r.Seconds != 1800 || s.Reached != 3 || s.Did["add"].Middle != 10 || s.Own.Did["add"].Middle != 7 ||
		s.Minutes.Middle != 9./60 || s.Own.Minutes.Middle < 7./60-1e-9 || s.Own.Minutes.Middle > 7./60+1e-9 {
		t.Errorf("%+v", r.Steps[1])
	}
	if len(r.Samples) != 3 || r.Samples[2].Online != 3 || r.Samples[0].Acts != 3*601 {
		t.Errorf("%+v", r.Samples)
	}
}

func TestTheSameSeedGivesTheSameReport(t *testing.T) {
	o := FastOptions{Players: 6, For: 10 * time.Minute, Drop: 3, DropEvery: 37 * time.Second, Seed: 9}
	first, second := quickly(t, 200, o), quickly(t, 200, o)
	if !bytes.Equal(first.JSON(), second.JSON()) {
		t.Errorf("%s\n%s", first.JSON(), second.JSON())
	}
	if first.Drops < 10 || first.Rejoins != first.Drops || first.Ended != 6 || len(first.Errors) != 0 {
		t.Errorf("cut %d, back %d, ended %d, errors %v", first.Drops, first.Rejoins, first.Ended, first.Errors)
	}
	if o.Seed++; bytes.Equal(first.JSON(), quickly(t, 200, o).JSON()) {
		t.Error("another seed gives the same report")
	}
}

// field is a scene the server moves by itself: a monster falls every third
// tick, whoever watches.
type field struct{ fallen, ticks int }

type hunter struct {
	p        *Player
	seen     int
	sittings int
}

func (h *hunter) Join(context.Context, *field) error {
	h.sittings++
	return nil
}

func (h *hunter) Act(_ context.Context, f *field) (time.Duration, error) {
	for ; h.seen < f.fallen; h.seen++ {
		h.p.Did("kill")
	}
	switch {
	case h.seen >= 100:
		h.p.Reach("a hundred")
		return 0, ErrDone
	case h.seen >= 50 && h.sittings == 1:
		h.p.Reach("fifty")
		return 0, Rest(8 * time.Hour)
	}
	return 0, nil // looks as often as it can
}

func TestAServerThatFightsIsMovedByTheVirtualClock(t *testing.T) {
	f := &field{}
	g := Game[*field]{Steps: []string{"fifty", "a hundred"}, Connect: func(context.Context, *Player) (*field, error) { return f, nil }, Close: func(*field) {},
		Mind: func(p *Player) Mind[*field] { return &hunter{p: p} }, Tick: 100 * time.Millisecond,
		World: func(time.Time) {
			if f.ticks++; f.ticks%3 == 0 {
				f.fallen++
			}
		}}
	var o FastOptions
	r, err := Fast(t.Context(), g, NewVirtual(o), FastOptions{Players: 1, For: 24 * time.Hour})
	if err != nil {
		t.Fatal(err)
	}
	// 50 kills are 15 seconds of play; the night is no play.
	if s := r.Steps; s[0].Minutes.Middle != 0.25 || s[0].Did["kill"].Middle != 50 || s[1].Reached != 1 || s[1].Minutes.Middle != 0.25 || r.Seconds < 8*3600 || r.Seconds > 8*3600+60 {
		t.Errorf("%+v after %v s", r.Steps, r.Seconds)
	}
	if r.Rejoins != 0 || r.Drops != 0 || r.Ended != 1 {
		t.Errorf("a rest is no lost connection: %+v", r)
	}
	g.Tick = 0
	if _, err := Fast(t.Context(), g, NewVirtual(o), FastOptions{Players: 1, For: time.Hour}); err == nil {
		t.Error("a world without a tick")
	}
}

func TestAFastPlayerWithoutAServerKeepsTrying(t *testing.T) {
	g := climbing(t, &Door{}, 0)
	tries := 0
	g.Connect = func(context.Context, *Player) (Wire, error) {
		tries++
		return nil, errors.New("closed")
	}
	var o FastOptions
	r, err := Fast(t.Context(), g, NewVirtual(o), FastOptions{Players: 1, For: time.Hour})
	if err != nil || len(r.Errors) != 1 || r.Errors[0].Count != int64(tries) || tries < 60 || tries > 400 {
		t.Error(err, tries, r)
	}
	if _, err := Fast(t.Context(), g, NewVirtual(o), FastOptions{}); err == nil {
		t.Error("a run without players")
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := Fast(ctx, g, NewVirtual(o), FastOptions{Players: 1, For: time.Hour}); !errors.Is(err, context.Canceled) {
		t.Error(err)
	}
}

func TestTheFastCommand(t *testing.T) {
	out := filepath.Join(t.TempDir(), "report.json")
	setup := func(*flag.FlagSet) func(Run) (Game[Wire], error) {
		return func(r Run) (Game[Wire], error) {
			if !r.Fast || r.Clock.Now() != time.Date(2026, 3, 1, 0, 0, 0, 0, time.UTC) {
				t.Error("the run is not described: ", r)
			}
			rules, err := NewRules(context.Background(), testkit.Counter{Game: "sample", Version: "v1"}, r.Clock, r.Seed)
			if err != nil {
				return Game[Wire]{}, err
			}
			g := climbing(t, &Door{}, 5)
			g.Connect, g.Close = rules.Connect, rules.Close
			return g, nil
		}
	}
	var said strings.Builder
	if code := run(t.Context(), setup, []string{"fast", "-players", "2", "-for", "1h", "-start", "2026-03-01T00:00:00Z", "-out", out}, &said, io.Discard); code != 0 {
		t.Fatal(code)
	}
	if raw, _ := os.ReadFile(out); !strings.Contains(string(raw), `"kind": "fast"`) || !strings.Contains(said.String(), "days") {
		t.Error(string(raw), said.String())
	}
}
