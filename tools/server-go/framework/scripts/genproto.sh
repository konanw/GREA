#!/bin/sh
# Regenerate api/serverv1, api/clientv1 and api/configv1 from api/grea/*/v1/*.proto.
# Pinned: libprotoc 34.1, protoc-gen-go v1.36.12, protoc-gen-go-grpc 1.6.2
# (build the plugins with `grea server protocol-tools --out <dir>` and put <dir> on PATH).
set -eu
cd "$(dirname "$0")/.."
include="${PROTOC_INCLUDE:-$(dirname "$(dirname "$(command -v protoc)")")/include}"
protoc -I api -I "$include" \
  --go_out=. --go_opt=module=github.com/konanw/GREA/tools/server-go/framework \
  --go-grpc_out=. --go-grpc_opt=module=github.com/konanw/GREA/tools/server-go/framework \
  grea/server/v1/server.proto grea/client/v1/client.proto grea/config/v1/options.proto
