# GREA 生命周期与当前执行计划

本文件是 GREA 产品唯一计划。本消费者开发工作树从 `v1.2.0` 建立，按实际 Unity 工程开发、Mac App 构建和运行中遇到的共因维护通用工具。具体游戏任务、路径和证据由项目自己的 PLAN 维护；下方已完成批次按原身份保留。工具、项目采用、Player 运行与发布分别验收。

## 压缩后从这里接续

先读下方 `activeImplementationTask`；为空时读取 `lastCompletedImplementationTask` 指向的批次及其 `resume`，核对同批交付清单和项目采用回执。GREA 单仓维护 source、prefab、asset、code、project 等执行模块。下文既有任务 ID、生产者及项目采用回执按原身份复用。按最新用户范围，B02 正式采用只验WASM 样本工程；JS 样本工程四页视觉结论独立保留。

```manager-task-view
{
  "schemaVersion": 1,
  "projectId": "grea",
  "updatedAt": "2026-11-16",
  "authority": "canonical-plan-owner; module unfinished tasks consolidated into this GREA source",
  "currentVersion": "1.2.2",
  "currentStage": "v1.2.2 本地安装包修复。完整 ZIP 内含 GREA 运行代码。v1.2.1 已发布于 becf5fad。v1.2.0 基线：两条消费者分支已并入；JS 草稿全量零错误编译（运行期全局环境与语言库），WASM 候选集声明闭包命令已交付并在真实 Unity Editor 中整体编译与执行；资源引用审计可覆盖十万级资产工程并区分缺失引用。宿主引擎绑定、来源资源转换覆盖率、候选体缺口与 Player 验收仍开放。",
  "commandArchitecturePilot": {
    "scope": "prefab intake-plan；B02 的采用、回滚和静态验证保持各自的入口",
    "status": "历史试点已完成；全模块推广与当前验收见 grea:T-command-architecture，原试点证据保持。",
    "design": "proposals/design/command-architecture.md",
    "evidence": ".private/cmd-pilot/comparison.json",
    "verification": "292 个公开动作目录一致；公共参数、请求文件、旧阶段 CLI、真实 stdio MCP 产出同一 SHA，候选与目标内容哈希保持；切换前后计划仅 implementationSha256 不同。工程与命令回归 719 passed、10 skipped、300 subtests passed。"
  },
  "activeImplementationTask": null,
  "releases": [
    {
      "id": "grea:R2026.10.27-maintenance",
      "title": "GREA 2026.10.27 同版本地维护",
      "version": "2026.10.27",
      "workflowStatus": "in_progress",
      "description": "源码和插件声明版本保持2026.10.27；fixed provider为独立精确候选，非GREA新发布版本。已完成当前入口维护，外部消费和兼容入口统一退役仍分属项目owner/运维；无新增发布安装授权。",
      "acceptanceCriteria": [
        "既有工具ID及阶段门保持，精确provider绑定与受影响入口检查有证据",
        "迁移保留WIP/Git与历史锁，源CLI/MCP及五技能在新根可用",
        "不以本地绑定、consumer静态采用或迁移通过冒充完整产品/新发布验收"
      ],
      "sourceRefs": [
        "pyproject.toml:project.version",
        "plugin/version.json:version",
        ".private/coordination/myprojects-migration-20261103/migration-verification.json"
      ],
      "versionKind": "historical_compatibility"
    },
    {
      "id": "grea:R1.0.0",
      "title": "GREA v1.0.0 正式收口",
      "version": "1.0.0",
      "workflowStatus": "done",
      "description": "正式v1.0.0于2026-11-04T07:39:13Z发布，main/tag源码16996f4；双平台完整ZIP与审核字节一致，8资产SHA/组件锁/5Skill图标及tag/Release已完整回读。原根WIP保全，未更新游戏/全局/活跃插件。",
      "acceptanceCriteria": [
        "两平台完整插件包/许可证/图标/版本/精确依赖一致",
        "从打包制品隔离安装，公开CLI/MCP代表链和拒绝护栏实际通过",
        "明确平台/静态/动态/视觉/Player支持边界，Windows原生以CI实际结果为准",
        "先发组件、更新最终hash后发GREA，回读tag/Release/下载SHA"
      ],
      "sourceRefs": [
        "Manager/decisions/20261104-toolchain-stable-release/PLAN.md",
        ".private/releases/v1.0.0/published-readback-index.json"
      ]
    },
    {
      "id": "grea:R1.1.0",
      "title": "GREA v1.1.0：JS 样本工程四页与WASM 样本工程全量静态Prefab工具交付",
      "version": "1.1.0",
      "workflowStatus": "in_progress",
      "description": "本版必交两批实际工具恢复与消费者采用，先JS 样本工程四活动收口，再WASM 样本工程全部有源静态Prefab；全部状态只在GREA维护，总监实际验收。未达到两批出口不得标v1.1完成。既有公共能力及二进制任务保留真实状态；binary仍暂停后置。",
      "acceptanceCriteria": [
        "JS 样本工程四活动完整页及必要子Prefab由grea-recovery程序成组恢复；字体/布局/组件/图片/引用共因修入工具，grea-development实际采用，四页同版本画面对照和相关既有绑定通过。",
        "JS 样本工程收口后，grea-recovery程序核WASM 样本工程完整有源分母/嵌套根/依赖，批量产真实Prefab并全量原生静态检查；代表视觉单列，grea-development采用，缺源/纯动态缺口明确。",
        "两批均由总监独立验收；IR/报告/文件数量/源测试/保存单项通过不能替代采用与完整验收。",
        "消费者固定交付/采用/结束条件与运行时责任一致",
        "仅适配已交且确有缺口的有限公开合同",
        "相关消费者有限验证通过，未验/无适用性明确",
        "先Mac后Windows独立编译身份/搬迁/代表流程验收",
        "新GREA公开源码及完整包只含已审模块二进制和明确helper白名单，旧历史保持",
        "审计整改与正式采用按固定身份经总监和 Claude CLI 独立双审放行。grea-recovery 已获准在途的静态批次沿现有作业完成。"
      ],
      "sourceRefs": [
        "Manager/decisions/20261104-product-driven-tooling/PLAN.md",
        "../../Manager/decisions/20261104-grea-unified-v110-tasks/PLAN.md"
      ],
      "candidateVersion": "1.1.0.dev2",
      "requiredTaskIds": [
        "grea:T-js-sample-four-activity-bulk",
        "grea:T-wasm-sample-bulk-static-prefabs",
        "grea:T-grea-recovery-audit-remediation-dual-review",
        "grea:T-js-sample-grea-recovery-visual",
        "grea:T-js-sample-grea-recovery-bindings",
        "grea:T-js-sample-grea-development-target-rewrite"
      ]
    },
    {
      "id": "grea:R1.2.0",
      "title": "GREA 1.2.0 架构整改开发线",
      "version": "1.2.0",
      "workflowStatus": "in_progress",
      "description": "v1.2.0.dev1 自 v1.1.0.dev2（含 codex/js-sample-recovery 合并）切出，承载整改方案的架构重构；不改变恢复算法、检查点签名与公开命令合同。",
      "acceptanceCriteria": [
        "整改方案 §3.5 各步验收逐项记录",
        "公开命令目录与恢复阶段签名保持，全量回归不新增失败"
      ]
    }
  ],
  "tasks": [
    {
      "id": "grea:T-bundled-plugin-install",
      "title": "GREA 1.2.2 完整安装包可从空缓存启动",
      "workflowStatus": "done",
      "ownerSessionId": "01a1e3a6-0eb3-7f83-9ba1-7f31daa9b93b",
      "archivedSessionId": "01a1c47b-bb83-70f0-81aa-7c26af663fa3",
      "description": "v1.2.1 正式包缺少运行模块，首启依赖私库。完整包从 ZIP 加载同一提交的 GREA 模块、Schema 与模板。",
      "resume": "从干净提交运行 scripts/build_plugin.py。macOS 空缓存安装与四项默认工具离线探测通过，真实 Codex 回读 5 个技能和 22 项工具。Linux ARM64 容器无 Git、系统编译器和预装 SDK，从 ZIP 安装到含空格路径，在断网的新容器中重启、加载 UnityPy 原生扩展、调用四项默认工具并用 MCP 完成文件复制。Windows 本次待原生 CI 验证。GitHub 现有正式版为 v1.2.1，基线 becf5fad。上次游戏能力交接见 grea:T-recovered-script-compilation。"
    },
    {
      "id": "grea:T-migration-entry-20261103",
      "title": "迁移GREA源码、技能和当前固定provider入口",
      "primaryReleaseId": "grea:R2026.10.27-maintenance",
      "workflowStatus": "done",
      "description": "新根入口与重启后原会话执行器已验证；版本未升级。整个工作区旧别名退役不在本项完成声明内。",
      "acceptanceCriteria": [
        "116项迁前WIP及HEAD/refs保持；只做定点路径修复",
        "新根CLI/MCP及fixed29 readiness通过，五技能副本一致",
        "fixed31/fixed29/dev7另建同版新锁，旧锁原字节保留",
        "重启后cwd/realpath/Git顶层及唯一临时文件写读删成功"
      ],
      "blockerIds": [],
      "sourceRefs": [
        ".private/coordination/myprojects-migration-20261103/migration-verification.json",
        ".private/coordination/myprojects-migration-20261103/post-restart-executor-check.json"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:T-qa8-fixed31-binding",
      "title": "交付屏外纯移动修正的QA八路固定绑定",
      "primaryReleaseId": "grea:R2026.10.27-maintenance",
      "workflowStatus": "done",
      "description": "fixed31仅QA8已直接交JS 样本工程；intake保持fixed29。GREA绑定验收完成，项目新QA Player的运行结论不由本项推定。",
      "acceptanceCriteria": [
        "精确producer/package入口pin通过，143运行文件与13索引pin一致",
        "20合同检查通过，19定向原生及未变矩阵按范围复用",
        "保留按钮/拖动/键盘/未知状态接管保护，交付消费者准确配对入口"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "validation/development/grea-development-fix31-qa8-integration-20261103.json",
        ".private/coordination/myprojects-migration-20261103/migration-verification.json:bindings"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:T-compatibility-retirement-handoff",
      "title": "等待统一确认旧路径消费者重绑后退役兼容入口",
      "primaryReleaseId": "grea:R2026.10.27-maintenance",
      "workflowStatus": "blocked",
      "description": "GREA已交迁移配对；旧27/30事务和AppSupport历史身份有旧路径，不能由GREA自行删除运维临时别名。仅等待实际消费者/运维统一收口，不新增巡检或产品复验。",
      "acceptanceCriteria": [
        "运维确认受影响会话、工具和历史事务路径均可脱离旧别名",
        "由运维执行统一退役；GREA仅处理新发现的自身入口问题"
      ],
      "blockerIds": [
        "grea:B-ops-old-alias"
      ],
      "sourceRefs": [
        ".private/coordination/myprojects-migration-20261103/migration-verification.json:remaining_old_consumers"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:T-build-provider-readiness-20261103",
      "title": "修复显式固定provider readiness并交付同版构建入口",
      "primaryReleaseId": "grea:R2026.10.27-maintenance",
      "workflowStatus": "done",
      "description": "JS 样本工程真实unity.plan已通过；显式grea-recovery锁保留全部身份门禁，build使用fixed17、QA保持fixed31。仅计划通过，不签编译或产品验收。",
      "acceptanceCriteria": [
        "16项定向测试、真实固定锁漂移拒绝及QA工程错用拒绝通过",
        "真实产品请求由fixed17执行unity.plan返回executed=true/ok",
        "旧锁/包身份保留，无升级/全局安装/Unity启动"
      ],
      "blockerIds": [],
      "sourceRefs": [
        ".private/build-provider-repair-20261103/delivery-index.json"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:T-stable-release-pack",
      "title": "保全WIP并整理正式候选及双平台分发",
      "primaryReleaseId": "grea:R1.0.0",
      "workflowStatus": "done",
      "description": "最终main16996f4：发布分支和main的源码CI/双平台dryrun四轮通过，五Skill图标/包身份闭包通过，完整双平台包已由原生CI安装验收；最终索引已交总监。",
      "acceptanceCriteria": [
        "隔离worktree和WIP快照",
        "公开树审计与版本/文档/许可证一致",
        "完整平台候选包精确索引"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "Manager/decisions/20261104-toolchain-stable-release/PLAN.md"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:T-stable-combination-acceptance",
      "title": "隔离安装并验收恢复到采用的CLI/MCP组合",
      "primaryReleaseId": "grea:R1.0.0",
      "workflowStatus": "done",
      "description": "已核最终远端grea-recovery0.7/grea-development0.6 wheel同字节。完整候选隔离安装10项CLI/MCP、外部集成6项及最终双平台分发验收通过，静态/native/视觉/业务范围分列。",
      "acceptanceCriteria": [
        "精确组件候选从制品安装",
        "中性代表链实际调度/数据保护/partial拒绝语义",
        "无游戏写入/全局安装"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "Manager/decisions/20261104-toolchain-stable-release/PLAN.md"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:T-stable-release-publish",
      "title": "验后发布并回读正式制品",
      "primaryReleaseId": "grea:R1.0.0",
      "workflowStatus": "done",
      "description": "总监grea-publish-approved-08放行后，正常tag触发41793202524成功发布。远端v1.0.0/tag peel16996f4、manifest、两完整ZIP实下载SHA、8资产服务端digest、组件锁及5Skill图标闭包核验通过。",
      "acceptanceCriteria": [
        "总监候选核查",
        "组件先发布且最终hash入锁",
        "正常tag/Release及远端下载回读"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "Manager/decisions/20261104-toolchain-stable-release/PLAN.md",
        ".private/releases/v1.0.0/published-readback-index.json"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:T-product-tooling-methods",
      "title": "消费者驱动的固定交付与结束方法",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "done",
      "description": "独立开发worktree实修4份Skill文档，159文档/五技能闭包与隔离同步通过。",
      "acceptanceCriteria": [
        "绑定真实消费者及固定交付身份",
        "无第二执行器、全局切换或游戏重验",
        "方法通过不等于消费者采用"
      ],
      "blockerIds": [],
      "sourceRefs": [
        ".private/development/product-driven-20261104/first-batch-index.json"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:T-runtime-ownership",
      "title": "登记固定依赖实际运行时归属与退役条件",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "done",
      "description": "旧0.5恢复/成功构建复用；新0.7观测候选已部署至GREA明确保留、独立于开发/插件缓存的前缀并记录解释器/依赖/retention。旧0.5私有兼容仍保留，不假称已迁长期部署。",
      "acceptanceCriteria": [
        "绑定真实消费者及固定交付身份",
        "无第二执行器、全局切换或游戏重验",
        "方法通过不等于消费者采用"
      ],
      "blockerIds": [],
      "sourceRefs": [
        ".private/development/product-driven-20261104/first-batch-index.json"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:T-player-observation-adapter",
      "title": "接收grea-development公开观测合同并做最小适配",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "verification",
      "description": "固定grea-development0.7dev1与GREA保管运行时已交；WASM 样本工程实际公开normal/STOP/deadline三类结果、全部自有进程关闭及168文件after-check已回读。JS 样本工程相关QA合同兼容，新debug模式不适用。尚不扩大整版游戏视觉/性能；旧重复脚本退为薄调用按消费者自然安全点收口。",
      "acceptanceCriteria": [
        "绑定真实消费者及固定交付身份",
        "无第二执行器、全局切换或游戏重验",
        "方法通过不等于消费者采用"
      ],
      "blockerIds": [],
      "sourceRefs": [
        ".private/development/product-driven-20261104/first-batch-index.json",
        ".private/development/product-driven-20261104/grea-development070dev1-handoff-index.json",
        "../../Tools/grea-development/.private/product-driven-v0.7.0-20261104/lead-handoff.json",
        ".private/development/product-driven-20261104/grea-development070dev1-consumer-adoption-supplement.json"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "implementationModules": [
        {
          "module": "grea-development",
          "legacyTaskId": "grea-development:T-0.7.0-player-observation",
          "descriptionAtMigration": "先取WASM 样本工程46行封装和JS 样本工程现成QA约定，映射0.6 player.run/debug/qa.prepare-launch-collect。确有缺口才最小扩既有公开入口，使项目仅保留观测配置与业务断言。",
          "verificationAtMigration": null,
          "fixedDeliveryAtMigration": {
            "index": "../../Tools/grea-development/.private/product-driven-v0.7.0-20261104/candidate-delivery.json",
            "version": "0.7.0.dev1",
            "producer": "5a4d5599c7e37f373d31290e150d3ac2048b82a91aa7904a2adfe38a7572bb88",
            "wheelSha256": "706f2a5c35c6fd5d4ac5cee6c750932f49037ff1c1142d662b282c20a51cee30",
            "retainedRuntimeIndex": ".private/development/product-driven-20261104/grea-development070dev1-handoff-index.json"
          },
          "sourceRefs": [
            {
              "path": "../grea-development/.private/product-driven-v0.7.0-20261104/first-batch-index.json",
              "selector": "$"
            }
          ],
          "independentTaskAuthority": "removed; GREA task only",
          "sourceModuleRoot": "../grea-development"
        }
      ],
      "nextAction": "复用已交真实采用证据，由GREA统一收口剩余薄封装退役/总监验收，不再复制一份模块待办。"
    },
    {
      "id": "grea:T-grea-recovery-bounce-ruling-v2",
      "title": "按更正完整冷读裁定Bounce静态表示映射",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "done",
      "description": "纠正旧scalar0/keys1错误目标；独立核两来源完整签名冷读及8原件SHA，批准仅版本/字段/数值限定profile实现。grea-recovery完整根与候选采用仍待交，不计恢复完成。",
      "acceptanceCriteria": [
        "旧裁定原件保留并撤回误值",
        "更正签名及原件SHA核验，有界实施/拒绝条件书面交owner"
      ],
      "sourceRefs": [
        ".private/development/product-driven-20261104/particle-constant-ruling-v2.json"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "blockerIds": []
    },
    {
      "id": "grea:T-binary-provider-macos",
      "title": "GREA二进制模块身份与Mac独立分发验收",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "todo",
      "description": "用户最新先四页真实Prefab及采用，binary在安全点暂停新编译/打包/兼容扩展/Windows，保留已有源码/WIP/候选。两ownerMac任务已实际派发；grea-development稳定源首probe ARM64已编译/基础隔离CLI通过但不可安装，发现身份空map、worker、runpy、helper及cap envelope operationId波动5项，已由GREA有界裁定；GREA独立binary安装/pin WIP、稳定投影与拒源码fallback护栏，不代表Mac组合完成。 GREA适配源码1.1.0.dev2/ecbdd2a已本地提交，237相关检查通过；新完整包主动拒源码fallback。",
      "acceptanceCriteria": [
        "grea-recovery0.7/grea-development0.6稳定源码编译，非源码归档fallback",
        "实际Mach-O及全部资源SHA/capabilities/版本/来源锁定；旧Python模式不放宽",
        "独立搬迁/源码不可访问/代表链与拒绝/生命周期实际通过",
        "helper/模板/嵌套归档白名单边界核验；未验资源仍拒绝发布"
      ],
      "sourceRefs": [
        "Manager/decisions/20261104-grea-binary-distribution/PLAN.md",
        ".private/development/binary-distribution-20261104/binary-provider-contract-v1.json",
        ".private/development/binary-distribution-20261104/first-batch-index.json"
      ],
      "executionStatus": "paused_by_user",
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "implementationModules": [
        {
          "module": "grea-recovery",
          "legacyTaskId": "grea-recovery:binary-macos-standalone",
          "descriptionAtMigration": "用户已批准二进制分发，覆盖同日完整模块源码包选择；专用稳定工作树86d47f，模块子Agent只写隔离环境。Nuitka standalone实际Mach-O、可搬迁验证与嵌套源码审计；只本地候选交GREA。",
          "verificationAtMigration": null,
          "fixedDeliveryAtMigration": null,
          "sourceRefs": [
            ".private/development/binary-distribution-20261104/binary-provider-contract-v1.json"
          ],
          "independentTaskAuthority": "removed; GREA task only",
          "sourceModuleRoot": "../grea-recovery"
        },
        {
          "module": "grea-development",
          "legacyTaskId": "grea-development:T-mac-binary-distribution",
          "descriptionAtMigration": "按最新用户优先级在无编译/Editor/Player的安全点暂停。适配源码未提交，未生成新二进制；旧Unity DLL缺UNITY_EDITOR只含BuildFilter，不可分发，全部保留待明确恢复。",
          "verificationAtMigration": null,
          "fixedDeliveryAtMigration": null,
          "sourceRefs": [
            {
              "path": "../../Manager/decisions/20261104-grea-binary-distribution/PLAN.md",
              "selector": "MacARM64首包与源码分发边界"
            }
          ],
          "independentTaskAuthority": "removed; GREA task only",
          "sourceModuleRoot": "../grea-development"
        }
      ],
      "nextAction": "按用户先两批Prefab工具交付，binary保WIP暂停；不新增编译或打包。技术probe及helper/身份/worker等原缺口保留待明确恢复。",
      "blockerIds": [
        "grea:B-grea-development-B-binary-implementation-identity",
        "grea:B-grea-development-B-binary-worker",
        "grea:B-grea-development-B-binary-toolkit-runpy",
        "grea:B-grea-development-B-binary-helper-boundary",
        "grea:B-grea-development-B-binary-capabilities-hash"
      ]
    },
    {
      "id": "grea:T-binary-provider-windows",
      "title": "Mac通过后Windows x64原生编译及调用",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "todo",
      "description": "用户最新先四页真实Prefab及采用，binary在安全点暂停新编译/打包/兼容扩展/Windows，保留已有源码/WIP/候选。待Mac组合通过；仅允许无资源占用设计准备，不先并行构建。",
      "acceptanceCriteria": [
        "原生Windows构建/调用/搬迁身份与受影响代表链实际通过",
        "Unity/桌面未验明确单列"
      ],
      "sourceRefs": [
        "Manager/decisions/20261104-grea-binary-distribution/PLAN.md"
      ],
      "executionStatus": "paused_by_user",
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "blockerIds": []
    },
    {
      "id": "grea:T-binary-unified-publication",
      "title": "公开GREA源码与内部模块二进制统一发行",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "todo",
      "description": "用户最新先四页真实Prefab及采用，binary在安全点暂停新编译/打包/兼容扩展/Windows，保留已有源码/WIP/候选。已有用户按序验后发布授权；须先精确双平台候选/CI受控制品与新源码边界通过，不覆盖历史tag或当前固定链。",
      "acceptanceCriteria": [
        "公开树/全部嵌套制品无模块当前实现源码/pyc/生成C源或fallback",
        "私有构建向公开制品传递不泄凭据/源码/日志",
        "版本/完整包/能力锁/许可/下载SHA回读一致"
      ],
      "sourceRefs": [
        "Manager/decisions/20261104-grea-binary-distribution/PLAN.md"
      ],
      "executionStatus": "paused_by_user",
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "blockerIds": []
    },
    {
      "id": "grea:T-repository-version-branches",
      "title": "立即清理三仓库废弃分支并统一版本命名",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "done",
      "description": "GREA本地/远端仅v1.0.0、v1.1.0.dev2，默认v1.0.0。grea-recovery归并全部Unity/Cocos及0.7有效修复到v0.8.0.dev9/265a123，本地/远端仅单头且相同，默认已切。grea-development仅v0.6.0、v0.7.0.dev1，默认v0.6.0；dev本地保留旧历史合并b848，远端7b8453a，源码tree一致，历史未上传。三仓库旧非版本heads均删除，标签/固定制品保持。",
      "sourceRefs": [
        "../../Manager/decisions/20261104-grea-repository-cleanup/PLAN.md",
        ".private/development/repository-cleanup-20261104/branch-migration.json"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "blockerIds": []
    },
    {
      "id": "grea:T-repository-root-wip",
      "title": "收口旧根120未提交文件并统一当前开发工作区",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "done",
      "description": "根目录120文件已逐项处理：19已跟踪修改和13旧测试由新版覆盖；49消费者历史记录脱敏入Git 1c7e677后退休当前树；36无调用方维护脚本/日志直接删除；其余已在dev。现行计划由159KB收敛25KB并纳入开发线，根目录切到v1.1.0.dev2，git status无未提交文件。无全局安装或运行时修改。",
      "sourceRefs": [
        ".private/development/repository-cleanup-20261104/root-wip-classification.json"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "blockerIds": []
    },
    {
      "id": "grea:T-grea-recovery-audit-remediation-dual-review",
      "title": "grea-recovery通用审计整改及总监/Claude独立双审",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "verification",
      "priority": 0,
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "description": "dev27/51a5e90双审退修。单Sprite原生/严格冻结正例已复现。错误归属及矛盾启用状态仍可通过，已解决诊断被拒；入口和Creator/Mask契约需修。",
      "acceptanceCriteria": [
        "固定集成候选源码提交、工具版本/摘要、运行入口、A1–A8矩阵与关键差异一致",
        "未mock关键门正反例：缺组件/可见资源/错状态/哈希/引用/字段拒绝，合法imported与明确纯动态静态正例通过",
        "总监独立审查及Claude CLI独立审查同一固定字节，分歧复核完成；总监记录精确放行身份",
        "不伪造原生/视觉/Player结果；不强杀在途、不丢WIP、不恢复Cocos产品/发布或二进制",
        "双向核对源组件、所属Prefab/节点、角色、持久身份与呈现，显式合法共享通过",
        "公开verify和冻结按当前未解决证据统一判定，覆盖已解决、纯动态、图范围与两种冻结入口",
        "Unity 矩形Mask在导出时具可执行契约，原生保存重开核实。共享源身份与归属按Unity正反例验收。"
      ],
      "sourceRefs": [
        "${MYPROJECTS_ROOT}/Manager/decisions/20261105-grea-recovery-audit-remediation/PLAN.md",
        "${MYPROJECTS_ROOT}/Manager/reviews/20261104-grea-recovery-dual-audit/FINAL-AUDIT.json",
        ".private/development/audit-remediation-20261105/dev25-minimal/audit-result.json",
        ".private/development/audit-remediation-20261105/dev26-minimal/audit-result.json",
        ".private/development/audit-remediation-20261105/dev26-jsonutility-probe/receipt.json",
        ".private/development/audit-remediation-20261105/dev27-minimal/review-handoff.json",
        "${MYPROJECTS_ROOT}/Manager/reviews/20261105-grea-recovery-dev27-dual-review/RESULT.md",
        ".private/development/audit-remediation-20261105/dev28-review/RESULT.json",
        ".private/development/audit-remediation-20261105/dev29-review/RESULT.json",
        ".private/development/audit-remediation-20261105/dev29-review/dual-review-input.json",
        "${MYPROJECTS_ROOT}/Manager/decisions/20261105-grea-unity-target-only/DECISION.md",
        "${MYPROJECTS_ROOT}/Manager/reviews/20261105-grea-recovery-dev29-dual-review/RESULT.md",
        ".private/development/audit-remediation-20261105/dev30-review/RESULT.json",
        "${MYPROJECTS_ROOT}/Manager/reviews/20261105-grea-recovery-dev30-dual-review/RESULT.md",
        ".private/development/audit-remediation-20261105/dev31-review/RESULT.json",
        "${MYPROJECTS_ROOT}/Manager/reviews/20261105-grea-recovery-dev31-dual-review/RESULT.md",
        ".private/development/audit-remediation-20261105/dev32-review/RESULT.json",
        ".private/development/audit-remediation-20261105/dev33-review/RESULT.json",
        "${MYPROJECTS_ROOT}/Manager/reviews/20261105-grea-recovery-dev33-dual-review/RESULT.md"
      ],
      "nextAction": "dev33/7fbf2cb 的所测 Mask 多行和冷读阶段判定已由总监裁定通过。相关生产者、消费代码及证据无变化时复用；其他静态诊断及产品门槛按各自任务处理。",
      "authorizationHumanMessage": "01a1a95b-4d69-73e2-abde-24f8b8cf8b42",
      "blockerIds": [],
      "fixedReviewCandidate": {
        "sourceCommit": "51a5e900b70107fa23de3fe808e3869383a93947",
        "packageSha256": "afc8f03d15a2df49e226da88e29217b203c9cdb24619667b0f499cfd0c46e1a8",
        "handoffSha256": "c3c75bb194a129a54d5d38e14075978b8e38195856a0e3592fc1911dcc3b28f7",
        "approval": "hold_after_independent_dual_review"
      }
    },
    {
      "id": "grea:T-grea-recovery-large-plan-export",
      "title": "大型展开计划的有界导出和续接",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "done",
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "moduleExecutorSessionId": "01a19b7a-b22a-7ac1-88b0-4c3d3219718b",
      "description": "原 grea-recovery 主开发已交 196238948 字节计划的有界导出与公开探读回执。",
      "sourceRefs": [
        "${MYPROJECTS_ROOT}/Manager/decisions/20261105-js-sample-grea-recovery-parallel/DEPENDENCIES-AFTER-DEV33.md",
        ".private/development/audit-remediation-20261105/dev34-review/RESULT.json",
        "${MYPROJECTS_ROOT}/Tools/grea-recovery/.private/audit-remediation-20261105/whole-mask-after-dev34/handoff-index.json",
        ".private/development/audit-remediation-20261105/dev34-review/whole-mask/RESULT.json",
        ".private/development/audit-remediation-20261105/dev35-review/before/verification.json",
        ".private/development/js-sample-grea-recovery-parallel-20261105/budget2048-36.json",
        ".private/development/audit-remediation-20261105/dev35-review/whole-result.json",
        ".private/development/js-sample-grea-recovery-parallel-20261105/grea-grea-recovery-whole-button-38.json",
        ".private/development/js-sample-grea-recovery-parallel-20261105/grea-native-whole-button-result-39.json",
        ".private/development/audit-remediation-20261105/dev36-review/RESULT.json",
        "../grea-recovery/.private/audit-remediation-20261105/dev37-button-material/handoff-index.json",
        ".private/development/audit-remediation-20261105/dev37-review/throughput.json",
        ".private/development/audit-remediation-20261105/dev37-review/retire-dev37.json",
        ".private/development/audit-remediation-20261105/dev38-review/whole/import.request.json",
        ".private/development/audit-remediation-20261105/dev39-review/fixed-small/native/execution-result.json",
        "../grea-recovery/.private/audit-remediation-20261105/dev40-text-rebind/handoff-index.json",
        ".private/development/audit-remediation-20261105/dev38-review/whole/native/execution-result.json",
        ".private/development/js-sample-grea-recovery-parallel-20261105/aggregate-read65.json",
        ".private/development/audit-remediation-20261105/dev38-review/whole-cold/result.json",
        ".private/development/audit-remediation-20261105/dev40-review/fixed-small/native/execution-result.json",
        ".private/development/audit-remediation-20261105/dev42-review/RESULT.json"
      ],
      "acceptanceCriteria": [
        "用同一固定输入完成有界导出或验证可恢复分片",
        "截断输入拒绝，重试核身份并防重复，提交工具与真实回执"
      ],
      "nextAction": "整包工具任务结束。公开验收语义失败已交总监，后续质量缺口由原审计/视觉条目另行接续；复用dev42完整报告。",
      "resume": {
        "eventId": "js-sample-grea-recovery-parallel-20261105",
        "humanDirection": "总监传达本轮人类指令 director-whole-budget-2048-native：整批默认2048 MiB、包内单文件128 MiB、导入指令256 MiB。复用现有候选，在 Unity 核全量导入、保存、重开和缺失；视觉另验。",
        "latestRuling": "director-compaction-resume-40，接 grea-native-whole-button-result-39。压缩后依据当前条目去重，旧分支、120文件和旧grea-development采用检查已闭合。",
        "candidate": "${MYPROJECTS_ROOT}/Tools/grea-recovery/.private/audit-remediation-20261105/whole-mask-after-dev34/UnityProject",
        "manifestSha256": "6bdafcfbce09c938c5659223d2f3075a4d0bd0d5693987b19c0e62c50ce580da",
        "importPlanSha256": "f32fff1a4892713ef38181905d20959f91edef7193cf147cc7d4c5dc83bbb4d1",
        "nativeReceipt": ".private/development/audit-remediation-20261105/dev35-review/native/execution-result.json",
        "missingPrefabList": ".private/development/audit-remediation-20261105/dev35-review/whole-result.json",
        "verifiedResult": "dev38 1677/1677保存、独立冷开、0缺失0失败、两场景可开。dev42公开读取两份聚合回执成功，GREA独立复跑exit1、static pass、editor fail、153319条blocking和3024条remainingDynamic。完整压缩报告SHA与提供方一致。",
        "pendingDispatches": {},
        "historicalClosedTasks": [
          "grea:T-repository-root-wip",
          "grea:T-repository-version-branches"
        ]
      }
    },
    {
      "id": "grea:T-command-architecture",
      "title": "按功能模块归属命令与执行，收口公共命令架构",
      "primaryReleaseId": "grea:R1.1.0",
      "workflowStatus": "done",
      "description": "14 个功能模块拥有公开动作、参数和执行编排；300 个公开动作与 217 个旧动作合同保持。中立目录不再依赖阶段 CLI，恢复/工程操作直接返回结构化回执。新旧生产者盘点共用版本化范围规则，固定事务继续精确校验。",
      "acceptanceCriteria": [
        "300 个现有公开动作的名称、参数、默认值、互斥关系和输出语义保持",
        "模块独立声明和执行；公共入口不依赖恢复/开发 CLI 分发；参数不重复声明",
        "旧阶段入口、请求文件、真实 stdio MCP 与结构化回执回归通过",
        "来源算法、原生事务和进程执行边界清楚；实现身份覆盖迁出的代码",
        "文档和技能契约一致，架构约束与全量回归通过"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "proposals/design/command-architecture.md",
        "docs/维护与发布.md",
        "tests/architecture/test_command_architecture.py",
        "tests/interface/test_command_modules.py",
        ".private/architecture-refactor/RESULT.md",
        ".private/architecture-refactor/contract-comparison.json",
        ".private/architecture-refactor/execution-comparison.json",
        ".private/architecture-refactor/pytest-final.log"
      ],
      "resume": "本轮验收已通过。后续动作在所属 features 模块扩展并运行架构/合同测试；固定旧计划继续使用原生产者。WASM 样本工程 B03 的完成及采用记录仍见 grea:T-wasm-sample-b03-visual。",
      "completedAt": "2026-11-07T13:43:20+08:00",
      "verification": "全量 3471 passed、71 skipped、1378 subtests passed；命令/Schema 生成、242 文档、154 调用示例、五技能闭包及语义检查通过。冻结 8a790be 与当前源码运行同一输入：查询产物字节一致，采用计划仅 implementationSha256 不同；当前公共/旧 CLI/请求文件 SHA 相同，真实 stdio MCP 成功及拒绝测试通过。"
    },
    {
      "id": "grea:T-architecture-remediation-v1.2",
      "title": "整改二：六层单向依赖、代码域收拢与目录/入口/测试重组（A0–A6）",
      "primaryReleaseId": "grea:R1.2.0",
      "workflowStatus": "in_progress",
      "description": "A0 tests/architecture/test_layering.py 按 AST 检查分层并以只减清单记录例外（层违规 14→6、跨包私有名 40→5）；A1 grea.kernel 单份有界 I/O、输出预算、只读根与候选快照，DevelopmentError 下沉，development 五个副本删除，recovery 绑定 ParseError；grea.contracts 收拢 *_contracts、lifecycle、命令模型；A2 recovery↔development、recovery→features、development→features 清零；A3 features/code 29 个算法模块迁入 recovery/code/wasm|js，命令声明集中于 features/code/commands.py，overlay 写入为 features/code/overlay_apply.py；旧阶段 CLI 迁入 grea.compat。 A4 recovery/ 257 个模块按 prefab/{static,spine,preview,unity}、unity、code/{js,wasm}、editor、cocos、shader、pipeline、evidence 分包，顶层余 17 个；A5 19 个阶段模块改为 StageActions（@actions.declare/@actions.handle），dispatch 分支链与 ROUTES 表删除，cli.py 只余帮助、公开路由、mcp、--version，其余进 grea.compat.entry；A6 365 个测试按被测包镜像到 tests/<层>/<子包>/。",
      "acceptanceCriteria": [
        "公开命令目录与旧 recover/develop 解析树（含帮助）逐字节一致；CLI 11 类调用输出与退出码一致",
        "inspect 阶段签名不变；package/normalize/UnityProject-plan/CocosProject-plan/emit 签名因路径与 signatures.py 变更一次（两个游戏项目均无已保存阶段）；tests/architecture/test_stage_signature_coverage.py 守住覆盖",
        "全量回归失败集合不超出基线环境性失败；收集用例数 4789 不变",
        "recovery/ 顶层 17 个 .py；层违规 14→6、跨包私有名 40→5，例外清单只减",
        "公开投影仍排除 compat/ 与源自 development 的 kernel 文件"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "proposals/remediation-plan-20261110.md",
        "tests/architecture/test_layering.py",
        "tests/architecture/layering-allowlist.json",
        "tests/architecture/test_stage_signature_coverage.py",
        "docs/维护与发布.md"
      ],
      "resume": "剩余：6 项层违规（features→application 的核心操作分派、unity_generation→features.qa/registry/runner）留在只减清单；recovery/io.py 因 stage_contracts 字节签名保留独立副本。W0–W5、J0–J4 需 D1–D4 裁定后开工；与 v1.1.0.dev2 在途分支合并时需处理目录移动带来的重命名。",
      "startedAt": "2026-11-10T13:06:42+08:00",
      "decisions": [
        {
          "id": "D5",
          "ruling": "A：现在在 v1.2.0.dev1 执行 A4–A6",
          "by": "user",
          "at": "2026-11-10"
        }
      ]
    },
    {
      "id": "grea:T-project-agnostic-neutral-names",
      "title": "GREA 去项目化与旧仓库名替换",
      "primaryReleaseId": "grea:R1.2.0",
      "workflowStatus": "done",
      "description": "移除旧仓库桥接（integrations/tools/modules/binary_provider 与模块 wheel 分发）；项目专用代码配置、探针、行为 IR、i18n 字体分析与测试迁回所属项目；任务迁回项目；合同 ID、标识符、资产与文件名改为模块名，项目布局升至 grea-project-layout/2.3.0。",
      "acceptanceCriteria": [
        "tests/architecture/test_neutral_names.py 通过",
        "旧合同 ID 经加载器归一，旧布局脚本名、旧状态文件与旧环境变量仍可读取",
        "资产身份盐不变：生成 GUID 与 1.1 一致",
        "全量回归失败集合不超出基线环境性失败"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "src/grea/kernel/legacy_names.py",
        "tests/architecture/test_neutral_names.py",
        "AGENTS.md"
      ],
      "resume": "已在 JS 样本工程 Tools/GreaExtensions 与两项目 Docs/GREA-TASKS-MIGRATED-20261110.json 落地迁出内容（未在项目内提交）。",
      "completedAt": "2026-11-10T15:22:40+08:00"
    },
    {
      "id": "grea:T-headless-player-smoke",
      "title": "Mac Player 显式无窗口启动检查",
      "primaryReleaseId": "grea:R1.2.0",
      "workflowStatus": "done",
      "description": "已有 hash-bound Player runner 新增显式 headless 选项；保持窗口默认行为及载荷校验，避免后台启动检查占用桌面。",
      "acceptanceCriteria": [
        "真实子进程参数、默认兼容、非法模式拒绝和载荷校验通过",
        "已构建 Mac Player 实际有界启动，单列视觉/输入/业务未验"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "src/grea/development/player.py",
        "src/grea/features/qa/development.py",
        "tests/development/test_player_boundaries.py"
      ],
      "resume": "本项完成；后续按消费者实际开发缺口维护通用工具。",
      "completedAt": "2026-11-10T08:27:00.237372+00:00",
      "verification": {
        "targetedTests": "33 passed, 237 subtests passed",
        "architecture": "12 passed",
        "skills": "7 passed, 7 subtests passed",
        "nativeConsumer": "Mac arm64 Mono Development: 10 seconds headless, stopped by budget, reaped, 370 payload files unchanged",
        "visualInputBusiness": "not_run"
      }
    },
    {
      "id": "grea:T-default-texture-alpha",
      "title": "Default 纹理保留透明像素 RGB",
      "primaryReleaseId": "grea:R1.2.0",
      "workflowStatus": "done",
      "description": "源图导出及静态资源补齐对 Default 纹理生成 alphaIsTransparency=0，避免 PMA/加法材质画出颜色扩散；Sprite 维持既有设置。已有 meta 不自动迁移，不修改原图、第三方运行时或 Shader。",
      "acceptanceCriteria": [
        "两种生成入口分别验证 Sprite 与 Default 导入设置，Default 导出保留半透明及零 alpha 的源 RGB",
        "签名覆盖、技能闭包/同步/分发和中立名称检查通过",
        "实际消费者用同帧原生导入对照定位，再用 Mac Player 主链与冷启动观察；生成合同与已有项目的受控重导分开报告"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "src/grea/recovery/unity/unity_visual_repair.py",
        "src/grea/recovery/prefab/static/prefab_static_asset_completion.py",
        "tests/recovery/unity/test_unity_visual_repair.py",
        "tests/recovery/prefab/static/test_static_asset_completion.py",
        "plugin/skills/grea-develop/references/Unity动画特效与事件时序.md"
      ],
      "resume": "本项完成；已有项目仅在核实源混合方式后通过原生 API 保留 GUID 重导，不批量覆盖历史 meta。",
      "completedAt": "2026-11-12T19:12:48+00:00",
      "verification": {
        "targetedTests": "40 passed, 9 subtests passed; includes both generators, signature coverage, skill closure/sync/distribution and neutral names",
        "nativeConsumer": "Mac arm64 Mono Development: same-frame alpha dilation true/false comparison removed PMA artifacts with source PNG/GUID/Shader/runtime unchanged; existing consumer meta reimported through native API",
        "playerConsumer": "61-step function journey and 25-step independent next-day cold run passed; virtual InputSystem pointer, not native OS mouse",
        "limits": "No full repository regression, full asset rebuild, global plugin install or publish. Compression/color-space byte equality is not claimed."
      }
    },
    {
      "id": "grea:T-audio-preference-validation",
      "title": "音量偏好与显示开关完整验收流程",
      "primaryReleaseId": "grea:R1.2.0",
      "workflowStatus": "done",
      "description": "将实际消费者发现的启动目录遗漏和音频实效检查补入开发技能：区分恢复总目录与Player采用目录、设置键与clip路径、资源倍率与用户倍率，并覆盖静音、重入、新音源、独立冷启动及表现开关不改变战斗。仅维护通用流程，不加入项目实现或数据。",
      "acceptanceCriteria": [
        "配置预检沿真实Bootstrap读取已采用资源；不以恢复总目录代替实际入口",
        "声音控件、音源状态、DSP与听感分开报告；明确现有/新建音源及冷启动完整用例",
        "显示开关验证实际扣血与暂停不变量，未恢复密度和例外保持缺口",
        "技能闭包、同步、分发检查通过"
      ],
      "blockerIds": [],
      "sourceRefs": [
        "plugin/skills/grea-develop/references/Unity动画特效与事件时序.md",
        "tests/repository/test_skill_closure.py",
        "tests/repository/test_skill_sync.py",
        "tests/repository/test_skill_distribution.py",
        "tests/repository/test_five_skill_distribution.py"
      ],
      "resume": "本项完成；后续由实际工程暴露的通用问题驱动维护，不扩大为游戏专用实现或全量代码转换。",
      "completedAt": "2026-11-12T20:46:49+00:00",
      "verification": {
        "skills": "15 passed, 9 subtests passed",
        "consumer": "One 72-step actual Mac function journey and 31-step independent cold run passed; InputSystem virtual pointer, real audio source/DSP and HP observations; consumer owns its immutable evidence",
        "limits": "Documentation workflow only; no new runtime command, full repository regression, global plugin install, publish or original-audio fidelity claim"
      }
    },
    {
      "id": "grea:T-reward-evidence-validation",
      "title": "追加奖励证据与已提交前缀接续验收流程",
      "workflowStatus": "done",
      "description": "仅补充已在实际消费者执行的通用验收方法；项目用例、策略和核账留在项目。",
      "sourceRefs": [
        "plugin/skills/grea/references/测试验收与结果交付.md"
      ],
      "verification": {
        "skills": "23 passed, 9 subtests passed",
        "consumer": "Actual Mac UI: 90 completed steps through source victory, explicit ad outcomes, earned inventory/progression and natural next-stage end; original wrong-expectation failure retained, formal source table independently checked, committed prefix validated; 15-step independent cold continuation passed with exact business-file hashes.",
        "limits": "Workflow documentation only. No real ad SDK, new generic runner command, original grant semantics, full repository regression, global install or publish claimed."
      },
      "resume": "本项完成；依实际消费者问题继续维护，具体经济规则、账本和探针保持在项目中。"
    },
    {
      "id": "grea:T-ugui-text-event-adapter",
      "title": "独立声明的uGUI按键事件文本验收适配",
      "workflowStatus": "done",
      "description": "复用受控QA实例/通道身份，显式能力门后调用选中InputField的原ProcessEvent校验路径；不称InputSystem虚拟Keyboard/OS键盘，不读系统键盘或剪贴板，禁密码/只读/失焦字段。",
      "sourceRefs": [
        "src/grea/development/targets/GreaDevelopmentVirtualPointer.md",
        "src/grea/development/qa_virtual_pointer.py",
        "src/grea/development/legacy_ui_text.py",
        "src/grea/development/targets/GreaDevelopmentLegacyUiText.cs",
        "validation/development/ugui-text-event-adapter.json"
      ],
      "resume": "本项源码与当前消费者闭环完成；默认指针/1保持，显式文本/2与mixed回执分层。后续通用问题按完整功能验收接续；具体项目业务与来源继续留在项目。",
      "verification": {
        "focused": "126 tests + 94 subtests; architecture/references 28 + 217; distribution/sync 9 + 2; closure 680 links",
        "native": "Exact helper pair compiles on Unity6000.6.2f1",
        "consumer": "80-step complete ordinary-UI business flow, 10-step same-build cold, successor 10-step upgrade cold and 24-step sidecar failure branch; UI values and durable results independently checked",
        "limits": "OS keyboard/IME, live takeover/interrupted-text edge cases and other target versions not claimed; no install/publish/push"
      }
    },
    {
      "id": "grea:T-saved-reward-display-evidence",
      "title": "分开验原始奖励不可变与回调后的展示更新",
      "workflowStatus": "done",
      "description": "连续源PTS确认更新前/变化中/稳定后，修复把持久化不变外推成UI不变的判断；具体奖励和页面实现留在项目。",
      "sourceRefs": [
        "plugin/skills/grea/references/测试验收与结果交付.md",
        "validation/development/saved-reward-display-evidence.json"
      ],
      "resume": "本项完成；下个消费者问题按来源与实际完整功能接续。",
      "verification": {
        "consumer": "60-step complete UI/provider/local delivery feedback +10-step independent cold passed;8 verifier mutations rejected",
        "workflow": "14 tests/24 subtests; closure680 links passed",
        "limits": "No new generic runtime/platform provider/full-source parity claim"
      }
    },
    {
      "id": "grea:T-template-visibility-earned-budget",
      "title": "模板可见性与真实预算分支的完整功能验收",
      "workflowStatus": "done",
      "description": "核来源模板激活/成本父级/精确展示、实际预算多支覆盖及冷读；项目目录和经济实现保持在消费者。",
      "sourceRefs": [
        "plugin/skills/grea/references/测试验收与结果交付.md",
        "validation/development/template-visibility-earned-budget.json"
      ],
      "resume": "本项完成；继续依实际消费者共因维护，不新增游戏专用实现。",
      "verification": {
        "consumer": "41 native rule/ledger +7 controls; three65-step Player branches +15-step independent cold;9 counterexamples rejected",
        "workflow": "14 passed,24 subtests;5 skills/52 Markdown/680 links closure passed",
        "limits": "Same artifact, earned inputs split across separate profiles; no original server/real payment/full product parity claim"
      }
    },
    {
      "id": "grea:T-payment-probability-ui-contracts",
      "title": "替代支付、概率说明和复合界面的验收约定",
      "workflowStatus": "done",
      "description": "把消费者实际出现的余额选择竞态、来源概率文案与离线奖池差异、隐藏页签图形引用和惯性滚动定位沉淀为通用规范；未新增运行时入口或发行插件。",
      "sourceRefs": [
        "plugin/skills/grea-develop/references/玩法规则与随机一致性.md",
        "plugin/skills/grea-develop/references/Unity界面还原与输入交互.md"
      ],
      "verification": "技能分发/闭包8测试通过；5技能52个Markdown与680本地链接闭包通过。实际原生文件账本与Mac输入/冷启动证据由消费者保留，不把本次文档检查外推为工具运行或完整游戏验收。",
      "resume": "继续按消费者完整功能推进；规则、源码/字节身份、真实输入、页面表现与持久化分别证明。工具与游戏分别本地提交，不自动推送。"
    },
    {
      "id": "grea:T-source-recording-dense-review",
      "title": "原片密集回查和抽帧身份约定",
      "workflowStatus": "done",
      "description": "消费者通过848帧有界回查找回稀疏联系表漏过的短暂页面，补充候选目检、请求时间与实际PTS分列及后期账号适用边界。",
      "sourceRefs": [
        "plugin/skills/grea/references/测试验收与结果交付.md"
      ],
      "verification": "技能闭包/五入口分发8测试通过；原片SHA、实际PTS、目检帧和片段由消费者保存，文档检查不冒充运行或全量视频内容证明。",
      "resume": "继续按完整功能验收；先回查已有原片，不用稀疏抽样排除页面，不把后期账号状态带回新号。"
    },
    {
      "id": "grea:T-timed-benefits-export-retention",
      "title": "限时权益、标量断言与旧导出清退规范",
      "workflowStatus": "done",
      "description": "依据消费者实际运行及磁盘清理，补充权益独立履约、历史加成收据、严格JSON标量类型和已退出导出的保留边界；未新增运行时或自动清理。",
      "sourceRefs": [
        "plugin/skills/grea/references/测试验收与结果交付.md",
        "validation/development/timed-benefits-and-export-retention.json"
      ],
      "verification": "五技能52篇Markdown及680链接闭包、隔离同步/回读/脱离仓库闭包通过；220文档/461示例/1042链接及11显式语义引用通过；8测试及7子测试通过。",
      "resume": "继续按消费者完整功能推进；具体商品、权益规则、原始录屏与Mac验收留在项目，工具与游戏分别本地提交，不自动推送。"
    },
    {
      "id": "grea:T-native-rendering-canvas-boundaries",
      "title": "原生真实渲染与来源Canvas排序边界",
      "workflowStatus": "done",
      "description": "补充Null设备/纯色读回不等于视觉验证、嵌套Canvas展平后须按源排序单变量核验；项目业务和截图helper不进入通用产品。",
      "sourceRefs": [
        "plugin/skills/grea/references/测试验收与结果交付.md",
        "validation/development/native-rendering-and-canvas-boundaries.json"
      ],
      "verification": "隔离五技能同步/回读与52篇Markdown/680链接闭包通过；文档及显式语义检查通过；8测试与7子测试通过。消费者真实图形后端已验证单变量排序，Player出口由消费者单独报告。",
      "resume": "继续按真实功能闭环维护；不把UI激活、字形网格或原生测试通过当作实际看见。"
    },
    {
      "id": "grea:T-adopted-sprite-source-geometry",
      "title": "既有Sprite的来源裁剪几何修复入口",
      "workflowStatus": "done",
      "description": "在固定非执行Unity来源检查及已有Sprite前镜像上，复用原生裁剪校验，仅恢复逻辑矩形/偏移/pivot/trim；保留GUID、localID、纹理引用与源网格。",
      "acceptanceCriteria": [
        "拒绝来源/前镜像/类型/图集键/网格/版本漂移，不伪造Prefab候选",
        "批量原生预检后修正，独立冷读、元数据及纹理文件保持不变",
        "消费者实际显示与正常输入单列，不把准备计划称为应用或像素验证"
      ],
      "resume": "prepare-sprite-geometry-repair已接模块命令及生成合同，复用原生源几何校验和四字段赋值；9个既有Sprite应用/卸载重读及独立冷读均exit0，GUID/localID、现有m_RD纹理与纹理/meta字节不变，保存后9份资产SHA冷读稳定。两个预检失败均发生在写入前并保留；Float32逐步舍入和已绑定纹理前检已修。61项/220子项、合同生成核对、五入口隔离同步通过。报告validation/releases/2026-11-14-adopted-sprite-source-geometry.json；消费者Player显示/输入仍独立待验，不冒称像素恢复或完整业务。"
    },
    {
      "id": "grea:T-unity-native-timeout-preflight",
      "title": "Unity原生超时参数在事务创建前拒绝",
      "workflowStatus": "done",
      "description": "当前非法超时直到原生run才拒绝，已创建输出/字体前镜像却没有process回执。将统一整数1..1200校验前置至apply/recover，同时保持run守卫。",
      "acceptanceCriteria": [
        "非法范围或类型在计划IO/Editor/输出创建前结构化拒绝，项目与既有回执不变",
        "合法端点继续进入既有计划与恢复守卫，不伪造原生执行",
        "构建策略/恢复负例及技能契约闭包通过；源码提交不代表原生构建或游戏通过"
      ],
      "resume": "apply/recover在读取计划和创建事务前共用严格整数1..1200守卫，run保留同一校验；非法输入不触发Editor、输出/锁/助手/字体前镜像，合法端点进入既有计划守卫。43项/241子项及五入口隔离同步通过；报告validation/releases/2026-11-14-native-timeout-preflight.json。未执行新原生构建，不重标旧回执/游戏验收；未改全局安装，未推送。共同验收三段中立规范已从4c3e4eca采用为3234fb11，保留本分支既有规范。当前无在途通用作业，消费者继续本身完整功能。"
    },
    {
      "id": "grea:T-sprite-trim-f32-boundary",
      "title": "已采用Sprite裁切端点按Float32一致核验",
      "workflowStatus": "done",
      "description": "源裁切留白与裁切宽度逐项为Float32，Python与原生助手的较宽相加曾误拒恰好贴边的合法记录；将两处端点校验统一为原Float32结果，不放宽真实越界。",
      "acceptanceCriteria": [
        "横纵轴贴边合法案例通过，相邻Float32真实越界继续拒绝",
        "CLI固定来源准备保持原合同与其他严格身份/网格校验，既有失败留存",
        "固定Unity原生保存与独立冷读分别报告，保留资源身份和纹理；消费者Player不借用通过"
      ],
      "resume": "Python与原生助手统一Float32裁切端点，横纵轴贴边通过/相邻真实越界拒绝。54项/220子项及另7项签名/原生资源检查通过；精确源CLI15项准备、固定Unity15项保存、独立15项冷读均实际exit0。源CS2552/font6稳定，4旧WIP原SHA恢复，临时助手清退；最初CLI误拒与原生失败原样保留。五技能隔离同步/680链接闭包通过，回执validation/releases/2026-11-14-sprite-trim-f32-boundary.json。源恢复签名按助手实现变化，旧检查点保持身份；不冒充像素或消费者Player通过。未构建插件、未改全局安装、未推送。"
    },
    {
      "id": "grea:T-ui-capture-observation-contract",
      "title": "明确动态UI网格与连续画面的观察边界",
      "workflowStatus": "done",
      "description": "实际消费者中非空可见UI网格的三维bounds未更新导致探针误拒；透明图集RGB误判与预览生命周期差异另按证据分层。规则进入原显示/验收主题，具体探针及资源留消费者。",
      "acceptanceCriteria": [
        "实际目标Player使用顶点观察通过完整页面与独立冷读，保留原失败",
        "原位合并显示/连续帧规则，不带入具体项目代码、参数或身份",
        "五技能隔离同步、引用闭包和受影响仓库检查通过"
      ],
      "resume": "实际目标Player完整页面、持续动效和独立冷读通过；观察器只改读取实际顶点，源产品与业务保持，原失败不重标。原位补充动态UI空bounds、RGBA/GPU核对、预览生命周期与完整录帧边界。23项/9子项仓库检查、五技能隔离同步、52Markdown/680链接闭包通过。回执validation/releases/2026-11-14-ui-capture-observation-contract.json；无运行工具实现、插件构建、全局安装或推送。消费者继续来源UI与业务恢复。"
    },
    {
      "id": "grea:T-spine-attachment-transform-contract",
      "title": "补充源骨骼挂件变换与Canvas单位核验",
      "workflowStatus": "done",
      "description": "从实际原生和目标Player的挂件尺度/反射问题归纳通用核验，保留源层级与参数；消费者实现留原项目。",
      "acceptanceCriteria": [
        "核对骨骼矩阵、继承反射与跟随选项，保留来源装配与尺寸语义",
        "实际外观切换、事件挂点、业务效果与独立冷启动分层验证",
        "五技能隔离同步、引用闭包与受影响仓库检查通过"
      ],
      "resume": "源骨骼矩阵存在继承反射而本地缩放为1；原生正交读回支持等价变换，目标Player完成完整外观切换/业务效果和独立冷读，连续待机画面已审阅。原位补充完整父链、矩阵反射/剪切、源渲染器尺寸、Canvas单位及分层出口。24项/9子项、隔离五技能同步、52Markdown/680链接闭包通过。回执validation/releases/2026-11-15-spine-attachment-transform-contract.json；无新增运行工具能力、插件构建、全局安装或推送。"
    },
    {
      "id": "grea:T-live-ui-state-result-audit-contract",
      "title": "核对实时显示字段语义与合法结果派生新增",
      "workflowStatus": "done",
      "description": "实际消费者中长期成长与局内状态同名字段误接，随后验收器将真实奖励生成的独立实例误判为改账；原位补充来源读取/刷新与结果支持的严格状态比较。",
      "acceptanceCriteria": [
        "来源getter/刷新事件、实际权威快照和显示更新分层核对",
        "新结果派生实体逐件对应，既有状态保持且反例拒绝，原失败保留",
        "完整目标Player和独立冷读、五技能闭包/隔离同步及受影响仓库检查通过"
      ],
      "resume": "实际完整Player流程与独立冷读通过，源getter/变化通知及真实业务效果已核。原验收器错误要求整份业务状态不变导致误拒；保留失败，同一Player完整复跑，新实例逐件对应实际结果，旧账及养成保持。九种副本反例拒绝；24项/9子项、隔离五技能、52Markdown/680链接闭包通过。回执validation/releases/2026-11-15-live-ui-state-and-result-audit-contract.json；无运行工具实现、插件构建、全局安装或推送。"
    },
    {
      "id": "grea:T-source-ui-effect-branch-contract",
      "title": "保留来源界面挂件的创建边界、绘制节点与排序",
      "workflowStatus": "done",
      "description": "根据已验实际消费者补充来源条件分支、空材质粒子节点分类和Canvas绘图节点完整变换/排序约定；项目实现留在消费者。",
      "acceptanceCriteria": [
        "实际消费者完整操作与独立冷读通过，界面播放且排除场景无残留",
        "原粒子父链/材质与内部排序保持，实际网格和连续帧分层报告",
        "受影响文档、五技能闭包和隔离同步检查通过"
      ],
      "resume": "来源创建分支、空材质节点分类、Canvas完整变换及内部排序约定已补。消费者完整100步及独立冷读22步/6文件精确保持，11种副本反例拒绝；仓库23项/9子项通过，隔离五技能/52Markdown/680链接闭包与同步一致。回执validation/releases/2026-11-15-source-ui-effect-branch-contract.json；无通用运行代码、插件构建、全局安装或推送。"
    },
    {
      "id": "grea:T-source-sprite-forward-atlas-offset",
      "title": "按原始Float32正向映射核验图集裁切原点",
      "workflowStatus": "done",
      "description": "实际来源图集出现F32(offset+trim)=origin成立、反向F32(origin-trim)不等于序列化offset；修复准备器误拒绝，继续保留精确UV、源网格、GUID及固定前像校验。",
      "acceptanceCriteria": [
        "中立回归复现不可逆Float32原点，错误原点/偏移/UV仍拒绝",
        "实际固定来源请求重准备并通过原生应用和独立冷读，身份/纹理/meta保持",
        "相关参数和技能参考/闭包/分层检查通过；静态、原生及Player范围分开报告"
      ],
      "resume": "Python准备器与C#原生校验统一核对Float32(offset+trim)正向原点，拒绝不符映射并保留UV/网格/前像。中立2轴正例与6个单ULP反例、相关回归/分层/命名/闭包共62项220子项通过。实际固定请求4个Sprite原生应用和独立冷读均实际exit0，2558份CS/64资产（仅声明4项修改）/font6/Sprite15固定，GUID/localID/meta/纹理保持，旧4WIP恢复，临时脚本清退。失败前像回执保留；详情validation/releases/2026-11-15-sprite-forward-atlas-offset.json。Player/像素同源/完整消费功能未代验，无构建/全局安装/推送。"
    },
    {
      "id": "grea:T-recovered-script-compilation",
      "title": "JS 草稿与 WASM 候选集成为可整体编译并在 Unity 中执行的 C# 脚本",
      "primaryReleaseId": "grea:R1.2.0",
      "workflowStatus": "done",
      "description": "JS：未声明标识符改为运行期全局对象查找，支持文件内置语言库的 CLR 实现，宿主对象经登记提供。WASM：新增 grea code close-candidate-corpus，按原程序集编译候选集并从固定声明程序集生成仅声明源码与 asmdef。",
      "acceptanceCriteria": [
        "JS 样本工程全量草稿以目标 Unity 引用编译零错误，同口径对比先前检查点",
        "WASM 样本工程保留候选集经声明闭包后按原程序集编译，剩余错误逐条列出",
        "真实 Unity Editor 导入、编译并执行生成脚本；编译、执行、行为与采用分别报告"
      ],
      "resume": "合并提交 73b0613d（JS 样本工程消费者分支快进 71 提交 + WASM 样本工程消费者分支 54 提交，4 处冲突取并集）。JS：6b885555，JS 样本工程 35,719 源函数/287 文件，Roslyn 对 Unity 6000.6.2f1 引用 19,007→0；14 项 Node 差分夹具通过。WASM：c0797e18 及后续提交，16,798 候选文件/10 程序集，829 份声明/13 程序集，1,421→4（2 项为结构体构造缺陷，生成器已修、该候选集未重导；2 项为提供方版本差异）。真实 Editor 批处理：0 编译错误，17 个程序集加载，恢复的纯静态方法结果正确，未恢复处抛出显式缺口，JS 语言库与 Promise/定时器执行正确，JS 模块在首个宿主 require 处停止。记录 validation/releases/2026-11-16-recovered-script-compilation.json。资源：grea asset references 增加显式文本预算（原 2 GiB 上限使 32 万文件的工程被拦）并把未解析 GUID 分为内置/包提供/缺失；两个消费者工程只读审计结果为 26,830 与 169,161 个 GUID，缺失引用分别为 1（第三方 TMP 设置）与 0。未做：宿主引擎绑定、来源资源到 Unity 的转换覆盖率核查、候选体 19,283 处部分/未恢复方法体、Player 构建、任何项目采用、推送。实际导入发现并已写入参考：Microsoft.CSharp 的 csc.rsp、.framework 目录名、unsafe、282 层嵌套触发 CS8078。"
    }
  ],
  "blockers": [
    {
      "id": "grea:B-ops-old-alias",
      "taskIds": [
        "grea:T-compatibility-retirement-handoff"
      ],
      "owner": "运维主管 local/01a19f0a-9171-72a0-b9b5-1f30a9130461，相关项目owner配合",
      "description": "临时旧路径别名仍承载历史固定事务/AppSupport旧身份；本会话重启执行器待验已解除，不再列为阻塞。",
      "releaseCondition": "运维确认全部实际旧消费者完成重绑且可安全退役，通知GREA实际需调整的剩余入口。",
      "sourceRefs": [
        ".private/coordination/myprojects-migration-20261103/migration-verification.json:alias_retirement",
        ".private/coordination/myprojects-migration-20261103/post-restart-executor-check.json"
      ],
      "workflowStatus": "blocked",
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a"
    },
    {
      "id": "grea:B-grea-development-B-binary-implementation-identity",
      "title": "grea-development:B-binary-implementation-identity",
      "workflowStatus": "blocked",
      "taskIds": [
        "grea:T-binary-provider-macos"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "implementationModule": "grea-development",
      "legacyBlockerId": "grea-development:B-binary-implementation-identity",
      "description": "Binary producer ca3d163bab055381827226140568f3bef7eaac187cebd76878e0b63e9e442356 equals exact grea-development.io.encoded({}) empty-file-map SHA256, unlike stable source producer; compiled __file__ scan does not bind code.",
      "releaseCondition": "原证据中的真实技术缺口修复并经受影响实际调用验证；迁移不视作完成。",
      "sourceRefs": [
        "../grea-development/.private/binary-distribution-20261104/first-probe-index.json"
      ],
      "sourceModuleRoot": "../grea-development"
    },
    {
      "id": "grea:B-grea-development-B-binary-worker",
      "title": "grea-development:B-binary-worker",
      "workflowStatus": "blocked",
      "taskIds": [
        "grea:T-binary-provider-macos"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "implementationModule": "grea-development",
      "legacyBlockerId": "grea-development:B-binary-worker",
      "description": "debug.start exits2 DEBUG_WORKER_FAILED: tries packageRoot/python (absent); source invokes sys.executable -c. No target process started.",
      "releaseCondition": "原证据中的真实技术缺口修复并经受影响实际调用验证；迁移不视作完成。",
      "sourceRefs": [
        "../grea-development/.private/binary-distribution-20261104/first-probe-index.json"
      ],
      "sourceModuleRoot": "../grea-development"
    },
    {
      "id": "grea:B-grea-development-B-binary-toolkit-runpy",
      "title": "grea-development:B-binary-toolkit-runpy",
      "workflowStatus": "blocked",
      "taskIds": [
        "grea:T-binary-provider-macos"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "implementationModule": "grea-development",
      "legacyBlockerId": "grea-development:B-binary-toolkit-runpy",
      "description": "tool evidence_manifest --help exits2 AttributeError nuitka_module_loader has no get_code; same source command exits0.",
      "releaseCondition": "原证据中的真实技术缺口修复并经受影响实际调用验证；迁移不视作完成。",
      "sourceRefs": [
        "../grea-development/.private/binary-distribution-20261104/first-probe-index.json"
      ],
      "sourceModuleRoot": "../grea-development"
    },
    {
      "id": "grea:B-grea-development-B-binary-helper-boundary",
      "title": "grea-development:B-binary-helper-boundary",
      "workflowStatus": "blocked",
      "taskIds": [
        "grea:T-binary-provider-macos"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "implementationModule": "grea-development",
      "legacyBlockerId": "grea-development:B-binary-helper-boundary",
      "description": "48 nonPython resources audited. Internal Editor C# and semantic/ObjC runtime compilers require raw helper source today; omitted in probe. Public SDK/user-template suggestions are not approved wholesale. Native operation/build not_run.",
      "releaseCondition": "原证据中的真实技术缺口修复并经受影响实际调用验证；迁移不视作完成。",
      "sourceRefs": [
        "../grea-development/.private/binary-distribution-20261104/first-probe-index.json"
      ],
      "sourceModuleRoot": "../grea-development"
    },
    {
      "id": "grea:B-grea-development-B-binary-capabilities-hash",
      "title": "grea-development:B-binary-capabilities-hash",
      "workflowStatus": "blocked",
      "taskIds": [
        "grea:T-binary-provider-macos"
      ],
      "ownerSessionId": "01a1aee8-38cc-7502-9b82-021df0eda50a",
      "implementationModule": "grea-development",
      "legacyBlockerId": "grea-development:B-binary-capabilities-hash",
      "description": "Two canonical entire capability envelopes differ only in operationId; data equal. Contract v1 currently says canonical JSON without naming stable projection.",
      "releaseCondition": "原证据中的真实技术缺口修复并经受影响实际调用验证；迁移不视作完成。",
      "sourceRefs": [
        "../grea-development/.private/binary-distribution-20261104/first-probe-index.json"
      ],
      "sourceModuleRoot": "../grea-development"
    }
  ],
  "currentVersionKind": "development_candidate",
  "versionPolicy": {
    "standard": "../../Manager/standards/VERSIONING.md",
    "nextFormalVersion": "1.1.0",
    "nextFormalDisplayVersion": "v1.1.0",
    "testVersionPattern": "1.1.0.devN",
    "defaultIncrement": "minor; reset patch to zero",
    "majorIncrement": "very large update; reset minor and patch to zero",
    "patchIncrement": "small correction",
    "currentDateVersion": "historical identity retained, not renamed",
    "newReleaseAuthorized": false,
    "authorization": "v1.0.0 的发布授权已执行。本轮只维护本地 v1.1.0 开发线。"
  },
  "targetVersion": "1.1.0",
  "toolchainLead": {
    "agentId": "grea",
    "scope": [
      "grea",
      "grea-recovery",
      "grea-development"
    ],
    "modelTarget": "gpt-6-astra/high",
    "authority": "Manager/decisions/20261104-grea-toolchain-lead/PLAN.md",
    "distributionAuthority": "Manager/decisions/20261104-grea-binary-distribution/PLAN.md",
    "distribution": "GREA public source + internal compiled modules; supersedes prior source-wheel distribution, historical releases unchanged",
    "singleWriters": "GREA 负责人单写本计划；grea-recovery 与 grea-development 各由现任主开发单写本模块。旧视觉与绑定会话退役。本轮不调用子 Agent。",
    "moduleOwnerSessions": {
      "grea-recovery": "01a1ab54-d75a-7802-b6db-779dced6b3d2",
      "grea-development": "01a1aee8-3a0e-7e13-9c2a-f02b30168d8e"
    }
  },
  "binaryPausedByUser": {
    "authority": [
      "human01a1a65c-0301-7f70-80b3-a2172bd80cbf",
      "human01a1a65d-8760-7142-be3e-acae0b4fa141"
    ],
    "status": "paused_by_user",
    "scope": "new binary compilation/packaging/compatibility expansion/Windows; preserve WIP/candidates",
    "resumeCondition": "Four actual restored/adopted pages delivered for director acceptance; unresolved acceptance fixes retain priority, no unrelated automatic restart"
  },
  "ownerSessionId": "01a1e3a6-0eb3-7f83-9ba1-7f31daa9b93b",
  "currentReleaseId": "grea:R1.1.0",
  "taskMigration": {
    "authorityHumanMessageId": "01a1a69d-7cb3-7093-8ac0-0a8beb3b7203",
    "sourceSnapshots": "../../Manager/decisions/20261104-grea-unified-v110-tasks/sources-before.json",
    "oldToNew": {
      "grea-recovery:js-sample-four-activity-closure": "grea:T-js-sample-four-activity-bulk",
      "grea-development:T-js-sample-four-root-adoption": "grea:T-js-sample-four-activity-bulk",
      "grea-recovery:battlemain-uv-empty-curve": "grea:T-wasm-sample-bulk-static-prefabs",
      "grea-recovery:binary-macos-standalone": "grea:T-binary-provider-macos",
      "grea-development:T-mac-binary-distribution": "grea:T-binary-provider-macos",
      "grea-development:T-0.7.0-player-observation": "grea:T-player-observation-adapter",
      "grea:T-grea-recovery-dev8-consumer-handoff": "grea:T-wasm-sample-bulk-static-prefabs"
    },
    "moduleActiveTaskRemoval": "verified_removed_in_both_source_files",
    "finalPluginReadback": "verified: default current projects only js-sample/wasm-sample/grea, all error=null; grea-recovery/grea-development explicit history reads have zero unfinished tasks",
    "sourceFiles": {
      "grea": "proposals/lifecycle-roadmap.md",
      "grea-recovery": "../grea-recovery/docs/PLAN.md",
      "grea-development": "../grea-development/docs/PLAN.md"
    },
    "moduleRemainingUnfinishedTasks": {
      "grea-recovery": 0,
      "grea-development": 0
    }
  },
  "lastCompletedImplementationTask": "grea:T-bundled-plugin-install",
  "latestUserDirection": "2026-11-16 接替技术中台维护、归档旧会话并修复安装包。此前 2026-11-15 的游戏工程方向为合并两条消费者分支至 v1.2.0，完善 Cocos/Unity 游戏转可维护工程、JS→C#、WASM→C# 及资源转换，验收为 Unity 实际运行的资源文件与可执行 C# 脚本。",
  "integratedBranchCheckpoints": [
    {
      "id": "grea:C-ui-catalog-preview-contract-20261115",
      "status": "done",
      "scope": "documentation contract only",
      "verification": "validation/releases/2026-11-15-ui-catalog-preview-contract.json",
      "resume": "正式配置与实际视觉查询共同预检；录屏外观快照不替代目录接线；临时原生资源按宿主生命周期释放。未做插件构建/全局安装/推送。"
    },
    {
      "id": "grea:C-consumer-branches-merged-20261115",
      "status": "done",
      "scope": "fast-forward of the JS sample consumer branch and merge of the WASM sample consumer branch into v1.2.0",
      "verification": "merge commit 73b0613d; four conflicts resolved as the union of both sides",
      "resume": "两个独立克隆中的分支经本地 fetch 并入；未推送。"
    }
  ]
}
```

