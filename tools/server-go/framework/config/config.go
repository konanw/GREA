// Package config defines the single process configuration for all three
// deployment profiles and enforces the security invariants that must never
// depend on operator discipline (see Validate).
package config

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// Profile selects the deployment form.
type Profile string

const (
	// Local: one process with all six roles, packaged with the client.
	// In-process transport, SQLite, in-memory cache, loopback gateway.
	Local Profile = "local"
	// Single: one Linux process with all six roles. In-process transport,
	// MySQL and Redis.
	Single Profile = "single"
	// Distributed: one role per process. Mutual TLS, MySQL and Redis.
	Distributed Profile = "distributed"
)

// Environment gates development-only features. Production forbids them.
type Environment string

const (
	Development Environment = "development"
	Production  Environment = "production"
)

// Duration is a time.Duration encoded as a Go duration string ("30s").
type Duration time.Duration

func (d Duration) D() time.Duration { return time.Duration(d) }

func (d Duration) MarshalJSON() ([]byte, error) { return json.Marshal(time.Duration(d).String()) }

func (d *Duration) UnmarshalJSON(b []byte) error {
	var s string
	if err := json.Unmarshal(b, &s); err != nil {
		return errors.New("duration must be a string such as \"30s\"")
	}
	v, err := time.ParseDuration(s)
	if err != nil || v < 0 {
		return fmt.Errorf("invalid duration %q", s)
	}
	*d = Duration(v)
	return nil
}

type TLSFiles struct {
	CA   string `json:"ca,omitempty"`
	Cert string `json:"cert"`
	Key  string `json:"key"`
}

type Gateway struct {
	// Address of the client-facing HTTP listener. ":0" style ports are allowed
	// for the local profile (the chosen address is reported when ready).
	Listen string `json:"listen"`
	// Client long-connection transports. Omitted or null enables WebSocket only.
	Transports []string `json:"transports"`
	TCPListen  string   `json:"tcpListen,omitempty"`
	// HTTPS certificate. Required unless Listen is loopback or TLS is
	// terminated by a trusted proxy (ProxyTermination).
	TLS *TLSFiles `json:"tls,omitempty"`
	// Declares that a reverse proxy in front of the gateway terminates TLS and
	// is the only network peer. Never set this when the port is reachable
	// directly.
	ProxyTermination bool `json:"proxyTermination,omitempty"`
	// Trusted proxy CIDRs whose X-Forwarded-For is used for per-client limits.
	TrustedProxies []string `json:"trustedProxies,omitempty"`
	// Exact browser origins allowed by CORS (development only).
	AllowedOrigins []string `json:"allowedOrigins,omitempty"`

	MaxBodyBytes int64 `json:"maxBodyBytes,omitempty"`
	// Concurrent HTTP requests in flight.
	MaxInFlight int `json:"maxInFlight,omitempty"`
	// Open TCP and WebSocket connections, including pending handshakes.
	MaxSockets int `json:"maxSockets,omitempty"`
	// Per client (IP) and per session token buckets.
	ClientRate   float64 `json:"clientRate,omitempty"`
	ClientBurst  int     `json:"clientBurst,omitempty"`
	SessionRate  float64 `json:"sessionRate,omitempty"`
	SessionBurst int     `json:"sessionBurst,omitempty"`
	// Size of each socket's outbound push queue.
	PushQueue int `json:"pushQueue,omitempty"`
	// How long a validated session is trusted from cache before login is asked again.
	SessionCacheTTL Duration `json:"sessionCacheTTL,omitempty"`
	RouteCacheTTL   Duration `json:"routeCacheTTL,omitempty"`
}

const (
	WebSocket = "websocket"
	TCP       = "tcp"
)

// AllowsTransport reports whether a client long-connection transport is enabled.
func (g Gateway) AllowsTransport(name string) bool {
	if g.Transports == nil {
		return name == WebSocket
	}
	return slices.Contains(g.Transports, name)
}

