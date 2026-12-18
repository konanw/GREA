package gateway

import (
	"net"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// buckets is a bounded set of token buckets keyed by client IP or session.
// Idle buckets are evicted, so the set cannot grow without limit.
type buckets struct {
	mu    sync.Mutex
	rate  float64
	burst float64
	max   int
	clock kernel.Clock
	items map[string]*bucket
}

type bucket struct {
	tokens float64
	at     time.Time
}

func newBuckets(rate float64, burst, max int, clock kernel.Clock) *buckets {
	return &buckets{rate: rate, burst: float64(burst), max: max, clock: clock, items: map[string]*bucket{}}
}

func (b *buckets) allow(key string) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	now := b.clock.Now()
	it := b.items[key]
	if it == nil {
		if len(b.items) >= b.max {
			b.evict(now)
			if len(b.items) >= b.max {
				return false
			}
		}
		it = &bucket{tokens: b.burst, at: now}
		b.items[key] = it
	}
	it.tokens = min(b.burst, it.tokens+now.Sub(it.at).Seconds()*b.rate)
	it.at = now
	if it.tokens < 1 {
		return false
	}
	it.tokens--
	return true
}

// evict drops buckets that have refilled completely (idle long enough that
// forgetting them changes nothing).
func (b *buckets) evict(now time.Time) {
	full := time.Duration(b.burst / b.rate * float64(time.Second))
	for k, it := range b.items {
		if now.Sub(it.at) >= full {
			delete(b.items, k)
		}
	}
}

// clientIP returns the address used for per-client limits. X-Forwarded-For
// is honoured only when the direct peer is a configured trusted proxy, and
// then the right-most address that is not itself a trusted proxy is used.
func clientIP(r *http.Request, trusted []*net.IPNet) string {
	host := peerIP(r.RemoteAddr)
	if !isTrusted(host, trusted) {
		return host
	}
	parts := strings.Split(strings.Join(r.Header.Values("X-Forwarded-For"), ","), ",")
	for i := len(parts) - 1; i >= 0; i-- {
		ip := strings.TrimSpace(parts[i])
		if net.ParseIP(ip) == nil {
			break
		}
		if !isTrusted(ip, trusted) {
			return ip
		}
	}
	return host
}

func peerIP(address string) string {
	host, _, err := net.SplitHostPort(address)
	if err != nil {
		return address
	}
	return host
}

func isTrusted(ip string, trusted []*net.IPNet) bool {
	parsed := net.ParseIP(ip)
	if parsed == nil {
		return false
	}
	for _, n := range trusted {
		if n.Contains(parsed) {
			return true
		}
	}
	return false
}
