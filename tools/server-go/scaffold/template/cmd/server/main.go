// Command server is the __GAME__ game server. One binary serves every
// profile of the GREA server framework:
//
//	server serve -config configs/single.json
//	server migrate -config configs/single.json
//	server companion -bundle <dir> -data <dir> -watch-stdin
package main

import (
	"grea.dev/server/stack"

	"__MODULE__/internal/game"
)

func main() { stack.Main(game.Factory) }
