# 第三方依赖与许可边界

GREA 自有代码与文档采用 [MIT](LICENSE)。第三方依赖保留各自许可证；MIT 不重新授权 Unity、Spine、游戏包、素材、源码或供应方工具。只处理自己拥有或获准分析的输入。

公开仓库只分发通用源码、流程、测试与接入说明。第三方二进制、安装副本、UPM 快照、插件包、Spine vendor 源码和项目派生解析器不随 Git 分发。已有本机副本可以继续使用，但其存在不等于获得再分发许可。

## 插件与运行时

通用插件使用用户环境中的 uv，由 uv.lock 锁定 Python 包。按需获取的原生工具遵循各自的许可证，版本、来源和可用制品见 [providers.lock.json](providers.lock.json)。上游归档的原始许可随安装内容保留。Unity CLI 和 Editor 遵循 Unity 条款。

网页版构建用 uv.lock 安装的 [Brotli](https://github.com/google/brotli) 计算压缩后体积。

ARM64 方法恢复通过 uv.lock 安装 Capstone 和 pyelftools，分别用于指令解码与 ELF 解析。两者的来源与许可见 [Capstone](https://github.com/capstone-engine/capstone) 和 [pyelftools](https://github.com/eliben/pyelftools)。

## 可选提供方

| 能力 | 官方来源 | 接入方式 |
| --- | --- | --- |
| Unity 资产提取 | [AssetRipper](https://github.com/AssetRipper/AssetRipper) | GREA 下载匹配宿主的锁定归档并校验 SHA-256 |
| IL2CPP 分析 | [Cpp2IL](https://github.com/SamboyCoding/Cpp2IL)、[Il2CppDumper](https://github.com/Perfare/Il2CppDumper)、[Il2CppInspectorRedux](https://github.com/LukeFZ/Il2CppInspectorRedux) | 通过相应 ID 安装或按需获取，保留上游许可 |
| ARM64 行为差分 | [Unicorn](https://github.com/unicorn-engine/unicorn) | 使用隔离的锁定 Python 包，按需安装；托管对照由 .NET 8 编译运行 |
| 托管代码分析 | [ILSpy](https://github.com/icsharpcode/ILSpy) | 从 NuGet 安装固定版本的 ilspycmd |
| .NET | [.NET](https://dotnet.microsoft.com/download) | 安装工具所需版本；本仓库不携带运行时 |
| Android 取证 | [Android SDK](https://developer.android.com/tools)、[scrcpy](https://github.com/Genymobile/scrcpy)、[Frida](https://github.com/frida/frida) | 按设备与系统安装；登记版本，显式授权实际操作 |
| Spine | [官方 runtimes](https://github.com/EsotericSoftware/spine-runtimes)、[许可条款](https://esotericsoftware.com/spine-runtimes-license) | GREA 标准为 spine-unity 4.3，运行时源码由用户自行取得并放在本机 `.private/providers/spine/Spine43`（不随 Git 分发）；4.1 本地构建说明见 [Spine 4.1](tools/unity/spine/Spine41/README.md) |
| Unity 包 | [Unity Package Manager](https://docs.unity3d.com/Manual/Packages.html) | 按目标项目 manifest/lock 解析，私人备份不公开 |
| 系统工具 | [工具目录](plugin/skills/grea/references/外部工具与第三方依赖.md) | 使用官方安装渠道；不把某台主机的安装复制成产品默认依赖 |

使用 [providers.example.json](providers.example.json) 配置同一个工具 ID 的本机命令，并通过 `GREA_PROVIDERS` 指定配置文件。该配置受信任且可执行，不从待分析游戏包自动加载。保留版本、来源、哈希和许可证；本仓库不会自动下载或接受供应方条款。

`unity-export-assets`、`webgl-xxtea-decrypt` 仅保留兼容 ID：它们原有的项目派生实现不公开，使用者须显式提供自己的适配器。缺失依赖返回 unavailable，不能仅凭包装脚本存在判断已安装。

## 设计参考

[UPSTREAM.json](UPSTREAM.json) 记录 REA 架构参考与 MCP SDK 来源。REA 用于设计研究，未复制其引擎实现。新增第三方源码前必须独立核对来源、许可和通知保留要求，不能只修改署名后纳入 MIT。

自动安装的依赖保存在用户目录 `~/.grea`，可用 `GREA_TOOLS_HOME` 指定其他位置。目录约定见 [安装说明](docs/安装与平台.md)；它们均不随公开包分发。

AssemblySanitizer 使用 [Mono.Cecil 0.11.6](https://github.com/jbevain/cecil)（MIT）；通过 NuGet 恢复，保留其许可通知。

## 可选静态解析与元数据依赖

- Acorn 8.15.0，MIT；npm 固定版本及完整性见 tools/cocos/package-lock.json。来源 https://www.npmjs.com/package/acorn/v/8.15.0 。只用于 AST 解析，不执行输入 JS；node_modules 不随 Git 或 Python 核心插件分发。
- TypeScript 编译器按 `tools/cocos/package-lock.json` 锁定为 6.0.3，使用 Apache-2.0 许可。整包导出用本机 Creator SDK 的声明文件查询成员签名、重载和位置。SDK 声明由使用者的 Creator 安装提供。[Microsoft TypeScript](https://github.com/microsoft/TypeScript)
- Mono.Cecil 0.11.6，MIT；官方 NuGet 包元数据声明该许可，固定内容哈希见 tools/unity/assembly-audit/packages.lock.json。来源 https://www.nuget.org/packages/Mono.Cecil/0.11.6 。只读 DLL 元数据；.NET SDK、Cecil 二进制与本机构建输出不随源码分发，未来分发二进制需一并保留上游许可。
- Cocos 引擎参考文件和原游戏代码/素材仅为私有协议研究输入，不复制进上述实现、公开 fixtures、运行时或插件。解析器为独立实现，不重新授权来源代码。

FairyGUI 界面包的格式、布局和缓动规则参照 [FairyGUI-unity](https://github.com/fairygui/FairyGUI-unity) 提交 `8cc8f214cca79685532eef13372d0a4f74acdf08`（MIT，Copyright (c) 2015 fairygui.com）独立实现。许可原文见 [fairygui-MIT.txt](licenses/fairygui-MIT.txt)。FairyGUI 的源码和二进制不随 GREA 分发，也不进入转换出的工程。

有限制作链使用已锁定的 Pillow 处理自有/授权图片，Unity Editor API 创建原生资产；没有新增 Spine runtime 分发。Spine 页闭包检查不建立运行时授权，匹配来源与适用许可应另核验，见 [制作边界](plugin/skills/grea-develop/references/Unity工程生成与制作工具.md)。


资源制作brief/来源字段与联系表方法参考[awesome-gamedev-agent-skills](https://github.com/gamedev-skills/awesome-gamedev-agent-skills)固定commit `38a4c2500eeb5ff9ac084336b8f66108069d2f8d`，Apache-2.0。选用范围与独立改写见[来源记录](UPSTREAM.json)，保留[LICENSE](licenses/awesome-gamedev-agent-skills/LICENSE)和[NOTICE](licenses/awesome-gamedev-agent-skills/NOTICE)。没有运行其安装器或复制Python工具；GREA检查器保留自身边界及色数上限修正。


## 示例游戏的字体

`examples/firefly-ferry` 带有 Noto Sans SC 的两个子集（字重 500 和 800），来自 [Google Fonts](https://github.com/google/fonts/tree/main/ofl/notosanssc)，采用 SIL Open Font License 1.1，Copyright 2014-2021 Adobe。子集只含游戏用到的字符，已改名为 Ferry Sans，许可原文见 [OFL.txt](examples/firefly-ferry/Project/Assets/Game/Content/Fonts/OFL.txt)。由它们制作的子集仍须使用同一许可。

`examples/tide-toys` 带有同一字体的两个子集（字重 600 和 900），来源和许可相同，已改名为 Tide Sans，许可原文见 [OFL.txt](examples/tide-toys/Project/assets/common/fonts/OFL.txt)。

两个示例游戏的图片、音乐和音效都是 AI 按文字提示生成的，部分简单图形由脚本绘制，没有使用第三方素材或参考文件；声音经过剪辑、混音和响度调整。音乐和音效已取得随本仓库公开分发的许可；要把声音文件单独用到别的项目，请自行确认许可。

## 文档网站

`website/` 用 [Astro](https://github.com/withastro/astro) 7.5.2 和 [Starlight](https://github.com/withastro/starlight) 0.43.3 把 `docs/` 生成网站，站内搜索是 [Pagefind](https://github.com/Pagefind/pagefind) 1.6.0，流程图由 [Mermaid](https://github.com/mermaid-js/mermaid) 13.0.0 绘制，四者都是 MIT 许可。它们和各自的依赖由 `website/package-lock.json` 锁定，生成网站时从 npm 下载，源码不随 Git 和插件分发，GREA 的命令也不使用它们。生成的网页里包含 Starlight、Pagefind 和 Mermaid 的脚本。

## Go 服务器框架

`tools/server-go/framework`（Go 模块 `github.com/konanw/GREA/tools/server-go/framework`）的依赖由 `go.mod`/`go.sum` 固定，构建时从 Go 模块代理获取，源码不随 Git 分发。下表列出编译进框架二进制的模块（`go list -deps ./...` 去掉测试依赖），许可证按模块缓存中的许可文件核对：

| 模块 | 版本 | 许可 |
| --- | --- | --- |
| github.com/go-sql-driver/mysql | v1.10.0 | MPL-2.0 |
| google.golang.org/grpc | v1.83.2 | Apache-2.0 |
| google.golang.org/genproto/googleapis/rpc | v0.0.0-20260526163538-3dc84a4a5aaa | Apache-2.0 |
| google.golang.org/protobuf | v1.36.12 | BSD-3-Clause |
| modernc.org/sqlite（内含 SQLite，公有领域） | v1.62.0 | BSD-3-Clause |
| modernc.org/libc、mathutil、memory | v1.80.1、v1.7.1、v1.12.1 | BSD-3-Clause |
| github.com/redis/go-redis/v9 | v9.23.0 | BSD-2-Clause |
| github.com/gorilla/websocket | v1.5.3 | BSD-2-Clause |
| github.com/gofrs/flock | v0.13.2 | BSD-3-Clause |
| github.com/google/uuid | v1.6.0 | BSD-3-Clause |
| filippo.io/edwards25519 | v1.2.0 | BSD-3-Clause |
| github.com/remyoudompheng/bigfft | v0.0.0-20230129092748-24d4a6f8daec | BSD-3-Clause |
| golang.org/x/net、sys、text | v0.64.0、v0.50.0、v0.44.0 | BSD-3-Clause |
| github.com/cespare/xxhash/v2 | v2.3.0 | MIT |
| github.com/dustin/go-humanize | v1.1.0 | MIT |
| github.com/mattn/go-isatty | v0.0.24 | MIT |
| github.com/ncruces/go-strftime | v1.1.0 | MIT |
| go.uber.org/atomic | v1.12.0 | MIT |

游戏服务端二进制（包括随客户端打包的本地形态）由项目自行分发，分发时须附带上述许可通知；`grea server build-local` 在输出目录生成 `THIRD_PARTY_NOTICES.txt`，内容按二进制实际链接的模块逐项收录许可全文。go-sql-driver/mysql 采用 MPL-2.0，按文件生效：未修改时引用上游源码地址即可；如果修改了它的文件，须公开修改后的这些文件。协议生成工具 protoc、protoc-gen-go、protoc-gen-go-grpc 由 [providers.lock.json](providers.lock.json) 按需获取，不随仓库分发。

## Unity 服务器客户端

`tools/unity/server-client/com.grea.server-client` 只包含 GREA 自有源码和由 protoc 生成的消息代码。它依赖的两个库由 `grea server unity-client` 按 providers.lock.json 从 NuGet 下载、校验 SHA-256 后装入目标项目，不随 Git 分发：

- [Google.Protobuf 3.34.1](https://www.nuget.org/packages/Google.Protobuf/3.34.1)，BSD-3-Clause。
- [System.Runtime.CompilerServices.Unsafe 4.5.3](https://www.nuget.org/packages/System.Runtime.CompilerServices.Unsafe/4.5.3)，MIT（.NET Foundation）。

随游戏发布时须保留这两个库的许可通知。

## 网页场景

`grea asset web-scene-read` 读取使用者自己的 three.js 页面，不携带也不下载 three.js。`src/grea/development/web_scene/shader.js` 里和 three.js 内置着色片段同名的几段，按 [three.js](https://github.com/mrdoob/three.js)（MIT，Copyright © 2010-2026 three.js authors）的公式写成，使读出的画面一致。

## JavaScript 行为对照测试

TC39 Test262 的测试和 harness 保留原始字节和版权声明。维护仓库的 `tests/recovery/code/js/test262/manifest.json` 记录选取文件的上游 Git 修订和 SHA-256，完整许可随插件提供。[Test262 许可](licenses/test262/LICENSE) · [上游项目](https://github.com/tc39/test262)

Jint 4.18.0 采用 BSD-2-Clause 许可，通过 NuGet 按需恢复，用作独立的 .NET JavaScript 测试实现。[Jint](https://github.com/sebastienros/jint)
