package admin

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/ledger"
)

// moment reads a date or a time of day in the zone of the operator.
func (t *tool[S]) moment(name, text string) (time.Time, error) {
	if text == "" {
		return time.Time{}, nil
	}
	for _, layout := range []string{"2006-01-02", "2006-01-02T15:04", "2006-01-02 15:04"} {
		if v, err := time.ParseInLocation(layout, text, t.zone); err == nil {
			return v, nil
		}
	}
	return time.Time{}, fmt.Errorf("--%s 写成 2026-01-31 或者 2026-01-31T18:30", name)
}

func (t *tool[S]) day(text string) (time.Time, time.Time, error) {
	from, err := t.moment("day", text)
	return from, from.AddDate(0, 0, 1), err
}

func (t *tool[S]) ledger(ctx context.Context, fs *flag.FlagSet, args []string) error {
	day, from, to := fs.String("day", "", "只看这一天"), fs.String("from", "", "从什么时候"), fs.String("to", "", "到什么时候以前")
	asset := fs.String("asset", "", "只看一种（种类）或一样东西（种类/编号）")
	reason := fs.String("reason", "", "只看一种原因")
	limit := fs.Int("limit", 100, "最多列几笔，列的是最近的，新的在下面")
	words, err := t.start(ctx, fs, args, 0, 1)
	if err != nil {
		return err
	}
	f := ledger.Filter{Game: t.Config.Game, Realm: t.Config.Realm, Reason: *reason, Newest: true, Limit: *limit + 1}
	f.Asset.Kind, f.Asset.ID, _ = strings.Cut(*asset, "/")
	if *day != "" && (*from != "" || *to != "") || *limit < 1 {
		return errors.New("--day 不能和 --from、--to 一起写，--limit 至少是 1")
	}
	if len(words) == 1 {
		if f.Player, err = t.player(ctx, words[0]); err != nil {
			return err
		}
	}
	if *day != "" {
		f.From, f.To, err = t.day(*day)
	} else if f.From, err = t.moment("from", *from); err == nil {
		f.To, err = t.moment("to", *to)
	}
	if err != nil {
		return err
	}
	var lines []string
	if err := ledger.Each(ctx, t.game, f, func(e ledger.Entry) error {
		line := t.at(e.At)
		if f.Player == "" {
			line += "  " + e.Player
		}
		line += fmt.Sprintf("  %s  %+d", t.assetName(e.Asset), e.Delta)
		if e.Balance.Valid {
			line += fmt.Sprintf("  剩 %d", e.Balance.Int64)
		}
		lines = append(lines, strings.TrimRight(line+"  "+reasonName(e.Reason)+"  "+e.Detail, " "))
		return nil
	}); err != nil {
		return err
	}
	if len(lines) == 0 {
		t.say("没有流水")
		return nil
	}
	if len(lines) > *limit {
		lines = lines[:*limit]
		t.say("还有更早的没有列出来，用 --limit 或日期再看")
	}
	slices.Reverse(lines)
	for _, line := range lines {
		t.say("%s", line)
	}
	return nil
}

func reasonName(reason string) string {
	switch reason {
	case command.ReasonOpening:
		return "一开始就有的"
	case command.ReasonUnexplained:
		return "没有说明原因"
	}
	return reason
}

func (t *tool[S]) audit(ctx context.Context, fs *flag.FlagSet, args []string) error {
	words, err := t.start(ctx, fs, args, 0, 1)
	if err != nil {
		return err
	}
	player := ""
	if len(words) == 1 {
		if player, err = t.player(ctx, words[0]); err != nil {
			return err
		}
	}
	r, err := ledger.Audit(ctx, t.game, t.clock, t.Module, t.Config.Realm, player)
	if errors.Is(err, ledger.ErrNoBalances) {
		return errors.New("这个游戏没有写怎么数货币和道具（模块没有实现 command.Balancer），对不了账")
	}
	if err != nil {
		return err
	}
	t.say("对了 %d 人、%d 笔流水", r.Players, r.Entries)
	if r.Unchecked > 0 {
		t.say("另有 %d 样东西一笔带余额的流水都没有，没有对：可能在开始记余额以前就有，也可能流水到期删掉了，或者被人删了", r.Unchecked)
	}
	const most = 50
	for i, f := range r.Findings {
		if i == most {
			t.say("还有 %d 处没有列出来", len(r.Findings)-most)
			break
		}
		where := fmt.Sprintf("%s  %s  %s  差 %+d：", t.at(f.At), f.Player, t.assetName(f.Asset), f.Off)
		switch f.Kind {
		case ledger.Unexplained:
			t.say("%s命令 %s 改了它，没有记流水（操作 %s）", where, f.Command, f.Operation)
		case ledger.Gap:
			t.say("%s到这一笔以前，有一段没有记（第 %d 版，操作 %s）", where, f.Revision, f.Operation)
		case ledger.Differs:
			t.say("%s最后一笔以后，存档里的数又变了（最后一笔在第 %d 版）", where, f.Revision)
		}
	}
	if len(r.Findings) > 0 {
		return fmt.Errorf("有 %d 处流水和存档对不上", len(r.Findings))
	}
	t.say("都对得上")
	return nil
}

