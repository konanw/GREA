package admin

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"math"
	"strconv"
	"strings"

	"google.golang.org/protobuf/types/known/anypb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

const maxItems = 20

// items reads "kind/id:count,kind/id:count", adds up what is named twice and
// puts it in a fixed order, so the same grant is always written the same way.
func (t *tool[S]) items(g Granter, text string, over bool) ([]Item, error) {
	sum := map[command.Asset]int64{}
	for _, part := range strings.Split(text, ",") {
		colon := strings.LastIndexByte(part, ':')
		if colon < 0 {
			return nil, errors.New("--items 写成 种类/编号:数量，几样之间用逗号")
		}
		kind, id, ok := strings.Cut(strings.TrimSpace(part[:colon]), "/")
		n, err := strconv.ParseInt(strings.TrimSpace(part[colon+1:]), 10, 64)
		if !ok || err != nil || n < 1 {
			return nil, fmt.Errorf("看不懂 %q，写成 种类/编号:数量，数量至少是 1", part)
		}
		a := command.Asset{Kind: kind, ID: id}
		if sum[a] > math.MaxInt64-n {
			return nil, fmt.Errorf("%s 太多了", a)
		}
		sum[a] += n
	}
	if len(sum) > maxItems {
		return nil, fmt.Errorf("一次最多 %d 样", maxItems)
	}
	var out []Item
	for _, a := range command.SortedAssets(sum) {
		_, most, ok := g.Grantable(a)
		if !ok {
			return nil, fmt.Errorf("游戏里没有 %s，或者它不能补发", a)
		}
		if sum[a] > most && !over {
			return nil, fmt.Errorf("%s 一次最多补发 %d，确实要给 %d 就加 --over", t.assetName(a), most, sum[a])
		}
		out = append(out, Item{Asset: a, Count: sum[a]})
	}
	return out, nil
}

func (t *tool[S]) grant(ctx context.Context, fs *flag.FlagSet, args []string) error {
	request := fs.String("id", "", "这次补发的编号，自己取。同一个编号对一个玩家只算一次")
	list := fs.String("items", "", "补发什么：种类/编号:数量，几样之间用逗号")
	note := fs.String("note", "", "为什么补发，写进操作记录")
	count := fs.Int("count", -1, "给所有人补发时，再写一遍人数，和现在的不一样就不做")
	over := fs.Bool("over", false, "超过游戏定的上限也给")
	words, err := t.start(ctx, fs, args, 1, 1)
	if err != nil {
		return err
	}
	g, ok := any(t.Module).(Granter)
	if !ok {
		return errors.New("这个游戏没有写补发（模块没有实现 admin.Granter）")
	}
	reason := strings.TrimSpace(*note)
	if !kernel.ValidKey(*request, 64) || reason == "" || len(reason) > 400 {
		return errors.New("要写 --id（字母数字，最多 64 个）和 --note（最多 400 字节）")
	}
	items, err := t.items(g, *list, *over)
	if err != nil {
		return err
	}
	var shown, exact []string
	for _, i := range items {
		shown = append(shown, fmt.Sprintf("%s × %d", t.assetName(i.Asset), i.Count))
		exact = append(exact, fmt.Sprintf("%s:%d", i.Asset, i.Count))
	}
	content := strings.Join(exact, ",") + "（" + reason + "）"
	if len(content) > 2048 {
		return errors.New("写得太长了")
	}
	if err := t.sameRequest(ctx, *request, content); err != nil {
		return err
	}

	everyone := words[0] == "all"
	players, who := []string{}, "所有人"
	if everyone {
		players, err = t.everyone(ctx)
	} else {
		who = words[0]
		var player string
		player, err = t.player(ctx, who)
		players = append(players, player)
	}
	if err != nil {
		return err
	}
	t.say("补发给%s（%d 人）：%s\n原因：%s\n编号：%s", who, len(players), strings.Join(shown, "、"), reason, *request)
	if !t.yes {
		if everyone {
			t.say("确定时要加 --count %d", len(players))
		}
		return t.ask()
	}
	if everyone && *count != len(players) {
		return fmt.Errorf("--count 要写现在的人数 %d，没有补发", len(players))
	}
	given, had := 0, 0
	for _, player := range players {
		again, err := t.give(ctx, g, player, *request, content, items)
		if err != nil {
			if everyone {
				return fmt.Errorf("停在 %s：%w。这次给了 %d 人，解决以后用原来的编号再来一遍，给过的不会重复", player, err, given)
			}
			return err
		}
		if again {
			had++
		} else {
			given++
		}
	}
	if had > 0 {
		t.say("有 %d 人用这个编号早就补发过，没有再给", had)
	}
	t.say("已补发给 %d 人", given)
	return nil
}

// sameRequest refuses an id that was used for something else, for whomever.
func (t *tool[S]) sameRequest(ctx context.Context, request, content string) error {
	other, err := store.Exists(ctx, t.game, `SELECT 1 FROM grea_admin_log WHERE game_id=? AND realm_id=? AND action='grant' AND request_id=? AND content<>? LIMIT 1`,
		t.Config.Game, t.Config.Realm, request, content)
	if err == nil && other {
		err = fmt.Errorf("编号 %s 已经用在别的补发上了，内容或原因不一样。用 admin log 看，或者换一个编号", request)
	}
	return err
}

func (t *tool[S]) everyone(ctx context.Context) ([]string, error) {
	var all []string
	for after := ""; ; {
		var some []string
		if err := t.game.Read(ctx, t.clock, func(tx *store.Tx) (err error) {
			some, err = command.Players(ctx, tx, t.Config.Game, t.Config.Realm, after, 1000)
			return err
		}); err != nil {
			return nil, err
		}
		if len(some) == 0 {
			return all, nil
		}
		all, after = append(all, some...), some[len(some)-1]
	}
}

// give grants to one player; true when the same request was granted before.
// The log says so for good, also when the receipt of the command is gone.
func (t *tool[S]) give(ctx context.Context, g Granter, player, request, content string, items []Item) (bool, error) {
	e := entry{action: "grant", request: request, target: player, content: content}
	if was, err := t.outcome(ctx, e); err != nil || was == done {
		return was == done, err
	}
	kind, payload, err := g.GrantCommand(request, items)
	if err != nil {
		return false, err
	}
	packed, err := anypb.New(payload)
	if err != nil {
		return false, err
	}
	p := &command.Pipeline[S]{DB: t.game, Clock: t.clock, Module: t.Module}
	accepted := func(r *v1.CommandResult) bool { return r.Code == command.Applied || r.Code == command.AlreadyApplied }
	res, err := p.Execute(ctx, command.Call{Player: t.ref(player), System: true, Detail: "admin:" + request,
		OnResult: func(ctx context.Context, tx *store.Tx, r *v1.CommandResult) error {
			switch {
			case accepted(r):
				return t.put(ctx, tx, e, done, "")
			case r.Code == command.PlayerNotFound || r.Code == command.OperationConflict:
				return nil // nothing was decided about this grant
			}
			return t.put(ctx, tx, e, refused, r.Code+" "+r.Message)
		}},
		&v1.Command{OperationId: command.DerivedID("admin.grant", request, player), Kind: kind, ConfigVersion: t.Module.ConfigVersion(), Payload: packed})
	if err != nil {
		return false, err
	}
	if !accepted(res) {
		return false, fmt.Errorf("游戏没有接受：%s %s", res.Code, res.Message)
	}
	return res.Replayed || res.Code == command.AlreadyApplied, nil
}