type Transport struct {
	// "inproc" (local, single) or "mtls" (distributed).
	Mode string `json:"mode"`
	// mTLS listener of this process's role.
	Listen string                 `json:"listen,omitempty"`
	TLS    *TLSFiles              `json:"tls,omitempty"`
	Peers  map[kernel.Role]string `json:"peers,omitempty"`
}

type SQLite struct {
	// Data directory. Each data owner gets its own file in it
	// (<owner>.sqlite3), mirroring one MySQL database per owner. Relative
	// paths resolve against the config file directory.
	Path string `json:"path"`
}

type MySQLOwner struct {
	// File holding the DSN (user:password@tcp(host:port)/database). The DSN
	// never appears in the config itself or in logs.
	DSNFile         string   `json:"dsnFile"`
	MaxOpen         int      `json:"maxOpen,omitempty"`
	MaxIdle         int      `json:"maxIdle,omitempty"`
	ConnMaxLifetime Duration `json:"connMaxLifetime,omitempty"`
	// TLS to the database server. Production requires it unless the server
	// is on a loopback address.
	TLS *TLSFiles `json:"tls,omitempty"`
}

type Receipts struct {
	// Receipts younger than RetainFor are always kept.
	RetainFor Duration `json:"retainFor,omitempty"`
	// The newest KeepLatest receipts of an aggregate are always kept.
	KeepLatest int `json:"keepLatest,omitempty"`
}

type Ledger struct {
	// Entries older than RetainFor are deleted; 0 keeps them all.
	RetainFor Duration `json:"retainFor,omitempty"`
}

type Storage struct {
	// "sqlite" (local) or "mysql" (single, distributed).
	Driver string                      `json:"driver"`
	SQLite *SQLite                     `json:"sqlite,omitempty"`
	MySQL  map[kernel.Owner]MySQLOwner `json:"mysql,omitempty"`
	// Apply pending migrations on start. Allowed only for the local profile;
	// servers run the binary's `migrate -config <file>` as an explicit deployment step.
	AutoMigrate bool     `json:"autoMigrate,omitempty"`
	Receipts    Receipts `json:"receipts,omitempty"`
	Ledger      Ledger   `json:"ledger,omitempty"`
}

type MemoryCache struct {
	MaxEntries int `json:"maxEntries,omitempty"`
}

type RedisCache struct {
	Endpoint      string    `json:"endpoint"`
	Username      string    `json:"username,omitempty"`
	PasswordFile  string    `json:"passwordFile,omitempty"`
	Prefix        string    `json:"prefix"`
	PoolSize      int       `json:"poolSize,omitempty"`
	MaxValueBytes int       `json:"maxValueBytes,omitempty"`
	TLS           *TLSFiles `json:"tls,omitempty"`
}

type Cache struct {
	// "memory" (local) or "redis" (single, distributed).
	Driver string       `json:"driver"`
	Memory *MemoryCache `json:"memory,omitempty"`
	Redis  *RedisCache  `json:"redis,omitempty"`
}

type LoginProvider struct {
	// Built-in types: "companion" (local only), "devtoken" (development only),
	// "password" (account name and password kept by login; options may set
	// "iterations", lowered only in development).
	// Games register further types (platform SDK verification) by name.
	Type string `json:"type"`
	// Secret shared with the client launcher (companion) or the allowlist file
	// of pre-shared credentials (devtoken).
	CredentialFile string          `json:"credentialFile,omitempty"`
	Options        json.RawMessage `json:"options,omitempty"`
}

type LoginConfig struct {
	SessionTTL Duration        `json:"sessionTTL,omitempty"`
	Providers  []LoginProvider `json:"providers"`
	// Failed attempts per credential key per minute before Exhausted.
	FailuresPerMinute     int `json:"failuresPerMinute,omitempty"`
	MaxSessionsPerAccount int `json:"maxSessionsPerAccount,omitempty"`
}

type BillingProvider struct {
	// Built-in: "sandbox" (development only, HMAC-signed local callbacks).
	Type    string          `json:"type"`
	KeyFile string          `json:"keyFile,omitempty"`
	Options json.RawMessage `json:"options,omitempty"`
}

