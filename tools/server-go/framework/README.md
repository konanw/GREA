# GREA 服务器框架

`github.com/konanw/GREA/tools/server-go/framework` 是 GREA 维护的 Go 游戏服务器框架，长期作为多个项目共用的底座。它只包含与具体游戏无关的部分：六个角色的服务、统一的命令事务管线、存储与缓存、内部通信，以及三种部署形态的装配。游戏规则全部由项目实现的 `command.Module` 提供。

| 目录 | 内容 |
| --- | --- |
| `api/grea/server/v1`、`api/grea/client/v1` | 框架协议与客户端协议（protobuf）；生成代码在 `api/serverv1`、`api/clientv1`，由 `scripts/genproto.sh` 生成 |
| `kernel`、`config`、`rpc`、`host` | 基础、配置与安全校验、内部网络与调用表、进程监督 |
| `store`、`cache`、`command` | 双方言存储与迁移、缓存、命令管线 |
| `ledger`、`admin` | 流水的查询、对账和清理；管理命令：查玩家、补发、公告、踢人、封禁 |
| `services/*` | login、world、game、billing、chat、gateway |
| `stack` | 装配、`Main` 子命令、本地启动器 |
| `testkit` | 一致性套件、协议客户端、端到端场景 |
| `players` | 没有人操作的玩家：游戏写一份行为，框架管连接、加人、断线、采样和报告，只能进测试服；同一份行为也能不连网，在虚拟时间里快速跑 |

## 在项目中使用

```bash
grea server framework-sync --project <Server>   # 在 go.mod 中引用 GREA 自带的版本，不联网
```

没有安装 GREA 时，也可以像其他 Go 模块一样用 `go get github.com/konanw/GREA/tools/server-go/framework@<版本>` 引用已发布的版本。版本是 GREA 仓库里形如 `tools/server-go/framework/v0.1.0` 的标签。主版本为 0 时，次版本升级可能不兼容。

游戏的 main：

```go
func main() { stack.Main(mygame.Factory) }
```

`Factory` 根据配置的 `module` 段构造 `stack.Game{Module: ..., ...}`。配置示例和三种形态的启动方式见 GREA 技能 `grea-develop` 的《服务器三种部署形态》，命令语义见《服务器命令事务与回执》。

## 开发与测试

```bash
go test -race ./...
go vet ./...
```

MySQL 与 Redis 相关测试默认跳过。要运行它们，先起一次性的回环容器，并设置以下环境变量：
- `GREA_TEST_MYSQL_DSN`：管理员 DSN，形如 `root:<pw>@tcp(127.0.0.1:<port>)/`；
- `GREA_TEST_REDIS`：`127.0.0.1:<port>`。

修改协议后，用固定版本的插件运行 `scripts/genproto.sh` 重新生成代码；插件可以用 `grea server protocol-tools --out <dir>` 构建。

框架的改动在 GREA 仓库完成，各项目再用 `framework-sync` 升级版本，不在项目里改框架。发布版本的步骤见仓库 `docs/维护与发布.md`。

## 许可

框架源码采用 GREA 的 MIT 许可。它依赖的 Go 模块及其许可证列在仓库根目录 `THIRD_PARTY.md` 的“Go 服务器框架”一节，其中 go-sql-driver/mysql 采用 MPL-2.0。游戏服务端二进制（包括随客户端打包的本地形态）分发时，须附带这些许可通知。`grea server build-local` 会在输出目录生成 `THIRD_PARTY_NOTICES.txt`，内容按二进制实际链接的模块逐项收录许可全文。