## 当前约束与实际结果

- grea-recovery 当前主开发线为 `v0.8.0.dev45`。dev44 已交描边和JS 样本工程批量静态成果；WASM 样本工程 300.411 全量工具进展见当前任务的交付索引。
- 本轮用户已验收JS 样本工程四个界面，并明确 B02 只考虑WASM 样本工程工程。JS 样本工程工程正式采用移出本批；此前计划中的先后顺序只作历史记录。WASM 样本工程项目已有 10 个不同根的采用回执，新批次的隔离原生结果另计。
- 二进制编译/打包仍由用户暂停；本次源码与分支整改不恢复该线，不新增 Release 或安装。
- 旧固定消费者、源码提交、锁、输入和运行时保留；路径型 sourceRefs 以仓库根为基准，私有执行证据不纳入公开源码。

## 历史与本轮整理

旧计划的逐次过程和 49 份继承验收记录已从当前源码树退休，保存在 [继承记录提交](https://github.com/konanw/GREA/commit/1c7e6778c278812cf7cef2651090c65e122e696a) 中。公开历史副本已去除本机用户目录，各 JSON 记录原件 SHA256 和字节数，不能将脱敏副本的字节身份冒充原件。现行能力、合同、回归与失败边界继续保留；36 份无调用方的一次性维护脚本/日志直接删除，不建立新的 archive 或备份目录。


统一任务管理：grea-recovery、grea-development保留内部实现、源码版本和已完成技术历史；六个未完任务归并到上方GREA任务，移除模块活动条目及重复两根采用待办，旧新ID见taskMigration。v1.1.0必须先交JS 样本工程四页、再交WASM 样本工程有源Prefab全量恢复与采用，并经总监验收。