type BillingConfig struct {
	// Empty means billing answers Unavailable (no provider configured).
	Provider *BillingProvider `json:"provider,omitempty"`
	// Public origin providers call back on (https://pay.example.com).
	CallbackOrigin string `json:"callbackOrigin,omitempty"`
	// A pending order nobody can say was paid expires this long after its
	// creation. A payment that still arrives later is delivered all the same.
	ExpireAfter Duration `json:"expireAfter,omitempty"`
	// How often pending orders are checked with the provider and expired.
	ReconcileEvery Duration `json:"reconcileEvery,omitempty"`
}

type Limits struct {
	RPCTimeout       Duration `json:"rpcTimeout,omitempty"`
	ShutdownTimeout  Duration `json:"shutdownTimeout,omitempty"`
	StartupTimeout   Duration `json:"startupTimeout,omitempty"`
	MaxConcurrentRPC int      `json:"maxConcurrentRPC,omitempty"`
	MaxMessageBytes  int      `json:"maxMessageBytes,omitempty"`
}

type Config struct {
	SchemaVersion int         `json:"schemaVersion"`
	Game          string      `json:"game"`
	Realm         string      `json:"realm"`
	Profile       Profile     `json:"profile"`
	Environment   Environment `json:"environment"`
	Instance      string      `json:"instance"`
	// Roles run by this process. Local and single run all six; distributed
	// runs exactly one.
	Roles []kernel.Role `json:"roles"`

	Gateway   Gateway       `json:"gateway"`
	Transport Transport     `json:"transport"`
	Storage   Storage       `json:"storage"`
	Cache     Cache         `json:"cache"`
	Login     LoginConfig   `json:"login"`
	Billing   BillingConfig `json:"billing,omitempty"`
	Limits    Limits        `json:"limits,omitempty"`
	// Operational health HTTP listener (/healthz, /readyz). Optional.
	HealthListen string `json:"healthListen,omitempty"`
	// Opaque configuration of the registered game module.
	Module json.RawMessage `json:"module,omitempty"`

	base string
}

// Load reads, defaults and validates a configuration file. Unknown fields are
// rejected so that a typo never silently disables a guard.
func Load(path string) (*Config, error) {
	abs, err := filepath.Abs(path)
	if err != nil {
		return nil, err
	}
	raw, err := os.ReadFile(abs)
	if err != nil {
		return nil, err
	}
	c, err := Parse(raw, filepath.Dir(abs))
	if err != nil {
		return nil, fmt.Errorf("%s: %w", abs, err)
	}
	return c, nil
}

// Parse decodes raw JSON; base resolves relative file paths.
func Parse(raw []byte, base string) (*Config, error) {
	d := json.NewDecoder(bytes.NewReader(raw))
	d.DisallowUnknownFields()
	var c Config
	if err := d.Decode(&c); err != nil {
		return nil, fmt.Errorf("invalid configuration JSON: %w", err)
	}
	if d.Decode(new(any)) != io.EOF {
		return nil, errors.New("configuration has trailing data")
	}
	c.base = base
	c.applyDefaults()
	if err := c.Validate(); err != nil {
		return nil, err
	}
	return &c, nil
}

// File resolves a path from the configuration relative to its directory.
func (c *Config) File(path string) string {
	if path == "" || filepath.IsAbs(path) {
		return path
	}
	return filepath.Join(c.base, path)
}

// SetBase sets the directory relative paths resolve against (for configs
// built in code, such as the local companion's).
func (c *Config) SetBase(dir string) { c.base = dir }

// Runs reports whether this process runs role r.
func (c *Config) Runs(r kernel.Role) bool {
	for _, x := range c.Roles {
		if x == r {
			return true
		}
	}
	return false
}

// InProcess reports whether all roles share one process (local, single).
func (c *Config) InProcess() bool { return c.Profile == Local || c.Profile == Single }

