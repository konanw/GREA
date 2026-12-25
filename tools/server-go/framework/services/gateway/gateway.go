// Package gateway is the only role clients reach. It speaks the client
// contract (api/grea/client/v1) over HTTP with ProtoJSON bodies and over
// WebSocket or TCP with binary protobuf frames, authenticates every call through
// login, routes players through world, and relays server pushes.
package gateway

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"log/slog"
	"net"
	"net/http"
	"strings"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/encoding/protojson"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/timestamppb"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/cache"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/rpc"
)

// Adapter mounts an additional client protocol (for example a legacy client
// during migration) on the gateway's HTTP mux, using the same API.
type Adapter interface {
	Mount(mux *http.ServeMux, api *Service)
}

type Options struct {
	Config        *config.Config
	Clock         kernel.Clock
	Log           *slog.Logger
	Cache         cache.Cache
	ConfigVersion string
	Login         v1.LoginClient
	World         v1.WorldClient
	Game          v1.GameClient
	Billing       v1.BillingClient
	Chat          v1.ChatClient
	Adapters      []Adapter
}

type Service struct {
	v1.UnimplementedGatewayServer
	o         Options
	cfg       config.Gateway
	inFlight  chan struct{}
	clients   *buckets
	sessions  *buckets
	trusted   []*net.IPNet
	hub       *hub
	recheck   *recheck
	mux       *http.ServeMux
	wsAdapter WebSocketAdapter
}

func New(o Options) (*Service, error) {
	g := o.Config.Gateway
	if o.Log == nil {
		o.Log = slog.Default()
	}
	s := &Service{o: o, cfg: g, inFlight: make(chan struct{}, g.MaxInFlight),
		clients:  newBuckets(g.ClientRate, g.ClientBurst, 200000, o.Clock),
		sessions: newBuckets(g.SessionRate, g.SessionBurst, 200000, o.Clock),
		hub:      newHub(g.MaxSockets, g.PushQueue),
		recheck:  &recheck{until: map[string]time.Time{}}}
	for _, cidr := range g.TrustedProxies {
		_, n, err := net.ParseCIDR(cidr)
		if err != nil {
			return nil, err
		}
		s.trusted = append(s.trusted, n)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/grea.client.v1.Client/Connect", s.serveSocket)
	mux.HandleFunc("/grea.client.v1.Client/", s.serveCall)
	mux.HandleFunc("/billing/callback/", s.serveBillingCallback)
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusNoContent) })
	for _, a := range o.Adapters {
		if bridge, ok := a.(WebSocketAdapter); ok {
			if s.wsAdapter != nil {
				return nil, kernel.Invalid("multiple WebSocket adapters")
			}
			s.wsAdapter = bridge
		}
		a.Mount(mux, s)
	}
	s.mux = mux
	return s, nil
}

// Handler is the client-facing HTTP handler.
func (s *Service) Handler() http.Handler { return http.HandlerFunc(s.serveHTTP) }

func (s *Service) serveHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	if origin := r.Header.Get("Origin"); origin != "" && s.originAllowed(origin) {
		w.Header().Set("Access-Control-Allow-Origin", origin)
		w.Header().Set("Vary", "Origin")
		if r.Method == http.MethodOptions {
			w.Header().Set("Access-Control-Allow-Methods", "POST")
			w.Header().Set("Access-Control-Allow-Headers", "Authorization, Content-Type")
			w.WriteHeader(http.StatusNoContent)
			return
		}
	}
	if !s.clients.allow(clientIP(r, s.trusted)) {
		writeError(w, kernel.Exhausted("request rate exceeded"), "")
		return
	}
	s.mux.ServeHTTP(w, r)
}

func (s *Service) originAllowed(origin string) bool {
	for _, o := range s.cfg.AllowedOrigins {
		if o == origin {
			return true
		}
	}
	return false
}

// ---------- shared API (HTTP, long connections, adapters) ----------

// Caller is an authenticated client call.
type Caller struct {
	Token   string
	Account string
	Player  *v1.PlayerRef
}

func tokenKey(token string) string {
	h := sha256.Sum256([]byte(token))
	return hex.EncodeToString(h[:])
}

func (s *Service) player(id string) (*v1.PlayerRef, error) {
	if !kernel.ValidID(id) {
		return nil, kernel.Invalid("player id must be 32 lowercase hex characters")
	}
	return &v1.PlayerRef{GameId: s.o.Config.Game, RealmId: s.o.Config.Realm, PlayerId: id}, nil
}

