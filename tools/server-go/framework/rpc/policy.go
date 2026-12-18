package rpc

import (
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

func svc(name string) string          { return "/" + name + "/" }
func method(service, m string) string { return "/" + service + "/" + m }

// DefaultPolicy is the framework's call graph. Every edge is a deliberate
// dependency; adding one is an architecture change, not a configuration tweak.
//
//	gateway → login, world, game, billing, chat
//	game    → login (ValidateSession), world (lease, routes)
//	billing → game (QuotePurchase, GrantPurchase), login (ValidateSession)
//	chat    → login (ValidateSession), world (routes), gateway (Push)
//	world   → gateway (Push)
func DefaultPolicy(r kernel.Role) Policy {
	login, world, game := v1.Login_ServiceDesc.ServiceName, v1.World_ServiceDesc.ServiceName, v1.Game_ServiceDesc.ServiceName
	billing, chat, gateway := v1.Billing_ServiceDesc.ServiceName, v1.Chat_ServiceDesc.ServiceName, v1.Gateway_ServiceDesc.ServiceName
	switch r {
	case kernel.Login:
		return Policy{
			svc(login):                       {kernel.Gateway},
			method(login, "ValidateSession"): {kernel.Gateway, kernel.Game, kernel.Billing, kernel.Chat},
		}
	case kernel.World:
		return Policy{
			method(world, "RegisterNode"):  {kernel.Game},
			method(world, "ReacquireNode"): {kernel.Game},
			method(world, "Heartbeat"):     {kernel.Game},
			method(world, "ResolveRole"):   {kernel.Gateway, kernel.Game, kernel.Billing, kernel.Chat},
		}
	case kernel.Game:
		return Policy{
			method(game, "Execute"):       {kernel.Gateway},
			method(game, "Read"):          {kernel.Gateway},
			method(game, "QuotePurchase"): {kernel.Billing},
			method(game, "GrantPurchase"): {kernel.Billing},
		}
	case kernel.Billing:
		return Policy{svc(billing): {kernel.Gateway}}
	case kernel.Chat:
		return Policy{svc(chat): {kernel.Gateway}}
	case kernel.Gateway:
		return Policy{svc(gateway): {kernel.Game, kernel.World, kernel.Chat, kernel.Billing}}
	}
	return Policy{}
}
