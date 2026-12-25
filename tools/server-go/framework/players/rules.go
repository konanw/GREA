package players

import (
	"context"
	"database/sql"
	"fmt"
	"strconv"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Rules runs the commands of a game in this process: the game's own module in
// the framework's own pipeline, on a store in memory. A behaviour written for
// Wire plays on it as on a server, without a network. Orders, chat and what
// other roles do are not there, and nothing is pushed.
type Rules[S any] struct {
	pipeline *command.Pipeline[S]
	seed     string
}

const realm = "players"

// NewRules prepares an empty store. The migrations are those of the game's own
// tables (stack.Game.Migrations).
func NewRules[S any](ctx context.Context, module command.Module[S], clock kernel.Clock, seed uint64, migrations ...store.Set) (*Rules[S], error) {
	raw, err := sql.Open("sqlite", ":memory:?_pragma=foreign_keys(1)&_txlock=immediate")
	if err != nil {
		return nil, err
	}
	// One connection is the store; a second one would open an empty one.
	raw.SetMaxOpenConns(1)
	raw.SetConnMaxLifetime(0)
	raw.SetConnMaxIdleTime(0)
	db := &store.DB{DB: raw, Dialect: store.SQLite, Owner: kernel.GameData}
	sets := append([]store.Set{command.Migrations(), store.OutboxMigrations("grea.game.outbox")}, migrations...)
	if _, err := store.Apply(ctx, db, clock.Now().UnixMilli(), sets...); err != nil {
		_ = raw.Close()
		return nil, err
	}
	return &Rules[S]{seed: strconv.FormatUint(seed, 10), pipeline: &command.Pipeline[S]{DB: db, Clock: clock, Module: module,
		Retention: command.Retention{RetainFor: time.Hour, KeepLatest: 8, PruneEvery: 16}}}, nil
}

// Connect gives the player a link to the rules.
func (r *Rules[S]) Connect(_ context.Context, p *Player) (Wire, error) {
	return &offline[S]{rules: r, player: p, call: command.Call{AccountID: "players:" + p.Account,
		Player: &v1.PlayerRef{GameId: r.pipeline.Module.GameID(), RealmId: realm, PlayerId: command.DerivedID("player", r.seed, p.Account)}}}, nil
}

// Close ends a link; the store keeps the player.
func (r *Rules[S]) Close(Wire) {}

type offline[S any] struct {
	rules    *Rules[S]
	player   *Player
	call     command.Call
	revision uint64
}

func (w *offline[S]) Execute(ctx context.Context, kind string, payload proto.Message) (*v1.CommandResult, error) {
	return w.run(ctx, kind, payload, nil)
}

func (w *offline[S]) Change(ctx context.Context, kind string, payload proto.Message) (*v1.CommandResult, error) {
	return w.run(ctx, kind, payload, &w.revision)
}

func (w *offline[S]) run(ctx context.Context, kind string, payload proto.Message, revision *uint64) (*v1.CommandResult, error) {
	packed, err := anypb.New(payload)
	if err != nil {
		return nil, err
	}
	w.player.Took(0)
	w.player.record.commands++
	c := &v1.Command{OperationId: command.DerivedID("command", w.rules.seed, w.player.Account, fmt.Sprint(w.player.record.commands)),
		Kind: kind, ConfigVersion: w.rules.pipeline.Module.ConfigVersion(), Payload: packed}
	if revision != nil {
		c.ExpectedRevision = proto.Uint64(*revision)
	}
	out, err := w.rules.pipeline.Execute(ctx, w.call, c)
	if err != nil {
		return nil, err
	}
	w.revision = settle(w.player, kind, out, w.revision)
	return out, nil
}

func (w *offline[S]) Read(ctx context.Context, view string, query, into proto.Message) (bool, error) {
	var packed *anypb.Any
	if query != nil {
		var err error
		if packed, err = anypb.New(query); err != nil {
			return false, err
		}
	}
	w.player.Took(0)
	out, err := w.rules.pipeline.Read(ctx, w.call, view, packed)
	if err != nil {
		return false, err
	}
	return reveal(out, into, &w.revision)
}

func (w *offline[S]) Pushes() []*clientv1.Push { return nil }