// Authorize validates token for player (reserving the player for the account
// when create is true and nobody owns it yet). Results are cached for at most
// SessionCacheTTL, which is also the longest a revoked session stays usable;
// after Disconnect the player's sessions are asked about again at once.
func (s *Service) Authorize(ctx context.Context, token, playerID string, create bool) (Caller, error) {
	if len(token) != 64 {
		return Caller{}, kernel.Unauthenticated("session required")
	}
	if !s.sessions.allow(tokenKey(token)) {
		return Caller{}, kernel.Exhausted("session request rate exceeded")
	}
	var player *v1.PlayerRef
	if playerID != "" {
		var err error
		if player, err = s.player(playerID); err != nil {
			return Caller{}, err
		}
	}
	key := "session:" + tokenKey(token) + ":" + playerID
	if raw, ok, _ := s.o.Cache.Get(ctx, key); ok && !s.recheck.wanted(playerID, s.o.Clock.Now()) {
		return Caller{Token: token, Account: string(raw), Player: player}, nil
	}
	reply, err := s.o.Login.ValidateSession(ctx, &v1.ValidateSessionRequest{RequestId: rpc.RequestID(ctx), AccessToken: token, Player: player, CreateRole: create && player != nil})
	if err != nil {
		return Caller{}, err
	}
	ttl := min(s.cfg.SessionCacheTTL.D(), time.Until(reply.ExpiresAt.AsTime()))
	if ttl > 0 {
		_ = s.o.Cache.Set(ctx, key, []byte(reply.AccountId), ttl)
	}
	return Caller{Token: token, Account: reply.AccountId, Player: player}, nil
}

func (s *Service) route(ctx context.Context, p *v1.PlayerRef, fresh bool) (*v1.Route, error) {
	key := "route:" + p.PlayerId
	if !fresh {
		if raw, ok, _ := s.o.Cache.Get(ctx, key); ok {
			r := &v1.Route{}
			if proto.Unmarshal(raw, r) == nil && r.ExpiresAt.AsTime().After(s.o.Clock.Now()) {
				return r, nil
			}
		}
	}
	r, err := s.o.World.ResolveRole(ctx, &v1.ResolveRequest{RequestId: rpc.RequestID(ctx), Player: p})
	if err != nil {
		return nil, err
	}
	if raw, err := proto.Marshal(r); err == nil {
		if ttl := min(s.cfg.RouteCacheTTL.D(), time.Until(r.ExpiresAt.AsTime())); ttl > 0 {
			_ = s.o.Cache.Set(ctx, key, raw, ttl)
		}
	}
	return r, nil
}

func (s *Service) call(c Caller) *v1.CallContext {
	return &v1.CallContext{Player: c.Player, AccountId: c.Account}
}

func (s *Service) SignIn(ctx context.Context, q *clientv1.SignInRequest) (*clientv1.SignInReply, error) {
	if !kernel.ValidKey(q.Provider, 64) || q.Credential == "" || len(q.Credential) > 8192 || len(q.Account) > 256 {
		return nil, kernel.Invalid("provider and credential required")
	}
	sess, err := s.o.Login.Authenticate(ctx, &v1.AuthenticateRequest{RequestId: rpc.RequestID(ctx), GameId: s.o.Config.Game, RealmId: s.o.Config.Realm,
		Provider: q.Provider, Credential: []byte(q.Credential), Account: q.Account})
	if err != nil {
		return nil, err
	}
	return s.signInReply(sess), nil
}

// Register creates an account with a provider that keeps its own accounts and signs it in.
func (s *Service) Register(ctx context.Context, q *clientv1.RegisterRequest) (*clientv1.SignInReply, error) {
	if !kernel.ValidKey(q.Provider, 64) || q.Account == "" || q.Credential == "" || len(q.Credential) > 8192 || len(q.Account) > 256 {
		return nil, kernel.Invalid("provider, account and credential required")
	}
	sess, err := s.o.Login.Register(ctx, &v1.RegisterRequest{RequestId: rpc.RequestID(ctx), GameId: s.o.Config.Game, RealmId: s.o.Config.Realm,
		Provider: q.Provider, Account: q.Account, Credential: []byte(q.Credential)})
	if err != nil {
		return nil, err
	}
	return s.signInReply(sess), nil
}

func (s *Service) signInReply(sess *v1.Session) *clientv1.SignInReply {
	return &clientv1.SignInReply{AccountId: sess.AccountId, SessionId: sess.SessionId, AccessToken: sess.AccessToken, RefreshToken: sess.RefreshToken,
		ExpiresAt: sess.ExpiresAt, PlayerId: sess.PlayerId, RealmId: s.o.Config.Realm, ConfigVersion: s.o.ConfigVersion}
}

