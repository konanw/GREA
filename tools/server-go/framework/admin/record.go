package admin

import (
	"context"
	"database/sql"
	"errors"
	"flag"
	"fmt"
	"strings"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Migrations creates the log of the administrator commands in the game
// owner's database.
func Migrations() store.Set {
	return store.Set{Namespace: "grea.admin", Migrations: []store.Migration{
		{Version: 1, Name: "admin log", Statements: []string{`CREATE TABLE grea_admin_log (
 entry_id CHAR(32) NOT NULL,
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 action VARCHAR(32) NOT NULL,
 request_id VARCHAR(64) NOT NULL,
 operator VARCHAR(64) NOT NULL,
 target VARCHAR(160) NOT NULL,
 content VARCHAR(2048) NOT NULL,
 outcome VARCHAR(16) NOT NULL,
 message VARCHAR(512) NOT NULL,
 created_ms BIGINT NOT NULL,
 updated_ms BIGINT NOT NULL,
 PRIMARY KEY (entry_id)
){table}`, `CREATE INDEX grea_admin_log_age ON grea_admin_log (game_id, realm_id, created_ms)`,
			`CREATE INDEX grea_admin_log_request ON grea_admin_log (game_id, realm_id, action, request_id)`}},
	}}
}

// Outcomes of a log entry. An entry that stays at started belongs to a command
// that was cut off; whether it took effect has to be looked up.
const (
	started = "started"
	done    = "done"
	refused = "refused"
	failed  = "failed"
)

var outcomeNames = map[string]string{started: "没有做完", done: "已做", refused: "游戏没有接受", failed: "没有成功"}

type entry struct{ action, request, target, content string }

func (t *tool[S]) entryID(e entry) string {
	return command.DerivedID("admin", t.Config.Game, t.Config.Realm, e.action, e.request, e.target)
}

// put writes an entry or replaces the one with the same action, request and target.
func (t *tool[S]) put(ctx context.Context, tx *store.Tx, e entry, outcome, message string) error {
	if len(message) > 512 {
		message = strings.ToValidUTF8(message[:512], "")
	}
	id := t.entryID(e)
	res, err := tx.ExecContext(ctx, `UPDATE grea_admin_log SET outcome=?, message=?, updated_ms=? WHERE entry_id=?`, outcome, message, tx.NowMs(), id)
	if err != nil {
		return err
	}
	if n, err := res.RowsAffected(); err != nil || n > 0 {
		return err
	}
	_, err = tx.ExecContext(ctx, tx.InsertIgnore()+` INTO grea_admin_log(entry_id, game_id, realm_id, action, request_id, operator, target, content, outcome, message, created_ms, updated_ms)
 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)`, id, t.Config.Game, t.Config.Realm, e.action, e.request, t.by, e.target, e.content, outcome, message, tx.NowMs(), tx.NowMs())
	return err
}

// outcome returns what became of an entry, "" when there is none.
func (t *tool[S]) outcome(ctx context.Context, e entry) (string, error) {
	var out string
	err := t.game.QueryRowContext(ctx, `SELECT outcome FROM grea_admin_log WHERE entry_id=?`, t.entryID(e)).Scan(&out)
	if errors.Is(err, sql.ErrNoRows) {
		return "", nil
	}
	return out, err
}

// perform does what is not a command of the game: it is logged before it is
// done, so nothing happens that is not in the log.
func (t *tool[S]) perform(ctx context.Context, action, target, content string, work func() error, events ...store.Event) error {
	e := entry{action: action, request: kernel.NewID(), target: target, content: content}
	if err := t.game.Transact(ctx, t.clock, func(tx *store.Tx) error { return t.put(ctx, tx, e, started, "") }); err != nil {
		return fmt.Errorf("记不下操作记录，没有做：%w", err)
	}
	if err := work(); err != nil {
		_ = t.game.Transact(ctx, t.clock, func(tx *store.Tx) error { return t.put(ctx, tx, e, failed, err.Error()) })
		return err
	}
	for i := range events {
		events[i].ID = command.EventID(t.Config.Game, t.Config.Realm, target, e.request, i)
	}
	if err := t.game.Transact(ctx, t.clock, func(tx *store.Tx) error {
		if err := tx.Enqueue(ctx, events...); err != nil {
			return err
		}
		return t.put(ctx, tx, e, done, "")
	}); err != nil {
		return err
	}
	if len(events) == 0 {
		return nil
	}
	return t.delivered(ctx, events[len(events)-1].ID)
}

// delivered waits until the server has taken the event from the outbox.
func (t *tool[S]) delivered(ctx context.Context, event string) error {
	for range 20 {
		var at int64
		if err := t.game.QueryRowContext(ctx, `SELECT delivered_ms FROM grea_outbox WHERE event_id=?`, event).Scan(&at); err != nil {
			return err
		}
		if at > 0 {
			return nil
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(250 * time.Millisecond):
		}
	}
	t.say("注意：服务器 5 秒内没有取走，它可能停着。启动以后才会送出，那时在线的人才收得到")
	return nil
}

func (t *tool[S]) log(ctx context.Context, fs *flag.FlagSet, args []string) error {
	limit := fs.Int("limit", 50, "最多列几条，新的在下面")
	words, err := t.start(ctx, fs, args, 0, 1)
	if err != nil {
		return err
	}
	targets := []string{}
	if len(words) == 1 {
		who, err := t.person(ctx, words[0])
		if err != nil {
			return err
		}
		targets = append(who.players, who.account)
	}
	lines, err := t.records(ctx, targets, *limit)
	if err != nil {
		return err
	}
	if len(lines) == 0 {
		t.say("没有操作记录")
	}
	for _, line := range lines {
		t.say("%s", line)
	}
	return nil
}

// records prints the newest log entries, oldest first. A grant to many players is one line.
func (t *tool[S]) records(ctx context.Context, targets []string, limit int) ([]string, error) {
	where, args := "game_id=? AND realm_id=?", []any{t.Config.Game, t.Config.Realm}
	for i, target := range targets {
		where += map[bool]string{true: " AND target IN (?", false: ",?"}[i == 0]
		args = append(args, target)
	}
	if len(targets) > 0 {
		where += ")"
	}
	rows, err := t.game.QueryContext(ctx, `SELECT MIN(created_ms), operator, action, request_id, content, outcome, MIN(message), COUNT(*), MIN(target) FROM grea_admin_log WHERE `+where+
		` GROUP BY operator, action, request_id, content, outcome ORDER BY MIN(created_ms) DESC LIMIT ?`, append(args, limit)...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []string
	for rows.Next() {
		var at, count int64
		var by, action, request, content, outcome, message, target string
		if err := rows.Scan(&at, &by, &action, &request, &content, &outcome, &message, &count, &target); err != nil {
			return nil, err
		}
		if count > 1 {
			target = fmt.Sprintf("%d 人", count)
		}
		line := fmt.Sprintf("%s  %s  %s  %s  %s", t.at(time.UnixMilli(at)), by, action, target, content)
		if action == "grant" {
			line += "  编号 " + request
		}
		if outcome != done {
			line += "  【" + outcomeNames[outcome] + "】" + message
		}
		out = append([]string{line}, out...)
	}
	return out, rows.Err()
}
