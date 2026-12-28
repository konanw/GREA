package players

import (
	"context"
	"errors"
	"fmt"
	"math/rand/v2"
	"sync"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// LiveOptions say how a run against a running server goes.
type LiveOptions struct {
	// Players in all, Group of them at a time every GroupEvery. Group 0 lets
	// all of them in at once.
	Players    int
	Group      int
	GroupEvery time.Duration
	// For is how long the run takes from the first player on.
	For time.Duration
	// Drop players lose their connection every DropEvery and come back. That
	// is what brings leaks and lost progress to light.
	Drop      int
	DropEvery time.Duration
	// SampleEvery is the time between two lines of measurements (default 30s).
	SampleEvery time.Duration
	// Speed makes players wait less between two looks; 1 is normal.
	Speed float64
	// Account is the start of the account names (default "player").
	Account string
	Seed    uint64
	// OnSample sees every line when it is measured.
	OnSample func(Sample)
}

func (o *LiveOptions) check() error {
	if o.Group <= 0 {
		o.Group = o.Players
	}
	if o.SampleEvery == 0 {
		o.SampleEvery = 30 * time.Second
	}
	if o.Speed == 0 {
		o.Speed = 1
	}
	if o.Account == "" {
		o.Account = "player"
	}
	switch {
	case o.Players < 1 || o.For <= 0:
		return errors.New("a run needs players and a duration")
	case o.Speed < 0 || o.SampleEvery < 0 || o.GroupEvery < 0:
		return errors.New("speed and times are positive")
	case o.Group < o.Players && o.GroupEvery == 0:
		return errors.New("groups need the time between two of them")
	case o.Drop < 0 || o.Drop > 0 && o.DropEvery <= 0:
		return errors.New("dropping connections needs the time between two drops")
	case time.Duration((o.Players-1)/o.Group)*o.GroupEvery >= o.For:
		return errors.New("the run ends before the last group joins")
	}
	return nil
}

const (
	retryMin = time.Second
	retryMax = 30 * time.Second
)

// Live plays against a running server until the time is over or every player
// has finished.
func Live[L any](ctx context.Context, g Game[L], o LiveOptions) (*Report, error) {
	if err := errors.Join(g.check(), o.check()); err != nil {
		return nil, err
	}
	began, b := time.Now(), newBook(kernel.SystemClock, o.Speed, g.Steps)
	ctx, stop := context.WithTimeout(ctx, o.For)
	defer stop()
	var all []*seat[L]
	var wg sync.WaitGroup
	left := make(chan struct{})
	join := func() {
		for range min(o.Group, o.Players-len(all)) {
			n := len(all) + 1
			p := &Player{Number: n, Account: fmt.Sprintf("%s-%d", o.Account, n), Rand: rand.New(rand.NewPCG(o.Seed, uint64(n))),
				clock: kernel.SystemClock, book: b, record: b.add()}
			s := &seat[L]{game: g, player: p, speed: o.Speed, cut: make(chan struct{}, 1)}
			all = append(all, s)
			wg.Add(1)
			go func() {
				defer wg.Done()
				s.play(ctx)
			}()
		}
		if len(all) == o.Players {
			go func() {
				wg.Wait()
				close(left)
			}()
		}
	}
	var samples []Sample
	measure := func() {
		s := b.sample(time.Since(began))
		samples = append(samples, s)
		if o.OnSample != nil {
			o.OnSample(s)
		}
	}
	join()
	groups, drops, lines := ticker(o.GroupEvery), ticker(o.DropEvery), ticker(o.SampleEvery)
	defer groups.Stop()
	defer drops.Stop()
	defer lines.Stop()
	chance := rand.New(rand.NewPCG(o.Seed, 0))
	for running := true; running; {
		select {
		case <-left:
			running = false
		case <-ctx.Done():
			running = false
		case <-groups.C:
			if len(all) < o.Players {
				join()
			}
		case <-drops.C:
			for _, i := range chance.Perm(len(all))[:min(o.Drop, len(all))] {
				select {
				case all[i].cut <- struct{}{}:
				default:
				}
			}
		case <-lines.C:
			measure()
		}
	}
	stop()
	wg.Wait()
	measure()
	return b.report("live", g.Note, o.Seed, time.Since(began), samples), nil
}

// ticker never ticks when there is no time given.
func ticker(every time.Duration) *time.Ticker {
	if every > 0 {
		return time.NewTicker(every)
	}
	t := time.NewTicker(time.Hour)
	t.Stop()
	return t
}

// seat runs one player: connect, act, and connect again when the link is lost.
type seat[L any] struct {
	game   Game[L]
	player *Player
	speed  float64
	cut    chan struct{}
}

func (s *seat[L]) play(ctx context.Context) {
	b, r := s.player.book, s.player.record
	mind := s.game.Mind(s.player)
	var lost time.Time
	for wait := retryMin; ctx.Err() == nil; {
		link, err := s.game.Connect(ctx, s.player)
		if err != nil {
			if ctx.Err() != nil {
				return
			}
			b.failed("connect: " + err.Error())
			if !pause(ctx, jitter(wait)) {
				return
			}
			wait = min(wait*2, retryMax)
			continue
		}
		wait = retryMin
		b.joined(r, time.Since(lost), !lost.IsZero())
		err = s.stay(ctx, mind, link)
		s.game.Close(link)
		b.left(r)
		lost = time.Now()
		pausing := jitter(retryMin)
		var rest Rest
		switch {
		case errors.Is(err, ErrDone):
			b.end(r)
			return
		case ctx.Err() != nil:
			return
		case errors.As(err, &rest):
			lost, pausing = time.Time{}, time.Duration(float64(max(time.Duration(rest), 0))/s.speed)
		case errors.Is(err, errCut):
			b.dropped()
		default:
			b.failed("act: " + err.Error())
		}
		if !pause(ctx, pausing) {
			return
		}
	}
}

var errCut = errors.New("the connection was cut on purpose")

// stay joins and then acts on one link until it is lost.
func (s *seat[L]) stay(ctx context.Context, mind Mind[L], link L) error {
	select {
	case <-s.cut: // from before this connection
	default:
	}
	err := s.unlessCut(ctx, func(ctx context.Context) error { return mind.Join(ctx, link) })
	for err == nil {
		var wait time.Duration
		err = s.unlessCut(ctx, func(ctx context.Context) (err error) {
			wait, err = mind.Act(ctx, link)
			return err
		})
		s.player.book.acted()
		if err == nil {
			err = s.wait(ctx, wait)
		}
	}
	return err
}

func (s *seat[L]) wait(ctx context.Context, d time.Duration) error {
	t := time.NewTimer(time.Duration(float64(max(d, 0)) / s.speed))
	defer t.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-s.cut:
		return errCut
	case <-t.C:
		return nil
	}
}

// unlessCut lets a cut end a request that is under way, as a lost network does.
func (s *seat[L]) unlessCut(ctx context.Context, do func(context.Context) error) error {
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	over := make(chan struct{})
	defer close(over)
	go func() {
		select {
		case <-s.cut:
			cancel(errCut)
		case <-over:
		}
	}()
	err := do(ctx)
	if errors.Is(context.Cause(ctx), errCut) {
		return errCut
	}
	return err
}

func pause(ctx context.Context, d time.Duration) bool {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-t.C:
		return true
	}
}

// jitter keeps players who lost their connection together from coming back together.
func jitter(d time.Duration) time.Duration { return d/2 + rand.N(d) }
