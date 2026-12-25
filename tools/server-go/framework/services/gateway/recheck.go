package gateway

import (
	"sync"
	"time"
)

// recheck names players whose cached sessions are not believed for a while:
// they were disconnected, perhaps because their account is banned.
type recheck struct {
	mu    sync.Mutex
	until map[string]time.Time
}

func (r *recheck) want(player string, now time.Time, d time.Duration) {
	r.mu.Lock()
	defer r.mu.Unlock()
	for p, t := range r.until {
		if !now.Before(t) {
			delete(r.until, p)
		}
	}
	r.until[player] = now.Add(d)
}

func (r *recheck) wanted(player string, now time.Time) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	return now.Before(r.until[player])
}
