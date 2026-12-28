package players

import (
	"cmp"
	"encoding/json"
	"slices"
	"time"
)

// Contract names the report format; schemas/player-run.schema.json describes it.
const Contract = "grea-player-run"

// Report is one run.
type Report struct {
	Contract      string `json:"contract"`
	SchemaVersion int    `json:"schemaVersion"`
	// Kind is "live", real connections to a running server, or "fast", the
	// rules in virtual time without a network. Seconds are then virtual too.
	Kind string `json:"kind"`
	Note string `json:"note,omitempty"`
	Seed uint64 `json:"seed"`
	// Players joined; Ended of them had nothing left to do.
	Players int `json:"players"`
	Ended   int `json:"ended"`
	// Seconds the run took and how much faster than normal players acted.
	Seconds float64 `json:"seconds"`
	Speed   float64 `json:"speed"`

	Steps    []Step    `json:"steps"`
	Refused  []Refusal `json:"refused"`
	Errors   []Failure `json:"errors"`
	Drops    int64     `json:"drops"`
	Rejoins  int64     `json:"rejoins"`
	RejoinMs Spread    `json:"rejoinMs"`
	Requests int64     `json:"requests"`
	SlowMs   float64   `json:"slowestMs"`
	Samples  []Sample  `json:"samples"`
}

// Step says how many players reached a step, after how many attempts and how
// long they had been online by then. Stopped players got no further.
type Step struct {
	Name    string            `json:"name"`
	Reached int               `json:"reached"`
	Stopped int               `json:"stopped"`
	Did     map[string]Spread `json:"did"`
	Minutes Spread            `json:"minutes"`
	// Own counts from the step before: what this step alone took. It shows
	// where a change is, while Did and Minutes carry it on to every later step.
	Own Leg `json:"own"`
}

// Leg is the way from one step to the next.
type Leg struct {
	Did     map[string]Spread `json:"did"`
	Minutes Spread            `json:"minutes"`
}

// Spread is a tenth of the players, half of them and nine tenths.
type Spread struct {
	Low    float64 `json:"low"`
	Middle float64 `json:"middle"`
	High   float64 `json:"high"`
}

// Refusal is a request the server turned down.
type Refusal struct {
	What  string `json:"what"`
	Code  string `json:"code"`
	Count int64  `json:"count"`
}

// Failure is a lost connection or a failed sign-in, by its text.
type Failure struct {
	Text  string `json:"text"`
	Count int64  `json:"count"`
}

// Sample is one line of the run. Requests, Acts, Rejoins and Errors count from
// the start; the times of requests are those since the last sample.
type Sample struct {
	Seconds  float64 `json:"seconds"`
	Joined   int     `json:"joined"`
	Online   int     `json:"online"`
	Acts     int64   `json:"acts"`
	Requests int64   `json:"requests"`
	MiddleMs float64 `json:"middleMs"`
	HighMs   float64 `json:"highMs"`
	Rejoins  int64   `json:"rejoins"`
	Errors   int64   `json:"errors"`
}

func spread(values []float64) Spread {
	slices.Sort(values)
	return Spread{Low: at0(values, 0.1), Middle: at0(values, 0.5), High: at0(values, 0.9)}
}

func (b *book) report(kind, note string, seed uint64, took time.Duration, samples []Sample) *Report {
	b.mu.Lock()
	defer b.mu.Unlock()
	r := &Report{Contract: Contract, SchemaVersion: 1, Kind: kind, Note: note, Seed: seed, Players: len(b.records), Seconds: took.Seconds(),
		Speed: b.speed, Drops: b.drops, Rejoins: int64(len(b.rejoins)), Requests: b.total, SlowMs: millis(b.slowest),
		Steps: []Step{}, Refused: []Refusal{}, Errors: []Failure{}, Samples: samples}
	for _, x := range b.records {
		if x.ended {
			r.Ended++
		}
	}
	for n := range b.steps {
		r.Steps = append(r.Steps, b.step(n))
	}
	for key, n := range b.turned {
		r.Refused = append(r.Refused, Refusal{What: key[0], Code: key[1], Count: n})
	}
	slices.SortFunc(r.Refused, func(x, y Refusal) int {
		return cmp.Or(cmp.Compare(y.Count, x.Count), cmp.Compare(x.What, y.What), cmp.Compare(x.Code, y.Code))
	})
	for text, n := range b.errors {
		r.Errors = append(r.Errors, Failure{Text: text, Count: n})
	}
	slices.SortFunc(r.Errors, func(x, y Failure) int { return cmp.Or(cmp.Compare(y.Count, x.Count), cmp.Compare(x.Text, y.Text)) })
	var waits []float64
	for _, d := range b.rejoins {
		waits = append(waits, millis(d))
	}
	r.RejoinMs = spread(waits)
	return r
}

func (b *book) step(n int) Step {
	name := b.steps[n]
	s := Step{Name: name}
	var total, own []mark
	for _, x := range b.records {
		if x.last == name && !x.ended {
			s.Stopped++
		}
		m, ok := x.marks[name]
		if !ok {
			continue
		}
		total, own = append(total, m), append(own, m.since(x.before(b.steps[:n])))
	}
	s.Reached = len(total)
	s.Did, s.Minutes = spreads(total)
	s.Own.Did, s.Own.Minutes = spreads(own)
	return s
}

// before is the last of the steps the player reached; steps can be skipped.
func (r *record) before(steps []string) (last mark) {
	for _, name := range steps {
		if m, ok := r.marks[name]; ok && m.at >= last.at {
			last = m
		}
	}
	return last
}

func (m mark) since(before mark) mark {
	out := mark{at: max(m.at-before.at, 0), did: map[string]int64{}}
	for what, n := range m.did {
		out.did[what] = max(n-before.did[what], 0)
	}
	return out
}

func spreads(marks []mark) (map[string]Spread, Spread) {
	did, minutes := map[string]Spread{}, []float64{}
	names := map[string]bool{}
	for _, m := range marks {
		minutes = append(minutes, m.at.Minutes())
		for what := range m.did {
			names[what] = true
		}
	}
	for what := range names {
		var counts []float64
		for _, m := range marks {
			counts = append(counts, float64(m.did[what]))
		}
		did[what] = spread(counts)
	}
	return did, spread(minutes)
}

// JSON is the report as it is written to a file.
func (r *Report) JSON() []byte {
	raw, _ := json.MarshalIndent(r, "", "  ") // plain numbers and strings always encode
	return append(raw, '\n')
}
