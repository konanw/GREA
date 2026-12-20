#!/bin/sh
# Write ferry.pb.go and the C# classes of the game from ferry.proto.
# Needs protoc 34.1 and protoc-gen-go on PATH (grea server protocol-tools --out <dir>).
set -eu
cd "$(dirname "$0")"
csharp=../../Project/Assets/Game/Scripts/Cloud/Generated
mkdir -p "$csharp"
protoc -I . --go_out=.. --go_opt=module=example.com/firefly-ferry --csharp_out="$csharp" ferry/v1/ferry.proto
