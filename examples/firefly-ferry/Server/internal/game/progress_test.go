package game

import (
	"context"
	"fmt"
	"math"
	"math/rand/v2"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"google.golang.org/protobuf/types/known/anypb"

	ferryv1 "example.com/firefly-ferry/api/ferryv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

// planned are the minutes of progress-plan.json, level by level.
var planned = []float64{2, 3, 3, 4, 4, 4, 5, 5}

// visitors plays made-up people through the server's own commands, days ago.
// wall is a level that takes four times as long and where half of them give up; 0: there is none.
func visitors(t *testing.T, s *server, db *store.DB, prefix string, wall int, random *rand.Rand) {
	t.Helper()
	for n := range 40 {
		clock := testkit.NewClock(time.Now().Add(-5*24*time.Hour + time.Duration(n)*time.Minute))
		pipeline := &command.Pipeline[*State]{DB: db, Clock: clock, Module: s.game.Module}
		player := &v1.PlayerRef{GameId: s.config.Game, RealmId: s.config.Realm, PlayerId: kernel.NewID()}
		number := uint64(0)
		save := func(levels int) {
			payload, _ := anypb.New(&ferryv1.Upload{Save: "{}", Base: number, Summary: &ferryv1.Summary{Levels: int32(levels), Pearls: int64(number)}})
			r, err := pipeline.Execute(context.Background(), command.Call{Player: player, AccountID: fmt.Sprintf("%s%d", prefix, n)},
				&v1.Command{OperationId: kernel.NewID(), Kind: Upload, ConfigVersion: s.game.Module.ConfigVersion(), Payload: payload})
			if err != nil || r.Code != command.Applied {
				t.Fatal(r, err)
			}
			number++
		}
		save(0)
		for level, minutes := range planned {
			minutes *= math.Exp(random.NormFloat64() * 0.25)
			stays := random.Float64() > 0.03
			if level+1 == wall {
				minutes, stays = minutes*4, random.Float64() > 0.5
			}
			for left := minutes; left > 0; left -= 4 { // a save every few minutes, also without a new level
				clock.Advance(time.Duration(min(left, 4) * float64(time.Minute)))
				if left > 4 {
					save(level)
				}
			}
			if !stays {
				break
			}
			save(level + 1)
			if random.Float64() < 0.2 {
				clock.Advance(8 * time.Hour) // the night is no playing time
			}
		}
	}
}

// With FERRY_PROGRESS_DIR the exports stay there, for tests/features/server/test_firefly_ferry_server.py.
func TestProgressOfPeopleAndRobots(t *testing.T) {
	dir := os.Getenv("FERRY_PROGRESS_DIR")
	if dir == "" {
		dir = t.TempDir()
	}
	for name, wall := range map[string]int{"wall": 6, "smooth": 0} {
		t.Run(name, func(t *testing.T) {
			s := start(t)
			db, err := store.Open(context.Background(), s.config, kernel.GameData)
			if err != nil {
				t.Fatal(err)
			}
			defer db.Close()
			random := rand.New(rand.NewPCG(1, 2))
			visitors(t, s, db, "password:小明-", wall, random)
			visitors(t, s, db, "robot:", 0, random)
			for file, filter := range map[string]string{"people": "--without", "robots": "--only"} {
				out, err := s.admin("progress", "--step", "progress/levels", filter, "robot:")
				if err != nil || strings.Count(out, "\n") != 41 {
					t.Fatal(out, err)
				}
				for _, secret := range []string{"password", "小明", "robot", time.Now().Format("2006-01")} {
					if strings.Contains(out, secret) {
						t.Fatalf("%q is in the export", secret)
					}
				}
				if err := os.WriteFile(filepath.Join(dir, name+"-"+file+".jsonl"), []byte(out), 0o600); err != nil {
					t.Fatal(err)
				}
			}
			if out, err := s.admin("audit"); err != nil {
				t.Fatal(out, err)
			}
		})
	}
}
