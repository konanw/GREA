// Command server is the server of the sample game Firefly Ferry. One binary
// serves every profile of the GREA server framework; serve.py of the sample
// starts it on this machine.
package main

import (
	"github.com/konanw/GREA/tools/server-go/framework/stack"

	"example.com/firefly-ferry/internal/game"
)

func main() { stack.Main(game.Factory) }