func (c *Config) applyDefaults() {
	if c.Environment == "" {
		if c.Profile == Local {
			c.Environment = Development
		} else {
			c.Environment = Production
		}
	}
	if c.InProcess() && len(c.Roles) == 0 {
		c.Roles = append([]kernel.Role(nil), kernel.Roles...)
	}
	if c.Transport.Mode == "" {
		if c.InProcess() {
			c.Transport.Mode = "inproc"
		} else {
			c.Transport.Mode = "mtls"
		}
	}
	g := &c.Gateway
	def := func(p *int, v int) {
		if *p == 0 {
			*p = v
		}
	}
	if g.MaxBodyBytes == 0 {
		g.MaxBodyBytes = 64 << 10
	}
	def(&g.MaxInFlight, 256)
	def(&g.MaxSockets, 4096)
	if g.ClientRate == 0 {
		g.ClientRate = 20
	}
	def(&g.ClientBurst, 60)
	if g.SessionRate == 0 {
		g.SessionRate = 30
	}
	def(&g.SessionBurst, 90)
	def(&g.PushQueue, 64)
	if g.SessionCacheTTL == 0 {
		g.SessionCacheTTL = Duration(30 * time.Second)
	}
	if g.RouteCacheTTL == 0 {
		g.RouteCacheTTL = Duration(30 * time.Second)
	}
	if c.Storage.Receipts.RetainFor == 0 {
		c.Storage.Receipts.RetainFor = Duration(7 * 24 * time.Hour)
	}
	def(&c.Storage.Receipts.KeepLatest, 128)
	if c.Cache.Driver == "memory" && c.Cache.Memory == nil {
		c.Cache.Memory = &MemoryCache{}
	}
	if c.Cache.Memory != nil {
		def(&c.Cache.Memory.MaxEntries, 100000)
	}
	if c.Cache.Redis != nil {
		def(&c.Cache.Redis.PoolSize, 16)
		def(&c.Cache.Redis.MaxValueBytes, 64<<10)
	}
	if c.Login.SessionTTL == 0 {
		c.Login.SessionTTL = Duration(24 * time.Hour)
	}
	def(&c.Login.FailuresPerMinute, 10)
	def(&c.Login.MaxSessionsPerAccount, 8)
	if c.Billing.ExpireAfter == 0 {
		c.Billing.ExpireAfter = Duration(24 * time.Hour)
	}
	if c.Billing.ReconcileEvery == 0 {
		c.Billing.ReconcileEvery = Duration(30 * time.Second)
	}
	l := &c.Limits
	if l.RPCTimeout == 0 {
		l.RPCTimeout = Duration(5 * time.Second)
	}
	if l.ShutdownTimeout == 0 {
		l.ShutdownTimeout = Duration(10 * time.Second)
	}
	if l.StartupTimeout == 0 {
		l.StartupTimeout = Duration(60 * time.Second)
	}
	def(&l.MaxConcurrentRPC, 512)
	def(&l.MaxMessageBytes, 4<<20)
	for owner, m := range c.Storage.MySQL {
		def(&m.MaxOpen, 16)
		def(&m.MaxIdle, 8)
		if m.ConnMaxLifetime == 0 {
			m.ConnMaxLifetime = Duration(5 * time.Minute)
		}
		c.Storage.MySQL[owner] = m
	}
}

