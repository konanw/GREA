package players

import (
	"container/heap"
	"context"
	"errors"
	"fmt"
	"math/rand/v2"
	"time"
)

// FastOptions say how a run in virtual time goes.
type FastOptions struct {
	Players int
	// For is how much time passes for the players. It costs only the work done in it.
	For time.Duration
	// Start is the time of the first moment. The default is the same for every
	// run, so that daily limits and opening hours come out the same.
	Start time.Time
	// Drop players lose their connection every DropEvery and come back.
	Drop      int
	DropEvery time.Duration
	// SampleEvery is the virtual time between two lines (default one day).
	SampleEvery time.Duration
	Account     string
	Seed        uint64
	OnSample    func(Sample)
}

// Monday morning.
var defaultStart = time.Date(2026, 1, 5, 8, 0, 0, 0, time.UTC)

func (o *FastOptions) check() error {
	if o.Start.IsZero() {
		o.Start = defaultStart
	}
	if o.SampleEvery == 0 {
		o.SampleEvery = 24 * time.Hour
	}
	if o.Account == "" {
		o.Account = "player"
	}
	switch {
	case o.Players < 1 || o.For <= 0:
		return errors.New("a run needs players and a duration")
	case o.SampleEvery < 0:
		return errors.New("times are positive")
	case o.Drop < 0 || o.Drop > 0 && o.DropEvery <= 0:
		return errors.New("dropping connections needs the time between two drops")
	}
	return nil
}

// Virtual is the clock of a fast run. It stands still while something happens
// and jumps to the next thing that does.
type Virtual struct{ now time.Time }

// Now is the virtual time.
func (v *Virtual) Now() time.Time { return v.now }

// NewVirtual starts at the time a run with these options starts.
func NewVirtual(o FastOptions) *Virtual {
	if o.Start.IsZero() {
		return &Virtual{now: defaultStart}
	}
	return &Virtual{now: o.Start}
}

// shortest is the least time between two looks of one player. Without it a
// behaviour that never waits would stop the virtual time.
const shortest = 10 * time.Millisecond

type moment struct {
	at   time.Time
	rank int // at the same time: the world, then players by number, cuts, measurements
	do   func()
}

type agenda []moment

func (a agenda) Len() int { return len(a) }
func (a agenda) Less(i, j int) bool {
	if a[i].at.Equal(a[j].at) {
		return a[i].rank < a[j].rank
	}
	return a[i].at.Before(a[j].at)
}
func (a agenda) Swap(i, j int) { a[i], a[j] = a[j], a[i] }
func (a *agenda) Push(x any)   { *a = append(*a, x.(moment)) }
func (a *agenda) Pop() any {
	old := *a
	last := old[len(old)-1]
	*a = old[:len(old)-1]
	return last
}

// Fast plays without a network in virtual time. Everything happens in one
// goroutine and in one order, so the same seed gives the same report, down to
// the last digit, as long as the game's rules use no chance of their own.
func Fast[L any](ctx context.Context, g Game[L], clock *Virtual, o FastOptions) (*Report, error) {
	if err := errors.Join(g.check(), o.check()); err != nil {
		return nil, err
	}
	f := &fast[L]{ctx: ctx, game: g, clock: clock, book: newBook(clock, 1, g.Steps), chance: rand.New(rand.NewPCG(o.Seed, 0))}
	began := clock.now
	end := began.Add(o.For)
	for n := 1; n <= o.Players; n++ {
		p := &Player{Number: n, Account: fmt.Sprintf("%s-%d", o.Account, n), Rand: rand.New(rand.NewPCG(o.Seed, uint64(n))),
			clock: clock, book: f.book, record: f.book.add()}
		s := &sitter[L]{fast: f, player: p, mind: g.Mind(p), backoff: retryMin}
		f.all = append(f.all, s)
		f.plan(0, n, s.connect)
	}
	if g.World != nil {
		f.every(g.Tick, 0, func() { g.World(clock.now) })
	}
	if o.Drop > 0 {
		f.every(o.DropEvery, o.Players+1, func() {
			for _, i := range f.chance.Perm(len(f.all))[:min(o.Drop, len(f.all))] {
				f.all[i].cut()
			}
		})
	}
	var samples []Sample
	measure := func() {
		s := f.book.sample(clock.now.Sub(began))
		samples = append(samples, s)
		if o.OnSample != nil {
			o.OnSample(s)
		}
	}
	f.every(o.SampleEvery, o.Players+2, measure)
	for f.playing(o.Players) && ctx.Err() == nil && f.err == nil && !f.agenda[0].at.After(end) {
		next := heap.Pop(&f.agenda).(moment)
		clock.now = next.at
		next.do()
	}
	if err := errors.Join(ctx.Err(), f.err); err != nil {
		return nil, err
	}
	if f.playing(o.Players) {
		clock.now = end
	}
	for _, s := range f.all {
		s.leave()
	}
	if took := clock.now.Sub(began).Seconds(); len(samples) == 0 || samples[len(samples)-1].Seconds < took {
		measure()
	}
	return f.book.report("fast", g.Note, o.Seed, clock.now.Sub(began), samples), nil
}

