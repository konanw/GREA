// Package cache is a bounded key/value cache with expiry. It holds derived,
// re-fetchable data only (validated sessions, routes); asset facts, receipts
// and orders always live in the store. A cache failure degrades to a miss.
package cache

import (
	"container/list"
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"os"
	"strings"
	"sync"
	"time"

	"github.com/redis/go-redis/v9"

	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

type Cache interface {
	Get(ctx context.Context, key string) ([]byte, bool, error)
	Set(ctx context.Context, key string, value []byte, ttl time.Duration) error
	Delete(ctx context.Context, key string) error
	Close() error
}

// Open builds the cache a configuration calls for.
func Open(ctx context.Context, c *config.Config, clock kernel.Clock) (Cache, error) {
	switch c.Cache.Driver {
	case "memory":
		return NewMemory(c.Cache.Memory.MaxEntries, clock), nil
	case "redis":
		return OpenRedis(ctx, c)
	}
	return nil, errors.New("unsupported cache driver")
}

// ---------- memory ----------

type entry struct {
	key     string
	value   []byte
	expires time.Time
}

// Memory is an LRU with per-entry expiry, safe for concurrent use.
type Memory struct {
	mu    sync.Mutex
	max   int
	clock kernel.Clock
	order *list.List
	items map[string]*list.Element
}

func NewMemory(max int, clock kernel.Clock) *Memory {
	return &Memory{max: max, clock: clock, order: list.New(), items: map[string]*list.Element{}}
}

func (m *Memory) Get(_ context.Context, key string) ([]byte, bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	el := m.items[key]
	if el == nil {
		return nil, false, nil
	}
	e := el.Value.(*entry)
	if !m.clock.Now().Before(e.expires) {
		m.order.Remove(el)
		delete(m.items, key)
		return nil, false, nil
	}
	m.order.MoveToFront(el)
	return append([]byte(nil), e.value...), true, nil
}

func (m *Memory) Set(_ context.Context, key string, value []byte, ttl time.Duration) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if el := m.items[key]; el != nil {
		e := el.Value.(*entry)
		e.value, e.expires = append([]byte(nil), value...), m.clock.Now().Add(ttl)
		m.order.MoveToFront(el)
		return nil
	}
	m.items[key] = m.order.PushFront(&entry{key: key, value: append([]byte(nil), value...), expires: m.clock.Now().Add(ttl)})
	for m.order.Len() > m.max {
		last := m.order.Back()
		m.order.Remove(last)
		delete(m.items, last.Value.(*entry).key)
	}
	return nil
}

func (m *Memory) Delete(_ context.Context, key string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if el := m.items[key]; el != nil {
		m.order.Remove(el)
		delete(m.items, key)
	}
	return nil
}

func (m *Memory) Close() error { return nil }

// Len is the number of entries (tests).
func (m *Memory) Len() int {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.order.Len()
}

// ---------- redis ----------

type Redis struct {
	client   *redis.Client
	prefix   string
	maxValue int
}

func OpenRedis(ctx context.Context, c *config.Config) (*Redis, error) {
	r := c.Cache.Redis
	opts := &redis.Options{Addr: r.Endpoint, Username: r.Username, PoolSize: r.PoolSize, MaxActiveConns: r.PoolSize,
		DialTimeout: c.Limits.RPCTimeout.D(), ReadTimeout: c.Limits.RPCTimeout.D(), WriteTimeout: c.Limits.RPCTimeout.D(),
		Protocol: 2, DisableIdentity: true}
	if r.PasswordFile != "" {
		raw, err := os.ReadFile(c.File(r.PasswordFile))
		if err != nil {
			return nil, err
		}
		opts.Password = strings.TrimSpace(string(raw))
	}
	if r.TLS != nil {
		cfg := &tls.Config{MinVersion: tls.VersionTLS12}
		if r.TLS.CA != "" {
			pem, err := os.ReadFile(c.File(r.TLS.CA))
			if err != nil {
				return nil, err
			}
			pool := x509.NewCertPool()
			if !pool.AppendCertsFromPEM(pem) {
				return nil, errors.New("redis CA contains no certificate")
			}
			cfg.RootCAs = pool
		}
		if r.TLS.Cert != "" {
			pair, err := tls.LoadX509KeyPair(c.File(r.TLS.Cert), c.File(r.TLS.Key))
			if err != nil {
				return nil, err
			}
			cfg.Certificates = []tls.Certificate{pair}
		}
		opts.TLSConfig = cfg
	}
	client := redis.NewClient(opts)
	if err := client.Ping(ctx).Err(); err != nil {
		client.Close()
		return nil, errors.New("redis unreachable")
	}
	return &Redis{client: client, prefix: r.Prefix, maxValue: r.MaxValueBytes}, nil
}

func (r *Redis) Get(ctx context.Context, key string) ([]byte, bool, error) {
	v, err := r.client.Get(ctx, r.prefix+key).Bytes()
	if errors.Is(err, redis.Nil) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	return v, true, nil
}

func (r *Redis) Set(ctx context.Context, key string, value []byte, ttl time.Duration) error {
	if len(value) > r.maxValue {
		return errors.New("cache value too large")
	}
	return r.client.Set(ctx, r.prefix+key, value, ttl).Err()
}

func (r *Redis) Delete(ctx context.Context, key string) error {
	return r.client.Del(ctx, r.prefix+key).Err()
}

func (r *Redis) Close() error { return r.client.Close() }