// Validate enforces structural rules and the security baseline:
//   - plaintext internal transport exists only in-process (bufconn);
//     distributed processes always use mutual TLS;
//   - companion credentials exist only in the local profile on loopback;
//   - development-only providers are rejected in production;
//   - the client listener is HTTPS, loopback, or behind a declared proxy;
//   - migrations are applied automatically only by the local profile.
func (c *Config) Validate() error {
	var problems []string
	bad := func(format string, args ...any) { problems = append(problems, fmt.Sprintf(format, args...)) }

	if c.SchemaVersion != 1 {
		bad("schemaVersion must be 1")
	}
	if !kernel.ValidKey(c.Game, 64) || !kernel.ValidKey(c.Realm, 64) || !kernel.ValidKey(c.Instance, 128) {
		bad("game, realm and instance are required printable keys")
	}
	if c.Environment != Development && c.Environment != Production {
		bad("environment must be development or production")
	}
	seen := map[kernel.Role]bool{}
	for _, r := range c.Roles {
		if !r.Valid() || seen[r] {
			bad("invalid or duplicate role %q", r)
		}
		seen[r] = true
	}
	switch c.Profile {
	case Local, Single:
		if len(seen) != len(kernel.Roles) {
			bad("profile %s runs all six roles in one process", c.Profile)
		}
		if c.Transport.Mode != "inproc" {
			bad("profile %s uses the in-process transport", c.Profile)
		}
	case Distributed:
		if len(c.Roles) != 1 {
			bad("profile distributed runs exactly one role per process")
		}
		if c.Transport.Mode != "mtls" {
			bad("profile distributed requires mutual TLS between roles")
		}
	default:
		bad("profile must be local, single or distributed")
	}
	if c.Profile == Local && c.Environment != Development {
		bad("profile local is a development profile")
	}

	// Transport.
	if c.Transport.Mode == "mtls" {
		t := c.Transport
		if t.TLS == nil || t.TLS.CA == "" || t.TLS.Cert == "" || t.TLS.Key == "" {
			bad("mutual TLS requires transport.tls ca, cert and key")
		}
		if _, _, err := net.SplitHostPort(t.Listen); err != nil {
			bad("transport.listen must be host:port")
		}
		for r, addr := range t.Peers {
			if !r.Valid() || c.Runs(r) {
				bad("transport.peers has an invalid or own role %q", r)
				continue
			}
			{
				if _, _, err := net.SplitHostPort(addr); err != nil {
					bad("transport.peers.%s must be host:port", r)
				}
			}
		}
		// Every role may be called by this process (pushes reach the gateway, grants reach game): a missing
		// address would surface only at the first call, so it is a configuration error here.
		for _, r := range kernel.Roles {
			if _, ok := t.Peers[r]; !ok && !c.Runs(r) {
				bad("transport.peers needs an address for role %s (every role this process does not run)", r)
			}
		}
	} else if c.Transport.Mode == "inproc" {
		if c.Transport.Listen != "" || len(c.Transport.Peers) != 0 || c.Transport.TLS != nil {
			bad("in-process transport has no listener, peers or certificates")
		}
	}

	// Storage.
	needsOwners := map[kernel.Owner]bool{}
	for _, r := range c.Roles {
		if o, ok := kernel.OwnerOf(r); ok {
			needsOwners[o] = true
		}
	}
	switch c.Storage.Driver {
	case "sqlite":
		if c.Profile != Local {
			bad("SQLite storage is the local profile's store")
		}
		if c.Storage.SQLite == nil || c.Storage.SQLite.Path == "" {
			bad("storage.sqlite.path is required")
		}
		if len(c.Storage.MySQL) != 0 {
			bad("storage.mysql is not used with SQLite")
		}
	case "mysql":
		if c.Profile == Local {
			bad("the local profile uses SQLite")
		}
		for o := range needsOwners {
			m, ok := c.Storage.MySQL[o]
			if !ok || m.DSNFile == "" {
				bad("storage.mysql.%s.dsnFile is required", o)
				continue
			}
			if m.MaxOpen < 1 || m.MaxIdle < 0 || m.MaxIdle > m.MaxOpen {
				bad("storage.mysql.%s pool limits are invalid", o)
			}
		}
	default:
		if len(needsOwners) > 0 {
			bad("storage.driver must be sqlite or mysql")
		}
	}
	if c.Storage.AutoMigrate && c.Profile != Local {
		bad("storage.autoMigrate is allowed only in the local profile; run migrations explicitly")
	}
	if c.Storage.Receipts.KeepLatest < 1 || c.Storage.Receipts.RetainFor.D() < time.Hour {
		bad("receipts keep at least 1 entry and at least 1h")
	}
	if keep := c.Storage.Ledger.RetainFor.D(); keep != 0 && keep < 24*time.Hour {
		bad("storage.ledger.retainFor must be at least 24h, or absent to keep the ledger")
	}

	// Cache.
	switch c.Cache.Driver {
	case "memory":
		if c.Profile != Local {
			bad("the in-memory cache is the local profile's cache; servers share Redis")
		}
		if c.Cache.Memory.MaxEntries < 1 {
			bad("cache.memory.maxEntries must be positive")
		}
	case "redis":
		if c.Profile == Local {
			bad("the local profile uses the in-memory cache")
		}
		r := c.Cache.Redis
		if r == nil || r.Endpoint == "" || r.Prefix == "" || !strings.HasSuffix(r.Prefix, ":") {
			bad("cache.redis endpoint and a prefix ending in ':' are required")
		} else {
			if _, _, err := net.SplitHostPort(r.Endpoint); err != nil {
				bad("cache.redis.endpoint must be host:port")
			}
			if c.Environment == Production && r.TLS == nil && !Loopback(r.Endpoint) {
				bad("production Redis on a network address requires TLS")
			}
			if r.PoolSize < 1 || r.MaxValueBytes < 1 {
				bad("cache.redis limits must be positive")
			}
		}
	default:
		bad("cache.driver must be memory or redis")
	}
	if c.Environment == Production && c.Storage.Driver == "mysql" {
		for o, m := range c.Storage.MySQL {
			if m.TLS == nil && !dsnLoopback(c.File(m.DSNFile)) {
				bad("production MySQL owner %s on a network address requires TLS", o)
			}
		}
	}

	// Gateway listener.
	if c.Runs(kernel.Gateway) {
		g := c.Gateway
		if _, _, err := net.SplitHostPort(g.Listen); err != nil {
			bad("gateway.listen must be host:port")
		}
		loop := Loopback(g.Listen)
		if c.Profile == Local && !loop {
			bad("the local profile's gateway listens on loopback only")
		}
		if !loop && g.TLS == nil && !g.ProxyTermination {
			bad("a gateway on a network address requires TLS or proxyTermination")
		}
		if g.ProxyTermination && g.TLS != nil {
			bad("gateway.tls and proxyTermination are exclusive: TLS ends either at the gateway or at the load balancer")
		}
		// Behind a load balancer every connection comes from the balancer;
		// without its addresses per-client limits would throttle all players together.
		if g.ProxyTermination && len(g.TrustedProxies) == 0 && c.Environment == Production {
			bad("proxyTermination in production requires gateway.trustedProxies (the load balancer's CIDRs)")
		}
		if g.TLS != nil && (g.TLS.Cert == "" || g.TLS.Key == "") {
			bad("gateway.tls requires cert and key")
		}
		if len(g.AllowedOrigins) > 0 && c.Environment != Development {
			bad("CORS origins are a development feature")
		}
		for _, o := range g.AllowedOrigins {
			if !validOrigin(o) {
				bad("invalid CORS origin %q", o)
			}
		}
		for _, p := range g.TrustedProxies {
			if _, _, err := net.ParseCIDR(p); err != nil {
				bad("invalid trusted proxy CIDR %q", p)
			}
		}
		seen := map[string]bool{}
		for _, transport := range g.Transports {
			if transport != WebSocket && transport != TCP {
				bad("unknown gateway transport %q", transport)
			}
			if seen[transport] {
				bad("duplicate gateway transport %q", transport)
			}
			seen[transport] = true
		}
		if g.AllowsTransport(TCP) {
			_, port, err := net.SplitHostPort(g.TCPListen)
			number, portErr := strconv.ParseUint(port, 10, 16)
			if err != nil || portErr != nil {
				bad("gateway.tcpListen must be host:port with a numeric port")
			} else if number != 0 && g.TCPListen == g.Listen {
				bad("gateway.tcpListen and gateway.listen must use separate listeners")
			}
			if !Loopback(g.TCPListen) {
				if c.Profile == Local {
					bad("the local profile's TCP gateway listens on loopback only")
				} else if !g.ProxyTermination || len(g.TrustedProxies) == 0 {
					bad("a TCP gateway on a network address requires proxyTermination and gateway.trustedProxies")
				}
			}
		} else if g.TCPListen != "" {
			bad("gateway.tcpListen requires the tcp transport")
		}
		if g.MaxBodyBytes < 1024 || g.MaxInFlight < 1 || g.MaxSockets < 1 || g.ClientRate <= 0 || g.ClientBurst < 1 ||
			g.SessionRate <= 0 || g.SessionBurst < 1 || g.PushQueue < 1 {
			bad("gateway limits must be positive")
		}
	}

	// Login providers.
	if c.Runs(kernel.Login) {
		if len(c.Login.Providers) == 0 {
			bad("login.providers must declare at least one identity provider")
		}
		types := map[string]bool{}
		for _, p := range c.Login.Providers {
			if !kernel.ValidKey(p.Type, 64) || types[p.Type] {
				bad("invalid or duplicate login provider %q", p.Type)
			}
			types[p.Type] = true
			switch p.Type {
			case "companion":
				if c.Profile != Local || !Loopback(c.Gateway.Listen) {
					bad("the companion provider exists only in the local profile on loopback")
				}
				if p.CredentialFile == "" {
					bad("the companion provider needs credentialFile")
				}
			case "password":
				if p.CredentialFile != "" {
					bad("the password provider keeps its accounts in the login store and takes no credentialFile")
				}
			case "devtoken":
				if c.Environment != Development {
					bad("the devtoken provider is development only")
				}
				if p.CredentialFile == "" {
					bad("the devtoken provider needs credentialFile")
				}
			}
		}
		if c.Login.SessionTTL.D() < time.Minute || c.Login.FailuresPerMinute < 1 || c.Login.MaxSessionsPerAccount < 1 {
			bad("login limits are invalid")
		}
	}
	if p := c.Billing.Provider; p != nil && c.Runs(kernel.Billing) {
		if p.Type == "sandbox" && c.Environment != Development {
			bad("the sandbox billing provider is development only")
		}
		if p.KeyFile == "" {
			bad("billing.provider.keyFile is required")
		}
		if c.Billing.CallbackOrigin != "" && !validOrigin(c.Billing.CallbackOrigin) {
			bad("billing.callbackOrigin must be an origin")
		}
		if c.Billing.ReconcileEvery.D() < time.Second || c.Billing.ExpireAfter.D() < time.Minute || c.Billing.ReconcileEvery > c.Billing.ExpireAfter {
			bad("billing.reconcileEvery must be at least 1s and billing.expireAfter at least 1m and not shorter than it")
		}
	}

	l := c.Limits
	if l.RPCTimeout.D() <= 0 || l.ShutdownTimeout.D() < l.RPCTimeout.D() || l.StartupTimeout.D() <= 0 ||
		l.MaxConcurrentRPC < 1 || l.MaxMessageBytes < 1024 {
		bad("limits are invalid")
	}
	if c.HealthListen != "" {
		if _, _, err := net.SplitHostPort(c.HealthListen); err != nil {
			bad("healthListen must be host:port")
		}
		if c.Profile == Local && !Loopback(c.HealthListen) {
			bad("the local profile's health listener is loopback only")
		}
	}
	if len(problems) > 0 {
		return errors.New("invalid configuration: " + strings.Join(problems, "; "))
	}
	return nil
}

