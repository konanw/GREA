# Go 服务端六服框架

> **用途**：Go 服务端的总览：GREA 服务器框架、六服职责与事务要求，以及现有模板工具。  
> **何时阅读**：开发或迁移自有 Go 服务端时先读本页，再按任务读下面的专题页。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 服务器框架

新服务端以 GREA 服务器框架（Go 模块 `github.com/konanw/GREA/tools/server-go/framework`）为底座：一套代码、一条命令管线，服务三种形态——本地随客户端打包（SQLite + 内存缓存）、Linux 单进程六服（MySQL + Redis）、六服分布式（MySQL + Redis + mTLS）。项目以哈希锁定的同步副本引用框架，不复制粘贴框架代码。

| 专题 | 内容 |
| --- | --- |
| [框架分层与游戏模块接入](服务器框架分层与游戏模块接入.md) | 分层、`command.Module` 接口、扩展点、`framework-sync`、协议 |
| [三种部署形态](服务器三种部署形态.md) | 配置、local 启动器与就绪行、迁移与启动、端到端场景 |
| [命令事务与回执](服务器命令事务与回执.md) | 操作号与指纹、结果码、版本、回执内容与清理、Prepare、流水与事件 |
| [流水与管理命令](服务器流水与管理命令.md) | 货币和道具为什么增减、对账，查玩家、补发、公告、踢人、封禁 |
| [存储缓存与迁移](服务器存储缓存与迁移.md) | 数据所有者、双方言 SQL、版本化迁移、缓存边界、旧存档 |
| [安全基线与运维](服务器安全基线与运维.md) | 配置强制的不变量、调用表、鉴权、限流、健康与日志 |
| [服务器与客户端配置表](服务器与客户端配置表.md) | protobuf schema 与注解、JSON 数据源与表格工具、双包构建、版本与分发 |

