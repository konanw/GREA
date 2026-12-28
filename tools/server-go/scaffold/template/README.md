# __GAME__ 服务端

基于 GREA 服务器框架（Go 模块 `github.com/konanw/GREA/tools/server-go/framework`，版本锁在 `go.mod`；用 `grea server framework-sync --project .` 升级）。

- `internal/game`：游戏规则（示例为计数器与购买发货，替换为你的命令）。
- `cmd/server`：唯一入口，`serve` / `migrate` / `check` / `companion` / `admin` / `pki`。
- `configs/local/server.json`：随客户端打包的本地载荷模板；`configs/single.json`、`configs/distributed/*.json`：Linux 部署示例（补齐其余五个角色的配置）。
- 网关不终止 TLS：证书部署在负载均衡器上，网关以明文 HTTP 监听（`proxyTermination`）。上线前，把 `trustedProxies` 中的示例网段 `192.0.2.0/24` 换成负载均衡器的实际网段。

需要 Go 1.26。测试、构建，并以本地服务的方式启动（`-bundle` 和 `-data` 必须是绝对路径）：

```bash
go test ./...
go build -o bin/server ./cmd/server
mkdir -p data
./bin/server companion -bundle "$PWD/configs/local" -data "$PWD/data"
```

出现 `GREA_SERVER_READY` 一行即启动成功。`configs/single.json` 和 `configs/distributed/` 需要 MySQL、Redis 和密钥文件，先运行 `migrate`，再运行 `serve`。
