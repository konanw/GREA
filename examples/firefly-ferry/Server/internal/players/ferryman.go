// Package players is how a player of Firefly Ferry behaves: which crossing
// comes next, when to strengthen the boat, when to look at the ranking.
//
// The crossings are fought on the device, not on the server, so nothing here
// can say who wins. This behaviour decides it with a small formula and numbers
// made up for the sample. Use campaign.py for how hard the game really is.
package players

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"math"
	"path/filepath"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/players"

	ferryv1 "example.com/firefly-ferry/api/ferryv1"
	"example.com/firefly-ferry/internal/game"
)

const (
	note = "输赢由示例的行为决定，不是战斗算出来的：这些数字不代表《萤火渡口》的真实难度。"

	crossings  = 10
	goodWaves  = 20 // the last step: a result in the endless crossing
	lookEvery  = 5  // crossings between two looks at the ranking
	upgrade    = 60 // pearls for one upgrade of the boat
	stronger   = 0.12
	needGrowth = 0.16
)

// save is what the player keeps. The server stores it as text and gives it back.
type save struct {
	Levels  int32 `json:"levels"`
	Stars   int32 `json:"stars"`
	Pearls  int64 `json:"pearls"`
	Boat    int32 `json:"boat"`
	Endless int32 `json:"endless"`
	Tries   int32 `json:"tries"`
}

type ferryman struct {
	p      *players.Player
	skill  float64
	harder int32
	out    bool // on the river, also while the connection is lost
	save   save
	number uint64 // of the cloud save this one continues

	sitting time.Duration // how long at a time, 0: without end
	sat     time.Time     // when this sitting began
}

// Setup makes the players; -harder is there to see that a report finds the
// crossing that became harder.
func Setup(flags *flag.FlagSet) func(players.Run) (players.Game[players.Wire], error) {
	door := players.Doors(flags)
	harder := flags.Int("harder", 0, "a crossing (1 to 10) that needs a much stronger boat")
	sitting := flags.Duration("sitting", 0, "how long a player plays at a time before the next day, 0: without end")
	table := flags.String("store", "../Project/Assets/Game/Content/Config/store.json", "the game's table of products, for a run without a server")
	return func(run players.Run) (players.Game[players.Wire], error) {
		g := players.Game[players.Wire]{Note: note, Connect: door.Connect, Close: door.Close,
			Mind: func(p *players.Player) players.Mind[players.Wire] {
				return &ferryman{p: p, skill: 0.8 + 0.4*p.Rand.Float64(), harder: int32(*harder), sitting: *sitting}
			}}
		for n := range crossings {
			g.Steps = append(g.Steps, crossing(n+1))
		}
		g.Steps = append(g.Steps, endless())
		if *harder < 0 || *harder > crossings {
			return g, fmt.Errorf("there are crossings 1 to %d", crossings)
		}
		if run.Fast {
			rules, err := byTheRules(run, *table)
			if err != nil {
				return g, err
			}
			g.Connect, g.Close = rules.Connect, rules.Close
		}
		return g, nil
	}
}

// byTheRules is the server's own module without the server.
func byTheRules(run players.Run, table string) (*players.Rules[*game.State], error) {
	file, err := filepath.Abs(table)
	if err != nil {
		return nil, err
	}
	module, err := json.Marshal(map[string]string{"store": file})
	if err != nil {
		return nil, err
	}
	g, err := game.Factory(&config.Config{Game: "firefly-ferry", Module: module})
	if err != nil {
		return nil, err
	}
	return players.NewRules(context.Background(), g.Module, run.Clock, run.Seed, g.Migrations...)
}

func crossing(n int) string { return fmt.Sprintf("第 %d 关", n) }
func endless() string       { return fmt.Sprintf("长夜 %d 波", goodWaves) }

