package admin

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"strings"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/services/login"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

type person struct {
	account string
	players []string
}

// person finds who a word means: a player id, an account, or a name of the password provider.
func (t *tool[S]) person(ctx context.Context, word string) (person, error) {
	var p person
	game, realm := t.Config.Game, t.Config.Realm
	err := t.login.Read(ctx, t.clock, func(tx *store.Tx) (err error) {
		if kernel.ValidID(word) {
			if p.account, err = login.AccountOf(ctx, tx, game, realm, word); err == nil && p.account != "" {
				p.players = []string{word}
			}
			return err
		}
		if name, ok := strings.CutPrefix(word, "password:"); ok || !strings.Contains(word, ":") {
			p.account, err = login.PasswordAccount(ctx, tx, game, realm, name)
		} else {
			p.account = word
		}
		if err != nil || p.account == "" {
			return err
		}
		if p.players, err = login.PlayersOf(ctx, tx, game, realm, p.account); err != nil || len(p.players) > 0 || p.account != word {
			return err
		}
		sessions, err := login.Sessions(ctx, tx, game, realm, p.account)
		if _, banned, e := login.FindBan(ctx, tx, game, realm, p.account); err == nil && e == nil && sessions == 0 && !banned {
			p.account = ""
		}
		return err
	})
	if err == nil && p.account == "" {
		err = fmt.Errorf("找不到玩家 %s", word)
	}
	return p, err
}

// player finds the one player a word means.
func (t *tool[S]) player(ctx context.Context, word string) (string, error) {
	p, err := t.person(ctx, word)
	if err != nil {
		return "", err
	}
	switch len(p.players) {
	case 0:
		return "", fmt.Errorf("账号 %s 还没有角色", p.account)
	case 1:
		return p.players[0], nil
	}
	return "", fmt.Errorf("账号 %s 有几个角色，写角色的编号：%s", p.account, strings.Join(p.players, "、"))
}

func (t *tool[S]) ref(player string) *v1.PlayerRef {
	return &v1.PlayerRef{GameId: t.Config.Game, RealmId: t.Config.Realm, PlayerId: player}
}

// assetName is how the game calls an asset.
func (t *tool[S]) assetName(a command.Asset) string {
	if g, ok := any(t.Module).(Granter); ok {
		if name, _, known := g.Grantable(a); known && name != "" {
			return name + "（" + a.String() + "）"
		}
	}
	return a.String()
}

func (t *tool[S]) find(ctx context.Context, fs *flag.FlagSet, args []string) error {
	words, err := t.start(ctx, fs, args, 1, 1)
	if err != nil {
		return err
	}
	who, err := t.person(ctx, words[0])
	if err != nil {
		return err
	}
	t.say("账号：%s", who.account)
	var ban login.Ban
	var banned bool
	var sessions int
	if err := t.login.Read(ctx, t.clock, func(tx *store.Tx) (err error) {
		if ban, banned, err = login.FindBan(ctx, tx, t.Config.Game, t.Config.Realm, who.account); err != nil {
			return err
		}
		sessions, err = login.Sessions(ctx, tx, t.Config.Game, t.Config.Realm, who.account)
		return err
	}); err != nil {
		return err
	}
	if banned {
		t.say("封禁：%s", t.banText(ban))
	} else {
		t.say("封禁：没有")
	}
	t.say("没有过期的登录：%d 个（不等于现在在线）", sessions)
	for _, player := range who.players {
		if err := t.describe(ctx, player); err != nil {
			return err
		}
	}
	lines, err := t.records(ctx, append(who.players, who.account), 5)
	if err != nil {
		return err
	}
	if len(lines) > 0 {
		t.say("最近的管理操作：")
	}
	for _, line := range lines {
		t.say("  %s", line)
	}
	return nil
}

func (t *tool[S]) describe(ctx context.Context, player string) error {
	return t.game.Read(ctx, t.clock, func(tx *store.Tx) error {
		state, stored, exists, err := command.Load(ctx, tx, t.Module, t.ref(player))
		if err != nil {
			return err
		}
		if !exists {
			t.say("角色 %s：还没有存档", player)
			return nil
		}
		t.say("角色 %s：%s 建立，最后一次存档 %s，第 %d 版", player, t.at(stored.Created), t.at(stored.Updated), stored.Revision)
		if d, ok := any(t.Module).(Describer[S]); ok {
			for _, f := range d.Describe(state) {
				t.say("  %s：%s", f.Name, f.Value)
			}
		}
		if b, ok := any(t.Module).(command.Balancer[S]); ok {
			holds := b.Balances(state)
			for _, a := range command.SortedAssets(holds) {
				if holds[a] != 0 {
					t.say("  %s：%d", t.assetName(a), holds[a])
				}
			}
		}
		return nil
	})
}

func (t *tool[S]) announcement(text string) (string, proto.Message, error) {
	if n, ok := any(t.Module).(Noticer); ok {
		return n.Notice(text)
	}
	return NoticeTopic, wrapperspb.String(text), nil
}

