# Go 服务端六服框架

> **用途**：规定 Go 六服服务端的职责划分、事务与协议要求，以及 server_go_project 模板工具。  
> **何时阅读**：开发或迁移自有 Go 服务端时阅读。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `grea server generate` | 模块命令 | 见命令帮助 |
| `grea server server-go-project` | 模块命令 | Generate the finite Go six-role, MySQL/Redis development example; never deploy. |

## 六服职责与事务

正式路线为Go：gateway外部HTTPS/JSON或WSS接入，chat聊天，server权威玩法事务，login身份会话，world节点/路由和跨服协调，billing订单与验签后幂等发货。内部统一gRPC/Protobuf；只用MySQL持久化、Redis缓存，Docker部署，不新增MQ/注册中心或其他数据库。每个数据所有者独立库/账号；禁止跨服SQL，协作走RPC。

框架与游戏模块分离。JSON为唯一数值制作源，公开子集派生给Unity/Cocos并带版本/hash，服务端私有字段不下发。ID、revision、金额、时间等64位值在JSON中用十进制字符串，货币用整数/固定单位；未知、null与缺省语义有协议说明，客户端不依赖表行顺序。坏配置拒绝，不静默回退旧表。

所有写命令有权限域、稳定操作号、内容摘要、expected revision和配置版本；相同ID相同内容返回持久回执，不同内容拒绝。事务中锁定/CAS权威状态、业务唯一键与命令回执，commit确认后才能成功。提交超时可能已发生，返回Unavailable/未知并以同号查询或重试，不更换ID或自动改expected revision。Redis不能是唯一资产账或支付回执。跨服任务需要持久outbox/inbox及幂等RPC；未实现不得用内存队列伪装可靠交付。

主动作连带触发多个同事务奖励时，逐项核对实际奖励接收方的操作号格式与唯一性合同。以父操作及稳定业务位置派生可重放的子身份，保留独立来源字段；不能将来源标签当作操作号，也不能让多个物件或奖励节点共用一个记录身份。父操作仍是提交和回执边界。使用正式启用的奖励/经济策略验证多项连锁、纯货币与实物、存储失败回滚、同号重试和重启；关闭新策略的旧夹具通过不代表当前生产路径已验。

配置版本由内容哈希派生，不手工维护一个长期不变的版本号；存档记录 schema 版本并提供逐级迁移函数，配置变化既能被检出，也不会让旧档一律失效。大单表按模块拆分，CI/测试校验 schema 与 hash 一致。

高频操作的本地预测、批量提交或同步确认由产品权威状态合同决定，不设通用“每N步”策略。需要预测时明确服务器校验、拒绝/回滚、断线及重试；缺少这些能力不能默认乐观更新。经济事件必须经权威事务确认后记为已完成，客户端表现先行不能成为资产事实。

六类服务保留独立进程/容器和数据所有权；开发期可共用部署环境，不据此合并服务边界或新增一套共享栈。未实现的chat/billing等能力显式Unavailable，不伪造成功；更新按实际受影响服务执行。部署使用声明式compose与版本化迁移，服务升级和数据迁移按本次授权处理。

运行底座具备显式secret引用、有限body/队列/并发、deadline/取消、稳定错误、健康状态、退出边界；日志不带token或SQL凭据。鉴权上下文由login校验，路由不授予写权限。生产内部TLS、外部HTTPS/WSS、会话/节点隔离及密钥轮换按实际部署实现，模板未实现项不是自动批准使用不安全降级。

Unity/Cocos Services适配共用HTTP JSON；Gameplay先持久pending后发送，异常保留同号内容，销毁/会话切换拒绝迟到结果。新命令同步核对客户端分类、已保存pending校验、目标运行时的实际序列化字段和服务端外部合同；仅服务端实现或按钮回调通过仍可能无法发包。零奖确认也要带完整目标和版本身份，报价上限等数值按对应命令严格验证，不为新增字段放宽其他命令。兼容已持久请求时保留原操作号和内容，不清pending或换号掩盖编码错误。客户端渲染失败不重发业务。接口示例、替代序列化器和服务端形状检查分别记录，不能代替各引擎的真实网络/存档验收。

生成器的六服样例、隔离栈命令与明确未实现能力见 [Go六服模板工具](#server_go_project-模板工具)。不要将模板生成当服务实现；实际 MySQL 提交/回读、同号重试、未知结果与真实客户端接入分别核验。任何本地栈只能使用新身份并清理本次身份，不重启现有服务或部署公网。

## server_go_project 模板工具

`grea server server-go-project` 生成基础源码模板；`grea server generate` 按显式 spec 生成服务候选。这两个入口的输入和输出不同。模板生成不安装、编译或启动实际服务。

`grea server server-go-project --output new-server` 写入全新目录。模板位于 `tools/server-go/template`，使用虚构 Signal 奖励业务；六个入口为 gateway、chat、server、login、world、billing。它不包含真实支付；完整服务边界以[Go六服与事务](#六服职责与事务)为准。

Go 1.26.2及go.mod/go.sum固定依赖。生成的api/game.pb.go/game_grpc.pb.go由本例IDL和具名protoc插件产生；重新生成使用protoc-gen-go 1.36.12、protoc-gen-go-grpc 1.6.2与系统protoc。编译各入口或统一`go build -o bin/role ./cmd/role`；Docker需`CGO_ENABLED=0 GOOS=linux GOARCH=arm64`或按目标架构设置，不能把macOS二进制放入Linux镜像。

显式准备隔离栈：`python3 stack.py prepare --name grea-<unique-run> --port <unused-loopback-port>`；会在新.local生成仅本栈凭据、MySQL初始化SQL、compose.json及身份。随后`python3 stack.py config/up/status/down`。只允许grea-身份，down仅清理该Compose项目自己的卷和容器。镜像digest在stack.py固定；自有Go镜像按运行名隔离。最大资源约1GiB/1.1CPU，唯一对外端口绑定loopback。源码不含可用凭据，.local不可提交/分发。

这是显式development HTTP/内部私网gRPC样例；入口拒绝非development模式，生产TLS/身份、WSS、渠道验签、owner迁移、outbox/inbox和跨玩家分布式业务尚未实现。它们不是当前样例验证通过的暗示，不能直接对公网开放。

HTTP：POST /v1/login传credential返回sessionId；其余/v1/state、command、chat、order从Authorization Bearer取得会话，不接受body伪造身份。命令含operationId/expectedRevision/action/configVersion。64位数字走ProtoJSON十进制字符串。clients目录给Unity/Cocos适配及恢复语义，自有测试可持久化后重开并同号重试；无真实客户端实测时必须明确标记。

浏览器适配：development网关只允许GREA_BROWSER_ORIGIN声明的精确Origin（默认http://127.0.0.1:7456），支持Authorization/Content-Type预检，其他Origin拒绝。按实际Creator预览Origin配置，不能使用通配符绕过。跨配置版本的历史pending迁移、会话撤销和生产身份兼容窗口尚需产品明确实现，不从本固定版本示例推断完成。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Go | 服务端语言与工具链 | <https://go.dev/> |
| MySQL | Go 服务端数据存储 | <https://www.mysql.com/> |
| Docker / Compose | 服务端容器编排 | <https://www.docker.com/> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。
