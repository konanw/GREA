package stack

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"net"
	"net/http"
	"sync"
	"testing"
	"time"

	"github.com/gorilla/websocket"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/host"
	"github.com/konanw/GREA/tools/server-go/framework/internal/streamframe"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

func TestGatewayLongConnectionTransports(t *testing.T) {
	c := localConfig(t, t.TempDir())
	c.Login.Providers = append(c.Login.Providers, config.LoginProvider{Type: "password"})
	c.Gateway.Transports = []string{config.WebSocket, config.TCP}
	c.Gateway.TCPListen = "127.0.0.1:0"
	c.Gateway.PushQueue = 2
	g := sample()
	var gateway v1.GatewayClient
	g.Extend = map[kernel.Role]Extension{kernel.Game: {Register: func(_ context.Context, env *host.Env, _ *rpc.Server, _ *Resources) error {
		gateway = v1.NewGatewayClient(env.Clients(kernel.Game).MustConn(kernel.Gateway))
		return nil
	}}}
	facts, stop := startWithFacts(t, c, g)
	defer stop()

	for _, transport := range c.Gateway.Transports {
		t.Run(transport, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
			defer cancel()
			client := testkit.NewClient(facts["gateway.url"])
			connectTCP := func(ctx context.Context, player string, topics ...string) (*testkit.Socket, error) {
				return client.ConnectTCP(ctx, facts["gateway.tcpAddress"], player, topics...)
			}
			connect, connectPeer := client.Connect, connectTCP
			if transport == config.TCP {
				connect, connectPeer = connectPeer, connect
			}
			var session clientv1.SignInReply
			credential := "example-password"
			if err := client.Call(ctx, "Register", &clientv1.RegisterRequest{Provider: "password", Account: transport, Credential: credential}, &session); err != nil {
				t.Fatal(err)
			}
			if err := client.Call(ctx, "SignIn", &clientv1.SignInRequest{Provider: "password", Account: transport, Credential: credential}, &session); err != nil {
				t.Fatal(err)
			}
			player := kernel.NewID()
			if sock, err := connect(ctx, "", "updates"); testkit.Code(err) != "UNAUTHENTICATED" {
				if sock != nil {
					_ = sock.Close()
				}
				t.Fatalf("unauthenticated Hello: %v", err)
			}
			client.Token = session.AccessToken
			open := func() *testkit.Socket {
				t.Helper()
				sock, err := connect(ctx, player, "updates", "shared")
				if err != nil {
					t.Fatal(err)
				}
				return sock
			}
			payload, _ := anypb.New(wrapperspb.Int64(5))
			add := func(revision uint64) *clientv1.ExecuteRequest {
				return &clientv1.ExecuteRequest{PlayerId: player, Command: &v1.Command{
					OperationId: kernel.NewID(), Kind: "add", ExpectedRevision: proto.Uint64(revision), ConfigVersion: session.ConfigVersion, Payload: payload,
				}}
			}
			// A first command reserves the player before Hello may subscribe as that player.
			var seeded v1.CommandResult
			if err := client.Call(ctx, "Execute", add(0), &seeded); err != nil || seeded.Code != command.Applied {
				t.Fatalf("create player: %v %v", &seeded, err)
			}
			sock := open()
			defer sock.Close()
			exchange := func(sock *testkit.Socket, q *clientv1.ClientFrame) *clientv1.ServerFrame {
				t.Helper()
				if err := sock.Send(q); err != nil {
					t.Fatal(err)
				}
				frame, err := sock.Next(5 * time.Second)
				if err != nil || frame.GetSeq() != q.Seq {
					t.Fatalf("request %d: %v %v", q.Seq, frame, err)
				}
				return frame
			}
			executed := exchange(sock, &clientv1.ClientFrame{Seq: 2, Body: &clientv1.ClientFrame_Execute{Execute: add(seeded.Revision)}})
			if executed.GetResult().GetCode() != command.Applied {
				t.Fatalf("execute: %v", executed)
			}
			ref := &v1.PlayerRef{GameId: c.Game, RealmId: c.Realm, PlayerId: player}
			push := func(to *v1.PlayerRef, topic string, body *anypb.Any) uint32 {
				t.Helper()
				p, err := gateway.Push(ctx, &v1.PushRequest{Player: to, Topic: topic, Payload: body})
				if err != nil {
					t.Fatal(err)
				}
				return p.GetAccepted()
			}
			if push(ref, "other", payload) != 0 ||
				push(&v1.PlayerRef{GameId: c.Game, RealmId: c.Realm, PlayerId: kernel.NewID()}, "updates", payload) != 0 ||
				push(ref, "updates", payload) != 1 {
				t.Fatal("incorrect player or topic routing")
			}
			pushed, err := sock.Next(5 * time.Second)
			if err != nil || pushed.GetSeq() != 0 || pushed.GetPush().GetTopic() != "updates" ||
				!proto.Equal(pushed.GetPush().GetPayload(), payload) {
				t.Fatalf("push: %v %v", pushed, err)
			}
			fast, err := connectPeer(ctx, player, "shared")
			if err != nil {
				t.Fatal(err)
			}
			defer fast.Close()
			if push(ref, "shared", payload) != 2 {
				t.Fatal("shared push did not reach both transports")
			}
			for _, conn := range []*testkit.Socket{sock, fast} {
				frame, err := conn.Next(5 * time.Second)
				if err != nil || frame.GetPush().GetTopic() != "shared" {
					t.Fatalf("shared push: %v %v", frame, err)
				}
			}
			// Saturate the queue of the idle reader while the other transport stays healthy.
			big, _ := anypb.New(wrapperspb.Bytes(bytes.Repeat([]byte{1}, 512<<10)))
			dropped := false
			for range 100 {
				if push(ref, "updates", big) == 0 {
					dropped = true
					break
				}
			}
			if !dropped {
				t.Fatal("slow reader never exhausted its queue")
			}
			assertSocketClosed(t, sock)
			pong := exchange(fast, &clientv1.ClientFrame{Seq: 3, Body: &clientv1.ClientFrame_Ping{Ping: &clientv1.Ping{}}})
			if pong.GetPong() == nil {
				t.Fatalf("healthy connection after saturation: %v", pong)
			}

			reconnected := open()
			defer reconnected.Close()
			read := exchange(reconnected, &clientv1.ClientFrame{Seq: 4, Body: &clientv1.ClientFrame_Read{Read: &clientv1.ReadRequest{PlayerId: player}}})
			var value wrapperspb.Int64Value
			if read.GetRead().GetRevision() != executed.GetResult().GetRevision() ||
				read.GetRead().GetView().UnmarshalTo(&value) != nil || value.Value != 10 {
				t.Fatalf("state after reconnect: %v", read)
			}
			if _, err := gateway.Disconnect(ctx, &v1.DisconnectRequest{Player: ref}); err != nil {
				t.Fatal(err)
			}
			assertSocketClosed(t, fast)
			assertSocketClosed(t, reconnected)
		})
	}
}

