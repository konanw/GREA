package players

import (
	"slices"
	"sync"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// book keeps what happened to every player. All players write into one book.
type book struct {
	clock kernel.Clock
	speed float64
	steps []string

	mu       sync.Mutex
	records  []*record
	online   int
	acts     int64
	drops    int64
	rejoins  []time.Duration
	turned   map[[2]string]int64
	errors   map[string]int64
	requests []time.Duration // since the last sample
	slowest  time.Duration
	total    int64
}

type record struct {
	online time.Duration // of the earlier connections
	since  time.Time     // zero while offline
	did    map[string]int64
	marks  map[string]mark
	ended  bool
	last   string

	commands int64 // sent in a fast run; they number the operation ids
}

// mark is the moment a player reached a step.
type mark struct {
	at  time.Duration
	did map[string]int64
}

func newBook(clock kernel.Clock, speed float64, steps []string) *book {
	return &book{clock: clock, speed: speed, steps: steps, turned: map[[2]string]int64{}, errors: map[string]int64{}}
}

func (b *book) add() *record {
	b.mu.Lock()
	defer b.mu.Unlock()
	r := &record{did: map[string]int64{}, marks: map[string]mark{}}
	b.records = append(b.records, r)
	return r
}

func (b *book) playedLocked(r *record) time.Duration {
	if r.since.IsZero() {
		return r.online
	}
	return r.online + time.Duration(float64(b.clock.Now().Sub(r.since))*b.speed)
}

func (b *book) played(r *record) time.Duration {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.playedLocked(r)
}

func (b *book) joined(r *record, lost time.Duration, again bool) {
	b.mu.Lock()
	defer b.mu.Unlock()
	r.since = b.clock.Now()
	b.online++
	if again {
		b.rejoins = append(b.rejoins, lost)
	}
}

func (b *book) left(r *record) {
	b.mu.Lock()
	defer b.mu.Unlock()
	r.online, r.since = b.playedLocked(r), time.Time{}
	b.online--
}

func (b *book) reach(r *record, step string) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if _, seen := r.marks[step]; seen {
		return
	}
	did := make(map[string]int64, len(r.did))
	for what, n := range r.did {
		did[what] = n
	}
	r.marks[step], r.last = mark{at: b.playedLocked(r), did: did}, step
	if !slices.Contains(b.steps, step) {
		b.errors["a step that Game.Steps does not list: "+step]++
	}
}

func (b *book) did(r *record, what string) {
	b.mu.Lock()
	defer b.mu.Unlock()
	r.did[what]++
}

func (b *book) refused(what, code string) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.turned[[2]string{what, code}]++
}

func (b *book) took(d time.Duration) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.requests = append(b.requests, d)
	b.slowest = max(b.slowest, d)
	b.total++
}

func (b *book) acted() {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.acts++
}

func (b *book) dropped() {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.drops++
}

func (b *book) failed(what string) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.errors[what]++
}

func (b *book) end(r *record) {
	b.mu.Lock()
	defer b.mu.Unlock()
	r.ended = true
}

// sample closes the time since the last one.
func (b *book) sample(at time.Duration) Sample {
	b.mu.Lock()
	defer b.mu.Unlock()
	slices.Sort(b.requests)
	s := Sample{Seconds: at.Seconds(), Joined: len(b.records), Online: b.online, Acts: b.acts, Requests: b.total, Rejoins: int64(len(b.rejoins)),
		MiddleMs: millis(at0(b.requests, 0.5)), HighMs: millis(at0(b.requests, 0.95))}
	for _, n := range b.errors {
		s.Errors += n
	}
	b.requests = b.requests[:0]
	return s
}

func millis(d time.Duration) float64 { return float64(d.Microseconds()) / 1000 }

// at0 is the value a share of the sorted list lies below, zero when empty.
func at0[T any](sorted []T, share float64) (v T) {
	if len(sorted) == 0 {
		return v
	}
	return sorted[int(share*float64(len(sorted)-1)+0.5)]
}