func (t *tool[S]) export(ctx context.Context, fs *flag.FlagSet, args []string) error {
	day := fs.String("day", "", "哪一天")
	if _, err := t.start(ctx, fs, args, 0, 0); err != nil {
		return err
	}
	if *day == "" {
		return errors.New("要写 --day")
	}
	from, to, err := t.day(*day)
	if err != nil {
		return err
	}
	encoder := json.NewEncoder(t.out)
	encoder.SetEscapeHTML(false)
	return ledger.Each(ctx, t.game, ledger.Filter{Game: t.Config.Game, Realm: t.Config.Realm, From: from, To: to}, func(e ledger.Entry) error {
		row := struct {
			At        string `json:"at"`
			Player    string `json:"player"`
			Kind      string `json:"kind"`
			ID        string `json:"id"`
			Delta     int64  `json:"delta"`
			Balance   *int64 `json:"balance"`
			Reason    string `json:"reason"`
			Detail    string `json:"detail,omitempty"`
			Operation string `json:"operation"`
			Revision  uint64 `json:"revision"`
		}{At: e.At.In(t.zone).Format("2006-01-02T15:04:05.000Z07:00"), Player: e.Player, Kind: e.Asset.Kind, ID: e.Asset.ID, Delta: e.Delta, Reason: e.Reason, Detail: e.Detail, Operation: e.Operation, Revision: e.Revision}
		if e.Balance.Valid {
			row.Balance = &e.Balance.Int64
		}
		return encoder.Encode(row)
	})
}

// progress prints a head and one course a line, for `grea server calibrate`.
func (t *tool[S]) progress(ctx context.Context, fs *flag.FlagSet, args []string) error {
	step := fs.String("step", "", "哪样东西的数量是进度，例如 progress/levels")
	idle := fs.Duration("idle", 10*time.Minute, "两次变化隔多久以内算一直在玩")
	only := fs.String("only", "", "只要账号以这几个字开头的，例如 robot:")
	without := fs.String("without", "", "不要账号以这几个字开头的，例如 robot:")
	if _, err := t.start(ctx, fs, args, 0, 0); err != nil {
		return err
	}
	o := ledger.ProgressOptions{Realm: t.Config.Realm, Idle: *idle, Kept: t.Config.Storage.Ledger.RetainFor.D(), Wanted: func(account string) bool {
		return strings.HasPrefix(account, *only) && (*without == "" || !strings.HasPrefix(account, *without))
	}}
	var ok bool
	if o.Step.Kind, o.Step.ID, ok = strings.Cut(*step, "/"); !ok || *idle < time.Minute {
		return errors.New("--step 写成 种类/编号，--idle 至少 1m")
	}
	courses, skipped, err := ledger.Progress(ctx, t.game, t.clock, t.Module, o)
	if errors.Is(err, ledger.ErrNoBalances) {
		return errors.New("这个游戏没有写怎么数进度（模块没有实现 command.Balancer）")
	}
	if err != nil {
		return err
	}
	encoder := json.NewEncoder(t.out)
	if err := encoder.Encode(map[string]any{"contract": "grea-progress/1", "step": *step, "idleMinutes": idle.Minutes(), "players": len(courses), "skipped": skipped}); err != nil {
		return err
	}
	for _, c := range courses {
		if err := encoder.Encode(c); err != nil {
			return err
		}
	}
	return nil
}
