package store

import (
	"context"
	"errors"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// OutboxMigrations creates the transactional outbox and the idempotent inbox
// of an owner. Any owner that sends events to another role, or receives
// them, applies this set under its own namespace.
func OutboxMigrations(namespace string) Set {
	return Set{Namespace: namespace, Migrations: []Migration{
		{Version: 1, Name: "outbox", Statements: []string{
			`CREATE TABLE grea_outbox (
 event_id CHAR(64) NOT NULL,
 destination VARCHAR(32) NOT NULL,
 topic VARCHAR(128) NOT NULL,
 payload {blob} NOT NULL,
 attempts INT NOT NULL DEFAULT 0,
 next_attempt_ms BIGINT NOT NULL,
 claim_token CHAR(32) NULL,
 claim_until_ms BIGINT NOT NULL DEFAULT 0,
 delivered_ms BIGINT NOT NULL DEFAULT 0,
 created_ms BIGINT NOT NULL,
 PRIMARY KEY (event_id)
){table}`,
			`CREATE INDEX grea_outbox_due ON grea_outbox (delivered_ms, next_attempt_ms)`,
		}},
		{Version: 2, Name: "inbox", Statements: []string{
			`CREATE TABLE grea_inbox (
 consumer VARCHAR(64) NOT NULL,
 event_id CHAR(64) NOT NULL,
 received_ms BIGINT NOT NULL,
 PRIMARY KEY (consumer, event_id)
){table}`,
		}},
	}}
}

// Event is a message to another role, written in the same transaction as the
// state change that caused it. ID must be deterministic for that change so a
// replayed transaction writes the same event.
type Event struct {
	ID          string
	Destination kernel.Role
	Topic       string
	Payload     *anypb.Any
}

// Enqueue writes events inside the caller's transaction. Re-enqueueing an
// event id that exists is a no-op.
func (t *Tx) Enqueue(ctx context.Context, events ...Event) error {
	for _, e := range events {
		if len(e.ID) == 0 || len(e.ID) > 64 || !e.Destination.Valid() || !kernel.ValidKey(e.Topic, 128) || e.Payload == nil {
			return errors.New("invalid outbox event")
		}
		raw, err := proto.Marshal(e.Payload)
		if err != nil {
			return err
		}
		if _, err := t.ExecContext(ctx, t.InsertIgnore()+` INTO grea_outbox(event_id, destination, topic, payload, next_attempt_ms, created_ms) VALUES(?,?,?,?,?,?)`,
			e.ID, string(e.Destination), e.Topic, raw, t.NowMs(), t.NowMs()); err != nil {
			return err
		}
	}
	return nil
}

// Receive records that consumer handled eventID inside the caller's
// transaction. It returns false when the event was already handled.
func (t *Tx) Receive(ctx context.Context, consumer, eventID string) (bool, error) {
	res, err := t.ExecContext(ctx, t.InsertIgnore()+` INTO grea_inbox(consumer, event_id, received_ms) VALUES(?,?,?)`, consumer, eventID, t.NowMs())
	if err != nil {
		return false, err
	}
	n, err := res.RowsAffected()
	return n == 1, err
}

// Deliver sends one event; a nil error marks it delivered.
type Deliver func(ctx context.Context, e Event) error

// Dispatcher delivers due outbox events with exponential backoff. A failing
// event is pushed back individually, so it never blocks the ones behind it.
type Dispatcher struct {
	DB      *DB
	Clock   kernel.Clock
	Deliver Deliver
	// Batch is the number of events claimed per pass.
	Batch int
	// Lease is how long a claim protects an event from other dispatchers.
	Lease time.Duration
	// MaxBackoff caps the retry delay.
	MaxBackoff time.Duration
}

// Pass claims and delivers one batch. It returns the number delivered.
func (d *Dispatcher) Pass(ctx context.Context) (int, error) {
	token := kernel.NewID()
	now := d.Clock.Now().UnixMilli()
	type claimed struct {
		Event
		attempts int
	}
	var batch []claimed
	err := d.DB.Transact(ctx, d.Clock, func(tx *Tx) error {
		batch = batch[:0]
		rows, err := tx.QueryContext(ctx, `SELECT event_id, destination, topic, payload, attempts FROM grea_outbox
 WHERE delivered_ms = 0 AND next_attempt_ms <= ? AND claim_until_ms <= ? ORDER BY next_attempt_ms LIMIT ?`+tx.ForUpdate(), now, now, d.Batch)
		if err != nil {
			return err
		}
		for rows.Next() {
			var c claimed
			var dest string
			var raw []byte
			if err := rows.Scan(&c.ID, &dest, &c.Topic, &raw, &c.attempts); err != nil {
				rows.Close()
				return err
			}
			c.Destination = kernel.Role(dest)
			c.Payload = &anypb.Any{}
			if err := proto.Unmarshal(raw, c.Payload); err != nil {
				rows.Close()
				return err
			}
			batch = append(batch, c)
		}
		rows.Close()
		if err := rows.Err(); err != nil {
			return err
		}
		for _, c := range batch {
			if _, err := tx.ExecContext(ctx, `UPDATE grea_outbox SET claim_token=?, claim_until_ms=? WHERE event_id=?`,
				token, now+d.Lease.Milliseconds(), c.ID); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		return 0, err
	}
	delivered := 0
	var failures []error
	for _, c := range batch {
		deliverErr := d.Deliver(ctx, c.Event)
		err := d.DB.Transact(ctx, d.Clock, func(tx *Tx) error {
			nowMs := tx.NowMs()
			if deliverErr == nil {
				_, err := tx.ExecContext(ctx, `UPDATE grea_outbox SET delivered_ms=?, claim_token=NULL, claim_until_ms=0 WHERE event_id=? AND claim_token=?`, nowMs, c.ID, token)
				return err
			}
			backoff := time.Second << min(c.attempts, 16)
			if backoff > d.MaxBackoff {
				backoff = d.MaxBackoff
			}
			_, err := tx.ExecContext(ctx, `UPDATE grea_outbox SET attempts=attempts+1, next_attempt_ms=?, claim_token=NULL, claim_until_ms=0 WHERE event_id=? AND claim_token=?`,
				nowMs+backoff.Milliseconds(), c.ID, token)
			return err
		})
		if deliverErr == nil && err == nil {
			delivered++
		}
		if deliverErr != nil {
			failures = append(failures, deliverErr)
		}
		if err != nil {
			failures = append(failures, err)
		}
	}
	return delivered, errors.Join(failures...)
}

// PruneDelivered deletes delivered events older than before.
func PruneDelivered(ctx context.Context, db *DB, before time.Time) error {
	_, err := db.ExecContext(ctx, `DELETE FROM grea_outbox WHERE delivered_ms > 0 AND delivered_ms < ?`, before.UnixMilli())
	return err
}
