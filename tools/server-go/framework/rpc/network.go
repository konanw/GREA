// Package rpc carries calls between roles. Two networks exist:
//
//   - InProcess (local and single profiles): one bufconn listener per role,
//     no socket is opened. A random per-process secret proves that a caller
//     is a role of this process, so the claimed role cannot be forged by
//     anything outside it.
//   - MutualTLS (distributed profile): TCP with TLS 1.3 and required client
//     certificates. The caller's role is read from its verified certificate.
//
// There is no plaintext network mode.
package rpc

import (
	"context"
	"crypto/subtle"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"net"
	"os"
	"strings"
	"sync"

	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/peer"
	"google.golang.org/grpc/test/bufconn"

	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// Caller is the authenticated identity of the role on the other side.
type Caller struct {
	Role     kernel.Role
	Instance string
}

// Network creates listeners for roles of this process and connections to any role.
type Network interface {
	// Listen returns the listener serving role r in this process.
	Listen(r kernel.Role) (net.Listener, error)
	// ServerOptions returns transport credentials for a role's server.
	ServerOptions() []grpc.ServerOption
	// DialOptions returns transport options for a client connecting to role r.
	DialOptions(r kernel.Role) (target string, opts []grpc.DialOption, err error)
	// Identify authenticates the caller of an incoming call.
	Identify(ctx context.Context) (Caller, error)
	// Self is the identity outgoing calls are made with.
	Self(from kernel.Role) Caller
	// Outgoing attaches the caller proof (if the network needs one) to an
	// outgoing call made on behalf of role from.
	Outgoing(ctx context.Context, from kernel.Role) context.Context
}

const (
	mdCallerRole     = "grea-caller-role"
	mdCallerInstance = "grea-caller-instance"
	mdCallerSecret   = "grea-caller-secret"
	mdRequestID      = "grea-request-id"
)

// ---------- in-process ----------

type InProcess struct {
	instance string
	secret   string
	mu       sync.Mutex
	listen   map[kernel.Role]*bufconn.Listener
}

// NewInProcess creates the in-process network of one stack.
func NewInProcess(instance string) *InProcess {
	return &InProcess{instance: instance, secret: kernel.NewID() + kernel.NewID(), listen: map[kernel.Role]*bufconn.Listener{}}
}

func (n *InProcess) listener(r kernel.Role) *bufconn.Listener {
	n.mu.Lock()
	defer n.mu.Unlock()
	l := n.listen[r]
	if l == nil {
		l = bufconn.Listen(1 << 20)
		n.listen[r] = l
	}
	return l
}

func (n *InProcess) Listen(r kernel.Role) (net.Listener, error) { return n.listener(r), nil }
func (n *InProcess) ServerOptions() []grpc.ServerOption         { return nil }

func (n *InProcess) DialOptions(r kernel.Role) (string, []grpc.DialOption, error) {
	l := n.listener(r)
	return "passthrough:///" + string(r), []grpc.DialOption{
		grpc.WithContextDialer(func(ctx context.Context, _ string) (net.Conn, error) { return l.DialContext(ctx) }),
		grpc.WithTransportCredentials(insecure.NewCredentials()),
	}, nil
}

func (n *InProcess) Self(from kernel.Role) Caller { return Caller{Role: from, Instance: n.instance} }

func (n *InProcess) Identify(ctx context.Context) (Caller, error) {
	md, _ := metadata.FromIncomingContext(ctx)
	roles, instances, secrets := md.Get(mdCallerRole), md.Get(mdCallerInstance), md.Get(mdCallerSecret)
	if len(roles) != 1 || len(instances) != 1 || len(secrets) != 1 ||
		subtle.ConstantTimeCompare([]byte(secrets[0]), []byte(n.secret)) != 1 {
		return Caller{}, kernel.Unauthenticated("in-process caller proof required")
	}
	r := kernel.Role(roles[0])
	if !r.Valid() {
		return Caller{}, kernel.Unauthenticated("invalid caller role")
	}
	return Caller{Role: r, Instance: instances[0]}, nil
}

func (n *InProcess) Outgoing(ctx context.Context, from kernel.Role) context.Context {
	return metadata.AppendToOutgoingContext(ctx, mdCallerRole, string(from), mdCallerInstance, n.instance, mdCallerSecret, n.secret)
}

// ---------- mutual TLS ----------

type MutualTLS struct {
	self   Caller
	listen string
	peers  map[kernel.Role]string
	server *tls.Config
	client *tls.Config
}

// NewMutualTLS loads the CA and this process's certificate. The certificate's
// common name must be "<role>:<instance>" and match the configured role.
func NewMutualTLS(c *config.Config) (*MutualTLS, error) {
	if len(c.Roles) != 1 || c.Transport.TLS == nil {
		return nil, errors.New("mutual TLS needs one role and transport.tls")
	}
	t := c.Transport.TLS
	pair, err := tls.LoadX509KeyPair(c.File(t.Cert), c.File(t.Key))
	if err != nil {
		return nil, fmt.Errorf("load role certificate: %w", err)
	}
	caPEM, err := os.ReadFile(c.File(t.CA))
	if err != nil {
		return nil, fmt.Errorf("load role CA: %w", err)
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(caPEM) {
		return nil, errors.New("role CA contains no certificate")
	}
	leaf, err := x509.ParseCertificate(pair.Certificate[0])
	if err != nil {
		return nil, err
	}
	self, err := callerFromName(leaf.Subject.CommonName)
	if err != nil || self.Role != c.Roles[0] {
		return nil, errors.New("role certificate common name must be <role>:<instance> of this process")
	}
	if self.Instance != c.Instance {
		return nil, errors.New("role certificate instance differs from configured instance")
	}
	return &MutualTLS{
		self: self, listen: c.Transport.Listen, peers: c.Transport.Peers,
		server: &tls.Config{MinVersion: tls.VersionTLS13, Certificates: []tls.Certificate{pair}, ClientCAs: pool, ClientAuth: tls.RequireAndVerifyClientCert},
		client: &tls.Config{MinVersion: tls.VersionTLS13, Certificates: []tls.Certificate{pair}, RootCAs: pool},
	}, nil
}

func (n *MutualTLS) Listen(r kernel.Role) (net.Listener, error) {
	if r != n.self.Role {
		return nil, fmt.Errorf("this process serves %s, not %s", n.self.Role, r)
	}
	return net.Listen("tcp", n.listen)
}

func (n *MutualTLS) ServerOptions() []grpc.ServerOption {
	return []grpc.ServerOption{grpc.Creds(credentials.NewTLS(n.server))}
}

func (n *MutualTLS) DialOptions(r kernel.Role) (string, []grpc.DialOption, error) {
	addr := n.peers[r]
	if addr == "" {
		return "", nil, fmt.Errorf("no peer address configured for role %s", r)
	}
	cfg := n.client.Clone()
	// Peers present certificates whose DNS SAN is the role name.
	cfg.ServerName = string(r)
	return "passthrough:///" + addr, []grpc.DialOption{grpc.WithTransportCredentials(credentials.NewTLS(cfg))}, nil
}

func (n *MutualTLS) Self(kernel.Role) Caller { return n.self }

func (n *MutualTLS) Outgoing(ctx context.Context, _ kernel.Role) context.Context { return ctx }

func (n *MutualTLS) Identify(ctx context.Context) (Caller, error) {
	p, ok := peer.FromContext(ctx)
	if !ok {
		return Caller{}, kernel.Unauthenticated("peer unknown")
	}
	info, ok := p.AuthInfo.(credentials.TLSInfo)
	if !ok || len(info.State.VerifiedChains) == 0 || len(info.State.PeerCertificates) == 0 {
		return Caller{}, kernel.Unauthenticated("verified client certificate required")
	}
	return callerFromName(info.State.PeerCertificates[0].Subject.CommonName)
}

func callerFromName(cn string) (Caller, error) {
	role, instance, ok := strings.Cut(cn, ":")
	r := kernel.Role(role)
	if !ok || !r.Valid() || !kernel.ValidKey(instance, 128) {
		return Caller{}, kernel.Unauthenticated("certificate does not name a role")
	}
	return Caller{Role: r, Instance: instance}, nil
}

// NewNetwork builds the network a configuration calls for.
func NewNetwork(c *config.Config) (Network, error) {
	switch c.Transport.Mode {
	case "inproc":
		return NewInProcess(c.Instance), nil
	case "mtls":
		return NewMutualTLS(c)
	}
	return nil, errors.New("unsupported transport mode")
}