type fast[L any] struct {
	ctx    context.Context
	game   Game[L]
	clock  *Virtual
	book   *book
	chance *rand.Rand // for the run itself, so that it does not disturb the players' own
	agenda agenda
	all    []*sitter[L]
	ended  int
	err    error
}

func (f *fast[L]) playing(players int) bool { return f.ended < players }

func (f *fast[L]) plan(after time.Duration, rank int, do func()) {
	heap.Push(&f.agenda, moment{at: f.clock.now.Add(after), rank: rank, do: do})
}

func (f *fast[L]) every(d time.Duration, rank int, do func()) {
	f.plan(d, rank, func() {
		do()
		f.every(d, rank, do)
	})
}

func (f *fast[L]) jitter(d time.Duration) time.Duration {
	return d/2 + time.Duration(f.chance.Int64N(int64(d)))
}

// sitter is one player of a fast run.
type sitter[L any] struct {
	*fast[L]
	player  *Player
	mind    Mind[L]
	link    L
	online  bool
	lost    time.Time
	backoff time.Duration
	turn    int // counts connections, so that a plan made for an earlier one does nothing
}

func (s *sitter[L]) connect() {
	link, err := s.game.Connect(s.ctx, s.player)
	if err != nil {
		s.book.failed("connect: " + err.Error())
		s.plan(s.jitter(s.backoff), s.player.Number, s.connect)
		s.backoff = min(s.backoff*2, retryMax)
		return
	}
	s.link, s.online, s.backoff = link, true, retryMin
	s.turn++
	s.book.joined(s.player.record, s.clock.now.Sub(s.lost), !s.lost.IsZero())
	s.lost = time.Time{}
	if err := s.mind.Join(s.ctx, link); err != nil {
		s.stop(err)
		return
	}
	s.act(s.turn)
}

func (s *sitter[L]) act(turn int) {
	if !s.online || turn != s.turn {
		return
	}
	wait, err := s.mind.Act(s.ctx, s.link)
	s.book.acted()
	if err != nil {
		s.stop(err)
		return
	}
	s.plan(max(wait, shortest), s.player.Number, func() { s.act(turn) })
}

func (s *sitter[L]) leave() {
	if s.online {
		s.game.Close(s.link)
		s.book.left(s.player.record)
		s.online = false
	}
}

func (s *sitter[L]) stop(err error) {
	s.leave()
	pause := s.jitter(retryMin)
	var rest Rest
	switch {
	case errors.Is(err, ErrDone):
		s.book.end(s.player.record)
		s.ended++
		return
	case errors.As(err, &rest):
		pause = max(time.Duration(rest), shortest)
	case errors.Is(err, errCut):
		s.lost = s.clock.now
		s.book.dropped()
	default:
		s.lost = s.clock.now
		s.book.failed("act: " + err.Error())
	}
	s.plan(pause, s.player.Number, s.connect)
}

func (s *sitter[L]) cut() {
	if s.online {
		s.stop(errCut)
	}
}