func assertSocketClosed(t *testing.T, sock *testkit.Socket) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for {
		_, err := sock.Next(time.Until(deadline))
		if err != nil {
			var timeout net.Error
			if errors.As(err, &timeout) && timeout.Timeout() {
				t.Fatalf("connection did not close: %v", err)
			}
			return
		}
	}
}

func TestGatewaySharesConnectionLimit(t *testing.T) {
	c := localConfig(t, t.TempDir())
	c.Gateway.Transports = []string{config.WebSocket, config.TCP}
	c.Gateway.TCPListen = "127.0.0.1:0"
	c.Gateway.MaxSockets = 1
	facts, stop := startWithFacts(t, c, sample())
	defer stop()
	tcpAddr := facts["gateway.tcpAddress"]
	wsAddr := "ws" + facts["gateway.url"][4:] + "/grea.client.v1.Client/Connect"
	// WebSocket capacity is reserved before an authenticated Hello.
	ws, _, err := websocket.DefaultDialer.Dial(wsAddr, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer ws.Close()
	blocked, err := net.DialTimeout("tcp", tcpAddr, time.Second)
	if err != nil {
		t.Fatal(err)
	}
	assertTCPClosed(t, blocked)
}

func TestGatewayRejectsBadFrames(t *testing.T) {
	c := localConfig(t, t.TempDir())
	c.Gateway.Transports = []string{config.WebSocket, config.TCP}
	c.Gateway.TCPListen = "127.0.0.1:0"
	facts, stop := startWithFacts(t, c, sample())
	defer stop()
	tcpAddr := facts["gateway.tcpAddress"]
	wsAddr := "ws" + facts["gateway.url"][4:] + "/grea.client.v1.Client/Connect"
	ping, _ := proto.Marshal(&clientv1.ClientFrame{Seq: 1, Body: &clientv1.ClientFrame_Ping{Ping: &clientv1.Ping{}}})

	t.Run("tcp", func(t *testing.T) {
		conn, err := net.DialTimeout("tcp", tcpAddr, time.Second)
		if err != nil {
			t.Fatal(err)
		}
		if err := streamframe.Write(conn, ping); err != nil {
			t.Fatal(err)
		}
		assertTCPClosed(t, conn)

		conn, err = net.DialTimeout("tcp", tcpAddr, time.Second)
		if err != nil {
			t.Fatal(err)
		}
		var header [4]byte
		binary.BigEndian.PutUint32(header[:], uint32(c.Gateway.MaxBodyBytes+1))
		if _, err := conn.Write(header[:]); err != nil {
			t.Fatal(err)
		}
		assertTCPClosed(t, conn) // Disconnects without a body.
	})
	t.Run("websocket", func(t *testing.T) {
		dial := func() *websocket.Conn {
			t.Helper()
			ws, response, err := websocket.DefaultDialer.Dial(wsAddr, nil)
			if err != nil {
				if response != nil {
					_ = response.Body.Close()
				}
				t.Fatal(err)
			}
			t.Cleanup(func() { _ = ws.Close() })
			return ws
		}
		ws := dial()
		if err := ws.WriteMessage(websocket.BinaryMessage, ping); err != nil {
			t.Fatal(err)
		}
		assertWebSocketRejected(t, ws, false)
		ws = dial()
		if err := ws.WriteMessage(websocket.BinaryMessage, make([]byte, c.Gateway.MaxBodyBytes+1)); err != nil {
			t.Fatal(err)
		}
		assertWebSocketRejected(t, ws, true)
	})
}

func assertTCPClosed(t *testing.T, conn net.Conn) {
	t.Helper()
	defer conn.Close()
	_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
	var data [1]byte
	n, err := conn.Read(data[:])
	var netErr net.Error
	if n != 0 || err == nil || errors.As(err, &netErr) && netErr.Timeout() {
		t.Fatalf("wanted TCP disconnect, read %d: %v", n, err)
	}
}

func assertWebSocketRejected(t *testing.T, conn *websocket.Conn, oversized bool) {
	t.Helper()
	_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
	_, _, err := conn.ReadMessage()
	var netErr net.Error
	if err == nil || errors.As(err, &netErr) && netErr.Timeout() ||
		oversized && !websocket.IsCloseError(err, websocket.CloseMessageTooBig) {
		t.Fatalf("wanted WebSocket disconnect, got %v", err)
	}
}

func TestGatewayTCPOnlyKeepsHTTP(t *testing.T) {
	c := localConfig(t, t.TempDir())
	c.Gateway.Transports = []string{config.TCP}
	c.Gateway.TCPListen = "127.0.0.1:0"
	facts, stop := startWithFacts(t, c, sample())
	stopOnce := sync.OnceFunc(stop)
	defer stopOnce()
	res, err := http.Get(facts["gateway.url"] + "/grea.client.v1.Client/Connect")
	if err != nil {
		t.Fatal(err)
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusNotFound {
		t.Fatalf("disabled WebSocket: %d", res.StatusCode)
	}
	if err := testkit.NewClient(facts["gateway.url"]).Call(context.Background(), "SignIn",
		&clientv1.SignInRequest{Provider: "companion", Credential: "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", Account: "test"},
		&clientv1.SignInReply{}); err != nil {
		t.Fatal(err)
	}
	// A waiting Hello is also closed on stack shutdown.
	conn, err := net.DialTimeout("tcp", facts["gateway.tcpAddress"], time.Second)
	if err != nil {
		t.Fatal(err)
	}
	stopOnce()
	assertTCPClosed(t, conn)
}