已有服务端整体迁到框架时，按[全量重构的调度与执行](全量重构的调度与执行.md#go-服务端)先写项目架构说明与改写项规格，再并行调度 Agent。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `grea server generate` | 模块命令 | 按 spec（`game`、`modulePath`）生成框架脚手架工程，与 `server-go-project` 相同 |
| `grea server build-local` | 模块命令 | Build one existing Go main package into a new host output directory. |
| `grea server local-bundle` | 模块命令 | Cross-compile the local-profile server for one platform and assemble its bundle beside it. |
| `grea server stack` | 模块命令 | Write a development deployment kit (image, Compose, configs, scripts) for single and distributed profiles. |
| `grea server server-go-project` | 模块命令 | Generate a minimal game server on the GREA server framework (scaffold); never deploy. |
| `grea server framework-sync` | 模块命令 | Require the GREA Go server framework version this GREA carries in a project's go.mod and go.sum, without network access; migrate a project that still uses a third_party copy. |
| `grea server framework-check` | 模块命令 | Report a project's framework version, its checksum, leftovers of older setups, and whether every Go module is available offline. |
| `grea server rewrite-plan` | 模块命令 | Plan a Go server rewrite run from an architecture spec; run it with grea code rewrite-run. |
| `grea server config-build` | 模块命令 | Build server/client configuration bundles from a protobuf schema and JSON tables. |
| `grea server config-excel` | 模块命令 | Convert configuration JSON tables to or from one .xlsx workbook. |
| `grea server unity-client` | 模块命令 | Install the GREA server client package and its locked runtime libraries into a Unity project. |

## 六服职责与事务

正式路线为Go：gateway 对外使用 HTTP/ProtoJSON，长连接使用 WebSocket 或 TCP 承载二进制 protobuf，默认 WebSocket，chat聊天，game（旧称server）权威玩法事务，login身份会话，world节点/路由和跨服协调，billing订单与验签后幂等发货。内部统一gRPC/Protobuf，客户端消息也只用protobuf（HTTP为其ProtoJSON）；服务器形态用MySQL持久化、Redis缓存，本地形态用SQLite与内存缓存，不新增MQ/注册中心或其他数据库。每个数据所有者独立库/账号；禁止跨服SQL，协作走RPC。

框架与游戏模块分离。JSON为唯一数值制作源，公开子集派生给Unity/Cocos并带版本/hash，服务端私有字段不下发。ID、revision、金额、时间等64位值在JSON中用十进制字符串，货币用整数/固定单位；未知、null与缺省语义有协议说明，客户端不依赖表行顺序。坏配置拒绝，不静默回退旧表。

所有写命令有权限域、稳定操作号、内容摘要、expected revision和配置版本；相同ID相同内容返回持久回执，不同内容拒绝。事务中锁定/CAS权威状态、业务唯一键与命令回执，commit确认后才能成功。提交超时可能已发生，返回Unavailable/未知并以同号查询或重试，不更换ID或自动改expected revision。Redis不能是唯一资产账或支付回执。跨服任务需要持久outbox/inbox及幂等RPC；未实现不得用内存队列伪装可靠交付。

主动作连带触发多个同事务奖励时，逐项核对实际奖励接收方的操作号格式与唯一性合同。以父操作及稳定业务位置派生可重放的子身份，保留独立来源字段；不能将来源标签当作操作号，也不能让多个物件或奖励节点共用一个记录身份。父操作仍是提交和回执边界。使用正式启用的奖励/经济策略验证多项连锁、纯货币与实物、存储失败回滚、同号重试和重启；关闭新策略的旧夹具通过不代表当前生产路径已验。

配置版本由内容哈希派生，不手工维护一个长期不变的版本号；存档记录 schema 版本并提供逐级迁移函数，配置变化既能被检出，也不会让旧档一律失效。大单表按模块拆分，CI/测试校验 schema 与 hash 一致。

高频操作的本地预测、批量提交或同步确认由产品权威状态合同决定，不设通用“每N步”策略。需要预测时明确服务器校验、拒绝/回滚、断线及重试；缺少这些能力不能默认乐观更新。经济事件必须经权威事务确认后记为已完成，客户端表现先行不能成为资产事实。

六类服务保留独立进程/容器和数据所有权；开发期可共用部署环境，不据此合并服务边界或新增一套共享栈。未实现的chat/billing等能力显式Unavailable，不伪造成功；更新按实际受影响服务执行。部署使用声明式compose与版本化迁移，服务升级和数据迁移按本次授权处理。

运行底座具备显式secret引用、有限body/队列/并发、deadline/取消、稳定错误、健康状态、退出边界；日志不带token或SQL凭据。鉴权上下文由login校验，路由不授予写权限。生产内部TLS、外部HTTPS/WSS、会话/节点隔离及密钥轮换按实际部署实现，模板未实现项不是自动批准使用不安全降级。

Unity/Cocos Services适配共用HTTP JSON；Gameplay先持久pending后发送，异常保留同号内容，销毁/会话切换拒绝迟到结果。新命令同步核对客户端分类、已保存pending校验、目标运行时的实际序列化字段和服务端外部合同；仅服务端实现或按钮回调通过仍可能无法发包。零奖确认也要带完整目标和版本身份，报价上限等数值按对应命令严格验证，不为新增字段放宽其他命令。兼容已持久请求时保留原操作号和内容，不清pending或换号掩盖编码错误。客户端渲染失败不重发业务。接口示例、替代序列化器和服务端形状检查分别记录，不能代替各引擎的真实网络/存档验收。

脚手架与旧生成器见 [server_go_project 脚手架](#server_go_project-脚手架)。不要将模板生成当服务实现；实际 MySQL 提交/回读、同号重试、未知结果与真实客户端接入分别核验。任何本地栈只能使用新身份并清理本次身份，不重启现有服务或部署公网。

## server_go_project 脚手架

`grea server server-go-project --output <新目录> [--game <key>] [--module <Go 模块路径>]` 在一个全新的目录里生成引用框架的最小游戏服务端，并自动执行一次 `framework-sync`。生成的内容：

- `cmd/server`：唯一入口 `stack.Main`；
- `internal/game`：示例模块（计数命令与购买发货，替换为自己的命令）；
- `configs/local/server.json`：本地载荷模板；
- `configs/single.json` 和 `configs/distributed/gateway.json`：部署示例，其余五个角色的配置照样补齐；
- 一条在本地形态上运行框架端到端场景的测试。

生成后离线执行 `go test ./...` 即可通过。这个入口只生成源码，不安装、不启动、也不部署任何服务；正式的身份和支付提供者由项目按类型名注册。

`grea server generate --spec <spec.json> --out <新目录>` 保留原来的参数，改为生成同一个脚手架。spec 只取 `game` 和 `modulePath` 两个字段。

框架之前的六进程种子已经删除。以下命令保留参数解析，但执行时返回 `SERVER_ACTION_RETIRED`，并说明替代方式：

| 已退役 | 替代方式 |
| --- | --- |
| `module-generate`、`module-plan` | 一个框架工程就是一个游戏模块；新增功能直接写成包，大规模迁移用 `rewrite-plan` |
| `compose-plan` | `grea server stack` |
| `migration-plan`、`migration-state` | 运行服务端二进制的 `check -config <file>`，它会列出各所有者待执行的迁移 |
| `migration-apply` | 运行服务端二进制的 `migrate -config <file>`；`stack.sh up` 会在启动服务前执行 |
| `runtime-inspect` | 探测网关的 `/healthz`；`stack.sh` 会等待它返回成功 |
| `build` | 二进制用 `grea server local-bundle --target linux/<arch>`，容器镜像用部署包里的 `build_image.sh` |

## 桌面本地开发服务

桌面本地模式可由客户端管理单个 Go 子进程。仅监听本机回环地址，为每个进程分配独立连接凭据，使用独立的开发存档路径，记录服务就绪和退出。项目按需要以 SQLite 落盘，事务确认后才向客户端返回成功。验收从真实界面发出请求，重启客户端和 Go 实例后读取同一存档。

`grea server build-local --project Server --package ./cmd/local --out Build/LocalServer` 使用当前主机的 Go 工具链构建一个已有的 main 包。也可用 `--package .` 指明模块根的 main 包。模块依赖从本机缓存读取，二进制、`build.json` 和按实际链接模块生成的 `THIRD_PARTY_NOTICES.txt` 写入新的输出目录；任一模块缺许可文件时构建失败。回执记录实际参与构建的模块源文件、目标平台、架构和二进制哈希。由项目把该制品接入自己的客户端，并运行目标 Player 验收。

`grea server verify-local-run --manifest scenario.json --trace requests.jsonl` 校验项目的本地 HTTP 测试服务回执。清单使用 `schemaVersion` 1，`steps` 按请求顺序声明唯一的 `id` 及 `response.status`。服务的 JSONL 以 `ready` 事件开始，包含 `contract` 为 `grea-local-http-fixture/1`、`schemaVersion` 1、IPv4 回环 `origin`、`manifestSha256` 和 `steps` 数量。每条通过测试凭据验证的请求记录一个 `request` 事件，包含 `outcome`、`status` 和适用的 `stepId`。`served` 按清单前进，包括预期的 HTTP 失败响应。末行 `stopped` 包含 `consumed` 和 `steps` 数量。

校验要求清单哈希、服务回执顺序、每个已响应步骤的状态码和关闭计数一致。协议定义的拒绝事件计入回执且不消耗步骤。日志不包含请求正文、查询参数或连接凭据。真实进程启动、客户端收包、业务状态和冷启动读回需要对应的运行证据。

原包提供客户端时，先从目标工程里的发布脚本和配置追到请求、应答、存档条件与奖励表。用户指定项目自行实现本地服务时，由项目实现缺失的权威运算。记录采用的来源字段、项目自行选定的算法和传输方式。可复查的原始资源和代码随工程完整交付，服务实现放在项目自己的开发目录。

分两次完成的业务可用同一持久标识关联生成结果与确认结算。开始操作时固定计算所用的阵容、配置和结果，确认时在一个事务内推进进度、发放资源并保存回执。引导保存点位于组中途时，同时保存已经完成的业务与下一步位置。从实际玩家入口分别验证待结算退出、发奖后重进和中途保存，核对重复请求后的库存、阵容、可操作界面及下一组触发条件。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Go | 服务端语言与工具链 | <https://go.dev/> |
| MySQL | Go 服务端数据存储 | <https://www.mysql.com/> |
| Docker / Compose | 服务端容器编排 | <https://www.docker.com/> |
| Google.Protobuf（C#） | Unity 客户端的 protobuf 运行时（3.34.1，BSD-3-Clause，按需从 NuGet 锁定安装） | <https://www.nuget.org/packages/Google.Protobuf> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。
