package players

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"google.golang.org/protobuf/types/known/wrapperspb"

	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/stack"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

const secret = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

type site struct {
	t                 *testing.T
	dir, listen, file string
	stop              func()
}

// open starts a server with the counter module; its data stay in the folder.
func open(t *testing.T) *site {
	t.Helper()
	s := &site{t: t, dir: t.TempDir(), listen: "127.0.0.1:0"}
	s.file = filepath.Join(s.dir, "companion.credential")
	if err := os.WriteFile(s.file, []byte(secret), 0o600); err != nil {
		t.Fatal(err)
	}
	s.start()
	t.Cleanup(func() { s.stop() })
	return s
}

func (s *site) start() {
	s.t.Helper()
	raw := fmt.Sprintf(`{"schemaVersion":1,"game":"sample","realm":"local","profile":"local","instance":"local-1",
 "gateway":{"listen":%q,"clientRate":1000,"clientBurst":4000,"sessionRate":200,"sessionBurst":400},
 "storage":{"driver":"sqlite","sqlite":{"path":"data"},"autoMigrate":true},"cache":{"driver":"memory"},
 "login":{"providers":[{"type":"companion","credentialFile":"companion.credential"}]}}`, s.listen)
	c, err := config.Parse([]byte(raw), s.dir)
	if err != nil {
		s.t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	ready, done := make(chan host.Ready, 1), make(chan error, 1)
	go func() {
		done <- stack.Run(ctx, c, stack.Game[*testkit.CounterState]{Module: testkit.Counter{Game: "sample", Version: "v1"}},
			stack.Options{Log: slog.New(slog.NewTextHandler(io.Discard, nil)), OnReady: func(r host.Ready) { ready <- r }})
	}()
	select {
	case r := <-ready:
		s.listen = strings.TrimPrefix(r.Facts["gateway.url"], "http://")
	case err := <-done:
		s.t.Fatal(err)
	case <-time.After(20 * time.Second):
		s.t.Fatal("not ready")
	}
	s.stop = func() {
		cancel()
		<-done
	}
}

func (s *site) door() *Door {
	return &Door{URL: "http://" + s.listen, Provider: "companion", CredentialFile: s.file}
}

// climber adds one at a time. It compares what the server keeps with what it was told.
type climber struct {
	p     *Player
	t     *testing.T
	total int64 // confirmed by the server
	sent  bool  // a request is under way; the answer may be lost
	goal  int64
}

func (c *climber) Join(ctx context.Context, w Wire) error {
	var kept wrapperspb.Int64Value
	if _, err := w.Read(ctx, "", nil, &kept); err != nil {
		return err
	}
	if kept.Value != c.total && !(c.sent && kept.Value == c.total+1) {
		c.t.Errorf("%s: the server has %d, the player %d", c.p.Account, kept.Value, c.total)
	}
	c.total, c.sent = kept.Value, false
	return nil
}

func (c *climber) Act(ctx context.Context, w Wire) (time.Duration, error) {
	c.p.Did("add")
	c.sent = true
	r, err := w.Change(ctx, "add", wrapperspb.Int64(1))
	if err != nil {
		return 0, err
	}
	if c.sent = false; r.Code == command.Applied {
		c.total++
	}
	for _, step := range []int64{3, 10} {
		if c.total >= step {
			c.p.Reach(fmt.Sprint("total ", step))
		}
	}
	if c.goal > 0 && c.total >= c.goal {
		return 0, ErrDone
	}
	return time.Second, nil
}

func climbing(t *testing.T, d *Door, goal int64) Game[Wire] {
	return Game[Wire]{Steps: []string{"total 3", "total 10", "total 1000000"}, Connect: d.Connect, Close: d.Close,
		Mind: func(p *Player) Mind[Wire] { return &climber{p: p, t: t, goal: goal} }}
}

func TestPlayersJoinInGroupsLoseTheirConnectionAndGoOn(t *testing.T) {
	s := open(t)
	var mu sync.Mutex
	g := climbing(t, s.door(), 0)
	var minds []*climber
	g.Mind = func(p *Player) Mind[Wire] {
		m := &climber{p: p, t: t}
		mu.Lock()
		defer mu.Unlock()
		minds = append(minds, m)
		return m
	}
	r, err := Live(t.Context(), g, LiveOptions{Players: 6, Group: 2, GroupEvery: 800 * time.Millisecond, For: 7 * time.Second,
		Drop: 2, DropEvery: 1500 * time.Millisecond, SampleEvery: time.Second, Speed: 20, Seed: 7})
	if err != nil {
		t.Fatal(err)
	}
	if r.Players != 6 || r.Drops < 4 || r.Rejoins < 4 || len(r.Errors) != 0 || r.RejoinMs.Middle < 400 {
		t.Errorf("joined %d, cut %d, back %d after %v ms, errors %v", r.Players, r.Drops, r.Rejoins, r.RejoinMs, r.Errors)
	}
	first := r.Steps[0]
	if first.Reached != 6 || first.Did["add"].Middle != 3 || r.Steps[1].Reached != 6 || r.Steps[1].Stopped != 6 || r.Steps[2].Reached != 0 {
		t.Errorf("%+v", r.Steps)
	}
	if n := len(r.Samples); n < 6 || r.Samples[0].Joined != 4 || r.Samples[n-1].Requests != r.Requests || r.Samples[1].MiddleMs <= 0 {
		t.Errorf("%+v", r.Samples)
	}
	for _, m := range minds {
		if m.total < 10 {
			t.Errorf("%s has only %d", m.p.Account, m.total)
		}
	}
}

func TestPlayersComeBackAfterTheServerRestarts(t *testing.T) {
	s := open(t)
	restarted := false
	r, err := Live(t.Context(), climbing(t, s.door(), 100), LiveOptions{Players: 1, For: time.Minute, SampleEvery: time.Second, Speed: 20,
		OnSample: func(x Sample) {
			if !restarted {
				restarted = true
				if x.Acts < 5 || x.Acts > 90 {
					t.Error("the restart does not come in the middle: ", x.Acts)
				}
				s.stop()
				s.start()
			}
		}})
	if err != nil {
		t.Fatal(err)
	}
	if r.Rejoins < 1 || len(r.Errors) == 0 || r.Ended != 1 {
		t.Errorf("back %d, ended %d, errors %v", r.Rejoins, r.Ended, r.Errors)
	}
}

func TestThePlayersEndWhenNothingIsLeft(t *testing.T) {
	r, err := Live(t.Context(), climbing(t, open(t).door(), 3), LiveOptions{Players: 3, For: time.Minute, Speed: 50})
	if err != nil {
		t.Fatal(err)
	}
	if r.Ended != 3 || r.Seconds > 20 || r.Steps[0].Reached != 3 || r.Steps[0].Stopped != 0 {
		t.Errorf("%+v", r)
	}
}

type stubborn struct{ p *Player }

func (stubborn) Join(context.Context, Wire) error { return nil }

func (s stubborn) Act(ctx context.Context, w Wire) (time.Duration, error) {
	_, err := w.Change(ctx, "add", wrapperspb.Int64(-1))
	return time.Second, err
}

func TestARequestThatIsAlwaysRefusedShowsUp(t *testing.T) {
	s := open(t)
	d := s.door()
	r, err := Live(t.Context(), Game[Wire]{Connect: d.Connect, Close: d.Close, Mind: func(p *Player) Mind[Wire] { return stubborn{p} }},
		LiveOptions{Players: 1, For: 2 * time.Second, Speed: 20})
	if err != nil {
		t.Fatal(err)
	}
	if len(r.Refused) != 1 || r.Refused[0].What != "add" || r.Refused[0].Code != "NEGATIVE" || r.Refused[0].Count < 10 {
		t.Errorf("%+v", r.Refused)
	}
}

// arena is a server with a protocol of its own that fights the battles itself
// and pushes the result: the behaviour only watches and moves on.
type arena struct {
	kills chan int
	quit  chan struct{}
}

type watcher struct {
	p     *Player
	kills int
}

func (w *watcher) Join(context.Context, *arena) error { return nil }

func (w *watcher) Act(ctx context.Context, a *arena) (time.Duration, error) {
	select {
	case n := <-a.kills:
		for range n {
			w.p.Did("kill")
			w.kills++
		}
	default:
	}
	if w.kills >= 5 {
		w.p.Reach("five kills")
		return 0, ErrDone
	}
	return 10 * time.Millisecond, nil
}

func TestAGameWhoseServerFightsUsesItsOwnLink(t *testing.T) {
	g := Game[*arena]{Steps: []string{"five kills"}, Close: func(a *arena) { close(a.quit) },
		Mind: func(p *Player) Mind[*arena] { return &watcher{p: p} },
		Connect: func(_ context.Context, p *Player) (*arena, error) {
			a := &arena{kills: make(chan int), quit: make(chan struct{})}
			go func() { // the battle goes on whatever the player does
				for {
					select {
					case <-time.After(20 * time.Millisecond):
					case <-a.quit:
						return
					}
					select {
					case a.kills <- 1:
					case <-a.quit:
						return
					}
				}
			}()
			return a, nil
		}}
	r, err := Live(t.Context(), g, LiveOptions{Players: 4, For: 10 * time.Second})
	if err != nil {
		t.Fatal(err)
	}
	if r.Ended != 4 || r.Steps[0].Reached != 4 || r.Steps[0].Did["kill"].Middle != 5 || r.Steps[0].Minutes.Middle <= 0 {
		t.Errorf("%+v", r.Steps)
	}
}

func TestPlayersGetIntoTestServersOnly(t *testing.T) {
	dir := t.TempDir()
	file := filepath.Join(dir, "tokens")
	raw, err := tokens(2, "player")
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(file, raw, 0o600); err != nil {
		t.Fatal(err)
	}
	for _, provider := range []string{"password", "", "store"} {
		if _, err := (&Door{Provider: provider, CredentialFile: file}).Connect(t.Context(), &Player{Number: 1}); err == nil || !strings.Contains(err.Error(), "test servers") {
			t.Errorf("%q: %v", provider, err)
		}
	}
	if _, err := (&Door{Provider: "devtoken", CredentialFile: file}).credential(&Player{Number: 3}); err == nil {
		t.Error("a player without a token")
	}
	// The other half of the lock: a production server refuses to start with the providers a Door takes.
	for _, provider := range []string{"companion", "devtoken"} {
		_, err := config.Parse([]byte(`{"schemaVersion":1,"game":"sample","realm":"r","profile":"single","environment":"production","instance":"one",
 "gateway":{"listen":"127.0.0.1:0"},"login":{"providers":[{"type":"`+provider+`","credentialFile":"tokens"}]}}`), dir)
		if err == nil || !strings.Contains(err.Error(), "the "+provider+" provider") {
			t.Errorf("a production server starts with %s: %v", provider, err)
		}
	}
}

func TestARunThatCannotWorkIsRefusedAtOnce(t *testing.T) {
	good := climbing(t, &Door{}, 0)
	for name, o := range map[string]LiveOptions{
		"no players":       {For: time.Second},
		"no time":          {Players: 1},
		"group, no time":   {Players: 4, Group: 2, For: time.Minute},
		"too short":        {Players: 4, Group: 1, GroupEvery: time.Minute, For: 3 * time.Minute},
		"drop, no time":    {Players: 1, Drop: 1, For: time.Second},
		"a negative speed": {Players: 1, For: time.Second, Speed: -1},
	} {
		if _, err := Live(t.Context(), good, o); err == nil {
			t.Error(name)
		}
	}
	twice := good
	twice.Steps = []string{"a", "a"}
	for _, g := range []Game[Wire]{{}, twice} {
		if _, err := Live(t.Context(), g, LiveOptions{Players: 1, For: time.Second}); err == nil {
			t.Error("the game is not complete")
		}
	}
}

func TestTheCommandLine(t *testing.T) {
	s, out := open(t), filepath.Join(t.TempDir(), "report.json")
	var said, failed strings.Builder
	setup := func(flags *flag.FlagSet) func(Run) (Game[Wire], error) {
		d, goal := Doors(flags), flags.Int64("goal", 0, "")
		return func(Run) (Game[Wire], error) {
			if *goal == 0 {
				return Game[Wire]{}, errors.New("no goal")
			}
			return climbing(t, d, *goal), nil
		}
	}
	args := []string{"live", "-url", "http://" + s.listen, "-credential-file", s.file, "-players", "2", "-for", "30s", "-speed", "50", "-out", out}
	if code := run(t.Context(), setup, args, &said, &failed); code != 1 || !strings.Contains(failed.String(), "no goal") {
		t.Fatal(code, failed.String())
	}
	if code := run(t.Context(), setup, append(args, "-goal", "3"), &said, &failed); code != 0 {
		t.Fatal(code, failed.String())
	}
	raw, err := os.ReadFile(out)
	if err != nil {
		t.Fatal(err)
	}
	var r Report
	if err := json.Unmarshal(raw, &r); err != nil || r.Contract != Contract || r.Ended != 2 || !strings.Contains(said.String(), "online") {
		t.Error(err, string(raw), said.String())
	}
	for _, args := range [][]string{nil, {"play"}, {"live"}, {"tokens", "-out", out, "extra"}} {
		if code := run(t.Context(), setup, args, io.Discard, io.Discard); code != 2 {
			t.Error(args, code)
		}
	}
	if code := run(t.Context(), setup, []string{"tokens", "-count", "3", "-out", out}, io.Discard, io.Discard); code != 0 {
		t.Error("tokens")
	}
	if raw, _ := os.ReadFile(out); strings.Count(string(raw), "\n") != 3 || !strings.Contains(string(raw), " player-3\n") {
		t.Error(string(raw))
	}
}
