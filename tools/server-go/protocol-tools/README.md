# 协议插件构建清单

`grea server protocol-tools --out <dir>` 用这里的 `go.mod`/`go.sum` 从本机模块缓存离线构建固定版本的 `protoc-gen-go` v1.36.12 与 `protoc-gen-go-grpc` 1.6.2。版本变化时同时更新两份文件和 `grea server toolchain` 的期望版本。