func (s *Service) Refresh(ctx context.Context, q *clientv1.RefreshRequest) (*clientv1.SignInReply, error) {
	sess, err := s.o.Login.Refresh(ctx, &v1.RefreshRequest{RequestId: rpc.RequestID(ctx), RefreshToken: q.RefreshToken})
	if err != nil {
		return nil, err
	}
	return s.signInReply(sess), nil
}

func (s *Service) SignOut(ctx context.Context, token string) error {
	_, err := s.o.Login.Revoke(ctx, &v1.RevokeRequest{RequestId: rpc.RequestID(ctx), AccessToken: token})
	return err
}

func (s *Service) Execute(ctx context.Context, token string, q *clientv1.ExecuteRequest) (*v1.CommandResult, error) {
	c, err := s.Authorize(ctx, token, q.PlayerId, true)
	if err != nil {
		return nil, err
	}
	if q.Command == nil {
		return nil, kernel.Invalid("command required")
	}
	for attempt := 0; ; attempt++ {
		r, err := s.route(ctx, c.Player, attempt > 0)
		if err != nil {
			return nil, err
		}
		res, err := s.o.Game.Execute(ctx, &v1.ExecuteRequest{Context: s.call(c), Command: q.Command, RouteEpoch: r.Epoch})
		if status.Code(err) == codes.FailedPrecondition && attempt == 0 {
			_ = s.o.Cache.Delete(ctx, "route:"+c.Player.PlayerId)
			continue
		}
		return res, err
	}
}

func (s *Service) Read(ctx context.Context, token string, q *clientv1.ReadRequest) (*v1.ReadReply, error) {
	c, err := s.Authorize(ctx, token, q.PlayerId, false)
	if err != nil {
		return nil, err
	}
	return s.o.Game.Read(ctx, &v1.ReadRequest{Context: s.call(c), Kind: q.Kind, Payload: q.Payload})
}

func (s *Service) CreateOrder(ctx context.Context, token string, q *clientv1.CreateOrderRequest) (*v1.Order, error) {
	c, err := s.Authorize(ctx, token, q.PlayerId, false)
	if err != nil {
		return nil, err
	}
	return s.o.Billing.CreateOrder(ctx, &v1.CreateOrderRequest{Context: s.call(c), IntentId: q.IntentId, Sku: q.Sku})
}

func (s *Service) QueryOrder(ctx context.Context, token string, q *clientv1.QueryOrderRequest) (*v1.Order, error) {
	c, err := s.Authorize(ctx, token, q.PlayerId, false)
	if err != nil {
		return nil, err
	}
	return s.o.Billing.QueryOrder(ctx, &v1.QueryOrderRequest{Context: s.call(c), OrderId: q.OrderId})
}

func (s *Service) ListOrders(ctx context.Context, token string, q *clientv1.ListOrdersRequest) (*v1.ListOrdersReply, error) {
	c, err := s.Authorize(ctx, token, q.PlayerId, false)
	if err != nil {
		return nil, err
	}
	return s.o.Billing.ListOrders(ctx, &v1.ListOrdersRequest{Context: s.call(c), Limit: q.Limit})
}

func (s *Service) ChatSend(ctx context.Context, token string, q *clientv1.ChatSendRequest) (*v1.ChatMessage, error) {
	c, err := s.Authorize(ctx, token, q.PlayerId, false)
	if err != nil {
		return nil, err
	}
	return s.o.Chat.Send(ctx, &v1.ChatSendRequest{Context: s.call(c), ChannelId: q.ChannelId, MessageId: q.MessageId, Text: q.Text})
}

func (s *Service) ChatHistory(ctx context.Context, token string, q *clientv1.ChatHistoryRequest) (*v1.ChatHistoryReply, error) {
	c, err := s.Authorize(ctx, token, q.PlayerId, false)
	if err != nil {
		return nil, err
	}
	return s.o.Chat.History(ctx, &v1.ChatHistoryRequest{Context: s.call(c), ChannelId: q.ChannelId, AfterSequence: q.AfterSequence, Limit: q.Limit})
}

// ---------- HTTP transport ----------

var jsonIn = protojson.UnmarshalOptions{}
var jsonOut = protojson.MarshalOptions{}

func bearer(r *http.Request) string {
	h := r.Header.Values("Authorization")
	if len(h) != 1 || !strings.HasPrefix(h[0], "Bearer ") {
		return ""
	}
	return strings.TrimPrefix(h[0], "Bearer ")
}

