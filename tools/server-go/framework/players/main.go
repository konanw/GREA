package players

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// Setup makes the game for one run. It adds the game's own flags and returns
// what makes the game once they are parsed.
type Setup[L any] func(flags *flag.FlagSet) func(Run) (Game[L], error)

// Run is what the game may need to know about the run it is made for.
type Run struct {
	Seed uint64
}

const usage = "usage: <program> live|tokens [flags]"

// Main is the command line of a game's players:
//
//	live   -players 50 -for 10m -out report.json ...   play against a running server
//	tokens -count 50 -out file                         make accounts for the devtoken provider of a test server
func Main[L any](setup Setup[L]) {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	os.Exit(run(ctx, setup, os.Args[1:], os.Stdout, os.Stderr))
}

func run[L any](ctx context.Context, setup Setup[L], args []string, stdout, stderr io.Writer) int {
	if len(args) == 0 {
		fmt.Fprintln(stderr, usage)
		return 2
	}
	flags := flag.NewFlagSet(args[0], flag.ContinueOnError)
	flags.SetOutput(stderr)
	out := flags.String("out", "", "file to write")
	var act func() ([]byte, error)
	switch args[0] {
	case "live":
		act = live(ctx, setup, flags, stdout)
	case "tokens":
		count := flags.Int("count", 0, "number of players")
		account := flags.String("account", "player", "start of the account names")
		act = func() ([]byte, error) { return tokens(*count, *account) }
	default:
		fmt.Fprintln(stderr, usage)
		return 2
	}
	if err := flags.Parse(args[1:]); err != nil {
		return 2
	}
	if *out == "" || flags.NArg() > 0 {
		fmt.Fprintln(stderr, "error: -out is required and nothing may follow the flags")
		return 2
	}
	raw, err := act()
	if err == nil {
		err = os.WriteFile(*out, raw, 0o600)
	}
	if err != nil {
		fmt.Fprintln(stderr, "error:", err)
		return 1
	}
	return 0
}

func live[L any](ctx context.Context, setup Setup[L], flags *flag.FlagSet, stdout io.Writer) func() ([]byte, error) {
	o := LiveOptions{OnSample: func(s Sample) {
		fmt.Fprintf(stdout, "%6.0fs  online %d/%d  requests %d  middle %.1f ms  95%% %.1f ms  back again %d  errors %d\n",
			s.Seconds, s.Online, s.Joined, s.Requests, s.MiddleMs, s.HighMs, s.Rejoins, s.Errors)
	}}
	flags.IntVar(&o.Players, "players", 10, "players in all")
	flags.IntVar(&o.Group, "group", 0, "players that join at a time, 0: all at once")
	flags.DurationVar(&o.GroupEvery, "group-every", 0, "time between two groups")
	flags.DurationVar(&o.For, "for", 5*time.Minute, "length of the run")
	flags.IntVar(&o.Drop, "drop", 0, "connections cut at a time")
	flags.DurationVar(&o.DropEvery, "drop-every", 0, "time between two cuts")
	flags.DurationVar(&o.SampleEvery, "sample-every", 30*time.Second, "time between two measurements")
	flags.Float64Var(&o.Speed, "speed", 1, "how much faster than normal players act")
	flags.StringVar(&o.Account, "account", "player", "start of the account names")
	flags.Uint64Var(&o.Seed, "seed", 1, "the same seed gives the same players")
	build := setup(flags)
	return func() ([]byte, error) {
		g, err := build(Run{Seed: o.Seed})
		if err != nil {
			return nil, err
		}
		r, err := Live(ctx, g, o)
		if err != nil {
			return nil, err
		}
		return r.JSON(), nil
	}
}

// tokens is a credential file for the devtoken provider, one line a player.
func tokens(count int, account string) ([]byte, error) {
	if count < 1 || count > 10000 || !kernel.ValidKey(account, 64) {
		return nil, errors.New("give 1 to 10000 players and a plain account name")
	}
	var b strings.Builder
	for n := range count {
		fmt.Fprintf(&b, "%s%s %s-%d\n", kernel.NewID(), kernel.NewID(), account, n+1)
	}
	return []byte(b.String()), nil
}

// Doors adds the flags of a Door, for a game that connects through Wire.
func Doors(flags *flag.FlagSet, topics ...string) *Door {
	d := &Door{Topics: topics}
	flags.StringVar(&d.URL, "url", "", "client address of the gateway")
	flags.StringVar(&d.Provider, "provider", "companion", "companion (local server) or devtoken (test server)")
	flags.StringVar(&d.CredentialFile, "credential-file", "", "companion secret, or the file made by tokens")
	return d
}
