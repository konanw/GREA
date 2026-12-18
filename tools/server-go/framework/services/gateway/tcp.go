package gateway

import (
	"context"
	"net"

	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/internal/streamframe"
)

type tcpSocket struct {
	net.Conn
	max int64
}

func (c tcpSocket) read() ([]byte, error)  { return streamframe.Read(c.Conn, c.max) }
func (c tcpSocket) write(raw []byte) error { return streamframe.Write(c.Conn, raw) }

// ServeTCP accepts client sessions on the configured TCP listener.
// The caller owns the listener and closes it to stop accepting.
func (s *Service) ServeTCP(ctx context.Context, listener net.Listener) error {
	requireProxy := !config.Loopback(s.cfg.TCPListen)
	for {
		conn, err := listener.Accept()
		if err != nil {
			return err
		}
		peer := peerIP(conn.RemoteAddr().String())
		if (requireProxy && !isTrusted(peer, s.trusted)) || !s.clients.allow(peer) {
			_ = conn.Close()
			continue
		}
		sock := s.hub.reserve(ctx)
		if sock == nil {
			_ = conn.Close()
			continue
		}
		go func() {
			defer s.hub.remove(sock)
			s.serveSession(sock, tcpSocket{Conn: conn, max: s.cfg.MaxBodyBytes}, config.TCP, peer)
		}()
	}
}
