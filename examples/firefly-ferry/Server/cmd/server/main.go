// Command server is the server of the sample game Firefly Ferry. One binary
// serves every profile of the GREA server framework; serve.py of the sample
// starts it on this machine.
package main

import (
	"fmt"
	"os"

	"github.com/konanw/GREA/tools/server-go/framework/stack"

	"example.com/firefly-ferry/internal/game"
	"example.com/firefly-ferry/internal/ops"
)

func main() {
	if len(os.Args) > 1 && os.Args[1] == "notice" {
		if err := ops.Notice(os.Args[2:]); err != nil {
			fmt.Fprintln(os.Stderr, "error:", err)
			os.Exit(1)
		}
		return
	}
	stack.Main(game.Factory)
}