// Loopback reports whether host:port names a loopback IP or "localhost".
func Loopback(address string) bool {
	host, _, err := net.SplitHostPort(address)
	if err != nil {
		return false
	}
	if strings.EqualFold(host, "localhost") {
		return true
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}

// dsnLoopback reports true when the DSN's host is loopback. A DSN
// that cannot be read at validation time counts as non-loopback.
func dsnLoopback(path string) bool {
	raw, err := os.ReadFile(path)
	if err != nil {
		return false
	}
	s := strings.TrimSpace(string(raw))
	start := strings.Index(s, "tcp(")
	if start < 0 {
		return strings.Contains(s, "unix(")
	}
	end := strings.Index(s[start:], ")")
	if end < 0 {
		return false
	}
	return Loopback(s[start+4 : start+end])
}

func validOrigin(origin string) bool {
	u, err := url.Parse(origin)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" || u.Path != "" ||
		u.RawQuery != "" || u.Fragment != "" || u.User != nil || strings.ContainsAny(origin, " *,") {
		return false
	}
	if _, port, err := net.SplitHostPort(u.Host); err == nil {
		if n, err := strconv.Atoi(port); err != nil || n < 1 || n > 65535 {
			return false
		}
	}
	return origin == u.Scheme+"://"+u.Host
}
