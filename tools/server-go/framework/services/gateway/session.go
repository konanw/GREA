package gateway

import (
	"context"
	"errors"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/emptypb"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/internal/streamframe"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
)

type emptyReply = emptypb.Empty

var errNonBinary = errors.New("expected a binary frame")

const (
	helloTimeout = 10 * time.Second
	pingEvery    = 30 * time.Second
	readTimeout  = 75 * time.Second
	writeTimeout = 10 * time.Second
)

type frameConn interface {
	read() ([]byte, error)
	write([]byte) error
	SetReadDeadline(time.Time) error
	SetWriteDeadline(time.Time) error
	Close() error
}

type socket struct {
	ctx    context.Context
	cancel context.CancelFunc
	player string
	topics map[string]bool
	out    chan []byte
}

// enqueue closes a slow connection without holding up a request or other players.
func (s *socket) enqueue(raw []byte) bool {
	if s.ctx.Err() != nil {
		return false
	}
	select {
	case s.out <- raw:
		return true
	default:
		s.cancel()
		return false
	}
}

func (s *Service) serveSession(sock *socket, conn frameConn, transport, peer string) {
	closeConn := context.AfterFunc(sock.ctx, func() { _ = conn.Close() })
	defer closeConn()
	defer conn.Close()

	read := func() (*clientv1.ClientFrame, error) {
		raw, err := conn.read()
		if err != nil {
			if errors.Is(err, streamframe.ErrTooLarge) {
				s.o.Log.Warn("gateway frame too large", "transport", transport, "peer", peer, "maxBytes", s.cfg.MaxBodyBytes)
			}
			return nil, err
		}
		f := &clientv1.ClientFrame{}
		return f, proto.Unmarshal(raw, f)
	}
	write := func(raw []byte) error {
		if err := conn.SetWriteDeadline(time.Now().Add(writeTimeout)); err != nil {
			return err
		}
		return conn.write(raw)
	}

	_ = conn.SetReadDeadline(time.Now().Add(helloTimeout))
	first, err := read()
	hello := first.GetHello()
	if err != nil || hello == nil || first.Seq == 0 {
		return
	}
	authCtx, cancel := context.WithTimeout(sock.ctx, s.o.Config.Limits.RPCTimeout.D())
	caller, err := s.Authorize(authCtx, hello.AccessToken, hello.PlayerId, false)
	cancel()
	if err != nil {
		raw, marshalErr := proto.Marshal(&clientv1.ServerFrame{Seq: first.Seq, Body: &clientv1.ServerFrame_Error{Error: ErrorOf(err, "")}})
		if marshalErr == nil {
			_ = write(raw)
		}
		return
	}
	if !s.hub.activate(sock, hello.PlayerId, hello.Topics) {
		return
	}
	welcome, err := proto.Marshal(&clientv1.ServerFrame{Seq: first.Seq, Body: &clientv1.ServerFrame_Welcome{Welcome: &clientv1.Welcome{PlayerId: hello.PlayerId, ServerTime: now(s.o.Clock)}}})
	if err != nil || write(welcome) != nil {
		return
	}

	var adapter WebSocketSession
	if transport == config.WebSocket && s.wsAdapter != nil {
		adapter = s.wsAdapter.OpenWebSocket(s, caller, peer)
	}

	// WebSocket has protocol-level ping/pong. TCP clients keep the session
	// alive with protobuf Ping frames, which work over either transport.
	var ticks <-chan time.Time
	var ping func() error
	if heartbeat, ok := conn.(interface{ heartbeat() func() error }); ok {
		ping = heartbeat.heartbeat()
		ticker := time.NewTicker(pingEvery)
		defer ticker.Stop()
		ticks = ticker.C
	}
	writerDone := make(chan struct{})
	go func() {
		defer close(writerDone)
		defer sock.cancel()
		for sock.ctx.Err() == nil {
			select {
			case <-sock.ctx.Done():
				return
			case raw := <-sock.out:
				if write(raw) != nil {
					return
				}
			case <-ticks:
				if ping() != nil {
					return
				}
			}
		}
	}()
	defer func() {
		sock.cancel()
		<-writerDone
	}()

	for sock.ctx.Err() == nil {
		_ = conn.SetReadDeadline(time.Now().Add(readTimeout))
		frame, err := read()
		if err != nil {
			return
		}
		if frame.Seq == 0 {
			return
		}
		out, pushes := s.handleFrame(sock.ctx, caller, frame, adapter)
		if !sock.send(out) {
			return
		}
		for _, push := range pushes {
			if !sock.send(&clientv1.ServerFrame{Body: &clientv1.ServerFrame_Push{Push: push}}) {
				return
			}
		}
	}
}

func (s *socket) send(frame *clientv1.ServerFrame) bool {
	raw, err := proto.Marshal(frame)
	return err == nil && s.enqueue(raw)
}

func (s *Service) handleFrame(ctx context.Context, caller Caller, frame *clientv1.ClientFrame, adapter WebSocketSession) (*clientv1.ServerFrame, []*clientv1.Push) {
	out := &clientv1.ServerFrame{Seq: frame.Seq}
	if !s.sessions.allow(tokenKey(caller.Token)) {
		out.Body = &clientv1.ServerFrame_Error{Error: ErrorOf(kernel.Exhausted("request rate exceeded"), "")}
		return out, nil
	}
	requestID := kernel.NewID()
	callCtx, cancel := context.WithTimeout(rpc.WithRequestID(ctx, requestID), 2*s.o.Config.Limits.RPCTimeout.D())
	defer cancel()
	switch body := frame.Body.(type) {
	case *clientv1.ClientFrame_Ping:
		out.Body = &clientv1.ServerFrame_Pong{Pong: &clientv1.Pong{}}
		if adapter != nil {
			return out, adapter.Poll(callCtx)
		}
	case *clientv1.ClientFrame_Execute:
		execute := func(ctx context.Context, request *clientv1.ExecuteRequest) (*v1.CommandResult, error) {
			return s.Execute(ctx, caller.Token, request)
		}
		var res *v1.CommandResult
		var err error
		if adapter != nil {
			res, err = adapter.Execute(callCtx, body.Execute, execute)
		} else {
			res, err = execute(callCtx, body.Execute)
		}
		out.Body = &clientv1.ServerFrame_Result{Result: res}
		if err != nil {
			out.Body = &clientv1.ServerFrame_Error{Error: ErrorOf(err, requestID)}
		}
	case *clientv1.ClientFrame_Read:
		res, err := s.Read(callCtx, caller.Token, body.Read)
		out.Body = &clientv1.ServerFrame_Read{Read: res}
		if err != nil {
			out.Body = &clientv1.ServerFrame_Error{Error: ErrorOf(err, requestID)}
		} else if adapter != nil {
			adapter.ObserveRead(body.Read, res)
		}
	case *clientv1.ClientFrame_ChatSend:
		res, err := s.ChatSend(callCtx, caller.Token, body.ChatSend)
		out.Body = &clientv1.ServerFrame_Chat{Chat: res}
		if err != nil {
			out.Body = &clientv1.ServerFrame_Error{Error: ErrorOf(err, requestID)}
		}
	default:
		out.Body = &clientv1.ServerFrame_Error{Error: ErrorOf(kernel.Invalid("unsupported frame"), requestID)}
	}
	return out, nil
}
