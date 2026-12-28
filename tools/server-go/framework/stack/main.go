package stack

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/admin"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Main is the command line of a game server binary. Every game binary
// offers the same subcommands:
//
//	serve     -config <file>                  run the roles of the configuration
//	migrate   -config <file>                  apply pending migrations (servers)
//	check     -config <file>                  validate the configuration and list pending migrations
//	companion -bundle <dir> -data <dir> [-watch-stdin]   local profile for a client
//	admin     <command> -config <file> ...            look players up, grant, announce, ban, read the ledger
//	pki       -dir <dir> -instances role=id,...           development certificates
func Main[S any](factory Factory[S]) {
	os.Exit(run(factory, os.Args[1:], os.Stdout, os.Stderr))
}

func run[S any](factory Factory[S], args []string, stdout, stderr io.Writer) int {
	if len(args) == 0 {
		fmt.Fprintln(stderr, "usage: <binary> serve|migrate|check|companion|admin|pki|probe [flags]")
		return 2
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if args[0] == "admin" {
		if err := admin.Run(ctx, args[1:], adminOpener(factory), stdout, stderr); err != nil {
			fmt.Fprintln(stderr, "error:", err)
			return 1
		}
		return 0
	}
	fs := flag.NewFlagSet(args[0], flag.ContinueOnError)
	fs.SetOutput(stderr)
	cfgPath := fs.String("config", "", "configuration file")
	bundle := fs.String("bundle", "", "companion: absolute bundle directory")
	data := fs.String("data", "", "companion: absolute data directory")
	watch := fs.Bool("watch-stdin", false, "companion: stop when stdin closes")
	dir := fs.String("dir", "", "pki: output directory")
	instances := fs.String("instances", "", "pki: role=instance,...")
	target := fs.String("target", "", "probe: role whose internal listener is checked")
	if err := fs.Parse(args[1:]); err != nil {
		return 2
	}
	log := slog.New(slog.NewJSONHandler(stdout, nil))
	fail := func(err error) int {
		fmt.Fprintln(stderr, "error:", err)
		return 1
	}
	var g Game[S]
	load := func() (*config.Config, error) {
		if err := kernel.RejectTestClock(); err != nil {
			return nil, err
		}
		if *cfgPath == "" {
			return nil, errors.New("-config is required")
		}
		c, err := config.Load(*cfgPath)
		if err != nil {
			return nil, err
		}
		g, err = factory(c)
		return c, err
	}
	switch args[0] {
	case "serve":
		c, err := load()
		if err != nil {
			return fail(err)
		}
		if err := Run(ctx, c, g, Options{Log: log}); err != nil {
			return fail(err)
		}
	case "migrate":
		c, err := load()
		if err != nil {
			return fail(err)
		}
		if err := Migrate(ctx, c, g, log); err != nil {
			return fail(err)
		}
	case "check":
		c, err := load()
		if err != nil {
			return fail(err)
		}
		sets := g.OwnerSets()
		for _, r := range c.Roles {
			o, ok := kernel.OwnerOf(r)
			if !ok {
				continue
			}
			db, err := store.Open(ctx, c, o)
			if err != nil {
				return fail(err)
			}
			pending, err := store.Status(ctx, db, sets[o]...)
			db.Close()
			if err != nil {
				return fail(err)
			}
			for _, p := range pending {
				fmt.Fprintf(stdout, "pending %s %s#%d %s\n", o, p.Namespace, p.Version, p.Name)
			}
		}
		fmt.Fprintln(stdout, "configuration valid")
	case "companion":
		if *watch {
			go func() {
				_, _ = io.Copy(io.Discard, os.Stdin)
				cancel()
			}()
		}
		if err := RunCompanion(ctx, factory, CompanionOptions{Bundle: *bundle, Data: *data, Ready: stdout}); err != nil {
			return fail(err)
		}
	case "probe":
		// Isolation of a deployed peer from this process's identity (distributed profile).
		c, err := config.Load(*cfgPath)
		if err != nil {
			return fail(err)
		}
		results, err := rpc.ProbeIsolation(ctx, c, kernel.Role(*target))
		for _, r := range results {
			fmt.Fprintf(stdout, "probe %s %s %s code=%s ok=%v\n", *target, r.Check, r.Method, r.Code, r.OK)
		}
		if err != nil {
			return fail(err)
		}
	case "pki":
		m := map[kernel.Role]string{}
		for _, pair := range strings.Split(*instances, ",") {
			role, id, ok := strings.Cut(strings.TrimSpace(pair), "=")
			if !ok {
				return fail(errors.New("-instances is role=instance,..."))
			}
			m[kernel.Role(role)] = id
		}
		if *dir == "" || len(m) == 0 {
			return fail(errors.New("-dir and -instances are required"))
		}
		if err := rpc.DevPKI(*dir, m, 90*24*time.Hour); err != nil {
			return fail(err)
		}
	default:
		fmt.Fprintln(stderr, "unknown subcommand", args[0])
		return 2
	}
	return 0
}

// adminOpener reads the configuration of the server the administrator commands
// work on. For a companion, data is the directory it was started with.
func adminOpener[S any](factory Factory[S]) admin.Opener[S] {
	return func(file, data string) (admin.Game[S], error) {
		var none admin.Game[S]
		if file == "" {
			return none, errors.New("-config is required")
		}
		if err := kernel.RejectTestClock(); err != nil {
			return none, err
		}
		c, err := config.Load(file)
		if err != nil {
			return none, err
		}
		if data != "" {
			if c.Profile != config.Local {
				return none, errors.New("-data belongs to the local profile")
			}
			if data, err = filepath.Abs(data); err != nil {
				return none, err
			}
			c.Storage.SQLite.Path = filepath.Join(data, companionDatabases)
		}
		g, err := factory(c)
		if err != nil {
			return none, err
		}
		return admin.Game[S]{Config: c, Module: g.Module, Sets: g.OwnerSets()}, nil
	}
}