func (t *tool[S]) notice(ctx context.Context, fs *flag.FlagSet, args []string) error {
	words, err := t.start(ctx, fs, args, 1, 1)
	if err != nil {
		return err
	}
	text := strings.TrimSpace(words[0])
	if text == "" || len(text) > 1024 {
		return errors.New("公告不能是空的，最多 1024 字节")
	}
	topic, message, err := t.announcement(text)
	if err != nil {
		return err
	}
	payload, err := anypb.New(message)
	if err != nil {
		return err
	}
	push, err := anypb.New(&v1.PushRequest{Player: t.ref(""), Topic: topic, Payload: payload})
	if err != nil {
		return err
	}
	t.say("给现在在线的所有人发公告：%s", text)
	if !t.yes {
		return t.ask()
	}
	if err := t.perform(ctx, "notice", "all", text, func() error { return nil }, store.Event{Destination: kernel.Gateway, Topic: topic, Payload: push}); err != nil {
		return err
	}
	t.say("已交给服务器")
	return nil
}

// ask ends a command that was not confirmed.
func (t *tool[S]) ask() error {
	t.say("还没有做。确定就在后面加 --yes 再运行一次")
	return nil
}

func (t *tool[S]) leave(players []string) ([]store.Event, error) {
	var out []store.Event
	for _, player := range players {
		payload, err := anypb.New(&v1.DisconnectRequest{Player: t.ref(player)})
		if err != nil {
			return nil, err
		}
		out = append(out, store.Event{Destination: kernel.Gateway, Topic: "disconnect", Payload: payload})
	}
	return out, nil
}

// account runs a command about one account: what is said, done in the login database, and whether its players have to leave.
func (t *tool[S]) onAccount(ctx context.Context, action string, who person, say, content string, leave bool, change func(tx *store.Tx) error) error {
	t.say("%s（%s，%d 个角色）", say, who.account, len(who.players))
	if !t.yes {
		return t.ask()
	}
	var events []store.Event
	if leave {
		var err error
		if events, err = t.leave(who.players); err != nil {
			return err
		}
	}
	if err := t.perform(ctx, action, who.account, content, func() error { return t.login.Transact(ctx, t.clock, change) }, events...); err != nil {
		return err
	}
	t.say("已做")
	return nil
}

func reasonFlag(fs *flag.FlagSet) func() (string, error) {
	reason := fs.String("reason", "", "原因，写进操作记录，封禁时也告诉玩家")
	return func() (string, error) {
		v := strings.TrimSpace(*reason)
		if v == "" || len(v) > 400 {
			return "", errors.New("要写 --reason，最多 400 字节")
		}
		return v, nil
	}
}

func (t *tool[S]) subject(ctx context.Context, fs *flag.FlagSet, args []string) (person, string, error) {
	why := reasonFlag(fs)
	words, err := t.start(ctx, fs, args, 1, 1)
	if err != nil {
		return person{}, "", err
	}
	reason, err := why()
	if err != nil {
		return person{}, "", err
	}
	who, err := t.person(ctx, words[0])
	return who, reason, err
}

func (t *tool[S]) kick(ctx context.Context, fs *flag.FlagSet, args []string) error {
	who, reason, err := t.subject(ctx, fs, args)
	if err != nil {
		return err
	}
	return t.onAccount(ctx, "kick", who, "请下线："+reason, reason, true, func(tx *store.Tx) error {
		return login.EndSessions(ctx, tx, t.Config.Game, t.Config.Realm, who.account)
	})
}

func (t *tool[S]) ban(ctx context.Context, fs *flag.FlagSet, args []string) error {
	days, forever := fs.Int("days", 0, "封几天"), fs.Bool("forever", false, "一直封着")
	who, reason, err := t.subject(ctx, fs, args)
	if err != nil {
		return err
	}
	if (*days > 0) == *forever || *days < 0 || *days > 36500 {
		return errors.New("写 --days 天数，或者 --forever")
	}
	long := "一直封着"
	if *days > 0 {
		long = fmt.Sprintf("%d 天", *days)
	}
	return t.onAccount(ctx, "ban", who, "封禁 "+long+"："+reason, long+"："+reason, true, func(tx *store.Tx) error {
		b := login.Ban{Account: who.account, Reason: reason}
		if *days > 0 {
			b.Until = tx.Now.Add(time.Duration(*days) * 24 * time.Hour)
		}
		return login.SetBan(ctx, tx, t.Config.Game, t.Config.Realm, b)
	})
}

func (t *tool[S]) unban(ctx context.Context, fs *flag.FlagSet, args []string) error {
	who, reason, err := t.subject(ctx, fs, args)
	if err != nil {
		return err
	}
	return t.onAccount(ctx, "unban", who, "解除封禁："+reason, reason, false, func(tx *store.Tx) error {
		_, banned, err := login.FindBan(ctx, tx, t.Config.Game, t.Config.Realm, who.account)
		if err == nil && !banned {
			err = errors.New("这个账号没有封着")
		}
		if err != nil {
			return err
		}
		return login.LiftBan(ctx, tx, t.Config.Game, t.Config.Realm, who.account)
	})
}

func (t *tool[S]) banText(b login.Ban) string {
	until := "一直封着"
	if !b.Until.IsZero() {
		until = "到 " + t.at(b.Until)
	}
	return until + "，原因：" + b.Reason
}

func (t *tool[S]) bans(ctx context.Context, fs *flag.FlagSet, args []string) error {
	if _, err := t.start(ctx, fs, args, 0, 0); err != nil {
		return err
	}
	var list []login.Ban
	if err := t.login.Read(ctx, t.clock, func(tx *store.Tx) (err error) {
		list, err = login.Bans(ctx, tx, t.Config.Game, t.Config.Realm)
		return err
	}); err != nil {
		return err
	}
	if len(list) == 0 {
		t.say("没有封着的账号")
	}
	for _, b := range list {
		t.say("%s  %s  %s", t.at(b.Created), b.Account, t.banText(b))
	}
	return nil
}