// Join takes the save of the cloud: after a lost connection the last upload
// may or may not have arrived.
func (f *ferryman) Join(ctx context.Context, w players.Wire) error {
	if f.sat.IsZero() {
		f.sat = f.p.Now()
	}
	cloud := &ferryv1.CloudSave{}
	if exists, err := w.Read(ctx, "save", nil, cloud); err != nil || !exists || cloud.Number == 0 {
		return err
	}
	f.number, f.save = cloud.Number, save{}
	return json.Unmarshal([]byte(cloud.Save), &f.save)
}

// Act sets out, and the next time comes back with the result.
func (f *ferryman) Act(ctx context.Context, w players.Wire) (time.Duration, error) {
	if !f.out {
		if f.sitting > 0 && f.p.Now().Sub(f.sat) >= f.sitting {
			next := f.sat.Add(24 * time.Hour).Sub(f.p.Now())
			f.sat = time.Time{}
			return 0, players.Rest(next)
		}
		for f.save.Pearls >= upgrade {
			f.p.Did("强化")
			f.save.Pearls, f.save.Boat = f.save.Pearls-upgrade, f.save.Boat+1
		}
		f.out = true
		return time.Duration(60+f.p.Rand.IntN(60)) * time.Second, nil
	}
	f.out = false
	f.save.Tries++
	if f.save.Levels < crossings {
		f.cross()
	} else {
		f.night()
	}
	if err := f.upload(ctx, w); err != nil {
		return 0, err
	}
	switch {
	case f.save.Endless >= goodWaves:
		f.p.Reach(endless())
	case f.save.Levels > 0:
		f.p.Reach(crossing(int(f.save.Levels)))
	}
	if f.save.Tries%lookEvery == 0 {
		f.p.Did("看排行")
		if _, err := w.Read(ctx, "ranking", &ferryv1.RankRequest{Most: 10}, &ferryv1.Ranking{}); err != nil {
			return 0, err
		}
	}
	// The results, the shop and a moment of nothing.
	return time.Duration(10+f.p.Rand.IntN(50)) * time.Second, nil
}

// chance to win against something that needs a boat of the given strength.
func (f *ferryman) chance(need float64) float64 {
	have := f.skill * (1 + stronger*float64(f.save.Boat))
	return 1 / (1 + math.Exp(-8*(have/need-1)))
}

func (f *ferryman) cross() {
	f.p.Did("渡河")
	next := f.save.Levels + 1
	need := 0.7 + needGrowth*float64(next)
	if next == f.harder {
		need *= 1.6
	}
	if f.p.Rand.Float64() < f.chance(need) {
		f.save.Levels, f.save.Stars, f.save.Pearls = next, f.save.Stars+1+f.p.Rand.Int32N(3), f.save.Pearls+50
	} else {
		f.save.Pearls += 20
	}
}

func (f *ferryman) night() {
	f.p.Did("长夜")
	waves := int32(0)
	for waves < 200 && f.p.Rand.Float64() < f.chance(1+0.09*float64(waves)) {
		waves++
	}
	f.save.Endless, f.save.Pearls = max(f.save.Endless, waves), f.save.Pearls+20+int64(waves)
}

func (f *ferryman) upload(ctx context.Context, w players.Wire) error {
	raw, err := json.Marshal(f.save)
	if err != nil {
		return err
	}
	s := f.save
	r, err := w.Execute(ctx, game.Upload, &ferryv1.Upload{Save: string(raw), Base: f.number, Summary: &ferryv1.Summary{
		Levels: s.Levels, Stars: s.Stars, Pearls: s.Pearls, Endless: s.Endless, Saved: f.p.Now().Unix()}})
	if err != nil {
		return err
	}
	if r.Code != command.Applied {
		return f.Join(ctx, w) // the refusal is in the report; go on from what the cloud has
	}
	done := &ferryv1.Uploaded{}
	if err := r.Result.UnmarshalTo(done); err != nil {
		return err
	}
	f.number = done.Number
	return nil
}
