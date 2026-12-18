package config

import (
	"encoding/json"
	"strings"
	"testing"
)

func local() map[string]any {
	return map[string]any{
		"schemaVersion": 1, "game": "sample", "realm": "local", "profile": "local", "instance": "local-1",
		"gateway": map[string]any{"listen": "127.0.0.1:0"},
		"storage": map[string]any{"driver": "sqlite", "sqlite": map[string]any{"path": "data/state.sqlite3"}, "autoMigrate": true},
		"cache":   map[string]any{"driver": "memory"},
		"login":   map[string]any{"providers": []any{map[string]any{"type": "companion", "credentialFile": "companion.credential"}}},
	}
}

func single() map[string]any {
	owners := map[string]any{}
	for _, o := range []string{"login", "world", "game", "billing", "chat"} {
		owners[o] = map[string]any{"dsnFile": "/run/secrets/" + o + ".dsn", "tls": map[string]any{"cert": "c", "key": "k"}}
	}
	return map[string]any{
		"schemaVersion": 1, "game": "sample", "realm": "r1", "profile": "single", "instance": "single-1",
		"gateway": map[string]any{"listen": "0.0.0.0:8443", "tls": map[string]any{"cert": "gw.pem", "key": "gw-key.pem"}},
		"storage": map[string]any{"driver": "mysql", "mysql": owners},
		"cache":   map[string]any{"driver": "redis", "redis": map[string]any{"endpoint": "redis:6379", "prefix": "sample:r1:", "tls": map[string]any{"cert": "c", "key": "k"}}},
		"login":   map[string]any{"providers": []any{map[string]any{"type": "platform"}}},
	}
}

func distributed(role string) map[string]any {
	c := single()
	c["profile"], c["roles"], c["instance"] = "distributed", []string{role}, role+"-1"
	c["transport"] = map[string]any{"mode": "mtls", "listen": "0.0.0.0:7000",
		"tls": map[string]any{"ca": "ca.pem", "cert": role + ".pem", "key": role + "-key.pem"}, "peers": peers(role)}
	return c
}

func peers(self string) map[string]any {
	out := map[string]any{}
	for _, r := range []string{"gateway", "login", "world", "game", "billing", "chat"} {
		if r != self {
			out[r] = r + ":7000"
		}
	}
	return out
}

func parse(t *testing.T, v map[string]any) error {
	t.Helper()
	raw, _ := json.Marshal(v)
	_, err := Parse(raw, t.TempDir())
	return err
}

func TestValidProfiles(t *testing.T) {
	for name, c := range map[string]map[string]any{"local": local(), "single": single(), "distributed": distributed("game")} {
		if err := parse(t, c); err != nil {
			t.Fatalf("%s: %v", name, err)
		}
	}
}

func TestSecurityBaseline(t *testing.T) {
	cases := []struct {
		name   string
		mutate func(map[string]any)
		want   string
	}{
		{"distributed without TLS", func(c map[string]any) { c["transport"] = map[string]any{"mode": "inproc"} }, "mutual TLS"},
		{"plaintext mode does not exist", func(c map[string]any) {
			c["transport"].(map[string]any)["mode"] = "plaintext"
		}, "mutual TLS"},
		{"companion outside local", func(c map[string]any) {
			c["login"] = map[string]any{"providers": []any{map[string]any{"type": "companion", "credentialFile": "x"}}}
		}, "companion"},
		{"devtoken in production", func(c map[string]any) {
			c["login"] = map[string]any{"providers": []any{map[string]any{"type": "devtoken", "credentialFile": "x"}}}
		}, "devtoken"},
		{"network gateway without TLS", func(c map[string]any) {
			delete(c["gateway"].(map[string]any), "tls")
		}, "requires TLS"},
		{"auto migrate on a server", func(c map[string]any) { c["storage"].(map[string]any)["autoMigrate"] = true }, "autoMigrate"},
		{"sandbox billing in production", func(c map[string]any) {
			c["billing"] = map[string]any{"provider": map[string]any{"type": "sandbox", "keyFile": "k"}}
		}, "sandbox"},
		{"redis without TLS on network", func(c map[string]any) {
			delete(c["cache"].(map[string]any)["redis"].(map[string]any), "tls")
		}, "Redis"},
		{"gateway with both TLS and proxy termination", func(c map[string]any) {
			c["gateway"].(map[string]any)["proxyTermination"] = true
		}, "exclusive"},
		{"gateway behind a balancer without its addresses", func(c map[string]any) {
			c["gateway"] = map[string]any{"listen": "0.0.0.0:8080", "proxyTermination": true}
		}, "trustedProxies"},
		{"distributed role missing a peer address", func(c map[string]any) {
			delete(c["transport"].(map[string]any)["peers"].(map[string]any), "world")
		}, "peers needs an address for role world"},
		{"orders expiring before billing looks", func(c map[string]any) {
			c["billing"] = map[string]any{"provider": map[string]any{"type": "pay", "keyFile": "k"}, "expireAfter": "2m", "reconcileEvery": "5m"}
		}, "billing.expireAfter"},
		{"unknown field", func(c map[string]any) { c["gatewya"] = 1 }, "unknown field"},
	}
	for _, tc := range cases {
		c := distributed("login")
		for _, role := range []string{"gateway", "billing"} {
			if strings.Contains(tc.name, role) {
				c = distributed(role)
			}
		}
		tc.mutate(c)
		err := parse(t, c)
		if err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Fatalf("%s: want %q, got %v", tc.name, tc.want, err)
		}
	}
}