func (s *Service) serveCall(w http.ResponseWriter, r *http.Request) {
	method := strings.TrimPrefix(r.URL.Path, "/grea.client.v1.Client/")
	if r.Method != http.MethodPost {
		w.Header().Set("Allow", http.MethodPost)
		writeError(w, status.Error(codes.InvalidArgument, "POST required"), "")
		return
	}
	select {
	case s.inFlight <- struct{}{}:
		defer func() { <-s.inFlight }()
	default:
		writeError(w, kernel.Exhausted("gateway busy"), "")
		return
	}
	if ct := r.Header.Get("Content-Type"); ct != "" && !strings.HasPrefix(ct, "application/json") {
		writeError(w, kernel.Invalid("Content-Type must be application/json"), "")
		return
	}
	requestID := kernel.NewID()
	w.Header().Set("X-Request-Id", requestID)
	ctx, cancel := context.WithTimeout(rpc.WithRequestID(r.Context(), requestID), 2*s.o.Config.Limits.RPCTimeout.D())
	defer cancel()
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, s.cfg.MaxBodyBytes))
	if err != nil {
		writeError(w, kernel.Invalid("request body too large"), requestID)
		return
	}
	decode := func(m proto.Message) error {
		if len(body) == 0 {
			body = []byte("{}")
		}
		if err := jsonIn.Unmarshal(body, m); err != nil {
			return kernel.Invalid("request is not valid ProtoJSON for " + string(proto.MessageName(m)))
		}
		return nil
	}
	token := bearer(r)
	var reply proto.Message
	switch method {
	case "SignIn":
		q := &clientv1.SignInRequest{}
		if err = decode(q); err == nil {
			reply, err = s.SignIn(ctx, q)
		}
	case "Register":
		q := &clientv1.RegisterRequest{}
		if err = decode(q); err == nil {
			reply, err = s.Register(ctx, q)
		}
	case "Refresh":
		q := &clientv1.RefreshRequest{}
		if err = decode(q); err == nil {
			reply, err = s.Refresh(ctx, q)
		}
	case "SignOut":
		if err = decode(&clientv1.SignOutRequest{}); err == nil {
			if err = s.SignOut(ctx, token); err == nil {
				reply = &clientv1.SignOutReply{}
			}
		}
	case "Execute":
		q := &clientv1.ExecuteRequest{}
		if err = decode(q); err == nil {
			reply, err = s.Execute(ctx, token, q)
		}
	case "Read":
		q := &clientv1.ReadRequest{}
		if err = decode(q); err == nil {
			reply, err = s.Read(ctx, token, q)
		}
	case "CreateOrder":
		q := &clientv1.CreateOrderRequest{}
		if err = decode(q); err == nil {
			reply, err = s.CreateOrder(ctx, token, q)
		}
	case "QueryOrder":
		q := &clientv1.QueryOrderRequest{}
		if err = decode(q); err == nil {
			reply, err = s.QueryOrder(ctx, token, q)
		}
	case "ListOrders":
		q := &clientv1.ListOrdersRequest{}
		if err = decode(q); err == nil {
			reply, err = s.ListOrders(ctx, token, q)
		}
	case "ChatSend":
		q := &clientv1.ChatSendRequest{}
		if err = decode(q); err == nil {
			reply, err = s.ChatSend(ctx, token, q)
		}
	case "ChatHistory":
		q := &clientv1.ChatHistoryRequest{}
		if err = decode(q); err == nil {
			reply, err = s.ChatHistory(ctx, token, q)
		}
	default:
		writeError(w, kernel.NotFound("unknown method"), requestID)
		return
	}
	if err != nil {
		writeError(w, err, requestID)
		return
	}
	out, err := jsonOut.Marshal(reply)
	if err != nil {
		writeError(w, kernel.Internal("reply cannot be encoded"), requestID)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_, _ = w.Write(out)
}

func (s *Service) serveBillingCallback(w http.ResponseWriter, r *http.Request) {
	provider := strings.TrimPrefix(r.URL.Path, "/billing/callback/")
	if r.Method != http.MethodPost || !kernel.ValidKey(provider, 64) {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 64<<10))
	if err != nil || len(r.Header) > 64 {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	var headers []*v1.Header
	for name, values := range r.Header {
		headers = append(headers, &v1.Header{Name: name, Values: values})
	}
	ctx, cancel := context.WithTimeout(rpc.WithRequestID(r.Context(), kernel.NewID()), 2*s.o.Config.Limits.RPCTimeout.D())
	defer cancel()
	reply, err := s.o.Billing.HandleProviderCallback(ctx, &v1.ProviderCallbackRequest{Provider: provider, Method: r.Method, Target: r.URL.RequestURI(), Headers: headers, Body: body})
	if err != nil {
		w.WriteHeader(httpStatus(status.Code(err)))
		return
	}
	if reply.ContentType != "" && !strings.ContainsAny(reply.ContentType, "\r\n") {
		w.Header().Set("Content-Type", reply.ContentType)
	}
	w.WriteHeader(int(reply.HttpStatus))
	_, _ = w.Write(reply.Body)
}

