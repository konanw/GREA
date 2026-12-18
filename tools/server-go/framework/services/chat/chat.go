// Package chat stores channel messages durably and pushes them to connected
// players best-effort. History is the source of truth: a client that missed a
// push reads History after its last sequence. Which players may use which
// channel is the game's decision (Authorizer); without one, chat is Unavailable.
package chat

import (
	"context"
	"database/sql"
	"errors"
	"strings"
	"time"
	"unicode/utf8"

	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/timestamppb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

// Authorizer decides channel access. Broadcast reports whether a message is
// pushed to the whole realm (empty player) or to Members.
type Authorizer interface {
	Authorize(ctx context.Context, player *v1.PlayerRef, channel string) (bool, error)
	Members(ctx context.Context, channel string) (broadcast bool, members []*v1.PlayerRef, err error)
}

// RealmChannel is an Authorizer with one channel "realm" open to every player
// of the realm.
type RealmChannel struct{}

func (RealmChannel) Authorize(_ context.Context, _ *v1.PlayerRef, ch string) (bool, error) {
	return ch == "realm", nil
}
func (RealmChannel) Members(context.Context, string) (bool, []*v1.PlayerRef, error) {
	return true, nil, nil
}

func Migrations() store.Set {
	return store.Set{Namespace: "grea.chat", Migrations: []store.Migration{
		{Version: 1, Name: "channels", Statements: []string{`CREATE TABLE grea_chat_channels (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 channel_id VARCHAR(128) NOT NULL,
 next_sequence BIGINT NOT NULL,
 PRIMARY KEY (game_id, realm_id, channel_id)
){table}`}},
		{Version: 2, Name: "messages", Statements: []string{`CREATE TABLE grea_chat_messages (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 channel_id VARCHAR(128) NOT NULL,
 sequence BIGINT NOT NULL,
 message_id CHAR(32) NOT NULL,
 sender_player_id CHAR(32) NOT NULL,
 body VARCHAR(2048) NOT NULL,
 sent_ms BIGINT NOT NULL,
 PRIMARY KEY (game_id, realm_id, channel_id, sequence)
){table}`, `CREATE UNIQUE INDEX grea_chat_message_id ON grea_chat_messages (game_id, realm_id, channel_id, message_id)`}},
	}}
}

type Service struct {
	v1.UnimplementedChatServer
	db      *store.DB
	clock   kernel.Clock
	auth    Authorizer
	gateway v1.GatewayClient
	// MaxRunes bounds a message's length.
	MaxRunes int
}

func New(db *store.DB, clock kernel.Clock, auth Authorizer, gateway v1.GatewayClient) *Service {
	return &Service{db: db, clock: clock, auth: auth, gateway: gateway, MaxRunes: 500}
}

func (s *Service) check(ctx context.Context, c *v1.CallContext, channel string) error {
	if s.auth == nil {
		return kernel.Unavailable("chat is not enabled for this game")
	}
	if c == nil || c.Player == nil || c.AccountId == "" || !kernel.ValidKey(channel, 128) {
		return kernel.Invalid("player and channel required")
	}
	ok, err := s.auth.Authorize(ctx, c.Player, channel)
	if err != nil {
		return kernel.Public(err)
	}
	if !ok {
		return kernel.Denied("channel not available to this player")
	}
	return nil
}

func (s *Service) Send(ctx context.Context, q *v1.ChatSendRequest) (*v1.ChatMessage, error) {
	return s.SendWithRecord(ctx, q, nil)
}

// SendWithRecord lets a game-specific chat RPC add typed facts to the same
// transaction as a fresh message. A replay returns the message already stored.
func (s *Service) SendWithRecord(ctx context.Context, q *v1.ChatSendRequest, record func(*store.Tx, *v1.ChatMessage) error) (*v1.ChatMessage, error) {
	if err := s.check(ctx, q.Context, q.ChannelId); err != nil {
		return nil, err
	}
	text := strings.TrimSpace(q.Text)
	if !kernel.ValidID(q.MessageId) || text == "" || !utf8.ValidString(text) || utf8.RuneCountInString(text) > s.MaxRunes || len(text) > 2048 {
		return nil, kernel.Invalid("message id and non-empty text within the length limit required")
	}
	p := q.Context.Player
	var msg *v1.ChatMessage
	fresh := false
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		fresh = false
		existing, err := find(ctx, tx, p, q.ChannelId, q.MessageId)
		if err != nil {
			return err
		}
		if existing != nil {
			if existing.SenderPlayerId != p.PlayerId || existing.Text != text {
				return kernel.Conflict("message id used for another message")
			}
			msg = existing
			return nil
		}
		if _, err := tx.ExecContext(ctx, tx.InsertIgnore()+` INTO grea_chat_channels(game_id, realm_id, channel_id, next_sequence) VALUES(?,?,?,1)`, p.GameId, p.RealmId, q.ChannelId); err != nil {
			return err
		}
		var seq uint64
		if err := tx.QueryRowContext(ctx, `SELECT next_sequence FROM grea_chat_channels WHERE game_id=? AND realm_id=? AND channel_id=?`+tx.ForUpdate(), p.GameId, p.RealmId, q.ChannelId).Scan(&seq); err != nil {
			return err
		}
		if _, err := tx.ExecContext(ctx, `UPDATE grea_chat_channels SET next_sequence=? WHERE game_id=? AND realm_id=? AND channel_id=?`, seq+1, p.GameId, p.RealmId, q.ChannelId); err != nil {
			return err
		}
		if _, err := tx.ExecContext(ctx, `INSERT INTO grea_chat_messages(game_id, realm_id, channel_id, sequence, message_id, sender_player_id, body, sent_ms) VALUES(?,?,?,?,?,?,?,?)`,
			p.GameId, p.RealmId, q.ChannelId, seq, q.MessageId, p.PlayerId, text, tx.NowMs()); err != nil {
			return err
		}
		msg = &v1.ChatMessage{ChannelId: q.ChannelId, Sequence: seq, MessageId: q.MessageId, SenderPlayerId: p.PlayerId, Text: text, SentAt: timestamppb.New(tx.Now)}
		if record != nil {
			if err := record(tx, msg); err != nil {
				return err
			}
		}
		fresh = true
		return nil
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	if fresh {
		s.push(p, msg)
	}
	return msg, nil
}

func (s *Service) push(from *v1.PlayerRef, msg *v1.ChatMessage) {
	if s.gateway == nil {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	broadcast, members, err := s.auth.Members(ctx, msg.ChannelId)
	if err != nil {
		return
	}
	payload, err := anypb.New(msg)
	if err != nil {
		return
	}
	if broadcast {
		_, _ = s.gateway.Push(ctx, &v1.PushRequest{Player: &v1.PlayerRef{GameId: from.GameId, RealmId: from.RealmId}, Topic: "chat", Payload: payload})
		return
	}
	for _, m := range members {
		_, _ = s.gateway.Push(ctx, &v1.PushRequest{Player: m, Topic: "chat", Payload: payload})
	}
}

func (s *Service) History(ctx context.Context, q *v1.ChatHistoryRequest) (*v1.ChatHistoryReply, error) {
	if err := s.check(ctx, q.Context, q.ChannelId); err != nil {
		return nil, err
	}
	limit := q.Limit
	if limit == 0 || limit > 100 {
		limit = 100
	}
	p := q.Context.Player
	rows, err := s.db.QueryContext(ctx, `SELECT sequence, message_id, sender_player_id, body, sent_ms FROM grea_chat_messages
 WHERE game_id=? AND realm_id=? AND channel_id=? AND sequence > ? ORDER BY sequence LIMIT ?`, p.GameId, p.RealmId, q.ChannelId, q.AfterSequence, limit+1)
	if err != nil {
		return nil, kernel.Unavailable("chat storage unavailable")
	}
	defer rows.Close()
	out := &v1.ChatHistoryReply{}
	for rows.Next() {
		m := &v1.ChatMessage{ChannelId: q.ChannelId}
		var sent int64
		if err := rows.Scan(&m.Sequence, &m.MessageId, &m.SenderPlayerId, &m.Text, &sent); err != nil {
			return nil, kernel.Unavailable("chat storage unavailable")
		}
		m.SentAt = timestamppb.New(time.UnixMilli(sent))
		out.Messages = append(out.Messages, m)
	}
	if uint32(len(out.Messages)) > limit {
		out.Messages, out.HasMore = out.Messages[:limit], true
	}
	return out, rows.Err()
}

func find(ctx context.Context, tx *store.Tx, p *v1.PlayerRef, channel, id string) (*v1.ChatMessage, error) {
	m := &v1.ChatMessage{ChannelId: channel, MessageId: id}
	var sent int64
	err := tx.QueryRowContext(ctx, `SELECT sequence, sender_player_id, body, sent_ms FROM grea_chat_messages WHERE game_id=? AND realm_id=? AND channel_id=? AND message_id=?`,
		p.GameId, p.RealmId, channel, id).Scan(&m.Sequence, &m.SenderPlayerId, &m.Text, &sent)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	m.SentAt = timestamppb.New(time.UnixMilli(sent))
	return m, nil
}
