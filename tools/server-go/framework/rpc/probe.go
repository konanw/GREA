package rpc

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"os"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/credentials/insecure"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/types/known/emptypb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

// ProbeResult is one isolation check against a peer's internal listener.
type ProbeResult struct {
	Check  string // reachable, plaintext, no-client-certificate, unauthorized-method
	Method string
	Code   codes.Code
	OK     bool // the listener behaved as the isolation requires
}

var serviceOf = map[kernel.Role]grpc.ServiceDesc{
	kernel.Login: v1.Login_ServiceDesc, kernel.World: v1.World_ServiceDesc, kernel.Game: v1.Game_ServiceDesc,
	kernel.Billing: v1.Billing_ServiceDesc, kernel.Chat: v1.Chat_ServiceDesc, kernel.Gateway: v1.Gateway_ServiceDesc,
}

// ProbeIsolation checks a deployed peer from this process's identity: the listener is reachable with mutual
// TLS (health check), refuses plaintext, refuses a client without a certificate, and refuses a method the
// call graph does not grant this role. Requests carry no payload; nothing is written.
func ProbeIsolation(ctx context.Context, c *config.Config, target kernel.Role) ([]ProbeResult, error) {
	n, err := NewMutualTLS(c)
	if err != nil {
		return nil, err
	}
	addr := c.Transport.Peers[target]
	if addr == "" {
		return nil, fmt.Errorf("no peer address configured for role %s", target)
	}
	self := n.self.Role
	forbidden := ""
	desc := serviceOf[target]
	for _, m := range desc.Methods {
		full := "/" + desc.ServiceName + "/" + m.MethodName
		if !DefaultPolicy(target).allows(full, self) {
			forbidden = full
			break
		}
	}
	caPEM, err := os.ReadFile(c.File(c.Transport.TLS.CA))
	if err != nil {
		return nil, err
	}
	roots := x509.NewCertPool()
	roots.AppendCertsFromPEM(caPEM)
	call := func(creds credentials.TransportCredentials, method string) codes.Code {
		cctx, cancel := context.WithTimeout(ctx, 5*time.Second)
		defer cancel()
		conn, err := grpc.NewClient("passthrough:///"+addr, grpc.WithTransportCredentials(creds))
		if err != nil {
			return codes.Unavailable
		}
		defer conn.Close()
		if method == "" {
			_, err = healthpb.NewHealthClient(conn).Check(cctx, &healthpb.HealthCheckRequest{})
		} else {
			err = conn.Invoke(cctx, method, &emptypb.Empty{}, &emptypb.Empty{})
		}
		return status.Code(err)
	}
	own := n.client.Clone()
	own.ServerName = string(target)
	bare := &tls.Config{MinVersion: tls.VersionTLS13, RootCAs: roots, ServerName: string(target)}
	probeMethod := forbidden
	if probeMethod == "" {
		probeMethod = "/grpc.health.v1.Health/Check"
	}
	reach := call(credentials.NewTLS(own), "")
	results := []ProbeResult{
		{Check: "reachable", Code: reach, OK: reach == codes.OK || reach == codes.Unimplemented},
		{Check: "plaintext", Method: probeMethod, Code: call(insecure.NewCredentials(), probeMethod)},
		{Check: "no-client-certificate", Method: probeMethod, Code: call(credentials.NewTLS(bare), probeMethod)},
	}
	results[1].OK = results[1].Code == codes.Unavailable
	results[2].OK = results[2].Code == codes.Unavailable
	if forbidden != "" {
		code := call(credentials.NewTLS(own), forbidden)
		results = append(results, ProbeResult{Check: "unauthorized-method", Method: forbidden, Code: code, OK: code == codes.PermissionDenied})
	}
	for _, r := range results {
		if !r.OK {
			return results, errors.New("isolation probe failed")
		}
	}
	return results, nil
}
