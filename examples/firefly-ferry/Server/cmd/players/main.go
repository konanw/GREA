// Command players lets players without anybody in front of them play Firefly
// Ferry against a running server. It is for development and test servers.
package main

import (
	"github.com/konanw/GREA/tools/server-go/framework/players"

	ferry "example.com/firefly-ferry/internal/players"
)

func main() { players.Main(ferry.Setup) }
