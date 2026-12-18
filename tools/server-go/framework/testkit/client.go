package testkit

import (
	"bytes"
	"context"
	"crypto/tls"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"strings"
	"time"

	"github.com/gorilla/websocket"
	"google.golang.org/protobuf/encoding/protojson"
	"google.golang.org/protobuf/proto"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	"github.com/konanw/GREA/tools/server-go/framework/internal/streamframe"
)

// Client speaks the client contract the way a game client does: ProtoJSON
// over HTTP and binary protobuf frames over WebSocket or TCP.
type Client struct {
	Base  string
	Token string
	HTTP  *http.Client
}

func NewClient(base string) *Client {
	return &Client{Base: strings.TrimSuffix(base, "/"), HTTP: &http.Client{Timeout: 15 * time.Second,
		Transport: &http.Transport{TLSClientConfig: &tls.Config{MinVersion: tls.VersionTLS12}}}}
}

// CallError is a non-2xx reply.
type CallError struct {
	HTTPStatus int
	Err        *clientv1.Error
}

func (e *CallError) Error() string {
	return fmt.Sprintf("%d %s: %s", e.HTTPStatus, e.Err.GetCode(), e.Err.GetMessage())
}

// Code returns the client error code of err ("" when err is not a CallError).
func Code(err error) string {
	var ce *CallError
	if errors.As(err, &ce) {
		return ce.Err.GetCode()
	}
	return ""
}

func (c *Client) Call(ctx context.Context, method string, in, out proto.Message) error {
	body, err := protojson.Marshal(in)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.Base+"/grea.client.v1.Client/"+method, bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	if c.Token != "" {
		req.Header.Set("Authorization", "Bearer "+c.Token)
	}
	res, err := c.HTTP.Do(req)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(res.Body, 4<<20))
	if err != nil {
		return err
	}
	if res.StatusCode/100 != 2 {
		e := &clientv1.Error{}
		_ = protojson.Unmarshal(raw, e)
		return &CallError{HTTPStatus: res.StatusCode, Err: e}
	}
	return protojson.Unmarshal(raw, out)
}

// Socket is a long connection to the gateway.
type Socket struct {
	ws  *websocket.Conn
	tcp net.Conn
}

// Connect opens a WebSocket and completes the Hello exchange.
func (c *Client) Connect(ctx context.Context, player string, topics ...string) (*Socket, error) {
	u := "ws" + strings.TrimPrefix(c.Base, "http") + "/grea.client.v1.Client/Connect"
	dialer := websocket.Dialer{HandshakeTimeout: 5 * time.Second, TLSClientConfig: &tls.Config{MinVersion: tls.VersionTLS12}}
	conn, _, err := dialer.DialContext(ctx, u, nil)
	if err != nil {
		return nil, err
	}
	return c.hello(ctx, &Socket{ws: conn}, player, topics)
}

// ConnectTCP opens a plaintext TCP connection and completes the same Hello exchange.
func (c *Client) ConnectTCP(ctx context.Context, address, player string, topics ...string) (*Socket, error) {
	var dialer net.Dialer
	conn, err := dialer.DialContext(ctx, "tcp", address)
	if err != nil {
		return nil, err
	}
	return c.hello(ctx, &Socket{tcp: conn}, player, topics)
}

func (c *Client) hello(ctx context.Context, s *Socket, player string, topics []string) (*Socket, error) {
	stop := context.AfterFunc(ctx, func() { _ = s.Close() })
	defer stop()
	f := &clientv1.ClientFrame{Seq: 1, Body: &clientv1.ClientFrame_Hello{Hello: &clientv1.Hello{AccessToken: c.Token, PlayerId: player, Topics: topics}}}
	if err := s.Send(f); err != nil {
		_ = s.Close()
		return nil, err
	}
	reply, err := s.Next(5 * time.Second)
	if err == nil && (reply.GetWelcome() == nil || reply.GetSeq() != f.GetSeq()) {
		if e := reply.GetError(); e != nil {
			err = &CallError{Err: e}
		} else {
			err = fmt.Errorf("expected welcome, got %v", reply)
		}
	}
	if err != nil {
		_ = s.Close()
		return nil, err
	}
	return s, nil
}

func (s *Socket) Send(f *clientv1.ClientFrame) error {
	raw, err := proto.Marshal(f)
	if err != nil {
		return err
	}
	if s.tcp != nil {
		_ = s.tcp.SetWriteDeadline(time.Now().Add(5 * time.Second))
		return streamframe.Write(s.tcp, raw)
	}
	_ = s.ws.SetWriteDeadline(time.Now().Add(5 * time.Second))
	return s.ws.WriteMessage(websocket.BinaryMessage, raw)
}

// Next waits for the next server frame.
func (s *Socket) Next(timeout time.Duration) (*clientv1.ServerFrame, error) {
	var raw []byte
	var err error
	deadline := time.Now().Add(timeout)
	if s.tcp != nil {
		_ = s.tcp.SetReadDeadline(deadline)
		raw, err = streamframe.Read(s.tcp, 4<<20)
	} else {
		_ = s.ws.SetReadDeadline(deadline)
		var kind int
		kind, raw, err = s.ws.ReadMessage()
		if err == nil && kind != websocket.BinaryMessage {
			return nil, errors.New("non-binary frame")
		}
	}
	if err != nil {
		return nil, err
	}
	f := &clientv1.ServerFrame{}
	return f, proto.Unmarshal(raw, f)
}

func (s *Socket) Close() error {
	if s.tcp != nil {
		return s.tcp.Close()
	}
	return s.ws.Close()
}
