package gateway

import (
	"errors"
	"net/http"
	"sync"
	"time"

	"github.com/gorilla/websocket"

	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/internal/streamframe"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

type webSocket struct {
	*websocket.Conn
	once sync.Once
}

func (c *webSocket) read() ([]byte, error) {
	kind, raw, err := c.ReadMessage()
	if errors.Is(err, websocket.ErrReadLimit) {
		return nil, streamframe.ErrTooLarge
	}
	if err == nil && kind != websocket.BinaryMessage {
		return nil, errNonBinary
	}
	return raw, err
}

func (c *webSocket) write(raw []byte) error { return c.WriteMessage(websocket.BinaryMessage, raw) }

func (c *webSocket) heartbeat() func() error {
	c.SetPongHandler(func(string) error { return c.SetReadDeadline(time.Now().Add(readTimeout)) })
	return func() error {
		return c.WriteControl(websocket.PingMessage, nil, time.Now().Add(writeTimeout))
	}
}

func (c *webSocket) Close() error {
	c.once.Do(func() {
		_ = c.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(websocket.CloseGoingAway, "closed"), time.Now().Add(time.Second))
		_ = c.Conn.Close()
	})
	return nil
}

func (s *Service) serveSocket(w http.ResponseWriter, r *http.Request) {
	if !s.cfg.AllowsTransport(config.WebSocket) {
		http.NotFound(w, r)
		return
	}
	upgrader := websocket.Upgrader{
		HandshakeTimeout: 5 * time.Second,
		// Native clients send no Origin. Browser origins require an explicit allowlist.
		CheckOrigin: func(r *http.Request) bool {
			origin := r.Header.Get("Origin")
			return origin == "" || s.originAllowed(origin)
		},
	}
	sock := s.hub.reserve(r.Context())
	if sock == nil {
		writeError(w, kernel.Exhausted("too many open connections"), "")
		return
	}
	defer s.hub.remove(sock)
	conn, err := upgrader.Upgrade(w, r, nil)
	if err != nil {
		return
	}
	conn.SetReadLimit(s.cfg.MaxBodyBytes)
	s.serveSession(sock, &webSocket{Conn: conn}, config.WebSocket, clientIP(r, s.trusted))
}
