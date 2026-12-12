package gateway

import (
	"context"
	"sync"
)

// hub shares the connection budget and player subscriptions across TCP and WebSocket.
type hub struct {
	mu       sync.Mutex
	max      int
	queue    int
	sockets  map[*socket]struct{}
	players  map[string]map[*socket]struct{}
	stopping bool
	drained  chan struct{}
}

func newHub(max, queue int) *hub {
	return &hub{max: max, queue: queue, sockets: map[*socket]struct{}{}, players: map[string]map[*socket]struct{}{}, drained: make(chan struct{})}
}

func (h *hub) count() int {
	h.mu.Lock()
	defer h.mu.Unlock()
	return len(h.sockets)
}

func (h *hub) reserve(ctx context.Context) *socket {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.stopping || len(h.sockets) >= h.max || ctx.Err() != nil {
		return nil
	}
	ctx, cancel := context.WithCancel(ctx)
	s := &socket{ctx: ctx, cancel: cancel, out: make(chan []byte, h.queue)}
	h.sockets[s] = struct{}{}
	return s
}

func (h *hub) activate(s *socket, player string, topics []string) bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	if s.ctx.Err() != nil {
		return false
	}
	s.player = player
	s.topics = make(map[string]bool, len(topics))
	for _, topic := range topics {
		s.topics[topic] = true
	}
	if h.players[player] == nil {
		h.players[player] = map[*socket]struct{}{}
	}
	h.players[player][s] = struct{}{}
	return true
}

func (h *hub) remove(s *socket) {
	s.cancel()
	h.mu.Lock()
	defer h.mu.Unlock()
	delete(h.sockets, s)
	if set := h.players[s.player]; set != nil {
		delete(set, s)
		if len(set) == 0 {
			delete(h.players, s.player)
		}
	}
	if h.stopping && len(h.sockets) == 0 {
		close(h.drained)
	}
}

func (h *hub) push(player, topic string, frame []byte) int {
	h.mu.Lock()
	defer h.mu.Unlock()
	deliver := func(targets map[*socket]struct{}) int {
		n := 0
		for s := range targets {
			if (len(s.topics) == 0 || s.topics[topic]) && s.enqueue(frame) {
				n++
			}
		}
		return n
	}
	if player != "" {
		return deliver(h.players[player])
	}
	n := 0
	for _, targets := range h.players {
		n += deliver(targets)
	}
	return n
}

func (h *hub) disconnect(player string) {
	if player == "" {
		return
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	for s := range h.players[player] {
		s.cancel()
	}
}

func (h *hub) shutdown(ctx context.Context) error {
	h.mu.Lock()
	if !h.stopping {
		h.stopping = true
		for s := range h.sockets {
			s.cancel()
		}
		if len(h.sockets) == 0 {
			close(h.drained)
		}
	}
	h.mu.Unlock()
	select {
	case <-h.drained:
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}
