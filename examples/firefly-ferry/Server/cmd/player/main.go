// Command player plays the sample from outside, for the rehearsal of an upgrade
// (grea server release-rehearse --play). It speaks the client contract over the
// port players use and keeps what it was told in GREA_REHEARSAL_DIR.
//
//	player seed     sign in three accounts and upload the next save of each
//	player verify   sign in again: every save must be the one uploaded last
//	player online   stay connected; succeeds when a notice came before the end
package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"time"

	"google.golang.org/protobuf/types/known/anypb"

	ferryv1 "example.com/firefly-ferry/api/ferryv1"
	"example.com/firefly-ferry/internal/game"
	"example.com/firefly-ferry/internal/ops"
	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

// kept is what one account must find again.
type kept struct {
	Password string
	Player   string
	Number   uint64
	Save     string
}

type player struct {
	*testkit.Client
	id, config string
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, "error:", err)
		os.Exit(1)
	}
}

func run() error {
	url, dir := os.Getenv("GREA_REHEARSAL_URL"), os.Getenv("GREA_REHEARSAL_DIR")
	if len(os.Args) != 2 || url == "" || dir == "" {
		return errors.New("usage: player seed|verify|online, with GREA_REHEARSAL_URL and GREA_REHEARSAL_DIR")
	}
	file, accounts := filepath.Join(dir, "accounts.json"), map[string]*kept{}
	if raw, err := os.ReadFile(file); err == nil {
		if err := json.Unmarshal(raw, &accounts); err != nil {
			return err
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	switch os.Args[1] {
	case "seed":
		for n := 1; n <= 3; n++ {
			name := fmt.Sprintf("player-%d", n)
			if err := seed(ctx, url, name, accounts); err != nil {
				return fmt.Errorf("%s: %w", name, err)
			}
		}
		raw, _ := json.MarshalIndent(accounts, "", " ")
		return os.WriteFile(file, raw, 0o600)
	case "verify":
		if len(accounts) == 0 {
			return errors.New("nothing was seeded")
		}
		for name, a := range accounts {
			p, err := signIn(ctx, url, name, a)
			if err != nil {
				return fmt.Errorf("%s: %w", name, err)
			}
			if err := p.same(ctx, a); err != nil {
				return fmt.Errorf("%s: %w", name, err)
			}
		}
		fmt.Printf("%d accounts have the save they uploaded last\n", len(accounts))
		return nil
	case "online":
		return online(ctx, url, accounts["player-1"])
	}
	return errors.New("unknown command " + os.Args[1])
}

func signIn(ctx context.Context, url, name string, a *kept) (*player, error) {
	c, in := testkit.NewClient(url), &clientv1.SignInReply{}
	if err := c.Call(ctx, "SignIn", &clientv1.SignInRequest{Provider: "password", Account: name, Credential: a.Password}, in); err != nil {
		return nil, err
	}
	c.Token = in.AccessToken
	return &player{Client: c, id: a.Player, config: in.ConfigVersion}, nil
}

func seed(ctx context.Context, url, name string, accounts map[string]*kept) error {
	a := accounts[name]
	if a == nil {
		a = &kept{Password: kernel.NewID(), Player: kernel.NewID()}
		in := &clientv1.SignInReply{}
		if err := testkit.NewClient(url).Call(ctx, "Register", &clientv1.RegisterRequest{Provider: "password", Account: name, Credential: a.Password}, in); err != nil {
			return err
		}
		accounts[name] = a
	}
	p, err := signIn(ctx, url, name, a)
	if err != nil {
		return err
	}
	next := fmt.Sprintf(`{"pearls":%d,"note":"第 %d 份 \"存档\""}`, a.Number*7+1, a.Number+1)
	payload, _ := anypb.New(&ferryv1.Upload{Save: next, Base: a.Number, Summary: &ferryv1.Summary{Levels: 3, Stars: 5, Pearls: int64(a.Number), Endless: int32(a.Number + 1), Saved: 1}})
	out := &v1.CommandResult{}
	if err := p.Call(ctx, "Execute", &clientv1.ExecuteRequest{PlayerId: p.id, Command: &v1.Command{OperationId: kernel.NewID(), Kind: game.Upload, ConfigVersion: p.config, Payload: payload}}, out); err != nil {
		return err
	}
	if out.Outcome != v1.Outcome_OUTCOME_COMMITTED {
		return fmt.Errorf("the save was refused: %s %s", out.Code, out.Message)
	}
	a.Number, a.Save = a.Number+1, next
	return p.same(ctx, a)
}

func (p *player) same(ctx context.Context, a *kept) error {
	out, save := &v1.ReadReply{}, &ferryv1.CloudSave{}
	if err := p.Call(ctx, "Read", &clientv1.ReadRequest{PlayerId: p.id, Kind: "save"}, out); err != nil {
		return err
	}
	if err := out.View.UnmarshalTo(save); err != nil {
		return err
	}
	if save.Number != a.Number || save.Save != a.Save {
		return fmt.Errorf("found save %d, expected %d", save.Number, a.Number)
	}
	return nil
}

func online(ctx context.Context, url string, a *kept) error {
	if a == nil {
		return errors.New("nothing was seeded")
	}
	p, err := signIn(ctx, url, "player-1", a)
	if err != nil {
		return err
	}
	socket, err := p.Connect(ctx, p.id, ops.Topic)
	if err != nil {
		return err
	}
	defer socket.Close()
	fmt.Println("connected")
	told := false
	for {
		frame, err := socket.Next(5 * time.Minute)
		if err != nil {
			if told {
				fmt.Println("disconnected after a notice")
				return nil
			}
			return fmt.Errorf("disconnected without a notice: %w", err)
		}
		if push := frame.GetPush(); push != nil && push.Topic == ops.Topic {
			told = true
			fmt.Println("notice")
		}
	}
}
