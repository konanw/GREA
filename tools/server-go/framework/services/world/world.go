// Package world owns node leases and player routing. A game node registers
// and receives a lease with an epoch that is unique and increasing across the
// realm; a route binds a player to one node's current epoch. The game node
// accepts a command only for routes carrying its own current epoch, and the
// command pipeline refuses writes from an epoch older than the aggregate's,
// so two nodes can never both write one player.
package world

import (
	"context"
	"database/sql"
	"errors"
	"time"

	"google.golang.org/protobuf/types/known/timestamppb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/store"
)

func Migrations() store.Set {
	return store.Set{Namespace: "grea.world", Migrations: []store.Migration{
		{Version: 1, Name: "nodes", Statements: []string{`CREATE TABLE grea_nodes (
 instance_id VARCHAR(128) NOT NULL,
 role VARCHAR(32) NOT NULL,
 endpoint VARCHAR(256) NOT NULL,
 capacity INT NOT NULL,
 active INT NOT NULL,
 lease_id CHAR(32) NOT NULL,
 epoch BIGINT NOT NULL,
 expires_ms BIGINT NOT NULL,
 PRIMARY KEY (instance_id)
){table}`}},
		{Version: 2, Name: "epochs", Statements: []string{`CREATE TABLE grea_epochs (
 name VARCHAR(64) NOT NULL,
 value BIGINT NOT NULL,
 PRIMARY KEY (name)
){table}`}},
		{Version: 3, Name: "routes", Statements: []string{`CREATE TABLE grea_routes (
 game_id VARCHAR(64) NOT NULL,
 realm_id VARCHAR(64) NOT NULL,
 player_id CHAR(32) NOT NULL,
 instance_id VARCHAR(128) NOT NULL,
 epoch BIGINT NOT NULL,
 assigned_ms BIGINT NOT NULL,
 PRIMARY KEY (game_id, realm_id, player_id)
){table}`, `CREATE INDEX grea_routes_instance ON grea_routes (instance_id)`}},
	}}
}

type Service struct {
	v1.UnimplementedWorldServer
	cfg   *config.Config
	db    *store.DB
	clock kernel.Clock
	// LeaseTTL is how long a node lease lasts without a heartbeat.
	LeaseTTL time.Duration
}

func New(c *config.Config, db *store.DB, clock kernel.Clock) *Service {
	return &Service{cfg: c, db: db, clock: clock, LeaseTTL: 15 * time.Second}
}

// RegisterNode registers a starting game process; it supersedes any earlier
// registration of the instance.
func (s *Service) RegisterNode(ctx context.Context, q *v1.NodeRegistration) (*v1.NodeLease, error) {
	return s.register(ctx, q, "")
}

// ReacquireNode gives a running node whose lease expired a new epoch, only
// with proof that it still holds the instance's registration.
func (s *Service) ReacquireNode(ctx context.Context, q *v1.NodeReacquisition) (*v1.NodeLease, error) {
	if q.GetPreviousLeaseId() == "" {
		return nil, kernel.Invalid("previous lease required")
	}
	return s.register(ctx, q.GetNode(), q.PreviousLeaseId)
}

func (s *Service) register(ctx context.Context, q *v1.NodeRegistration, previous string) (*v1.NodeLease, error) {
	if q == nil {
		return nil, kernel.Invalid("game node registration required")
	}
	if kernel.Role(q.Role) != kernel.Game || !kernel.ValidKey(q.InstanceId, 128) || len(q.Endpoint) > 256 || q.Capacity == 0 {
		return nil, kernel.Invalid("game node registration required")
	}
	var lease *v1.NodeLease
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		if _, err := tx.ExecContext(ctx, tx.InsertIgnore()+` INTO grea_epochs(name, value) VALUES('node', 0)`); err != nil {
			return err
		}
		var epoch uint64
		if err := tx.QueryRowContext(ctx, `SELECT value FROM grea_epochs WHERE name='node'`+tx.ForUpdate()).Scan(&epoch); err != nil {
			return err
		}
		epoch++
		if _, err := tx.ExecContext(ctx, `UPDATE grea_epochs SET value=? WHERE name='node'`, epoch); err != nil {
			return err
		}
		if previous != "" {
			if err := reacquirable(ctx, tx, q.InstanceId, previous); err != nil {
				return err
			}
		}
		id := kernel.NewID()
		expires := tx.Now.Add(s.LeaseTTL)
		if _, err := tx.ExecContext(ctx, `DELETE FROM grea_nodes WHERE instance_id=?`, q.InstanceId); err != nil {
			return err
		}
		if _, err := tx.ExecContext(ctx, `INSERT INTO grea_nodes(instance_id, role, endpoint, capacity, active, lease_id, epoch, expires_ms) VALUES(?,?,?,?,0,?,?,?)`,
			q.InstanceId, q.Role, q.Endpoint, q.Capacity, id, epoch, expires.UnixMilli()); err != nil {
			return err
		}
		lease = &v1.NodeLease{InstanceId: q.InstanceId, LeaseId: id, Epoch: epoch, ExpiresAt: timestamppb.New(expires)}
		return nil
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	return lease, nil
}