func TestGatewayBehindALoadBalancer(t *testing.T) {
	c := distributed("gateway")
	c["gateway"] = map[string]any{"listen": "0.0.0.0:8080", "proxyTermination": true, "trustedProxies": []string{"192.0.2.0/24"}}
	if err := parse(t, c); err != nil {
		t.Fatalf("plain HTTP behind a TLS-terminating balancer: %v", err)
	}
	dev := single()
	dev["environment"] = "development"
	dev["gateway"] = map[string]any{"listen": "0.0.0.0:8080", "proxyTermination": true}
	if err := parse(t, dev); err != nil {
		t.Fatalf("a development stack may omit the balancer's addresses: %v", err)
	}
}

func TestLocalStaysOnLoopback(t *testing.T) {
	c := local()
	c["gateway"] = map[string]any{"listen": "0.0.0.0:9000"}
	if err := parse(t, c); err == nil || !strings.Contains(err.Error(), "loopback") {
		t.Fatalf("want loopback error, got %v", err)
	}
	c = local()
	c["storage"] = map[string]any{"driver": "mysql", "mysql": map[string]any{}}
	if err := parse(t, c); err == nil {
		t.Fatal("local profile must use SQLite")
	}
}

func TestDistributedRunsOneRole(t *testing.T) {
	c := distributed("game")
	c["roles"] = []string{"game", "login"}
	if err := parse(t, c); err == nil || !strings.Contains(err.Error(), "exactly one role") {
		t.Fatalf("got %v", err)
	}
}

func TestGatewayClientTransports(t *testing.T) {
	for _, profile := range []struct {
		name string
		doc  func() map[string]any
	}{
		{"local", local}, {"single", single}, {"distributed", func() map[string]any { return distributed("gateway") }},
	} {
		t.Run(profile.name, func(t *testing.T) {
			doc := profile.doc()
			gateway := doc["gateway"].(map[string]any)
			raw, _ := json.Marshal(doc)
			c, err := Parse(raw, t.TempDir())
			if err != nil || !c.Gateway.AllowsTransport(WebSocket) || c.Gateway.AllowsTransport(TCP) {
				t.Fatalf("omitted transports must enable only WebSocket: %v", err)
			}
			gateway["transports"] = []string{WebSocket, TCP}
			gateway["tcpListen"] = "127.0.0.1:0"
			if profile.name != "local" {
				delete(gateway, "tls")
				gateway["proxyTermination"] = true
				gateway["trustedProxies"] = []string{"192.0.2.0/24"}
				gateway["tcpListen"] = "0.0.0.0:9080"
			}
			if err := parse(t, doc); err != nil {
				t.Fatal(err)
			}
			if profile.name != "local" {
				delete(gateway, "trustedProxies")
				if err := parse(t, doc); err == nil || !strings.Contains(err.Error(), "trustedProxies") {
					t.Fatalf("network TCP without trusted proxy: %v", err)
				}
			}
		})
	}

	for _, tc := range []struct {
		transports    []string
		address, want string
	}{
		{[]string{TCP}, "", "tcpListen"},
		{[]string{TCP}, "127.0.0.1:70000", "numeric port"},
		{[]string{TCP}, "0.0.0.0:9080", "loopback"},
		{[]string{WebSocket}, "127.0.0.1:9080", "requires the tcp transport"},
		{[]string{TCP, TCP}, "127.0.0.1:0", "duplicate"},
		{[]string{"quic"}, "", "unknown gateway transport"},
		{[]string{TCP}, "127.0.0.1:0", ""},
		{[]string{}, "", ""},
	} {
		doc := local()
		gateway := doc["gateway"].(map[string]any)
		gateway["transports"], gateway["tcpListen"] = tc.transports, tc.address
		err := parse(t, doc)
		if tc.want == "" && err != nil || tc.want != "" && (err == nil || !strings.Contains(err.Error(), tc.want)) {
			t.Errorf("%v/%q: expected %q, got %v", tc.transports, tc.address, tc.want, err)
		}
	}
}