// ErrorOf converts an error into the client Error message.
func ErrorOf(err error, requestID string) *clientv1.Error {
	st, _ := status.FromError(kernel.Public(err))
	return &clientv1.Error{Code: codeName(st.Code()), Message: st.Message(), RequestId: requestID}
}

func codeName(c codes.Code) string {
	names := map[codes.Code]string{codes.InvalidArgument: "INVALID_ARGUMENT", codes.Unauthenticated: "UNAUTHENTICATED", codes.PermissionDenied: "PERMISSION_DENIED",
		codes.NotFound: "NOT_FOUND", codes.Aborted: "ABORTED", codes.AlreadyExists: "ABORTED", codes.FailedPrecondition: "FAILED_PRECONDITION",
		codes.ResourceExhausted: "RESOURCE_EXHAUSTED", codes.Unavailable: "UNAVAILABLE", codes.Unknown: "UNKNOWN", codes.DeadlineExceeded: "DEADLINE_EXCEEDED",
		codes.Canceled: "UNAVAILABLE", codes.Unimplemented: "NOT_FOUND"}
	if n, ok := names[c]; ok {
		return n
	}
	return "INTERNAL"
}

func httpStatus(c codes.Code) int {
	switch c {
	case codes.InvalidArgument:
		return http.StatusBadRequest
	case codes.Unauthenticated:
		return http.StatusUnauthorized
	case codes.PermissionDenied:
		return http.StatusForbidden
	case codes.NotFound, codes.Unimplemented:
		return http.StatusNotFound
	case codes.Aborted, codes.AlreadyExists:
		return http.StatusConflict
	case codes.FailedPrecondition:
		return http.StatusPreconditionFailed
	case codes.ResourceExhausted:
		return http.StatusTooManyRequests
	case codes.Unavailable, codes.Canceled:
		return http.StatusServiceUnavailable
	case codes.DeadlineExceeded:
		return http.StatusGatewayTimeout
	}
	return http.StatusInternalServerError
}

func writeError(w http.ResponseWriter, err error, requestID string) {
	e := ErrorOf(err, requestID)
	st, _ := status.FromError(kernel.Public(err))
	out, _ := jsonOut.Marshal(e)
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(httpStatus(st.Code()))
	_, _ = w.Write(out)
}

// ---------- push RPC ----------

func (s *Service) Push(_ context.Context, q *v1.PushRequest) (*v1.PushReply, error) {
	if q.Player == nil || q.Player.GameId != s.o.Config.Game || q.Player.RealmId != s.o.Config.Realm || !kernel.ValidKey(q.Topic, 128) {
		return nil, kernel.Invalid("push target in this realm required")
	}
	frame := &clientv1.ServerFrame{Body: &clientv1.ServerFrame_Push{Push: &clientv1.Push{Topic: q.Topic, Payload: q.Payload}}}
	raw, err := proto.Marshal(frame)
	if err != nil {
		return nil, kernel.Internal("push cannot be encoded")
	}
	return &v1.PushReply{Accepted: uint32(s.hub.push(q.Player.PlayerId, q.Topic, raw))}, nil
}

func (s *Service) Disconnect(_ context.Context, q *v1.DisconnectRequest) (*emptyReply, error) {
	if q.Player == nil {
		return nil, kernel.Invalid("player required")
	}
	// Longer than anything cached before now lives.
	s.recheck.want(q.Player.PlayerId, s.o.Clock.Now(), 2*s.cfg.SessionCacheTTL.D())
	s.hub.disconnect(q.Player.PlayerId)
	return &emptyReply{}, nil
}

// Sockets is the number of open TCP and WebSocket connections (metrics, tests).
func (s *Service) Sockets() int { return s.hub.count() }

func now(c kernel.Clock) *timestamppb.Timestamp { return timestamppb.New(c.Now()) }

// Shutdown stops admitting sessions and waits for open connections to close.
func (s *Service) Shutdown(ctx context.Context) error { return s.hub.shutdown(ctx) }