// reacquirable allows a running node to take a new epoch only with proof that
// it still holds the instance's registration and that this lease has expired.
// Runs after the epoch counter row is locked, so concurrent registrations of
// one instance are serialized.
func reacquirable(ctx context.Context, tx *store.Tx, instance, previous string) error {
	var lease string
	var expires int64
	err := tx.QueryRowContext(ctx, `SELECT lease_id, expires_ms FROM grea_nodes WHERE instance_id=?`+tx.ForUpdate(), instance).Scan(&lease, &expires)
	switch {
	case errors.Is(err, sql.ErrNoRows):
		return nil // nothing to steal from
	case err != nil:
		return err
	case lease != previous:
		return kernel.Precondition("lease superseded by a newer registration of this instance; the node must stop")
	case expires > tx.NowMs():
		return kernel.Precondition("lease still active; renew it with Heartbeat")
	}
	return nil
}

func (s *Service) Heartbeat(ctx context.Context, q *v1.HeartbeatRequest) (*v1.NodeLease, error) {
	var lease *v1.NodeLease
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		var epoch uint64
		var expires int64
		err := tx.QueryRowContext(ctx, `SELECT epoch, expires_ms FROM grea_nodes WHERE instance_id=? AND lease_id=?`+tx.ForUpdate(), q.InstanceId, q.LeaseId).Scan(&epoch, &expires)
		if errors.Is(err, sql.ErrNoRows) || err == nil && expires <= tx.NowMs() {
			// An expired lease is never revived: the node registers again and
			// receives a new epoch, which fences everything it wrote before.
			return kernel.Precondition("lease expired; register again")
		}
		if err != nil {
			return err
		}
		next := tx.Now.Add(s.LeaseTTL)
		if _, err := tx.ExecContext(ctx, `UPDATE grea_nodes SET expires_ms=?, active=? WHERE instance_id=?`, next.UnixMilli(), q.Active, q.InstanceId); err != nil {
			return err
		}
		lease = &v1.NodeLease{InstanceId: q.InstanceId, LeaseId: q.LeaseId, Epoch: epoch, ExpiresAt: timestamppb.New(next)}
		return nil
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	return lease, nil
}

func (s *Service) ResolveRole(ctx context.Context, q *v1.ResolveRequest) (*v1.Route, error) {
	p := q.Player
	if p == nil || p.GameId != s.cfg.Game || p.RealmId != s.cfg.Realm || !kernel.ValidID(p.PlayerId) {
		return nil, kernel.Invalid("player outside this realm")
	}
	var route *v1.Route
	err := s.db.Transact(ctx, s.clock, func(tx *store.Tx) error {
		var instance string
		var epoch uint64
		err := tx.QueryRowContext(ctx, `SELECT instance_id, epoch FROM grea_routes WHERE game_id=? AND realm_id=? AND player_id=?`+tx.ForUpdate(),
			p.GameId, p.RealmId, p.PlayerId).Scan(&instance, &epoch)
		if err != nil && !errors.Is(err, sql.ErrNoRows) {
			return err
		}
		if err == nil {
			var endpoint string
			var expires int64
			e := tx.QueryRowContext(ctx, `SELECT endpoint, expires_ms FROM grea_nodes WHERE instance_id=? AND epoch=?`, instance, epoch).Scan(&endpoint, &expires)
			if e == nil && expires > tx.NowMs() {
				route = &v1.Route{Player: p, InstanceId: instance, Endpoint: endpoint, Epoch: epoch, ExpiresAt: timestamppb.New(time.UnixMilli(expires))}
				return nil
			}
			if e != nil && !errors.Is(e, sql.ErrNoRows) {
				return e
			}
		}
		// Assign to the live game node with the most free capacity.
		var endpoint string
		var expires int64
		e := tx.QueryRowContext(ctx, `SELECT instance_id, endpoint, epoch, expires_ms FROM grea_nodes WHERE role='game' AND expires_ms > ?
 ORDER BY (capacity - active) DESC, instance_id LIMIT 1`, tx.NowMs()).Scan(&instance, &endpoint, &epoch, &expires)
		if errors.Is(e, sql.ErrNoRows) {
			return kernel.Unavailable("no live game node")
		}
		if e != nil {
			return e
		}
		if errors.Is(err, sql.ErrNoRows) {
			_, err = tx.ExecContext(ctx, `INSERT INTO grea_routes(game_id, realm_id, player_id, instance_id, epoch, assigned_ms) VALUES(?,?,?,?,?,?)`,
				p.GameId, p.RealmId, p.PlayerId, instance, epoch, tx.NowMs())
		} else {
			_, err = tx.ExecContext(ctx, `UPDATE grea_routes SET instance_id=?, epoch=?, assigned_ms=? WHERE game_id=? AND realm_id=? AND player_id=?`,
				instance, epoch, tx.NowMs(), p.GameId, p.RealmId, p.PlayerId)
		}
		if err != nil {
			return err
		}
		route = &v1.Route{Player: p, InstanceId: instance, Endpoint: endpoint, Epoch: epoch, ExpiresAt: timestamppb.New(time.UnixMilli(expires))}
		return nil
	})
	if err != nil {
		return nil, kernel.Public(err)
	}
	return route, nil
}

// Prune drops nodes whose lease expired long ago.
func (s *Service) Prune(ctx context.Context) error {
	_, err := s.db.ExecContext(ctx, `DELETE FROM grea_nodes WHERE expires_ms < ?`, s.clock.Now().Add(-time.Hour).UnixMilli())
	return err
}
