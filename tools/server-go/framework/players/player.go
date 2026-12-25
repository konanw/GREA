// Package players plays a game without anybody in front of it. The game writes
// one behaviour, what a player sees and what it does about it, and the package
// runs it in two ways:
//
//   - Live: as real clients of a running server. Players join in groups, lose
//     their connections and come back, and are measured all the time.
//   - Fast: without a network in virtual time, many days in a minute, to see
//     how long it takes to get where. The same seed gives the same report.
//
// The behaviour talks to the server through a link of the game's own type L.
// A game on the framework's client protocol uses Wire and needs no code for
// it. A game with a protocol of its own, for example one whose server fights
// the battles and pushes what happens, gives its own link; steps, attempts,
// samples and the report are the same for both.
//
// These players are for development and test servers. Wire signs in only with
// the providers that the server's configuration forbids in production.
package players

import (
	"context"
	"errors"
	"math/rand/v2"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// ErrDone from Mind.Act ends the player: there is nothing left to do.
var ErrDone = errors.New("the player has finished")

// Rest from Mind.Act takes the player offline for a while, for example until
// the next day. It is no lost connection; Join follows when the player is back.
type Rest time.Duration

func (r Rest) Error() string { return "the player rests for " + time.Duration(r).String() }

// Game is what a game gives: how a player connects and how it thinks.
type Game[L any] struct {
	// Steps are the steps of the way through the game, in order. The report
	// says when players reach each of them and where they stop.
	Steps []string
	// Note is printed in every report: what the numbers do not say, for
	// example that the behaviour decides who wins and no battle is fought.
	Note string
	// Connect signs a player in. It is called again after a lost connection,
	// for the same Player and the same Mind.
	Connect func(ctx context.Context, p *Player) (L, error)
	// Close ends a link. It may be called while Act is waiting on the link.
	Close func(link L)
	// Mind makes the behaviour of one player. It lives as long as the player,
	// through lost connections.
	Mind func(p *Player) Mind[L]
	// World is called every Tick of virtual time in a fast run, before any
	// player acts at that moment. A game whose server fights the battles moves
	// its scene here; a game that only answers requests leaves it nil. Live
	// does not use it: a running server moves by itself.
	World func(now time.Time)
	Tick  time.Duration
}

func (g Game[L]) check() error {
	if g.Connect == nil || g.Close == nil || g.Mind == nil {
		return errors.New("a game needs Connect, Close and Mind")
	}
	if (g.World != nil) != (g.Tick > 0) {
		return errors.New("World and Tick belong together")
	}
	seen := map[string]bool{}
	for _, s := range g.Steps {
		if s == "" || seen[s] {
			return errors.New("steps need different names")
		}
		seen[s] = true
	}
	return nil
}

// Mind is the behaviour of one player.
type Mind[L any] interface {
	// Join is called first on every new link, also after a lost connection. The
	// server may then have more, or less, than the player last saw, because the
	// answer to the last request can be lost: read what it has and go on from
	// there. An error is a lost connection, as in Act.
	Join(ctx context.Context, link L) error
	// Act looks at what the link shows, does what a player would do now, and
	// says how long the player waits before looking again. An error is a lost
	// connection: the player connects and joins again. ErrDone ends the player.
	Act(ctx context.Context, link L) (time.Duration, error)
}

// Player is one of the players. Its methods are for the behaviour and the link.
type Player struct {
	// Number counts from 1. The same number and seed give the same player.
	Number int
	// Account is the name the player signs in with.
	Account string
	// Rand is the only source of chance a behaviour may use; with it a run can
	// be repeated.
	Rand *rand.Rand

	clock  kernel.Clock
	book   *book
	record *record
}

// Now is the time of the server the player is on.
func (p *Player) Now() time.Time { return p.clock.Now() }

// Played is how long the player has been online, without the breaks.
func (p *Player) Played() time.Duration { return p.book.played(p.record) }

// Reach notes that the player got to a step. Only the first time counts.
func (p *Player) Reach(step string) { p.book.reach(p.record, step) }

// Did counts one attempt at something: a battle, a kill, an upgrade. Compare
// attempts before times: players who need as many battles as real ones but half
// the time only do not open as many windows.
func (p *Player) Did(what string) { p.book.did(p.record, what) }

// Refused counts a request the server turned down. A behaviour that asks for
// the same impossible thing for hours shows up here.
func (p *Player) Refused(what, code string) { p.book.refused(what, code) }

// Took is how long a request took.
func (p *Player) Took(d time.Duration) { p.book.took(d) }
