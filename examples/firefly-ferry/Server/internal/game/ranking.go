package game

import (
	"database/sql"
	"errors"

	ferryv1 "example.com/firefly-ferry/api/ferryv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// The ranking lives beside the saves, so a result counts in the transaction
// that stores the save it comes from.
func ranking() store.Set {
	return store.Set{Namespace: "firefly-ferry.game", Migrations: []store.Migration{
		{Version: 1, Name: "ranking", Statements: []string{
			`CREATE TABLE ferry_ranking (
 realm_id VARCHAR(64) NOT NULL,
 player_id VARCHAR(64) NOT NULL,
 waves INT NOT NULL,
 reached_ms BIGINT NOT NULL,
 PRIMARY KEY (realm_id, player_id)
){table}`,
			`CREATE INDEX ferry_ranking_order ON ferry_ranking (realm_id, waves, reached_ms)`,
		}},
	}}
}

// rank records a better result. A lower one changes nothing: the player may
// have gone back to an older save.
func rank(ctx *command.Context, waves int32) error {
	if waves == 0 {
		return nil
	}
	var best int32
	err := ctx.Tx.QueryRowContext(ctx, `SELECT waves FROM ferry_ranking WHERE realm_id=? AND player_id=?`, ctx.Player.RealmId, ctx.Player.PlayerId).Scan(&best)
	if errors.Is(err, sql.ErrNoRows) {
		_, err = ctx.Tx.ExecContext(ctx, `INSERT INTO ferry_ranking(realm_id, player_id, waves, reached_ms) VALUES(?,?,?,?)`,
			ctx.Player.RealmId, ctx.Player.PlayerId, waves, ctx.Now.UnixMilli())
		return err
	}
	if err != nil || waves <= best {
		return err
	}
	_, err = ctx.Tx.ExecContext(ctx, `UPDATE ferry_ranking SET waves=?, reached_ms=? WHERE realm_id=? AND player_id=?`,
		waves, ctx.Now.UnixMilli(), ctx.Player.RealmId, ctx.Player.PlayerId)
	return err
}

// places returns the best players; who got there first stands higher.
func places(ctx *command.Context, most int) (*ferryv1.Ranking, error) {
	rows, err := ctx.Tx.QueryContext(ctx, `SELECT player_id, waves FROM ferry_ranking WHERE realm_id=? ORDER BY waves DESC, reached_ms, player_id LIMIT ?`, ctx.Player.RealmId, most)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := &ferryv1.Ranking{}
	for rows.Next() {
		var player string
		var waves int32
		if err := rows.Scan(&player, &waves); err != nil {
			return nil, err
		}
		one := &ferryv1.Place{Place: int32(len(out.Places) + 1), Name: name(player), Waves: waves, Mine: player == ctx.Player.PlayerId}
		out.Places = append(out.Places, one)
		if one.Mine {
			out.Mine = one
		}
	}
	if err := rows.Err(); err != nil || out.Mine != nil {
		return out, err
	}
	var waves int32
	var reached int64
	err = ctx.Tx.QueryRowContext(ctx, `SELECT waves, reached_ms FROM ferry_ranking WHERE realm_id=? AND player_id=?`, ctx.Player.RealmId, ctx.Player.PlayerId).Scan(&waves, &reached)
	if errors.Is(err, sql.ErrNoRows) {
		return out, nil
	}
	if err != nil {
		return nil, err
	}
	var before int32
	err = ctx.Tx.QueryRowContext(ctx, `SELECT COUNT(*) FROM ferry_ranking WHERE realm_id=? AND (waves>? OR waves=? AND (reached_ms<? OR reached_ms=? AND player_id<?))`,
		ctx.Player.RealmId, waves, waves, reached, reached, ctx.Player.PlayerId).Scan(&before)
	out.Mine = &ferryv1.Place{Place: before + 1, Name: name(ctx.Player.PlayerId), Waves: waves, Mine: true}
	return out, err
}
