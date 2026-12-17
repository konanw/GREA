# GREA 生命周期与当前执行计划

本文件是 GREA 产品计划。2026-12-16 起开发分支为 `GREA-release-2.1.0`（版本 2.1.0），已包含 `GREA-release-2.0.1`、`1.3.0` 与此前 `cocos-2.4`（自 `v1.2.4` 的 `7bb692dc` 接续）的全部提交；下列任务 ID、发布 ID 与历史实测按原身份保留。目标是从冻结的 Cocos 原始资料生成可编辑、可默认启动的 Unity 工程。每项通用功能通过对应验收后单独提交 Git。具体游戏资料与对照证据由样本项目持有。

## 压缩后从这里接续

先读下方 `activeImplementationTask`；为空时读取 `lastCompletedImplementationTask` 指向的批次及其 `resume`，核对同批交付清单和项目采用回执。GREA 单仓维护 source、prefab、asset、code、project 等执行模块。下文既有任务 ID、生产者及项目采用回执按原身份复用。按最新用户范围，B02 正式采用只验WASM 样本工程；JS 样本工程四页视觉结论独立保留。

```manager-task-view
{
  "schemaVersion": 1,
  "projectId": "grea",
  "updatedAt": "2026-12-16",
  "currentBranch": "GREA-release-2.1.0",
  "authority": "canonical-plan-owner; module unfinished tasks consolidated into this GREA source",
  "currentVersion": "2.1.0",
  "currentStage": "整包离线导出包含 1,696 个来源 Prefab 的导入指令和 325 条遮罩记录，Unity 已验证矩形与跨包图片遮罩裁剪。默认 Player 自动执行主包，场景启动前事件与 Canvas 已通过冷启动验证。数值 cc.tween 已接入 Unity 帧更新，来源血条方法的逐帧填充量和 Metal 像素已核对。157 组引擎定义已批量转换，覆盖 129 条主包直接成员路径。原始 Prefab 的实例化和对象池已在 Unity 验证。颜色和尺寸类通过来源对照，原包按钮样式在两种存档下均读回正确。触点坐标和窗口尺寸已在原生窗口验证。整包已扫描全部脚本的多层 cc 访问，包括别名和工厂返回值。两张原始模块表共 485 个工厂已编译至共享 C# 程序集，302 个成员可独立接入。两种存档均完成来源主包初始化，注册 910 个脚本。首场景的 17 个自定义组件已按 UUID 构造。两条存档路径都实际启用 13 个实例，来源加载逻辑和节点状态决定其余实例的激活时机。同批原始输入的独立工程已在新档完成开场及厨房入口操作，同档冷启动可回到主街并打开设置。WASM→C# 的 macOS 与 WebGL 启动路径及后续验证见 grea:T-wasm-startup-path-recovery。",
  "commandArchitecturePilot": {
    "scope": "prefab intake-plan；B02 的采用、回滚和静态验证保持各自的入口",
    "status": "历史试点已完成；全模块推广与当前验收见 grea:T-command-architecture，原试点证据保持。",
    "design": "proposals/design/command-architecture.md",
    "evidence": ".private/cmd-pilot/comparison.json",
    "verification": "292 个公开动作目录一致；公共参数、请求文件、旧阶段 CLI、真实 stdio MCP 产出同一 SHA，候选与目标内容哈希保持；切换前后计划仅 implementationSha256 不同。工程与命令回归 719 passed、10 skipped、300 subtests passed。"
  },
  "activeImplementationTask": "grea:T-cocos-runnable-project",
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
    },
    {
      "id": "grea:R1.2.2",
      "title": "GREA v1.2.2 正式发布",
      "version": "1.2.2",
      "workflowStatus": "done",
      "description": "标签指向 a2417fd854abe52cd76f3a781887e0b2f2008a40。GitHub Release 的五个附件已下载校验，完整安装包 SHA-256 为 a286632a6023b40397fc0db5d9b8bceb38b1878a8a08ad0567a6004848da9724。",
      "sourceRefs": [
        "https://github.com/konanw/GREA/releases/tag/v1.2.2",
        "https://github.com/konanw/GREA/actions/runs/43848442533"
      ]
    },
    {
      "id": "grea:R1.2.4",
      "title": "GREA v1.2.4 Cocos 到 Unity 可执行工程",
      "version": "1.2.4",
      "versionKind": "development",
      "workflowStatus": "in_progress",
      "requiredTaskIds": [
        "grea:T-cocos-runnable-project",
        "grea:T-cocos-package-startup"
      ],
      "description": "从冻结的 Cocos 来源独立导出 Unity 工程，按首场景、来源脚本和首轮交互推进。以每个已实测功能为一个本地 Git 提交。"
    }
  ],
  "tasks": [
    {
      "id": "grea:T-bundled-plugin-install",
      "title": "GREA 1.2.2 完整安装包可从空缓存启动",
      "primaryReleaseId": "grea:R1.2.2",
      "workflowStatus": "done",
      "ownerSessionId": "01a1e3a6-0eb3-7f83-9ba1-7f31daa9b93b",
      "archivedSessionId": "01a1c47b-bb83-70f0-81aa-7c26af663fa3",
      "description": "v1.2.1 正式包缺少运行模块，首启依赖私库。完整包从 ZIP 加载同一提交的 GREA 模块、Schema 与模板。",
      "resume": "正式 ZIP 已在 macOS ARM64、Windows x64 和 Linux x64 从空缓存启动并通过四项默认工具的离线探测。Linux ARM64 另在无 Git、系统编译器和预装 SDK 的容器中安装，并在断网重启后调用 MCP 完成文件复制。隔离 Codex 验收显式传递预热和启动共用的 uv 缓存。已从 GitHub 正式附件更新本机 Codex，新进程回读 1.2.2、5 个技能和 22 个工具。上次游戏能力交接见 grea:T-recovered-script-compilation。"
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
    },
    {
      "id": "grea:T-source-inventory-host-surface",
      "title": "Cocos 资源包整包清点、JS 宿主接口面清单与深层分支平铺",
      "workflowStatus": "done",
      "description": "续 grea:T-recovered-script-compilation 的开放项：先让来源资产与宿主依赖有可核的分母，再修已知的生成器输出缺陷。",
      "acceptanceCriteria": [
        "实际 Cocos 2.4 来源的全部资源包可被离线读取器整包读取，逐类型给出可解码、转向与 native 在位数量",
        "JS 草稿候选给出范围内代码对宿主名称的引用清单，区分语言库与宿主",
        "方法体恢复不再输出 Unity 编译器无法接受的深层嵌套，行为由实际编译执行核对"
      ],
      "resume": "分支 v1.2.3，自 main e7eec6c9。审阅结论：我方交接后由 Codex 完成三项加固（声明闭包的名称/路径约束与源码快照、GUID 按已解析包图归属、严格模式写入/数组空位/Promise 首次决议）及 v1.2.1、v1.2.2 的打包发布，功能缺口未动。本批：3f08f63c 读取器按引擎规则接受字面身份、大包只解码所选小节、新增 --inventory 与 --alias-root；JS 样本工程 9 个资源包 23,824 项资产中 22,315 项可解码、1,509 项转向、0 失败，11,497 个 native 载荷全部在位（与获取记录一致），此前其中三个包共 16,904 项被整包拒绝。c8fe1cf5 草稿候选写出 host-surface.json；最大来源需宿主提供 133 个名称、1,420 条成员路径、15,911 处引用，引擎命名空间约占八成，重生成语料仍为 0 编译错误。随后提交：分支嵌套达 48 层时平铺发射，70 级提前退出链经实际编译执行结果正确。记录 validation/releases/2026-11-16-cocos-bundle-inventory.json、2026-11-16-javascript-host-surface.json。未做：任何宿主绑定实现、纹理/音频/字体/骨骼载荷解码与 Unity 资产转换覆盖率、WASM 候选重导（原导出请求输入已不在本机）、Player 构建、项目采用、版本号与发布、推送。"
    },
    {
      "id": "grea:T-cocos-registration-host",
      "title": "在 Unity Mono Player 中执行 Cocos 2.4 的脚本注册",
      "workflowStatus": "done",
      "description": "接续 JS 宿主接口面清单，经公开入口生成可选宿主，以真实包工厂、序列化组件和来源方法验收。",
      "acceptanceCriteria": [
        "CLI 和 stdio MCP 从同一来源生成字节一致的 C# 候选",
        "绑定 Cocos 脚本帧、装饰器、类和模块导出，未实现的引擎调用保留可追踪路径",
        "在真实 macOS Player 冷启动两次，通过来源资源类型查回注册类，执行来源方法并核对结果"
      ],
      "resume": "真实主包在两次独立 macOS Mono Player 进程中均完成 25 次压栈和出栈，登记 25 个类，其中 21 个有序列化组件 ID。实际解码的组件实例查回原类。两项方法与固定来源片段的 Node 结果相同。包初始化停在 new cc.RenderTexture()._getHash()；接续时从该表达式核查纹理初始状态和哈希，再验首个真实图形操作。证据见 validation/releases/2026-11-17-cocos-registration-player.json。"
    },
    {
      "id": "grea:T-cocos-runnable-project",
      "title": "从 Cocos 2.4 原始资料恢复可执行的 Unity 工程",
      "primaryReleaseId": "grea:R1.2.4",
      "workflowStatus": "in_progress",
      "description": "从同版应用包、代码分包和冻结资源生成新工程。既有消费者工程的画面、输入与状态可作为验收参照。工具按实际启动路径补通用能力。",
      "prioritizedWork": [
        {
          "order": 1, "priority": "P0", "title": "打通整包结构化导出，从遮罩转换开始",
          "status": "done", "verification": "validation/releases/2026-11-18-cocos-package-mask.json",
          "imageStencilVerification": "validation/releases/2026-11-18-cocos-cross-bundle-mask.json",
          "deliverable": "在整包导出时复用已有 cc.Mask 转换器，按组件 ID 核对原始记录和同步生成的记录。当前整包计划约 189 MiB，超过组件接续入口单文件 128 MiB 的读取范围。按场景或 Prefab 的依赖范围组织转换，记录各批的成功资产和阻断原因。",
          "acceptance": "固定输入上 325 条目标遮罩记录均可追溯，原 STATIC_MASK_CONTRACT_REQUIRED 停点消除。Unity 能保存、重开代表性的带遮罩 Prefab，读回组件与裁剪范围。缺证据的非入口资产保留身份与诊断，其余可恢复资产仍可导出。"
        },
        {
          "order": 2, "priority": "P0", "title": "原始入口、首场景与可构建的工程",
          "status": "done", "verification": "validation/releases/2026-11-18-cocos-source-launch-scene.json",
          "deliverable": "在整包导出路径解析应用的 launchScene，经 bundle 场景表定位来源对象，生成有独立 GUID 的可编辑 Unity 场景并加入默认构建场景。对无关资源的错误保留可定位的清单。",
          "acceptance": "删除旧导出后重新生成。Unity 保存重开能按来源 ID 找回首场景节点，默认构建的 Player 冷启动直接进入该场景。用含多个场景且测试场景排在首位的样本验入口选择。"
        },
        {
          "order": 3, "priority": "P0", "title": "可执行的来源 C# 与主包启动宿主",
          "status": "done", "verification": "validation/releases/2026-11-19-cocos-whole-member-conversion-player.json",
          "storageVerification": "validation/releases/2026-11-18-cocos-player-storage.json",
          "deliverable": "把已有 JS 模块、依赖与注册宿主接入上述工程的运行时程序集，沿源入口执行。先实现本地存储缺键、写入、重读及跨进程持久化，依照实际来源调用补事件、调度与所需平台接口。",
          "acceptance": "默认 Player 入口自动加载正确的主包。逐个功能核对源码返回值、类注册与第一个中断点，最终让主包初始化返回。干净用户数据和重启已有数据各验一次。",
          "relatedTaskId": "grea:T-cocos-package-startup"
        },
        {
          "order": 4, "priority": "P0", "title": "原场景组件绑定、生命周期与事件",
          "status": "in_progress", "lifecycleVerification": "validation/releases/2026-11-19-cocos-component-lifecycle-player.json",
          "progress": "来源字段、组件引用、启停、帧更新及销毁已在两种存档的原生 Player 核对。真实鼠标已触发原始继续按钮和对话触摸回调，两次冷启动都完成开场漫画和对白。统一 Canvas 的命中排序后，普通控件和排序代理按同一深度比较。动态装饰图片允许输入到达棋盘，十次拖拽已触发来源合成回调。",
          "deliverable": "将来源序列化类型 ID 和字段映射到可执行组件，保留 Node、组件与资源引用。让场景激活、实例化及 UI 输入触发原方法。",
          "acceptance": "首场景每个来源组件都有可查的归属和处置。保存重开后引用稳定，实际 Player 按原有顺序执行 onLoad、onEnable、start，真实点击命中原来的目标与处理方法。"
        },
        {
          "order": 5, "priority": "P0", "title": "首屏动态加载与实际绘制",
          "status": "in_progress", "visualVerification": "validation/releases/2026-11-20-creator-scene-layout-input-player.json",
          "richTextLayoutVerification": "validation/releases/2026-11-22-creator-rich-text-layout-player.json",
          "progress": "750×1334 Metal Player 已验证来源漫画、街区和 HUD。已补齐 Canvas 投影、Widget 场景边界、Spine 比例和透明度、空 SpriteFrame，以及来源 2.4 扩展 SortOrder 和 SortRoot。字体验证覆盖来源系统字体、TTF、位图字体切换，整包 Player 已读回三处 HUD 数字的原字体与颜色，金币标签回到窗口范围。来源安装的字体回调已接入原生组件生命周期。366 个 Prefab 重开后读回 1,697 个描边，750×1334 后台图形 Player 的新档与同档重开均显示原包字形和外描边，两个对话样本与原图的描边交并比分别为 0.7747 和 0.6579。2.4 节点矩阵与锚点保持来源引用，同档和新档均已显示首组合成提示并等待真实拖拽。反向遮罩现按来源区域筛选触摸。750×1334 后台整包在新档与同档重开均把三笔拖拽交给棋盘，并通过原按钮提交首单。两次退出均回收本地服务。新档从主界面进入厨房，同档重开从主界面打开设置，两个来源控件的命中及页面变化均已验证。",
          "deliverable": "复用离线资源索引和原生转换，以 bundle、UUID、逻辑路径解析到目标资产。先接通首屏实际请求的依赖、预制体实例化、回调和渲染，再按使用点扩大覆盖。",
          "acceptance": "构建后的 Player 从本地资源完成一次真实跨包加载并实例化，加载成功与缺件可区分。在有图形设备的 Player 核对同状态首屏、关键文字和动画，记录一次有效输入。"
        },
        {
          "order": 6, "priority": "P1", "title": "首轮业务行为、配置消费与存档",
          "startupVerification": "validation/releases/2026-11-20-creator-windowless-player.json",
          "memberDeclarationVerification": "validation/releases/2026-11-21-creator-member-declarations.json",
          "runtimeLookupVerification": "validation/releases/2026-11-21-creator-member-lookup.json",
          "typedArrayTest262Verification": "validation/releases/2026-11-21-typed-array-test262-player.json",
          "progress": "来源教程的十次合成、两份订单和试吃均由原始回调确认。客户端完成引导后，以原始请求写入本地角色档案，再从主界面读取主棋盘。同档重启跳过开场漫画并打开原始设置窗口。",
          "deliverable": "对照原始行为和已有项目的输入记录，从用户输入追到来源 C#、实际配置行、可观察状态及持久化。沿遇到的路径补 JS 语义与宿主。",
          "acceptance": "在新导出的 Player 实际完成一轮核心交互，核对变更前后状态和配置来源。关闭进程并重开后读回进度，业务所需的外部依赖有独立记录。"
        },
        {
          "order": 7, "priority": "P1", "title": "扩大可编辑内容与视听还原覆盖",
          "deliverable": "沿实际玩法扩展嵌套 Prefab、资源重定向、动画、Spine、字体排版、材质与音频的转换和动态使用。保留源 ID 与目标 GUID 的对应，在工程重新导出时核对引用。",
          "acceptance": "以关卡或界面为单位，对照原版同状态画面和动画、音频触发时序，回读保存重开的原生资产及其引用。给剩余类型列出可复现样本。"
        },
        {
          "order": 8, "priority": "P2", "title": "平台服务与缺源分包",
          "deliverable": "区分可在客户端还原的行为、需要真实服务的接口与缺少原代码的功能。主流程一旦实际依赖某项，将它提升到对应步骤。",
          "acceptance": "需外部服务的路径以真实接口验收。缺源逻辑记录版本、受影响功能与所需资料，单独报告可运行范围。"
        },
        {
          "order": 9, "priority": "P0", "title": "类型模型优先的原生代码导出",
          "status": "in_progress", "design": "proposals/design/类型模型优先的原生代码导出.md",
          "verification": "validation/releases/2026-11-27-native-count-class-shapes.json",
          "nativeFieldVerification": "validation/releases/2026-11-27-native-field-owners.json",
          "progress": "第 0 批：委托骨架默认不生成，宿主保留原函数体；每次导出写 native-code-metrics.json。同一样本的原生转换率为 0.24%（91 个无状态规则，0 个有状态方法），业务分层行数从 308,209 降到 37,899。Editor 冷启动导入、Play 探针和干净编译通过，行为轨迹与基线一致。第 1 批：audit-class-shapes 找到 1,919 个类，注册组件类的字段定型 64.8%；序列化实例与字段值的分母可独立复算，重复运行逐字节一致。整条继承链已定型且有实例的组件类 67 个、612 个实例。",
          "deliverable": "按来源类而非单个函数推进：恢复类形状和字段类型，生成原生类型并迁移实例，再按类型模型转换方法。外提的委托骨架不计入转换。",
          "acceptance": "按设计文档各批通过条件分别验收。转换率只计签名已定型、状态在生成类型上、宿主函数体已删除、程序集不引用 SourcePackage 的方法；SourcePackage 行数、dynamic 数量与启动注册脚本数随批次下降。",
          "batch2": "标量字段部分完成：19 个类由生成的可读组件持有字段，501 个实例改挂组件，运行时由源类原型上的访问器读写组件。Editor 中启动场景实例取值一致，addComponent 双向读写通过，回调探针与第 0 批一致。整包 Prefab 导入在第 33 个 Prefab 因 CreatorOutlineText 停止，第 0 批同样如此，为已有缺陷。",
          "next": "修复整包导入中 CreatorOutlineText 的实例对应，回读全部 501 个实例的字段值；再为节点、引擎组件、资源和数组字段建立源对象与 Unity 对象的双向映射，覆盖其余 48 个继承链已定型的组件类。"
        }
      ],
      "acceptanceCriteria": [
        "同一冻结输入可在空输出目录生成可编辑 Unity 工程，代码和资源属于同次导出。默认 Player 能进入来源首场景并执行来源组件。",
        "图形设备上有同状态首屏对照，输入改变与来源一致的游戏状态，重启读回进度。逐项保存输入身份、导出版本与运行回执。"
      ],
      "resume": "原始 Prefab 重开后保留了血条脚本对填充精灵的引用。独立验证 Player 调用来源方法，在 0.3 秒内将填充量从 1 降至 0.25，两种存档的起点、中点、结束画面均测得 266、166、67 像素。原包对象池的空池创建、归还、再次取用和清空均已通过。42 个来源引擎常量在两种存档的 Player 中逐项读回。Color 和 Size 的工厂、原型、预设及字段注册已成组恢复。原包按钮方法执行绿、黄、绿三次切换，文字与描边的 RGBA 和描边宽度均与原始引擎一致。原引擎触点与视口的 12 组数值对照通过。验证 Player 将窗口收到的按下、拖动和抬起事件交给原包输入方法，并在两次调整窗口尺寸后核对结果。 全包 3 个脚本的 32,645 处确定访问归为 2,338 种成员表达式。两个来源渲染器持有的顶点格式已在原生 Player 读回。首场景的 17 个实例已接回原字段。默认 Player 启动后，原方法更新了版本和进度文字。两次冷启动已完成来源继续按钮和对话触摸的实际输入，并显示街区与 HUD。新手合成窗口已完成排序和引导遮罩矩阵计算。两次冷启动已通过反向遮罩、三次合成和首单提交。本分支的图形验收直接运行后台专用 Player，使用进程内虚拟鼠标和离屏纹理。两代 LTS 的曲线与组合动作均已在独立 Unity Player 取样。由同批原始资料导出的 2.4 工程在新档和同档重开时均由原包确认食材掉落、十次合成与两份订单提交。九种数值类型数组保留各自的构造函数和原型，来源二进制编码器已通过原始传输保存引导检查点。同一角色冷启动后读回了相同的棋盘、修订号和游标。两代 LTS 的启动宿主共用显存纹理的渲染与输入尺寸，3.8 样例从来源 API 读回 750 × 1334 的画布及安全区。2.4 整包新档与同档重开均已通过主界面实际输入、画面及前台进程核验。主街顶部的部分数值仍显示为方块。",
      "sourceRefs": [
        "validation/releases/2026-11-22-creator-rich-text-layout-player.json",
        "validation/releases/2026-11-22-creator-asset-completion-player.json",
        "validation/releases/2026-11-22-creator-nested-field-references-player.json",
        "validation/releases/2026-11-22-creator24-38-grid-and-scroll-player.json",
        "validation/releases/2026-11-22-creator-toggle-container-selection-player.json",
        "validation/releases/2026-11-22-creator24-animation-visibility-spine-runtime.json",
        "validation/releases/2026-11-21-typed-array-test262-player.json",
        "validation/releases/2026-11-21-creator-member-lookup.json",
        "validation/releases/2026-11-21-creator-member-declarations.json",
        "validation/releases/2026-11-20-creator-typed-array-wire-player.json",
        "validation/releases/2026-11-20-creator-canvas-input-player.json",
        "validation/releases/2026-11-20-creator-windowless-player.json",
        "validation/releases/2026-11-20-creator-tween-curves-player.json",
        "validation/releases/2026-11-20-creator-mask-input-player.json",
        "validation/releases/2026-11-20-creator24-node-matrix-player.json",
        "validation/releases/2026-11-20-creator-label-sdf-player.json",
        "validation/releases/2026-11-20-creator-label-font-placement-player.json",
        "validation/releases/2026-11-20-creator24-sort-queue-player.json",
        "validation/releases/2026-11-20-creator-scene-layout-input-player.json",
        "validation/releases/2026-11-20-creator-spine-alpha-player.json",
        "validation/releases/2026-11-20-creator-label-sprite-player.json",
        "validation/releases/2026-11-19-cocos-component-lifecycle-player.json",
        "validation/releases/2026-11-19-cocos-whole-member-conversion-player.json",
        "validation/releases/2026-11-19-cocos-touch-coordinates-player.json",
        "validation/releases/2026-11-19-cocos-value-class-player.json",
        "validation/releases/2026-11-18-cocos-engine-values-player.json",
        "validation/releases/2026-11-18-cocos-instance-pool-player.json",
        "validation/releases/2026-11-18-cocos-engine-api-conversion.json",
        "validation/releases/2026-11-18-cocos-tween-player.json",
        "validation/releases/2026-11-18-cocos-misc-math-player.json",
        "validation/releases/2026-11-18-cocos-canvas-player.json",
        "validation/releases/2026-11-18-cocos-package-mask.json",
        "validation/releases/2026-11-18-cocos-source-launch-scene.json",
        "validation/releases/2026-11-18-cocos-unity-project-assessment.json",
        "validation/releases/2026-11-18-cocos-texture-player.json",
        "validation/releases/2026-11-16-cocos-bundle-inventory.json"
      ]
    },
    {
      "id": "grea:T-cocos-package-startup",
      "primaryReleaseId": "grea:R1.2.4",
      "title": "在 Unity Player 中按原 Cocos 主包的真实调用顺序恢复宿主能力",
      "workflowStatus": "in_progress",
      "description": "从同一份主包、引擎脚本和冻结范围重新生成 C#，用原包方法核对通用实现。工具在本分支维护，游戏输入与采用由消费者工程持有。",
      "acceptanceCriteria": [
        "从源工厂执行主包 require，读回已产生的引擎状态，保留首个中断的宿主路径",
        "同一候选在两个独立 Unity Player 进程中保留类注册和来源方法行为",
        "主包完成初始化后，另行验证实际资源加载、图形分配、绘制和场景启动"
      ],
      "resume": "全包导出保留原始模块加载器、依赖映射及缓存。426 个引擎工厂和 59 个平台适配工厂进入同一来源程序集。原 JS 与 C# 的 170 个 gfx 导出、四份实际布局及五组来源方法读回一致。两种存档均完成主包 require 并注册 910 个脚本，场景启动前回调分别执行 1 次和 0 次。32 节点的首场景可保存并重开。两种存档均在注册表中按 UUID 唯一对应了全部 17 个自定义组件实例，涉及 12 个来源类型。下一步把这些实例保存的字段接入来源 onLoad、onEnable、start，验证其资源请求和首屏结果。",
      "sourceRefs": [
        "validation/releases/2026-11-19-cocos-whole-member-conversion-player.json",
        "validation/releases/2026-11-19-cocos-touch-coordinates-player.json",
        "validation/releases/2026-11-19-cocos-value-class-player.json",
        "validation/releases/2026-11-18-cocos-engine-values-player.json",
        "validation/releases/2026-11-18-cocos-instance-pool-player.json",
        "validation/releases/2026-11-18-cocos-engine-api-conversion.json",
        "validation/releases/2026-11-18-cocos-tween-player.json",
        "validation/releases/2026-11-18-cocos-misc-math-player.json",
        "validation/releases/2026-11-18-cocos-canvas-player.json",
        "validation/releases/2026-11-18-cocos-before-scene-player.json",
        "validation/releases/2026-11-18-cocos-default-package-player.json",
        "validation/releases/2026-11-18-cocos-player-storage.json",
        "validation/releases/2026-11-17-cocos-registration-player.json",
        "validation/releases/2026-11-18-cocos-texture-player.json"
      ]
    },
    {
      "id": "grea:T-wasm-startup-path-recovery",
      "title": "WASM→C# 沿原游戏启动路径恢复并在 Unity Player 中实跑",
      "workflowStatus": "in_progress",
      "description": "以实际 Unity IL2CPP v29 WebGL 来源为对象，从默认入口自然启动 macOS Mono 与 WebGL Player，每轮把首个停点归为通用恢复规则、装配范围或宿主缺口，全量 133,490 方法导出与两端 Player 分别验收。2026-11-17 至 11-18 的各轮规则与验证范围见 153caf59..eb6b6bea 的提交说明及消费者工程 Research/recovery 下的回执；本条记录自 2026-11-18 接手后的结果。",
      "acceptanceCriteria": [
        "每条新规则有独立正反例，全量导出两次独立结果一致，既有完整方法零回退，原程序集编译零错误",
        "macOS 与 WebGL Player 的首次启动和冷启动结果一致，停点逐项记录原因",
        "方法恢复、装配范围、Player 运行、原 WASM 对照和项目采用分别报告"
      ],
      "resume": "2026-11-23 用户指定本任务后续交由 Claude Code 接手。交接入口为 proposals/wasm-recovery-handoff.md，首轮复核现存离线候选的版本检查及下一实际停点。\n\n2026-11-23 第一百零一轮固定方法清单最后四项已核验。工具 eaee0fd8、用例 b65c83134f。9211 合并六个键类型的泛型字典循环，24591 绑定原虚表槽位的 Object.ToString，161131 跳过已支配的重复初始化，178568 绑定新对象的原构造函数 178557。固定 3,493 项两次重放一致，原 3,193 个完整正文哈希一致，现自动完整 3,197 项。原 363 项覆盖 363/363，其中自动正文 330、审阅实现 19、运行时提供的委托入口 14。原问题集外的 263 项未生成独立正文，其中 259 项无绑定函数槽、3 项缺宿主实现、1 项泛型无托管正文。四个正文均进入 macOS 与 WebGL 制品，四次首启和同档重启各通过六个字典用例与五个日志和资源用例。24591 的互助回调未由离线启动触发，日志用例使用维护工程的 Reporter，原 159918 仍待恢复。原启动在 /ver/check_ver.php 等待离线版本响应，未到主菜单，仍可见 164507 文本渲染缺口。回归 2,241 项通过、1 项跳过，项目加本轮构建实占 99.61 GB。\n\n2026-11-23 第一百轮 MethodInfo 栈槽和泛型枚举器已核验。工具 68008246、用例 4395eb05eb。固定 3,493 项两次重放一致，原 3,192 个完整正文哈希一致。新增 174，自动完整 3,193 项，含四项来源审阅共 3,197 项。原 363 项累计 359、余 4。从 848 个泛型定义中确认三个匹配特化均属 174。+44 为入口 MethodInfo，返回区 +16 到 +32、+8 到 +24 各复制 8 字节。原注册绑定覆盖工厂、MoveNext、Current 和受约束 Dispose，GameLogic 两端制品已核对。macOS 与 WebGL 首启和同档重启四次各通过 7 个枚举器用例，方法 175 在用例中用记录式回调。游戏原启动仍停在离线 /ver/check_ver.php。回归 2,227 项通过、1 项跳过，项目加本轮构建占用 99.52 GB。余 9211、24591、161131、178568，分别缺结构化 WASM 全局读取、原虚槽声明、字段接收者布局、外部接收者写入证明。回执 startup-enumerator-context-300411.json。 2026-11-23 第九十九轮跨分片泛型和共享上下文已核验。工具 7bfcce67、用例 4f45578fbb。固定 3,493 项独立两次重放逐字节一致，原 3,191 个完整正文哈希一致。新增 141483，原 363 项累计 358、余 5。141483 按原 MethodSpec 136926 绑定有效 getter 及其等待桩，核对 RGCTX 槽的 84008、内部调用 ABI 和同接收者字段读取。另补全其依赖 141220，三个相关正文已装入两个 Player 的 BattleCore。174 的三种特化通过跨分片等价比较，函数表转发和同一 MoveNext MethodDef 135701 已核验。尚要恢复 +44 的 MethodInfo 栈槽和枚举器 16 字节返回区。同类复查 373 项，固定清单外新增 286 个完整正文候选。macOS 与 WebGL 首启、同档重启四次各通过 6 项使用记录式加载依赖的配置读取探针，重启复用默认登录，原启动仍停在离线版本检查。恢复与架构回归 2,221 通过、1 跳过。项目占用 96.74 GB。余 174、9211、24591、161131、178568，回执 startup-generic-context-300411.json。 2026-11-23 第九十八轮按引用捕获结构体已核验。工具 3be6275d93、用例 83f021f3ae。固定 3,493 项独立重放两次逐字节一致，原 3,190 个完整正文哈希一致。新增 75401，自动完成 3,191 项，连同此前四项来源审阅正文共 3,195 项。原 363 项累计 357，余 6。将 16 字节栈帧中 +8 至 +15 的捕获结构体与 +8、+12 两个引用字段合并为同一托管局部量，校验调用 75409 的 ABI 和各字段确定赋值。批查 16 个同类调用者，清单外新增 23224、90461–90464，均随被调函数通过独立 GameLogic 编译。macOS 和 WebGL 首启与同档重启四次各通过 6 项捕获探针及 27 项 UDP 探针，默认登录复用，游戏启动停在离线版本检查。Player 中的捕获回调由记录式依赖驱动。恢复与架构回归 2,220 通过、1 跳过。余 174、9211、24591、141483、161131、178568，分别缺跨分片泛型绑定、全局读取恢复、虚槽绑定、共享泛型上下文绑定、接收者布局及外部接收者写入证明。项目占用 96.53 GB。回执 startup-ref-capture-300411.json。 2026-11-23 第九十七轮 UDP 托管封装已核验。工具 db1c21a6ad、用例 d625c1f1ac。固定 3,493 项的自动正文两次重放一致，3,190 个完整正文哈希一致；另有四个经来源审阅并经实际 Player 验证的托管正文，累计 356/363、余 7。159834、159837、159838、159839 的 WASM 与 JS 导入绑定、UTF-8 释放、字节数组偏移及两个原始跨段转发桩均已核验。macOS 与 WebGL 首启和同档重启四次各通过 27 项录制式宿主探针，默认登录复用，游戏启动停在离线版本检查。真实微信 SDK 集成仍待验收。恢复与架构回归 2,219 通过、1 跳过。75401 的局部函数名称对齐后还有捕获结构体与引用字段的栈布局冲突。项目占用约 96.51 GB。回执 startup-datagram-host-300411.json。 2026-11-23 第九十六轮首次读表路径已核验。工具 69018fabfd、用例 50258d36ec。固定 3,493 项独立两次重放一致，3,190 个完整正文哈希稳定；累计 352/363，余 11。沿 136739 及四个调用者的源读点反查，已绑定读表路径及上游覆盖 1,315 个函数。原 1,052 个未定宿主复制点有 26 个落在这些路径内，加上两个启动入口片段共 155 个。还缺 227 个间接分派的运行期目标，其中 167 个槽号来自内存读取；启动入口到首次读表未闭合，运行期覆盖与否仍待证。恢复与架构测试 2,218 通过、1 跳过，用哈希匹配的程序集和离线资源重建，两端首启及同档重启仍停在离线版本检查。占用约 96.32 GB。回执 startup-reader-paths-300411.json。 2026-11-23 第九十五轮写入追踪已收尾。工具 43ba6ea6bb、用例 91d34d266e。增加 WASM 存储、批量写入和已绑定宿主复制的区间追踪，扫描 212,264 个原函数字节，无确认的运行期覆盖。恢复与架构测试 2,214 通过、1 跳过，固定方法结果一致。回执 startup-shared-writes-300411.json。 2026-11-23 第九十四轮正文已核验。工具 dbb7e3555c、用例 5670b546a4。固定 3,493 项两次重放一致，已有 3,186 个正文哈希一致。恢复四个调用者 7189、7192、7193、7195，累计 352/363，固定清单余 11 项。核明十项表的零初始化与活动段 11557 写入，绑定原读表 MethodDef 136739 并在原声明程序集生成转发。136739 超出固定清单，写入别名证明与实际读表功能闭环仍待完成。独立 Player 四次各通过 142 项。装入新正文的离线验证包在 macOS 和 WebGL 首启与同档重启均停在版本检查，读表实现保留显式缺口。项目占用约 96.30 GB。回执 startup-shared-table-300411.json。 2026-11-23 第九十三轮方法正文已核验。工具 1c577d2bed、用例 aed81c4c9c。固定 3,493 项两次重放一致，原有 3,184 个正文哈希一致。恢复 8359 和 165677，累计 348/363，余 15 项。验证跨分片 InternalCall 转发桩、闭合泛型接口的 MethodSpec 与调用 ABI、双精度合流和带掩码转换。将两项正文装入隔离的恢复工程后重建 macOS 和 WebGL，两端首启、同档重启均保留默认登录并停在离线版本检查。独立 Unity Player 在两端的首启和同档重启各通过 124 项检查，均运行到第 30 帧。项目占用约 99.87 GB。回执 startup-native-calls-300411.json。 2026-11-23 第九十二轮方法正文已核验。工具 57faf01e27、用例 649cdc3250。固定 3,493 项两次重放一致，原有 3,182 个正文哈希一致。恢复 17999 和 25132，累计 346/363，余 17 项。验证私有引用字段的接收者类型、原声明程序集内的标量读取方法、合流处的路径读取及装箱头范围证明。macOS 和 WebGL 验证用 Player 首启及同档重启四次各通过 105 项并运行至第 30 帧。整包启动证据沿用第七十八轮。项目占用约 99.86 GB。回执 startup-private-chains-300411.json。 2026-11-23 第九十一轮方法正文已核验。工具 3796363ed0、用例 b4390956c0。固定 3,493 项两次重放一致，原有 3,180 个正文哈希一致。恢复 8390 和 30511，累计 344/363，余 19 项。验证闭合 HashSet 的 16 字节布局、私有缓冲区成员、保护区内外的返回区复用、窄栈槽确定赋值与字面零的分离。macOS 和 WebGL 验证用 Player 首启及同档重启四次各通过 98 项并运行至第 30 帧。整包启动证据沿用第七十八轮。项目占用约 99.86 GB。回执 startup-private-frame-300411.json。 2026-11-22 第九十轮方法正文已核验。工具 c6948103a9、用例 31a0b41e2f。固定 3,493 项两次重放一致，原有 3,178 个正文哈希一致。新增两个完整候选，累计 342/363，余 21 项。验证闭合列表计数的整数类型、隐式和显式零值入口的局部槽生命周期，以及逐字节的栈读确定赋值。macOS 和 WebGL 验证用 Player 首启及同档重启四次各通过 89 项并运行至第 30 帧。整包启动证据沿用第七十八轮。项目占用约 99.85 GB。回执 startup-closed-list-frame-300411.json。 2026-11-22 第八十九轮方法正文已核验。工具 7a2130ee01、用例 848846c7b4。固定 3,493 项两次重放一致，原有 3,176 个正文哈希均一致。恢复两个完整候选，累计 340/363，余 23 项。验证共享栈槽的到达定义、复制至独立枚举器存储、循环和异常清理的栈槽读取，以及分支汇合后的等价接收者地址。macOS 和 WebGL 独立 Player 首启及同档重启四次各通过 81 项并运行至第 30 帧。整包启动证据沿用第七十八轮。项目占用约 99.73 GB。回执 startup-result-lifetimes-300411.json。 2026-11-22 第八十八轮方法正文已核验。工具 92442e1cc7、用例 b87415389a。固定 3,493 项两次重放一致，原有 3,174 个正文哈希均一致。新增两个完整候选，累计 338/363，余 25 项。验证公开实例属性转发、接收者的原始求值、宽 Nullable 字段复制、闭合值类型枚举器返回布局。枚举器样本剩余阻点为循环与异常清理中的同地址栈槽生命周期。macOS 和 WebGL 独立 Player 首启及同档重启四次各通过 74 项并运行至 30 帧。整包启动证据沿用第七十八轮。项目占用约 99.61 GB。回执 startup-member-bindings-300411.json。 2026-11-22 第八十七轮方法正文已核验。工具 749b6f585f、用例 8513ef0c2e。固定 3,493 项两次重放一致，原有 3,171 个正文哈希均一致。新增 30453、159827、160389 三个完整候选，累计 336/363，余 27 项。验证共享物理栈地址的不同分支布局、汇合前的类型化快照、跨分片原生清零和整值复制、两个闭合 Nullable<long> 参数的交错复制。macOS 和 WebGL 独立 Player 首启及同档重启四次各通过 68 项并运行至 30 帧。整包启动证据沿用第七十八轮。项目占用约 98.60 GB。回执 startup-reused-frame-slots-300411.json。 2026-11-22 第八十六轮方法正文已核验。工具 ff92e4ca9a、用例 44f8fdc894。固定 3,493 项两次重放一致，原有 3,169 个正文哈希均一致。新增 176928、177129 两个完整候选，累计 333/363，余 30 项。根据原签名证明调用的 out 写入，约束 ref 的确定赋值，并从已写满的私有结构体读取确切成员。30453 仍需区分同一栈区的两种布局与生命周期，159827 仍需绑定跨分片的帧填充和复制。macOS 和 WebGL 独立 Player 首启及同档重启四次各通过 63 项并运行至 30 帧。整包启动证据沿用第七十八轮。项目占用约 98.17 GB。回执 startup-aggregate-frame-references-300411.json。 2026-11-22 第八十五轮方法正文已核验。工具 0789d8f34c、用例 f5bf840fa8。固定 3,493 项重放两次，原有 3,161 个正文哈希均一致。新增 8 个完整正文候选，累计 331/363，余 32 项。核对复用栈槽内的枚举装箱及原异常保护区，验证循环引用选择中零初值的类型恢复，以及字典枚举器的完整返回、键值对复制和标量覆写时的到达定义。macOS Mono 和 WebGL 独立夹具首启及同档重启每次通过 60 项并运行至 30 帧。整包启动证据沿用第七十八轮。项目占用约 97.5 GB。回执 startup-stack-lifetimes-300411.json。 2026-11-22 第八十四轮方法正文已核验。工具 c9144751e4、用例 5c2315585e。固定 3,493 项重放两次，原有 3,157 个正文哈希均一致。新增 4 个完整正文候选，累计 323/363，余 40 项。通用恢复核对窄引用参数与相邻对象槽、同分片的 Monitor 清理配对，以及 24 字节枚举器返回和两个 Current 成员。静态表初值由零初始化和活动数据段共同提供，四个读表方法缺共享内存的运行期写入范围证明。macOS Mono 和 WebGL 独立夹具的首启及同档重启各通过 39 项并运行至 30 帧。整包启动证据沿用第七十八轮。项目占用约 97.3 GB。回执 startup-static-tables-and-frame-layout-300411.json。 2026-11-22 第八十三轮方法正文已核验。工具 2bc7624b75、用例 317e0be5c9。固定 3,493 项重放两次，原有 3,155 个正文哈希均一致。新增 2 个完整正文候选，累计 319/363，余 44 项。闭合列表枚举器的 16 字节返回按两个 8 字节复制验证，保留迭代器状态机对完整值的保存、推进、读取和清零。保留捕获对象的操作数以及拆箱地址的分时校验和读字行为。macOS Mono 和 WebGL 独立夹具首启及同档重启各通过 19 项并运行至 30 帧。整包启动证据沿用第七十八轮。项目占用约 96.9 GB。回执 startup-closed-enumerator-300411.json。 2026-11-22 第八十二轮方法正文已核验。工具 361ecaa63c、用例 e77b0f9d41。固定 3,493 项重放两次，原有 3,154 个正文哈希均一致。新增 1 个完整正文候选，累计 317/363，余 46 项。恢复活动异常栈交接、共享函数的跨分片释放绑定，以及内层只转递异常析构的初始化与保护区配对。保持带类型的栈帧和异常保护块。两份方法的下一阻点是闭合泛型枚举器的值类型返回缓冲区。macOS Mono 和 WebGL 独立夹具首启及同档重启各通过 11 项并运行至 30 帧。整包启动证据沿用第七十八轮。项目占用约 96.4 GB。回执 startup-exception-handoff-300411.json。 2026-11-22 第八十一轮方法正文已核验。工具 b6bf8b5d31、用例 f1aa08deff。固定 3,493 项重放两次，原有 3,149 个正文哈希均一致。新增 5 个完整正文候选，累计 316/363，余 47 项。恢复两级清理的异常链，用逐字节到达定义验证栈槽复用、前置调用的不逃逸以及枚举器的跨块返回复制。分配和构造在相同的异常出边上合并。五份正文均通过 C# 语法检查。macOS Mono 和 WebGL 独立夹具首启及同档重启各通过 7 项并运行至 30 帧。尚有三个异常结构缺口，集中在活动异常栈交接、跨分片析构调用和异步清理区配对。整包启动证据沿用第七十八轮。项目占用约 95.9 GB。回执 startup-enumerator-lifetimes-300411.json。 2026-11-22 第八十轮方法正文已核验。工具 c2764a2a91、用例 3f20e48eda。固定 3,493 项重放两次，原有 3,147 个可生成正文哈希均一致。新增 2 个完整正文候选，累计 311/363，余 52 项。恢复固化参数的 64 位调用包装，以及由同一析构接续的正常和异常路径。外层 catch 处理清理失败，清理成功后原异常对象及抛出帧得到保留。macOS Mono 和 WebGL 独立测试工程首启及同档重启均通过 7 项并跑到 30 帧。仍有 7 个异常结构缺口，包含嵌套枚举器的帧槽复用、活动异常栈、跨分片析构调用和异步清理区。整包启动证据沿用第七十八轮。项目占用 95.46 GB。回执 startup-nested-cleanup-300411.json。 2026-11-22 第七十九轮方法正文已核验。工具 de3ccaf274、用例 df926a451e。固定 3,493 项方法正文重放，原有 3,145 个可生成正文哈希均一致。固定剩余 56 项两次重放均新增 176867、176968 两个完整正文候选，累计候选 309/363，余 54 项。循环尾部冗余块出口的归一化作为恢复回退。保留嵌套枚举器在原指令中的赋值顺序，两个正常出口可合并已证明无副作用、仅会传播原异常的清理。相邻清理区即使共用栈槽和函数，也按活动范围绑定内层 catch。两项进一步到不可访问字段。macOS 与 WebGL 的独立 Unity 测试工程首启和同档重启各跑到 30 帧，保留异常身份及对象运行时类型。包级业务验收仍用第七十八轮回执。固定剩余 9 项首因为异常结构，其中 164751 与 176670 共用外层类型化处理器的着陆路径。下一步联合验证内层清理成功、清理失败进入外层 catch 与 resume。项目占用 95.03 GB。回执 startup-exception-cleanup-300411.json。 2026-11-22 第七十八轮已核验。工具 6f192f901b、用例 9c613326b7。固定 3,493 项两次重放得到 3,177 完整、260 抽象、17 部分、39 缺正文。第 72 至 77 轮固定缺口均为 57，本轮补全 30454，原始 363 项累计补全 307，余 56。分支合流前的字段读取保持每条正常返回路径的 out 赋值。相同 231 个根导出 55,152 项，51,299 完整，原有范围补全 3 项，54 个新类型带入 270 个完整方法。两个范围重复编译各九程序集逐字节相同。原始显式或内联构造指令证实并装入 50 个构造目标。双平台普通入口与定向入口均首启、同档重启，普通离线仍待版本响应，定向仍为 20 服务、162 活动和 61/136 数据模块。本地注册回调已越过 5218，下一条 5229 落到已证实为空、仍在装配范围外的构造 104089。相机两条空分支均返回假并写零，有效相机到达 164785 的未装入依赖。按固定清单优先处理 13 个异常保护区，先比较 164751 和 176670，后续成批核对同级分派的构造依赖。 项目占用 94.47 GB。回执 Research/recovery/startup-camera-packet-300411.json。 2026-11-22 第七十七轮已核验。工具 ef29520c7f、用例 b9404527b0。固定 3,493 仍为 3,176 完整、260 抽象、17 部分、40 缺正文，本轮固定补全 0，原始 363 累计补全 306。相同 231 根扩展到 54,882，完整 51,026，旧范围补全单步枚举器 18999，72 个新增类型带入 361 个完整方法。两个范围各重复导出，九程序集逐字节一致。泛型约束、原始构造操作数和接口槽把行构造、嵌套对象与解包依赖装入运行包。两端定向首启与同档重启均读完原物品表 6,041 行，嵌套字段摘要与独立原包解码相同。参数 48 为 9999 且原表无此键，玩家已赋值并建立七个独立装备槽，七个配置均为空。普通离线入口停在版本请求，定向登记仍为 20 服务、162 子项、61/136 模块。下一轮优先恢复按消息选择的协议工厂构造依赖。本地登录响应已走到好友请求 5218，工厂 96037 已恢复，包内 104029 仅有声明，原始函数为空构造。同一工厂的 50 个构造目标均在当前运行范围外，单独导出 50/50 完整，其中 24 个是在调用处内联的空构造。按相同根和原始调用关系复测首发消息与后续启动，继续分组处理固定 57 个缺口。 项目占用 94.99 GB。回执 Research/recovery/startup-nested-protocol-300411.json。 2026-11-22 第七十六轮已核验。工具 3486964f62、用例 8efb3d1921。跨 WASM 无条件 block 的共享泛型 getter 现能保留原接收者、实参计算与 out 写回。相同 231 个根，上一轮 54,410 个方法中补全 11 个，之前完整的 50,550 个正文摘要保持一致；自动新增 15 个依赖类型的 111 个方法，其中 103 个完整。新范围 54,521 个方法中完整 50,664 个。固定 3,493 项中完整 3,176 项、抽象 260 项，原 363 个问题累计补全 306 个，余 17 个部分和 40 个缺正文。两范围分别独立导出两次，各自九个程序集逐字节一致。通用离线装配从两端原始运行日志识别已预载包中缺失的动态请求，首启和同档重启读取参数表 343 行，参数 48 等于 9999，物品表原始字节也成功加载。普通离线停在 /ver/check_ver.php；定向达 20/20 服务、162 个活动子项、61/136 数据模块。两端四次本地原协议登录均在 93570 的 IL_0008 创建 93560 时遇到声明占位，玩家与装备尚未赋值。独立解码消费原物品表全部 1,175,559 字节，6,041 个不同 ItemID 全部逐行核对，9999 出现零次。下一轮优先把封闭泛型反序列化循环实际构造的行类型、行构造与嵌套解包调用纳入运行装配，验证 93570→93560 和 93573→93563；子类型 93560–93564 的五个原始方法均可定向补全。用两端四次登录验证 6,041 行装入、查无 9999 后玩家与七个装备槽的真实状态。并以 18999 的 Dictionary.GetEnumerator 隐藏返回槽、MoveNext、Current 和 KeyValuePair 值读取作为共性恢复切入，复核固定集 8562/8564 同类调用和各自较早的栈帧诊断。独立确认事件仍在 25183。 项目占用 96.26 GB。回执 Research/recovery/startup-generic-lookup-300411.json。 2026-11-22 第七十五轮已核验。工具 fdd86fba79、用例 4c0aebda47。GREA 按 IL2CPP 泛型上下文绑定类和构造器，核对封闭字段布局、构造顺序与异常前的写入，再恢复原目标忽略接收者的字段内部地址调用。固定 3,493 项完整 3,176 项，原 363 项已补 306 项，余 17 项部分及 40 项缺正文。相同 231 个运行根的 54,410 项新增 9048、18456，累计完整 50,550 项。两个范围各做两次导出，九个程序集分别逐一相同。macOS、WebGL 普通离线首启与同档重启仍等待版本响应。定向路径注册 20/20 个系统、162 个活动子项及 61/136 个数据模块。本地原协议响应两端四次均成功构造物品配置管理器，实际冷查询进入 17635，默认配置尚未缓存、玩家对象尚未赋值。两种封闭类型各有独立集合，独立输入验证两次冷填充、两次缓存命中与异常后仍为空。下一轮验证 GetGoodsConfig（17635）在共享泛型间接调用后跨 WASM block 读取原接收者 +32 并传递 TryGetValue 的 out 值，同样字节形态还有 145、18999。并补齐离线资源目录的泛型动态请求，原包 FuncParamConfig 有 343 行，参数 48 指向物品 9999，两端当前对该路径均报 unmapped-key。随后重放实际登录路径并检查缓存、玩家赋值与七个装备。独立确认事件仍在 25183。 项目占用 96.41 GB。回执 Research/recovery/startup-shared-field-ctor-300411.json。 2026-11-22 第七十四轮已核验。工具 1e10e2dfe3、用例 1cff4f9fde。依据原方法内的字节覆盖恢复同一标量字段的重叠清零，遇到读取、调用、分支或不明值时结束匹配。固定 3,493 项完整 3,176 项，原 363 项已补 306 项，余 17 项部分及 40 项缺正文。同一 231 个运行根覆盖 54,410 项，补全 18440、8509，累计完整 50,548 项。两种范围各自两次导出的九个程序集一致。macOS、WebGL 普通离线首启与同档重启等待版本响应。定向注册 20/20 个系统、162 个活动子项和 61/136 个数据模块。两端本地原协议响应均进入 18440，先写两项再首次创建配置管理器，在 9048 停住，玩家对象尚未赋值。在独立用例提供已初始化的配置管理器后，原构造函数创建七个不同装备对象。非零字段和两次不同的默认配置验证清零边界。8509 在正常和中途抛错时保留原集合操作顺序。下一轮优先恢复值类型键与引用类型值并存的开放泛型构造函数。针对 9048，核对六个源实例，证明没有独立槽的 119688 与 26221 的共享关系、函数 14878 的两次泛型间接构造调用及 +8、+12 的封闭类型字段布局。再重放本地登录响应并检查默认配置首次创建和装备列表，复测两端首启和重启。独立确认事件仍在 25183。项目占用 96.91 GB。回执 Research/recovery/startup-split-field-clears-300411.json。 2026-11-22 第七十三轮已核验。工具提交 217a2c9e29，用例提交 49c00aaed4。GREA 可按原始导入证明必需宿主的多次调用顺序、双字符串封送及释放，并识别 P/Invoke 包装体中的自调用误判。固定 3,493 项完整 3,176 项，原 363 项已补 306 项、余 17 项部分及 40 项缺正文。同一 231 个运行根的 54,410 项补全 160989，累计完整 50,546 项。两种范围各自重复导出，九个程序集逐一相同。普通 macOS 与 WebGL 离线首启和同档重启均等待版本响应，定向路径到 20/20 服务、162 个活动子项、61/136 数据模块。两端各两次用本地协议响应触发 18003，原上报模块依次更新四项并生成四份离线截获请求。随后 18003 经 20990、18469 进入 18440。下一轮从原函数 21418 的连续单字节写入恢复相邻字段清零，重点核对偏移 +37 至 +43 的覆盖、字段宽度和余下字节，保留分配与调用前后顺序。按同一写入形态筛查固定余下 57 项和运行范围的同类方法。用已注册服务重放同一响应，实测两端首启和重启，核对装备初始化及下一阻点。独立确认事件仍在 25183。项目占用 97.36 GB。回执 Research/recovery/startup-required-report-host-300411.json。 2026-11-22 第七十二轮已核验。工具提交 f848d66552，用例提交 19b68c261f。泛型类 RGCTX 现能还原构造集合的跨类型调用、接口约束回调、私有栈帧装箱和直接泛型基类构造顺序。固定 3,493 项保持 3,176 项完整，原 363 项余 17 项部分恢复及 40 项缺正文。从实测的 8981 接入池的 9116 至 9119；原范围额外补全 9042、9044、9240。231 个根覆盖 54,410 项，其中完整 50,545 项。两种范围分别重复导出，九个程序集逐一相同。双端真实首启和同档重启验证池注册、分配、销毁、后进先出复用及清池前记录实际类型和数量。用原协议构造器和已注册服务重放本地成功响应后，18003 在两端均越过池，进入 160989。下一轮先恢复双字符串宿主导出的参数生存期及平台绑定，验证原始导入 a.Fd 对应的键值写入和上报初始化。记录离线行为。独立的泛型确认事件仍在 25183。普通离线入口等待版本响应，定向初始化到 20/20 服务、61/136 数据模块。项目占用 97.40 GB。回执 Research/recovery/startup-generic-pool-300411.json。 2026-11-22 第七十一轮已核验。工具提交 af3fd64af3，用例提交 83e8bdf7e4。恢复器在常量位移后保留托管对象的已注册字段布局。固定 3,493 项中补全关卡结算方法 30513，原 363 项累计 306 项完整，剩余 17 项部分恢复和 40 项缺完整正文。上轮运行范围内补全 17 个旧缺口，另 1 项转为部分恢复，已有 50,397 份完整正文哈希一致。228 个根包含自动识别的 2764、2767，再从实测的失败处理和预加载入口接入 31546、160315，最终 230 个根覆盖 54,406 项，两种范围各自的两次导出均复现九个相同程序集。双端普通及定向首启、同档重启已验证。关卡超时返回并保留其它暂停原因。三次预加载失败均在共享泛型事件 25183 停止，定向调用两个原始回调后确认取消、重试、过期和重复调用的结果。登录响应 18003 已越过 31547、160299，macOS 下一帧为 GameMemPool<T> 构造 9116。接续先查 TypeDef 1071 在闭合 GameCoroutine 上的构造与 Alloc 注册，8981 的 Alloc 已有 MethodSpec 123208。确认事件另有精确的 MethodSpec 142810。普通入口等待离线版本响应，定向完成 20/20 服务和 61/136 数据模块。项目占用 96.32 GB。回执 Research/recovery/startup-preload-confirmation-300411.json。 2026-11-21 第七十轮已核验。工具提交 39d3879edb，用例提交 75b75046b9。恢复器按特化注册函数的全部 WASM 操作数核验闭合泛型实例方法的内联字段转发，补全窗口方法 2764、2767。固定 3,493 项逐方法结果相同，原 363 项累计 305 个完整，余 17 个部分、41 个缺完整正文。上轮 54,007 项的 50,382 份完整正文哈希一致，另补 2 项。运行根从 225 增至 226，以实测入口 177130 自动带入协程与帮助类的 13 个原始方法，运行范围达到 54,020 项。两种范围各两次独立导出，均复现九个相同程序集。两端各通过普通与定向首启和同档重启。两次窗口排序、关卡通知 30506 的两个分支以及游戏缓存未命中的 272 字节资源回调均通过。登录响应 18003 的下一处为 31547，原构造与 31546 回调均可独立恢复。后续优先从已补全的 2764 刷新调用边到 31637，再沿闭合单例的反射构造和委托目标纳入装配。普通离线入口仍缺版本响应，定向完成 20/20 服务、61/136 数据模块。用例占用 96.59 GB。回执 Research/recovery/startup-window-search-300411.json。 2026-11-21 第六十九轮已核验。工具提交 b50921bd1c，用例提交 5a89b4663f。已恢复共享泛型方法中的捕获类、构造与回调所需的原始委托绑定和装配。固定 3,493 项新补 2 个，原 363 项累计补齐 305，余 17 个部分正文、41 个无完整正文。同一批 225 个运行根因新增原始依赖由 50,788 项扩至 54,007 项。固定与运行范围各独立导出两次，分别复现 9 个相同程序集。大型跳转表保留 254 路分派，生成的 C# 最大嵌套由 259 降至 6，Unity 的编译器及封装验证通过，531 组行为对照一致。两端各验证普通与定向首启和同档重启。缓存命中、类型不符与空提供方，以及窗口捕获回调均已走通。接续优先证实 2764、2767 对封闭泛型列表偏移 +8 的读取，并将已独立恢复的异步冷加载入口 177039 及其执行依赖从普通调用装入。默认离线入口仍缺版本响应，独立初始化达到 20/20 服务、61/136 数据模块。用例占用 96.43 GB。回执 Research/recovery/startup-generic-captures-300411.json。 2026-11-21 第六十八轮已核验。工具提交 9edb85a01f，用例提交 6b74f4f364。Python 恢复器对跳转表实际指向的连续块单独计算预算，原始 254 路分支方法 161009 已装入两个 Player。移除外部工具搜索路径后相同正文可复现。固定 3,493 项新增 0，3,173 个完整正文哈希一致。原 363 项累计补齐 303，余 17 个部分正文、43 个无完整正文。相同运行范围 50,788 项新增 1，完整 47,401 项。两种范围均独立重放两次，分别得到相同的 9 个程序集。两端普通及定向首启和同档重启共 8 次。定向运行经原始资源目录读取 5,319,066 字节加密表，按 16 字节分段解密，经原始泛型读取器核对 105,429 行的全部字段及顺序。封装程序集的 531 组对照相同。登录响应 18003 与关卡通知 30506 均走到 UI 方法 2756。下一批可同时修复 2756 及固定清单中的 165548、165562 所需的泛型捕获类声明、方法句柄与委托装配，重放原始三条路径。普通离线入口缺版本响应，独立初始化为服务 20/20、数据模块 61/136。项目实占 97.42 GB。回执 Research/recovery/startup-segmented-text-300411.json。 2026-11-21 第六十七轮已核验。工具提交 31b6a933eb，用例提交 9c2df88a24。固定 3,493 项重复导出补齐 3 个泛型方法，原有 3,170 个完整正文保持相同哈希。原 363 个问题累计补齐 303 个，余 17 个部分正文、43 个无完整正文。相同运行范围 50,788 项补齐 9 个，47,400 项有完整正文，两次的 9 个程序集逐字节一致。外部工具目录和可执行路径为空时，7 个重点方法的原始函数绑定和托管正文逐字节复现。低层 C# 工具为历史上 84 个缺口对应的 98 个原生函数提供对照，直接采用的托管正文为 0。当前 60 个缺口对应的 69 个原生函数也都有低层对照。双端原始和定向首启及同档重启合计 8 次。泛型事件的两种退订、对象池扩容复制及删除完成，272 字节配置的引用释放与注册表清理返回。配置驱动的下一处为方法 161009。该方法有 9,562 条指令、259 层嵌套及 254 路跳转。隔离放宽限额得到的纯 Python 托管候选和上游低层 C# 在 531 组输入中都与原始 WASM 字节一致，尚待生产装配及双端真实配置验收。原始离线入口仍缺版本响应，独立系统初始化完成 20/20 个服务、61/136 个数据模块。项目实占 96.65 GB。下一步为大规模多路分支建立有界的正式恢复规则。固定清单优先处理 18 个布局首因和 13 个异常流程。回执 Research/recovery/startup-pool-arrays-300411.json。 2026-11-21 第六十六轮已核验。工具提交 3e223e1f48，用例提交 ce01b34abf。Python 恢复器用原始函数槽、接收者类型和返回类型绑定公开成员，记录合并后的等价实例方法，并按注册布局恢复引用和闭合值字段清零。固定 3,493 项独立重放两次，本轮 4 个部分正文补成完整。原 363 个问题累计补齐 300 个，余 17 个部分正文、46 个无完整正文。原有 3,166 个完整正文保持；同一运行范围 50,772 项补齐 11 个，47,365 个原完整正文哈希一致。扩大范围后两次各 50,788 项，47,391 个完整，9 个程序集逐字节一致。5 个重点方法在外部工具目录与可执行搜索路径为空时独立恢复。剩余 63 个方法对应的 77 个原生函数都有低层 C# 对照。双端首启和同档重启共 8 次。定向场景验证 41 条语言映射、三种迭代器状态与原始资源释放。配置读取 272 字节、清空资源引用后停在对象池的泛型列表追加。原始离线入口到达版本服务，重试再次发起请求。独立系统初始化完成 20/20 个服务、61/136 个数据模块。项目实占 95.47 GB。下一步将泛型上下文的扩容调用和引用数组写入一起恢复，同时按首因推进固定清单的 21 个布局问题和 13 个异常流程。回执 Research/recovery/startup-reference-release-300411.json。 2026-11-21 第六十五轮已核验。工具提交 24042bd705，用例提交 33cbf5e3dc。Python 恢复器补充布尔属性的原生字段判断、异常清理中的未使用实参、分支汇合后的静态委托目标，以及托管数组到核心库 Array 的转换。固定 3,493 项重放两次，本轮新增 3 项，原 363 项累计补齐 296 项，余下 21 个部分正文、46 个无完整正文。相同的 50,335 项合计新增 8 个完整方法，46,934 个旧完整正文哈希一致，另有一个字段非空判断恢复为来源属性。扩大依赖后两次各导出 50,772 项，其中 47,365 项完整，九个程序集一致。四个托管方法在纯 Python、外部工具目录和命令搜索路径为空时独立重现。两端定向实测六种静态回调、正则匹配两路、SDK 错误处理和原始资源 272 字节分段复制及重入。资源释放停在共享泛型虚方法 164250，已核实它清除接收者上偏移 24 的四字节字段。原始离线启动在两个平台的首次与同档重启均停在版本服务；网页点击重试再次发起检查。独立系统初始化 20/20 个服务、61/136 个数据模块。项目最终 97.37 GB。余下 67 项对应的 81 个原生函数均已有低层 C# 对照，首个阻点为布局 21、异常 13、调用绑定或访问 11。下一步将已证实的接收者字段清零和共享虚方法装配联通，同时合并复核剩余同类布局与异常问题。回执 Research/recovery/startup-source-bindings-300411.json。 2026-11-21 第六十四轮已核验。工具提交 47227475be，用例提交 424aaa9c05。Python 恢复器保留重叠整数栈槽的原始位，核对按条件选择的结构体字段、分支汇合处的实例调用、枚举器异常清理和泛型无帧尾调用。8 个原生函数有独立的低层 C# 对照，6 个托管方法在无外部工具环境生成相同正文。固定 3,493 项重放两次，原 363 项累计补齐 293 项，余下 23 个部分正文、47 个无完整正文。相同 49,865 项增加 20 个完整方法，既有 46,640 个完整方法哈希一致。扩展后两次导出 50,335 项，完整 46,935 项，九个程序集一致。桌面和 WebGL 首次、同档重启均验证两处原始登录时间、极端 64 位 ID、双向列表回收刷新以及版本字典的 9 个字段和缺键默认值。桌面回环代理对照出现版本对象并到达宿主方法 160989。封闭 IPv4 及 IPv6 回环后，双端原始离线入口均停在版本检查，浏览器实际点击可重试。独立系统初始化完成 20/20 服务、61/136 数据模块。项目最终 96.18 GB。余下 70 项都有上游低层视图，按各项首个阻点为布局 23、异常流 14、调用绑定或访问 11。下一轮先按真实偏移和接收者类型复核可共用的布局规则，并复核相同异常处理形状。回执 Research/recovery/startup-frame-layouts-300411.json。 2026-11-21 第六十三轮已核验。工具提交 18f00e281e，用例提交 f8d61e7754。GREA 的 Python 恢复器逐字节核对虚调用的按值副本和私有帧生命周期，在原位置补回调用器固化的整数参数，按表槽、签名与原函数核对跨 WASM 分片的接口查找。两个分片上有十二个原生函数的独立上游 C# 对照，移除外部翻译器后仍生成哈希一致的三个新增正文。固定 3,493 项重放两次，累计补齐 288/363，余下 27 项部分正文、48 项无完整正文。相同扩展范围 49,655 项增加 7 个完整正文，既有 46,440 个完整正文哈希一致。补入测试依赖后两次导出 49,865 项，完整方法 46,640 个，九个程序集一致。桌面与 WebGL 首次启动和同档重启均验证相机拖动的两个角度状态和限幅，以及本地双音源的创建、参数与异常。战斗返回按原配置和事件登记到达地图处理 26021 和回退 25183，仍缺两层同时存活的临时帧和共享泛型的签名绑定。双端原始离线入口均卡在版本检查，WebGL 点击可重试。53 个原包成员、721 个缓存条目、5 个数据归档成员及 27,947 条 TextAsset 记录中未找到相应版本响应。独立系统初始化仍为 20/20 个服务和 61/136 个数据模块。项目末占用 97.85 GB。现余首个阻点为布局 26、异常流 15、调用绑定或访问 11。固定余项中已有 71 项可直接检查原始指令，只有 178586 出现多个独立栈分配点。后续优先核对多方法共用的字段和值类型布局。回执 Research/recovery/startup-dispatch-values-300411.json。 2026-11-21 第六十二轮已核验。工具提交 86f00ed21a，用例提交 a96fb2798b。通过原生字节和八个上游 C# 函数核对嵌套枚举器的共享返回区、混合字宽复制和共同清理。Python 逐次绑定栈上返回值、保留各正常出口执行的赋值，并保留原始表调用的元数据求值。移除外部工具、离线运行生成的三个新正文均与完整导出一致。固定 3,493 项两次重放，新增 3 项，累计 285/363，余 30 项部分正文、48 项无正文。相同扩展范围 49,637 项共增 22 项，原有 46,400 个完整正文哈希一致。装入 18 个新增依赖后，两次独立导出 49,655 项，共 46,440 个完整方法，九个程序集逐字节一致。桌面和开启托管异常检查的 WebGL 在首次启动和同档重启中验证两个不同 64 位分组的清理、顺序、组队约束与两项通知状态写入。此用例显式提供两个已登记通知名，原始管理器的冷初始化另卡在枚举数组转换。两端原始离线入口均返回两个事件，版本请求缺少响应，WebGL 实际点击后可重试。独立系统初始化入口完成 20/20 个服务和 61/136 个数据模块。项目末占用 97.83 GB。现有首个阻点中布局 26、异常流 15、调用绑定或访问 14。已重放全部 15 个异常样本，其中八个能识别部分托管捕获。八个仅报告调用绑定问题的方法中，五个缺少托管目标、两个受访问限制、一个有两个候选。纯 Python 原型单独重放剩余 78 项，证明虚分派中完整值参数的重复临时复制可再生成一个候选，该候选尚未编译和运行，未计入交付。逐项清单与双端运行见用例回执 startup-chat-notifications-300411.json，SHA-256 b304131cde606b53a0ea1c99b85c59fe7ea3971b5ea2901c35e9bbf5889d3355。 2026-11-21 第六十一轮已核验。工具提交 e0ec673aca，用例提交 f8ce7981e0。原生字节、WABT 指令和上游 C# 共同确认两个静态函数表目标不读取传入的临时栈地址。Python 按原生参数、签名与唯一槽位证明栈槽可复用，在另一分片和另一种闭合字典上也补全了一个方法。移除外部工具并离线运行时，两份正文均与正式导出同哈希。固定 3,493 项两次独立重放，新增 1 项，累计 282/363，余部分正文 30 项、无正文 51 项。原扩展范围 49,623 项共增 2 项，包含固定范围新增项。加入读取依赖后的 49,637 项中有 46,400 个完整方法，两次编译九个程序集逐字节相同，既有方法中 11 个有意修正取余。原始资源表的 105 次公开查询在桌面与启用托管异常检查的 WebGL 上通过首次及同档重启。异常负例触发了五处捕获中的三处。默认 WebGL 关闭托管异常检查，刻意输入空引用时有差异，同包的正常对照已重新通过。两端普通启动返回两个事件，到达离线版本检查，缺少源端响应。系统初始化用例桌面完成 61/136、默认 WebGL 完成 63/136，启用异常检查的 WebGL 完成 61/136。项目末占用 95.86 GB。剩余最多的三类为布局 26、异常流 16、调用绑定 14。下轮可从两个嵌套枚举器共用返回偏移 16 的存活范围切入；两处 40 字节复制的原始辅助函数已核验，单独识别复制未使方法完成。逐项清单、双端日志及上游适用范围见用例回执 startup-shader-path-map-300411.json，SHA-256 2098dfd44d0e85e4eff67a64b90e22a54cee15ed020f07bdf55a2de20d62f8e5。 2026-11-21 第六十轮完成开源转译器与 Python 恢复规则的对照。工具提交 15a96e2b10，用例提交 df4bf31fe4。固定 3,493 项重放两遍，原 3,151 个完整正文及九个程序集字节一致。累计 281/363，剩余 30 个部分正文和 52 个无正文。Python 静态分析按原始签名追踪直接调用的私有栈写入，保留五处类型化 catch。一个资源方法的阻点已转为泛型枚举器的隐藏返回缓冲区，另两处方法报告相同的泛型返回类型诊断。在同一数值样例上，WABT 与上游的 Unity Mono 输出 14/16 一致，Python 导出器 16/16。扩展范围定向重新生成 11 个既有方法，九个程序集编译零错误，11 个 IL 方法均有边界分支。此次未重跑游戏 Player，沿用第五十九轮的启动证据。接续应从 24 字节枚举器的返回区、键值对拷贝和 catch 出口的栈槽活跃性入手，继续使用同一批方法核验。用例回执 startup-transpiler-python-300411.json 及相邻 363 项清单。 2026-11-21 第五十九轮已验收。沿用开源工具优先的工作流，用 wasm2usharp 从原始函数生成的 C# 作为行为对照，由恢复器绑定托管引用、字段和原始调用。固定 3,493 项两次回放新增 1284、178645，原有 3,149 个完整正文未变化。累计 281/363，余 30 个部分正文、52 个无正文。同一扩展范围 49,623 项净增 27 个完整正文，其中包含固定范围的两项。原 46,358 个完整正文未变化，九个程序集重复编译逐字节一致。两端各完成首次与同档重启，七组字符串选择的对象身份逐项相同。原始启动读到 57 条文本，完成事件调用，版本检查挂起后恢复并返回，离线来源尚缺服务端响应。浏览器点击确认重走原始版本检查。界面文字仍缺顶点值的栈帧绑定，原始函数的两个整顶点写入已核实为 108 字节。全套 5,560 项通过，项目末占用 98.42 GB。恢复器本地提交 3e8a267038，用例提交 fdd6841d48，逐项与双端证据见用例的 startup-effect-paths-300411.json 及相邻清单。已对 17 个仅有异常路径诊断的方法运行同一轮筛查。其中 10 个在异常展开时无法识别决定分支的调用返回值。176712 的五个调用已能识别托管捕获，余五处原生异常匹配和 18 处标志地址引用，优先核实这些路径是否可达，再重放全批。筛查尚未增加补全数。 2026-11-21 按用户最新方向采用开源转译器优先。现有 code inspect-wasm-functions 可加 --csharp-view，用 wasm2usharp 0.2.3 转译完整原始分片并按原始函数编号、签名、模块和方法体 SHA-256 保存所选 C#。两个原始分片实际运行，固定 84 项映射为 98 个不同原生函数。另有 1 个界面方法和 4 个已完成的对照函数。两次产品调用与独立的具名选取所得 103 份函数文本逐字节一致。4 个对照方法在 Unity Mono 和 WABT/Clang 上的 88 组返回值与内存核对通过。Cpp2IL 主分片 60 个 DLL 中的 84 项有 80 项抛出占位、4 项无 IL。WebAssemblySharp 对两原始分片的导入类型未能解析。累计仍为 279/363，剩余 32 个部分正文、52 个无正文，本次未进行新的 Player 验收。下一步用已转换正文补托管绑定，先处理 20 个只有同分片直接调用的方法。141 个不同直接目标中 66 个已有可绑定的托管实现或运行时证据。19 个方法涉及同一元数据初始化函数，11 个涉及类初始化，8 个涉及分配。1284 的两个直接目标均已定位，优先完成该方法的对象字段、返回引用及原业务入口核验，再扩至同批。此前两项规则候选维持 WIP。用例提交 e5db37ad77，证据 startup-open-source-backends-300411.json 及相邻逐方法清单。 2026-11-21 第五十八轮已验收。恢复器依据原生表槽、函数签名和异常退出路径重建跨分片析构调用、64 位 invoke 包装函数以及外层清理保护的类型化 catch。固定 3,493 项独立导出两遍，9 个程序集逐字节一致。18120、178570 补全，165936、178568、178645 取得部分正文，原有 3,147 个完整正文保持一致。累计 279/363，剩余 84（部分 32、无正文 52）。原扩展范围另补全 62254、178708。版本检查协程 178708 有五处类型化 catch 和一次异常清理，24 个原始调用依赖已解析。新范围 49,623 项两遍编译零错误、9 个程序集一致。macOS 和 WebGL 原始启动各完成首次与同档重启，均发起版本请求、挂起、恢复、结束，未取得服务端版本信息。WebGL 实际点击确认按钮后二次进入原始检查，原始界面渲染 164507 同时影响文字。离线控制组仍分别为 61/136、63/136。核对 2,996 条原始来源清单，按命名定位的 VersionCfg 是解密配置。下一步查证原始版本响应的来源，并把文本绘制的结构体返回、UIVertex 数组步长和接口调用与固定范围的布局缺口合批。完整测试 5,554 通过、78 跳过，磁盘实测最高 98.617 GB，结束 98.487 GB。工具提交 9787b640e4，用例提交 27d57e2fcb。回执 Research/recovery/startup-update-unwind-300411.json。 2026-11-21 第五十七轮完成。通用恢复器用被调用 WASM 原函数证明非末尾栈地址参数的入口值未读，并区分枚举器隐藏返回区与同址暂存、装箱的基本值。固定 3,493 项独立导出两遍，新增 176878、178674，原 3,145 个完整正文保持一致。累计 277/363，剩余 29 个部分正文和 57 个无正文。按原始启动协程依赖扩大装配到 49,614 项，新选入 136 个方法或声明，其中 62 个具备完整非空正文。原有 46,285 个完整正文保持一致。两种范围均零编译错误，各自 9 份程序集独立重放逐字节相同。macOS 和 WebGL 均已验证离线默认登录、首次启动及同档重启，原始启动路径读取 57 条配置和 8 个字符的标题，两个事件调用均返回，观测队列为空。随后图片地址初始化和更新协程创建返回，四次均停在原始版本检查协程 178708 的异常清理路径，尚未进入主界面。独立用例在两端均验证资源池两次调用的集合和计数。固定范围内 24 个异常方法涉及 104 组方法与目标槽，18 个方法与新启动阻点共用首个异常匹配参数判定，12 个存在先清理后匹配的调用路径，其中 6 个重叠。下一轮从两种异常路径入手，重放同一批 86 项并复测离线 Player。产品套件 5,548 项通过，78 项跳过，1,380 个子测试通过。项目占用最终为 95,842,050,048 字节。通用实现 c8ab76c5，项目验收 8759d12cd7。2026-11-21 第五十六轮完成。通用恢复器按原注册槽恢复栈上枚举装箱与字符串转换，支持跨程序集私有引用字段下的公开标量、窄整数字段读取和共享泛型调用的引用槽回写。固定 3,493 项重放两遍，净增 1 项 20137，原 3,144 项完整正文指纹不变。最初出现 5 个候选，另外 4 个依赖同一可写稀疏查找表，15 个初始输入与托管执行一致，计算地址写入的反例证明初值不足以确定运行期常量，4 项继续保留。累计 275/363，剩余 29 个部分正文和 59 个无正文。扩展范围 49,478 项，在原选区净增 23 项，原 46,244 项完整正文保持一致，另选入 20 项。两种范围均独立导出两遍，各自 9 个程序集逐字节一致。保留默认登录与离线资源。macOS 和 WebGL 原始启动各两次，从同一资源键装入与原件逐字节一致的 2,379 字节，将 57 条文本写进游戏字典，查询标题 1048 返回 8 个字符。两个平台均在启动事件 178674 的上报入口停住，未到主界面。该方法属于固定未恢复项，已按原函数和 MethodInfo 定位 Dictionary<string,string> 的值类型枚举器返回、复制和 MoveNext。文字网格回调 164507 并发报错。默认业务入口依次维持桌面 61/136 和浏览器 63/136，均加载两张定点表，注册 20 项服务和 162 个活动子项。后续按全部根因组合挑选整批，剩余 88 项快速重放用时 8.921 秒。优先处理 24 个仅受异常控制流影响的方法，并与启动上报的 20 个共享诊断方法同批回归，两组去重 44 项。已逐方法核对这 44 项的原始函数与调用前登记的 MethodInfo，在 20 个方法中找到集合 GetEnumerator，其中字典 7 个、列表 14 个、散列表 2 个，部分方法使用多种集合。具体收益以完整正文对照为准。工具 3b4bfe28，消费者 7e657e3f85，验收回执 Research/recovery/startup-text-resources-300411.json。全套 5,546 项通过，78 项跳过，1,380 个子测试通过。项目实测最高 99,330,260,992 字节，正式工程未采用本次隔离 Player。 2026-11-21 第五十五轮完成。按全部根诊断归并剩余方法，先快速重放整批，再合并多项通用规则验收。98 个方法中 31 个跨多类阻点。包含来源签名的快速重放用时 9.279 秒，产生 9 个候选，与两次固定范围全量编译净增完全一致。固定 3,493 个方法净增 9 个，其中 3 个宿主字符串读取和 6 个分段泛型、参数布局或操作数恢复。原 3,135 个完整正文指纹一致。累计补齐 274/363，尚有 30 个部分正文和 59 个无正文。49,458 个扩展方法中共补全 50 个，含上述 9 个，原 46,194 个完整正文一致。两种范围均重复导出，9 个程序集分别逐字节相同。由原始字节执行 48 次、投影执行 96 次。macOS 和 WebGL 的原始更新入口在首次启动和同档重启中均返回 940 字节原始配置并写入渠道和版本地址。两端更新协程均停在泛型单例创建的构造函数 178690，该函数未装入启动程序集，原始字节在指令 85、93 仍缺类型和取址证明。同期文字网格回调 164507 最先报错。默认登录和离线资源路径四次均加载两张定点数表，完成 20 项服务和 162 个活动子项。桌面数据模块达到 61/136，浏览器达到 63/136，尚未抵达主界面。下一批将布局、调用目标和操作数类型一同快速重放，涉及 52 个固定方法，其中 32 个的已知阻点全部在这三类。已核原始同一个复制函数同时出现在 4 个剩余固定方法和文字网格回调。其余按互斥分组有 24 个异常控制流、4 个宿主导入、9 个其他方法。配置启动阻点另列运行验收。全套工具复跑有 5,537 项通过、78 项跳过、1,380 个子测试通过。项目验收后实占 97,349,349,376 字节。工具提交 87b9658f，消费者验收 77bc641501。回执 Research/recovery/startup-host-string-queries-300411.json，逐方法记录 Research/recovery/startup-363-after-host-string-queries-300411.jsonl。 2026-11-21 第五十四轮完成。固定 3,493 个方法净增 10 个完整正文，其中 8 个可选宿主回调转发、2 个值类型完整成员复制。原 3,125 个完整正文指纹一致。累计补齐 265/363，余 33 个部分正文和 65 个无正文。扩展启动名单有 49,458 项，上一轮已选方法中 52 个补全，包含固定范围这 10 个。另 42 个都曾超出控制流嵌套深度，其中 40 个为协议创建或解包。新选 88 项，原有 46,054 个完整正文一致。两个范围各自重复导出，九个程序集分别逐字节相同。两端默认登录及离线资源首次启动、同档重启均加载两张定点数表，完成 20 项服务和 162 个活动子项。桌面数据模块完成 61/136，第 62 项配置地址为空。浏览器完成 63/136，第 64 项仍缺方法 19929 的异常清理。另行执行原始更新入口，两端都进入恢复的协程 178468，首次异常均为宿主配置读取 160976。额外两对 Player 运行检验八个宿主方法的缺席、空成员和回调，原始 WASM 及生成目标另行核对异常传播。项目实测最高 96.25 GB，保留 94.14 GB。通用实现 0af7011e，消费者逐方法台账与验收 1488d7c8ab。下一批将 160976 与三个固定清单的宿主字符串返回包装合并，通过原始指针转换、释放与跨段间接分派逐一核实。其余优先重放以值布局为首阻点的 25 项和以异常控制流为首阻点的 24 项，分别追踪同一方法的多重阻点、固定净增及实际启动出口。 2026-11-21 第五十三轮完成。原始固定 3,493 个方法本轮补全 8 个，原 3,117 个完整正文指纹一致。原始问题累计 255/363，余 35 个部分正文、73 个无正文。通用规则从原始访问器恢复多字段值类型传参、按位写入、单字段数值转换和共用函数的结构体返回，并核实了私有输出缓冲区边界和静态方法别名。扩展启动范围 49,370 项，上一轮已选方法中 34 个补全，包含固定范围 8 个。此前 45,235 个完整正文保持，新增选择 893 项。96 个已知调用方驱动的装配补入上轮全部 25 条遗漏调用边的 23 个目标。两份范围各自重复导出并与最终生成器逐项复验，9 个程序集一致。两端首次启动和同档重启保留原始入口、默认登录、离线资源、两张表、20 项服务和 162 个活动子项。桌面端完成数据模块 61/136，第 62 项缺原始宿主配置字符串。Web 端完成 63/136，第 64 项原始方法仍有两处异常清理捕获，尚未抵达主界面。全套工具测试 5,510 项通过、78 项跳过、1,380 个子测试通过。项目验收后实占 95,790,854,144 字节。工具提交 4a8afc4a，消费者验收提交 501c925579。按全部根诊断交叉归并，调用目标、对象类型和字段偏移涉及 40 个不同方法，13 个目前只出现这三类。下一批从 5 处共用的复制函数及另 1 处经重叠复制转发的调用入手。原始函数经 2,220 组对照，包含 804 组重叠区间。验证带引用值类型、范围与别名，以及上述三类共现的缺口。19 条次生异常路径调用原始动态终止处理器。直接及间接回调都保留为待恢复。按同一固定清单净增及双端真实启动出口验收。 2026-11-21 第五十二轮完成。固定 3,493 个方法本轮补全 11 个，上一轮为 5 个。既有 3,106 个完整正文指纹保持，原始问题累计补全 247/363，余 41 个部分正文和 75 个无正文。通用恢复覆盖按值传入的多字结构体、跨程序集字段写入、帧引用与私有字段组合、多个出口共同约束的查找表、条件构造和捕获后再抛出。装配器可从同源的两份方法清单自动找出新增完整正文的调用方，按给定深度补入依赖。此次从 41 个调用方找到 4 个遗漏目标。扩展启动范围共 48,477 项，上一轮已选方法中有 55 个补全，包含固定范围的 11 个，既有 45,049 个完整正文指纹保持。两个范围的最终生成器均复验逐方法结果、编译来源和 9 个程序集。双端首次与同档重启均保留默认身份、离线目录、两张定点表、20 个服务及 162 个活动子项。桌面两次完成 61/136 个数据模块后停在缺失的原始启动配置，浏览器两次完成 63/136 个，原先的请求初始化声明异常已消失，首个异常移至下一数据模块的深层异常处理。剩余首个诊断中 28 个为布局、24 个为异常处理、22 个为调用绑定或访问。定向回放在其中 19 个异常方法中记录到相同的零类型异常匹配，其中 13 个为直接调用、6 个经表槽调用，原始函数表将两组绑定到同一份 118 字节的函数正文。下一批成组验证该调用的异常出口及结构体调用 ABI，并以原始配置生产链及双端首次和同档重启复核启动出口。 2026-11-21 第五十一轮完成。按共同的源码结构合并异常清理、迭代器成员调用及无接收者依赖的调用投影。从原始析构、清理调用及再抛出指令核对异常专属清理，覆盖直接调用和跨分段函数表转发。在相同的 3,493 个方法中新增 5 个完整正文，既有 3,101 个完整正文指纹保留，原始问题累计 236/363，余 50 个部分和 77 个无正文。同一组规则在 48,315 个扩展启动方法中共补全 41 个，包含固定范围的 5 个，原有 45,008 个完整正文指纹保留。两个范围各自重复导出并编译，九个程序集逐字节一致。桌面和浏览器首次启动与同档重启均保留默认身份、两张定点表、20 个服务与 162 个活动子项。桌面两次完成 61/136 个数据模块，原始宿主配置在离线启动的前置协程中尚未接回。浏览器两次完成 63/136 个数据模块，网络协程已执行到嵌套请求的初始化，该调用在当前程序集仅有声明。定向选取该类型与其迭代器的 11 个方法后，其中 10 个可生成完整正文；另 1 个涉及跨控制流的待构造对象。下一验收批按共同阻点集中处理程序集传递依赖、字段布局和异常帧多入口。每组先定向回放，再合并成一次固定与扩展清单复跑以及双端首次和同档重启。固定范围、扩展范围、真实业务出口和项目采用分别留存。 2026-11-21 第五十轮完成。固定 3,493 个方法全量重放两次，新增 1 个完整正文，累计 231/363，余 50 个部分和 82 个无正文。扩展启动范围增至 48,315 个方法，两次导出的九个程序集均逐字节相同，原有 40,645 个完整正文不变。泛型类型展开按独立布局与方法计量，保留整批数据读取和耗时上限。对相同的 476 个工厂构造，原有 201 个指纹保持，隔离预算新增 255 个，识别表槽分派的原始基类静态初始化再新增 13 个，共 469 个；7,528 条调用获证，90 个构造首次进入程序集。依据被调函数在所有路径上的到达定义证明未使用的帧地址，恢复列表和字典值枚举器。双端首次与同档重启通过此前的第 47 个模块，桌面完成 61/136 个模块，浏览器 63/136 个；枚举器读到的离线样本为零行。桌面下一阻点为启动配置未传入的版本地址，已从原始宿主脚本定位配置对象及串行化出口。浏览器下一数据模块和另一个协程暴露深层控制流与异常恢复问题。同一批 31 个来源方法中 26 个有零类型参数的异常匹配；下轮成组证明捕获、清理和再抛出语义，再跑固定清单和双端启动。每批汇总固定清单净增、装配增量和实际业务出口。 2026-11-20 第四十九轮完成。固定 3,493 个方法重复导出，新增 5 个完整正文，累计 230/363，余 50 个部分和 83 个无正文。先前 3,095 个完整正文均保留。扩展导出 43,696 个方法，先前 38,482 个完整正文的源码指纹保持，两次独立导出的九个程序集逐字节相同。对 21 个已触达的泛型工厂，按原始调用者、具体方法实例、包装器和构造正文核实 3,204 条调用，覆盖 201 个构造，其中 111 个新进入装配。恢复整值帧返回、到达定义及受保护的调用。双平台首次和同档重启均由原始路径创建并读取存档，数据初始化从 41 项推进至 46/136。第 47 项的值类型列表枚举器仍无完整正文。相同 476 个候选的对照显示，泛型类型展开预算跨方法累积会掩盖可证正文，逐项归零能保留旧的 201 个并额外证明 255 个。后续优先修复批量预算隔离和多个方法共用的枚举器模式，按固定清单与实际启动分别核验。 2026-11-20 第四十八轮完成。固定 3,493 个方法全量重放，原有 3,092 个完整正文保持，从 141 个待修方法中新增 3 个完整正文，累计 225/363，余 54 个部分、84 个无正文。相邻且同出口的分配和构造异常区可联合恢复，两处原始槽均被记录。启动装配补入 554 条经元数据和原始空正文核实的隐式基类构造关系，涉及 22 个父构造。扩展至 41,390 个方法，两种口径各自独立重放两次，九个程序集逐字节一致。两目标首启及同档重启均完成 41/136 个原始数据模块，新增定时器入队。另有两个文件方法在双端通过正负路径，一个成功路径仍受目录依赖阻塞。第 42 个模块已命中闭合泛型存档工厂的构造占位。下一批按原始 MethodSpec 和可达调用点解析该工厂全族，同时按首个失败指令归并布局、异常和调用组，以固定清单净增和真实双端出口验收。 2026-11-20 第四十七轮完成。固定 3,493 项新增两个有原始指令的完整方法，累计 222/363，余 141（56 个部分、85 个无正文）。扩展 41,384 项，两种口径各独立重放两次，九个程序集、源码和引用均一致。通用规则已从同一 RGCTX 槽恢复带实参的静态成员调用，并从已登记的共享实现恢复无独立槽的静态成员。两目标首启及同档重启均进入原始泛型工厂；第 20/136 个数据模块构造实例时，编译后的隐式基类构造调用命中声明占位。下一批对已达构造函数沿元数据父类链补齐有原始字节证明的依赖，并同时筛查字段与值布局、异常流、调用目标这三组固定范围缺口，再统一重放、双端实测。 2026-11-20 第四十六轮完成。固定 3,493 项与扩展的 41,384 项各独立重放两遍，编译零错误，源码、引用及九个程序集一致。固定范围新增 1 个完整正文，2 个无正文方法首次产生部分正文，3,089 个原有完整正文保持。累计 220/363，余 143（56 个部分、87 个无正文）。先前发现的 32 个归档目标沿有来源指令的普通调用、虚声明和委托绑定扩展到 79 个位置、64 个已编译的独立方法。macOS 与 WebGL 首次启动、同档重启均通过原先的活动初始化出口，数据中心依序完成 19/136 个模块；第 20 个模块访问泛型单例时中断。下一批核对共享泛型类中带实参的 RGCTX 静态分派和无独立槽的被调静态成员，继续用同一固定范围核算净补全。 2026-11-20 第四十五轮。固定 3,493 项两次独立导出，新增 6 个完整正文，另有 1 个无正文方法恢复为部分正文。原始 363 项已补全 219，余 144（54 项部分、90 项无正文）。扩展启动范围 41,093 项两次重放，较上轮已选范围补全 27 项，新增选择 30 项；38,130 个先前完整正文均保持。两种范围各自的源码、编译输入、引用和 9 个程序集一致、编译零错误。来源字典注册、枚举值的实例调用和实例自身的虚调用连通后，27 个具体类型共用 7 个来源实现。两个平台的初启及同档重启均通过此前第 105 个活动子项，在第 147/162 项遇到一个有原始正文的普通调用，所属类只进入了归档。已将同一启动图中同类的 32 个调用目标整批重放，32 项均能生成正文，分属 9 个类型。下一阶段按实际调用边装配这些方法，并按原始异常处理路径给固定清单中的 36 项分组，确认整批增量后统一双端复测。 2026-11-20 第四十四轮完成。固定 3,493 项和扩展启动 41,063 项各独立重放两遍，源码、编译输入、引用及九个程序集分别一致，零编译错误。较上轮固定清单新增 5 个完整方法（191、8392、160292、164290、164291），原有 3,078 个完整正文及状态保持，累计 213/363，余 150（59 个部分、91 个无正文）。较上轮已选的较大范围补全 196 个，原有 35,406 个完整正文保持。最后一个中间检查点之后，扩展范围补全 98 个，其中 33 个构造函数共享纯常数、58 个构造函数复用经原始指令逐条验证的直接基类初始化。另验证跨程序集原始非公开字段的按值读取。两端各自首次和同档启动均观察到独立二维数组、38/38 和 82/82 个子模块以及基类两项字段值，原始路径由活动项 99 推至 105/162。下一步沿集合元素到非虚基类辅助方法再到虚调用的接收者传递，验证 27 个具体工厂类型。剩余固定清单首个阻点中布局 37、异常 36、调用及访问 26；按具体指令和证据需求合批，以平均净补全约 20 为计划目标，分别报告固定清单、扩展范围和实机结果。 以下为本轮中间记录。2026-11-20 第四十四轮进行中，按固定清单的共因合批，每轮以平均约 20 个净补全为工作目标。中间候选补齐矩形数组分配、维度和元素访问、私有帧清零与宽复制、带异常清理的泛型枚举器返回缓冲区复用。固定 3,493 个方法独立重放两次，新增 4 个完整正文，累计 212/363，余 151（60 个部分正文、91 个无正文）。两次重放的 9 个程序集逐字节一致，原有的 3,078 个完整方法保持。实际启动选择扩至 41,025 个方法，上轮范围内新增 157 个完整正文（含上述 4 个），原有 35,406 个完整方法保持，两个范围单独统计。macOS 和 WebGL 首次启动及同档重启均进入原登记顺序的第 99/162 个活动子系统，实测完成前 23 项签到子模块注册。下一处位于第 24 项的构造函数，原始压缩整数常量由两个字段初始化器使用。余项按最新首个技术阻点计，字段和值类型布局 38、异常控制流 36、调用绑定及可访问性 26，优先将这三组可验证的子类和实机阻点合并验收。本轮仍在进行，上一正式轮次余 155。2026-11-20 第四十三轮将闭合泛型调用、值类型栈槽、精确类比较、基类虚分派和字典枚举合并验收。固定清单新增 15 个完整方法，累计 208/363，余 155（60 个部分正文、95 个无正文）。固定范围原有 3,063 个完整方法保持。较大的原运行范围补全 59 个，含固定范围的 15 个，另选入 563 个。固定 3,493 项和运行 38,479 项各重放两遍，九个程序集分别逐字节一致。两端首次和同档重启均加载两项配置单例，进入第 39 个活动子系统，当前受阻于两次矩形数组分配。后续每批同时纳入实际启动阻点和原始指令、布局或调用约定相同的方法组，在小范围内逐组重放，再统一构建和验收。优先调查 36 个异常控制流、34 个字段和值布局、30 个调用及访问缺口。原始异常路径重放中有 6 个方法在同一个 finally 清理对象构造识别步骤停止，可与矩形数组纳入下一批。规划以每轮约 20 个完整方法为目标，实际数量从固定清单的状态变化计算。 2026-11-20 第四十二轮固定清单补全 13 个，累计 193/363，余 170（72 个部分正文、98 个无正文）。私有栈区按调用参数迭代推导布局，另恢复可空布尔写入及接口间接调用。上一轮的运行范围另计，本轮其中 16 个原有缺口得到完整正文。扩展后的 37,916 个方法独立重放两次，9 个程序集逐字节一致。双端首启与同档重启均走过前一个配置单例构造。下一个配置单例已经执行至内联泛型间接调用，仍留有该调用和随后字段写入两处来源缺口。下一批按相同原始操作和调用约定归组，优先处理布局 43、异常控制流 36、调用及访问 35。 2026-11-20 第四十一轮固定清单补全 11 个，累计 180/363，余 183（85 个部分正文、98 个无正文），另 4 个方法进入下一类阻点。同批通用规则在上一轮 36,953 个运行方法中补全 32 个。扩展闭包为 37,249 个，两份独立重放的 9 个程序集逐字节一致。双端首次启动和同档重启均登记全部 162 个活动子对象；开始逐项初始化后，第 3 个来源子类型的闭合泛型单例构造只装入声明。原构造重放留下 3 处泛型访问与字段布局缺口。下一轮同时按原生调用目标、托管类型和布局覆盖收集多组候选；剩余首因中布局 50、调用 39、异常 36。 2026-11-20 第四十轮已完成，固定清单净增 10 个完整方法，另 2 个从无正文推进到部分恢复，累计 169/363，余 194。连续两轮各补全 10 个。真实双端首启及同档重启均在第 19 个数据模块内登记前 150 个活动子管理器。下一处原始构造使用一条 i64.store 写入两个相邻的 32 位只读枚举，先按布局、偏移、写入宽度和构造上下文归集同类，再重放固定清单与运行装配。余额中首因为字段或值布局 51、调用身份或访问 43、异常控制流 38。2026-11-20 按用户要求，将后续验收改为批量。共用固定方法基线，先按相同首因清点受影响的方法，比较真实指令并按可验证的通用规则成组处理；组内用定向重放识别后续缺口，组合后重复导出 3,493 项并核对 macOS/WebGL 首启和同档重启。单列完整正文净增、推进到下一个缺口的方法和自然启动出口。第三十九轮已完成。固定清单净增 10 个完整正文，另 1 个从无正文推进到部分恢复，累计 159/363，余 204。两端首次和同档重启都完成 18 个数据模块，第 19 项创建子管理器时停在隐式基类构造 15132。接续按该工厂的完整继承链做装配检查，同时批量处理 38 个异常流候选和 62 个布局候选中的同形指令，优先核对处理器入口、清理路径及有原始类型身份的字段偏移。每条规则先测试匹配和反例，再合起来做一次双端验收。第三十八轮已验收。固定范围累计补齐 149/363，余 214。两端都完成了首个数据模块的初始化，第二个模块初始化时缺少嵌套单例构造 22458。将 38 个异常路径、12 个结构体枚举器和 7 个泛型集合值参数纳入同一批定向验证。2026-11-20 第三十七轮。固定范围累计补齐 148/363，余 215。两个 Player 首次及同档重启均成功创建原始客户端并完成第六个系统的命令注册，首个数据模块的构造函数 19369 缺装配。接续从原始模块初始化入口成批核对 136 个泛型工厂的具体构造和接口调用；同时处理构造前字段写入顺序。详见下方第 2 项。2026-11-20 第三十六轮。固定清单累计补齐 144/363，余 219。两个跨程序集输入方法及其被内联的目标已实际装配，四次启动均越过微信菜单查询，UISys 完成注册。第六个系统 DataCenterSys 构造 GameClient 时调用 GameBase 的 CreateTcpClient（165490）受阻。下一步按已完成构造与空引用的分支合流处理原始工厂并核对装配深度。详见下方第 2 项。2026-11-20 第三十五轮。原始 152 项界面控制器注册全部完成。macOS 与 WebGL 的首启和同档重启都在下一项微信菜单边界查询停止，固定范围仍余 221。接续从原始 SDK 分派和 ClientRect 结构验证离线设备能力边界。详见下方第 2 项。2026-11-20 第三十四轮。固定清单累计补齐 142/363，余 221。两端的首启和同档重启均完成前 48 项界面控制器注册，第 49 项原始接口实现按当前范围归档。接续按具体工厂接收者的接口槽装配精确方法及其初始化依赖，保留原始范围核算。详见下方第 2 项。2026-11-20 第三十三轮。固定范围累计 130/363，余 233。两端首启和同档重启均已创建前十个控制器，九个登录回调挂接成功。接续验证委托 Invoke 与重载目标的实际签名，同时跟踪原始文本绘制的值类型 ABI。详见下方第 2 项。2026-11-20 第三十二轮。固定清单累计 130/363，余 233。两端首启和同档重启均挂上七个登录回调，第八个遇到事件编号初始化依赖缺失。沿泛型工厂的实际返回对象解析后续接口分派。详见下方第 2 项。2026-11-20 第三十一轮。自动装入全部 152 个源控制器构造，两端首启和同档重启均实际加入第 1 个；订阅第 1 个界面事件时停止。固定范围累计补齐 108 个、余 255 个。详见下方第 2 项。2026-11-20 第三十轮。固定清单补齐 107 个，余 256。双端进入 UI 控制器注册；首个构造缺装配，继续处理泛型工厂的约束转换与闭合构造。详见下方第 2 项。2026-11-20 第二十九轮。两端设备查询已接通，首启和同档重启实际进入鼠标界面初始化。macOS 缺对应预制体映射，WebGL 加载预制体后在方法 74460 写异步操作私有状态时停止。固定清单累计仍为 103，余 260。详见下方第 2 项。2026-11-20 第二十八轮。固定范围新增 14 个由运行时提供并已验证的委托成员，累计 103 个（89 个已恢复或复核的方法体、14 个运行时成员），余 260 个。原始 WASM 及两端安装产物已分别验证；实际启动仍在第 5 个系统的设备信息查询处停止。详见下方第 2 项。2026-11-20 第二十七轮。两端原始 UI 根、Canvas 和四处 Sprite 引用均已在首启与同档重启实测，均走到宿主设备查询。构造依赖随定时器分配调用自动装入，四种循环定时器及单次回调重入通过安装产物实测。新增 8 项，累计 89 个、余 274 个。详见下方第 2 项。2026-11-20 第二十六轮。恢复泛型按键及索引读取、六种源类型转换和原异常重抛。新增 3 个完整方法，累计 81 个、余 282 个。macOS 和 WebGL 均在首启和同档重启回填原始 20 项配置，并各自读回修改后的伤害提示数量 37。已完成 4 个系统注册；第 5 项在 macOS 缺原界面根的目标平台资源，WebGL 已生成画布并进入设备信息宿主调用。继续对照原始资源的层级、脚本、图像和跨包引用。详见下方第 2 项。2026-11-20 第二十五轮。原始嵌套 JSON、对象构造及枚举器私有返回区已核对。新增 17 个完整方法，累计 78 个、余 285 个。WebGL 首次通过原始界面根和两份材质，macOS 缺对应离线映射；同档重启底层 JSON 能解出 20 项设置，原始泛型按键读取仍阻断设置对象回填。继续核对多种返回 ABI 和转换异常流。详见下方第 2 项。2026-11-20 第二十四轮。新增 10 个完整方法，累计 61 个、余 302 个。两端首次启动通过原始设置 JSON 写入，同档重启准确复现原始读取中的构造缺口。优先装入画质分级和异常上报的已恢复依赖，核对反序列化构造及集合恢复。详见下方第 2 项。2026-11-20 第二十三轮。对共享泛型值转对象逐个证明原始装箱、函数表分派及剩余指令一致，四份实现覆盖五个源实例。两端首次及同档重启通过设置字典填充，随后停在 JSON 序列化器中已内联的跨程序集字段选择。累计 51 个，余 312 个。详见下方第 2 项。2026-11-20 第二十二轮。通过嵌套只读分支证明异常标记未改变，保留六个有真实调用的捕获区。原设置在两端首次及同档重启中均加入存档缓存（20 项、默认音乐 2）。首次写入时遇到泛型值写入方法；两端独立写入／重开控件均证实尚无持久数据。累计 50 个，余 313 个。详见下方第 2 项。2026-11-20 第二十一轮。共享泛型键经过委托、查重和插入，macOS 和 WebGL 首启及同档重启均写入原始 8 条音乐记录，默认 ID 为 2。固定范围新补全 1 个，累计 49 个、余 314 个。新阻点为本地数据读取中的异常处理；另有重复键分支仍待恢复。详见下方第 2 项。2026-11-20 第二十轮。泛型循环的共同入口、空值和空表出口已恢复；实际两端首启与同档重启均读取原表并在第一条记录的键转换前停止。已验证安装程序集解码 8 行、72 个字段值。固定范围累计 48 个，余 315 个。下一步处理泛型键在委托、字典和分支间的传递。详见下方第 2 项。2026-11-20 第十九轮。两种共享读取器从行类型推导配置文件名，四个泛型事件重载验证通过，累计 48 个，余 315 个。两端首启及同档重启已进入具名读取器，尚未解码音乐配置行。下一步核对不同键 ABI 的值传递、装箱与字典插入。详见下方第 2 项。2026-11-20 第十八轮。共享泛型虚方法里的字典构造与文件分派通过两端首次和同档重启，累计 44 个，余 319 个。原游戏已创建音乐字典，数据行仍为零。下一步为二进制资源读取器核对泛型方法的多组代码登记和参数用途。详见下方第 2 项。2026-11-20 第十七轮。恢复多字段构造及共享类上下文分配后，固定范围新补全 3 个，累计 43 个、余 320 个。两端首启和同档重启均写入延迟加载标记并进入派生类的文件加载方法，当前尚无音乐配置行。下一步恢复共享虚方法中传递类参数、比较器和泛型字典构造的调用。详见下方第 2 项。2026-11-20 第十六轮。内联泛型属性调用恢复后，运行集增加 7 个完整方法和 1 个部分方法。固定 3,493 项累计补全 40 个，余 323 个。两端首次及同档重启均进入默认音乐查询并停在泛型资源容器的延迟加载。下一步从共享实例的类上下文构造、虚分派和固定集中的构造字段写入入手。详见下方第 2 项。2026-11-20 第十五轮。运行集两项对象池依赖补齐，固定范围累计 40 个，余 323 个。WebGL 首启与同档重启均跑完 852 条音频查询，原路径记录两个独立句柄。两端都已创建音频管理器，默认音乐查询成为共同停点，另用只标记该异常文本的 WebGL 对照验证其方法身份。下一步恢复受保护调用后内联的泛型属性返回值。详见下方第 2 项。2026-11-19 第十四轮。固定范围补全 5 个，持续目标累计 40 个，余 323 个。WebGL 首启与同档重启均在原业务路径缓存兼容性判断，资源引用表新增第一条音频路径，分配句柄时停在对象池的共享泛型方法。macOS 仍停在默认音乐查询。下一步核对方法上下文缓存、泛型容器分配及闭合属性中内联的非公开调用。详见下方第 2 项。2026-11-19 第十三轮。固定启动范围补全 4 个，持续目标累计 35，余 328。WebGL 两次从原包读取资源释放配置，6 条记录的顺序和字段完全一致，后续停在资源兼容性查询。macOS 两次均停在默认音乐查询。下一步检查封闭泛型调用内联后的字段访问，以及兼容性查询中取址、装箱的字节型局部量和跨程序集依赖。详见下方第 2 项。2026-11-19 第十二轮。固定范围补全 4 个泛型资源字典方法，持续目标累计 31，余 332。运行范围共补全 15 个方法。两端首启和同档重启通过上轮阻点。macOS 已创建音频管理器，WebGL 已取得第一份映射的音频组件。下一步从原属性内联时的私有字段读取和共享异常处理区域入手。详见下方第 2 项。2026-11-19 第十一轮。固定范围补全 6 个方法，持续目标累计 27，剩余 336。装配器沿泛型读取器刷新普通方法，并从实际接口槽装配跨程序集实现。两端均通过配置头和记录解码，具体资源引用分支和启动阻点分别记录。下一步优先泛型类实例方法槽与值类型字段的构造前初始化。详见下方第 2 项。2026-11-19 第十轮。固定启动范围新补全 11 个方法，余 342。双端首启和同档重启都从已预载包取得原始音频配置字节。首次异常已定位到配置读取器调用的跨程序集方法，该方法在全量导出中已有正文，运行集尚缺实现。下一步沿读取器调用边自动装配并复测解码。详见下方第 2 项。2026-11-19 第九轮。混合值与引用特化的资源容器构造和基类构造已闭合，固定 3,493 项余 353 个问题方法。双端首次和同档重启均到达原始音频配置读取器，首个未恢复体为泛型方法从其他方法或类转传实参的资源读取入口。详见下方第 2 项。2026-11-19 第八轮。持续目标为补齐固定启动范围余下的方法并跑通原始游戏引用链。此次从 363 项中补全 9 项，另 1 个无体恢复为部分体，余 354 项。双端首启、同档重启进入第五个系统的存档和音频配置构造，首个异常定位到资源字典的泛型基类无参构造；下一步恢复混合值类型与引用类型特化的构造和显式基类依赖。详见下方第 2 项。2026-11-19 第七轮。固定 3,493 项补全 9 项，余 363 项，布局首因由 106 降至 97。通过原始接口偏移和虚表装入实现及其构造依赖，并从方法泛型上下文恢复闭合调用。双端首启、同档重启均完成第五项业务系统的管理器构造并进入创建，首个异常推进到泛型单例通过反射调用的无参构造。详见下方第 2 项。2026-11-19 第六轮。固定 3,493 项补全 17 项，余 372 项，含 106 项布局首因。已由闭合 MethodSpec 追踪动态组件构造，并从真实虚表恢复引用共享的常量或空回调。双端首进、同档重启均挂载对象池且实际登记四个业务系统。下一个阻点为第五个系统初始化里已恢复但未装配的 UI 管理器构造；其后创建方法还有未定型的元数据接收者。详见下方第 2 项。2026-11-19 第五轮。固定范围补全 9 项，余 389 项。启动入口的跨程序集普通调用与嵌套辅助方法已自动装入；四次实际启动均从原始配置写入 9 条缓存规则和 7 条常驻路径。下一步核对引擎动态添加组件时的构造依赖，以及系统注册时泛型基类虚方法的函数绑定。布局首因余 111 项。2026-11-19 第四轮。原始调用指向归档类型时，启动装配可按方法补入已证明完整的构造正文。双端首进及同档重启均登记 275 个来源键和对象，随后进入资源缓存配置。两份配置读出后，首个未装配的普通方法是已恢复的 UTF-8 解码函数。固定 3,493 项本轮从布局组补全 13 项，余 398 项。下一步从缓存配置读取入口追踪其已恢复的普通调用依赖，并继续处理 118 项布局缺口。详见下方第 2 项。2026-11-19 第三轮。固定 284 个类型、3,493 个启动方法，新增 34 个完整体，其中 31 个来自上轮 168 项布局组。另有 3 个无体获得部分体，既有完整体零变化。构造与静态初始化依赖已从同源语料闭合，固定分母和扩充运行集分别独立重放两次。两端的首次进入与重启均越过原来的调度器异常，实际到达首个被显式归档的事件接口构造。下一轮需处理启动所需的归档接口边界，并按首要诊断推进余下 411 项。详见下方第 2 项。此前各轮记录如下。 2026-11-18 本轮三条规则：仅有 new() 约束的类型形参在该定义全部来源 MethodSpec 都闭合为引用类型时恢复引用共享 getter（含上下文槽中的无参静态泛型调用），全部登记实现为空函数的共享泛型构造函数恢复为空构造体，未赋值 out 形参转交被调方 out 形参在调用完成后计为确定赋值。全量导出完整非空 97,504→97,557、原空体 15,383→15,395、未恢复 5,182→5,117、部分体 12,273 不变；完整方法零回退、已完整正文零变化，16 个程序集零编译错误，两次独立导出的候选与程序集哈希一致；工具回归 5,055 通过、78 跳过。Player 装配范围按依赖审计由 95 个类型扩到 159 个，SpineImp、UIUtilImp、SDKLib 因工程侧已有声明或宿主替身暂留。两端各两次启动均越过 177002 与全部范围外停点，泛型单例生命周期探针通过，20 项注册与套接字回调探针保持。定点数查找表仍未由自然启动加载。本轮规则未做原 WASM 差分对照。下一批停点：AssetBundlePrepare 构造函数（字段初始化临时值多次使用）、FileUtilImp.Exists（被调函数为多个方法共用）、XResCacheMgr.CheckExpireCache（值类型枚举器的泛型调用）、DodLibNative 需并入装配范围。启动可达的 35 个带缺口方法中 9 个卡在同一根因“内联泛型方法不是已证转发”，全量涉及 1,889 个方法，建议下一轮改为直接解析 RGCTX 槽的 MethodSpec。回执见消费者工程 Research/recovery/wasm-generic-singleton-300411.json。未做：游戏 Player 完整流程、视觉对照、项目采用、推送。同日第二轮（内联泛型方法经类上下文槽的调用）：void 的内联方法只丢弃被调方返回值时仍按纯转发还原为对它的调用（Dictionary 的 Add 与索引器赋值）；不是纯转发时直接读取上下文槽的 MethodSpec，用内联方法的类实参闭合后恢复为被调方调用（AddRange→InsertRange(Count, x)、无参 Sort/Reverse）。完整非空 97,557→98,243，零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；工具回归 5,066 通过、78 跳过。原带此根因的 1,969 个方法中 666 个完整恢复，607 个只剩其他根因，696 个仍卡在游戏配置表 getter（先调受保护的 CheckLoad 再读字段）。启动可达的带缺口方法 35→28，其中不再有此根因；Player 范围 159→161，两端各两次启动通过新增的上下文被调方探针（RegPersistResPath 追加顺序与 IsNeedPersist 结果），原有探针保持。丢弃返回值的转发规则没有 Player 探针，两条规则均未做原 WASM 差分。有 20 个未完整方法因诊断越过三项上限由部分体转为未恢复。停点不变，另加 BaseSDKPlatform 待并入范围。回执 Research/recovery/wasm-context-callee-300411.json。同日第三轮（启动停点）：基类构造调用前的常量数组字面量折叠为字段初始化器（AssetBundlePrepare 构造函数）；直接调用宿主导入的内联包装体绑定到唯一转发该导入的 static extern 声明，按导入名跨分段对应（WXSDKPlatform.IsSDKVersion 等）；合并为同一函数的同名同签名非泛型静态声明绑定元数据序号最小者并在回执列出全部候选，这是用户当日裁定的例外，偏离此前“不任选合法目标”的约定，225 处多候选调用中只有 3 处适用，其余保持缺口（FileUtilImp.Exists）。完整非空 98,243→98,268，零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；工具回归 5,069 通过、78 跳过。Player 范围 161→163，两端各两次启动结果一致，原有探针保持。三条规则均无专用探针，也未做原 WASM 差分。自然启动现停在：AssetBundleUtil.IsFileExist（try/catch 编译为 Emscripten 异常导入，尚不恢复；全量有 464 个未完整方法的根因落在这类导入调用上）、webgl_isSDKVersion（static extern，需宿主导入实现）、XResCacheMgr.CheckExpireCache（帧上结构体枚举器的 foreach，由定时器触发，不阻断启动路径）。定点数查找表仍未由自然启动加载。回执 Research/recovery/wasm-startup-stops-300411.json。同日第四轮（try/catch）：方法请求新增 exceptionBindings，由原 JavaScript 导入表给出 invoke_*、异常辅助导入的角色，抛出标志地址、包装类型和两个 catch 辅助函数由 WASM 核对；只恢复一种完整形状，即单个受保护调用、落地块紧跟其后、处理体不使用异常对象的类型化 catch，生成 try { 调用 } catch (T) { 处理体 }，其余形状统一报 Exception handling shape is not recovered。全量有 1,790 个游戏方法使用异常导入：149 个类型化 catch 有 117 种布局，本轮恢复 3 个（IsFileExist 两处、DeleteFile）；其余约 1,640 个是 lock/using/foreach 的 try/finally，finally 体为经表调用的独立函数。完整非空 98,268→98,271，零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；工具回归 5,100 通过、78 跳过。两端各两次启动通过类型化 catch 探针（被保护调用抛出 ArgumentNullException 与 ArgumentException 后由恢复的处理体吸收），原有探针保持；未做原 WASM 差分。Player 范围 163→164。自然启动现完整执行 GameMain.InitFixedLib 的两次文件检查并上报，随后在空 TextAsset 上按原逻辑抛空引用：GameCoreConfig.UseAssetBundle 未被置位，XGameStartup.InitAbStartup 仍是部分体，定点数查找表仍未加载。其余停点：webgl_isSDKVersion 宿主导入、XResCacheMgr.CheckExpireCache。回执 Research/recovery/wasm-typed-catch-300411.json。2026-11-18 第五轮（资源包启动设置）：静态写入方法的证明放宽为可带所属类的已审阅类初始化（当且仅当该类声明静态构造函数）并可写任意标量字段；调用方内联的实例字段写入除属性 setter 外可绑定方法体仅存入唯一参数的非虚无返回值单参方法（有属性 setter 时仍用属性，被更靠近接收者类型的同名成员遮蔽的不采用，浮点位模式写入同样生成调用）。XGameStartup.InitAbStartup、InitFileProtocol、InitCustomAbVfs 由此完整。完整非空 98,271→98,647（+376），零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；一个原部分体因多出一个阻塞点转为未恢复（37849）。工具回归 5,101 通过、78 跳过。Player 范围 164→165；两端各两次启动通过资源包启动探针：在真实 XGameStartup 对象上执行恢复出的三个方法，核对 RunWebGL、超时 40、外部目录 /StreamingAssets/ab/、file:// 协议、哈希标志、规则重置和 VFS 工厂委托，随后还原；原有探针保持，未做原 WASM 差分。这三个方法仍不在 Player 自然启动路径上：宿主适配的 Start 是已审阅的捷径，试将其改为进入恢复的 InitStart 时第一条语句即进入微信 SDK 提供方（MiniGameOnShowMgr.Init→WX.OnShow），已撤回；UseAssetBundle 因而仍为 false，GameMain.InitFixedLib 停点不变。InitStart 路径上的后续缺口：WX.OnShow/WXBase.InitSDK 宿主替身、LocalizationMgr.Init、DealMessageUtil.DealMessageLanguage、DUnityUtil.FindChildComponent、GameStartup 协程，以及置位后 XResource.LoadAsset 进入的 AssetBundleLoader/AssetBundleDepend/VfsSystem 读取链。回执 Research/recovery/wasm-ab-startup-300411.json。2026-11-18 第六轮（InitStart 路径缺口）：新增两条规则。其一 inlined-effect：闭合泛型接收者上无参直线型方法被内联时，比较原方法唯一函数体与调用方直线指令段对接收者字段的写入和返回值，相等才还原为一次调用（List<T>.Clear() 166 处、Dictionary<K,V>.Count 57 处调用方方法），段内临时量的定义与使用须全部在段内。其二 lookup-table：成立分支首条语句为按同一局部量下标的常量表取字、表位于同一初始数据段且不超过 256 项时，还原为常量数组下标读取；表项为守卫已初始化的字符串字面量槽且两分支合流后只解引用一次时生成字符串表。DodGame.LocalizationMgr.Init 与 T5Game.DealMessageUtil.DealMessageLanguage 由此完整；后者的语言代码表与 EGameLanguage 成员名逐项对照，16 项中 13 项按名称吻合，其余 3 项为默认值 en。完整非空 98,647→99,047（+400：inlined-effect 184、字符串表 136、整数表 80），零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；工具回归 5,111 通过、78 跳过。Player 范围 165→174；两端各两次启动通过内联惯用法探针（VerticalText 两个对齐表按枚举成员名核对九个锚点及表外默认分支、战斗核心中的顺子判定方法 IsStraight 在含已删除键的字典上按存活项计数、LineRenderGroupController.OnDisable 清空 List<Vector3> 且保留容量并使旧枚举器失效），原有四个探针保持；字符串表形态仅在 GameLogic 中出现，未进 Player；未做原 WASM 差分，inlined-effect 在提升器层面没有独立单元测试。本轮三项缺口中第三项未完成：T5Game.DUnityUtil.FindChildComponent<T>（164810）是泛型方法共享体，现有泛型方法恢复只识别两种整方法形状，此方法为第三种（FindChild 后判空，经 MethodInfo 上下文调用 GetComponent<T>，否则返回帧上的 default(T)）；另有 183 个泛型方法止于 Nongeneric source methods only。InitStart 作为 Player 入口仍需微信 SDK 宿主替身与 GameStartup 协程。回执 Research/recovery/wasm-initstart-gaps-300411.json。2026-11-18 第七轮（泛型方法体）：非泛型类型上的泛型方法在不属于两种固定读取形状时，按其唯一的引用共享函数体进入通用提升路径，类型参数保持开放。资格逐项核对：登记的实例化全部以引用类型闭合并对应同一函数；类型参数带 class 约束、非接口基类约束，或源中每个 MethodSpec（含经其他泛型方法转发的开放实参，递归核对）都以已证明的引用类型闭合它。共享体对隐藏 MethodInfo 的读取只接受三种并按方法自己的 RGCTX 表解析：方法项的间接调用还原为对该 MethodSpec 的调用，经已审阅查找函数取得的类按类型用法处理，类型令牌按 typeof 处理；帧槽清零后立即读回还原为 default(T)。同时新增由已审阅类型测试派生的引用检查转换（castclass），x as T 的第二次转换识别为冗余，直接比较类指针的变体仅对 sealed 目标成立；事件访问器保留其专用证明与写法。游戏程序集共 201 个泛型方法，原恢复 2 个，现 81 个；T5Game.DUnityUtil.FindChildComponent<T> 完整。完整非空 99,047→99,201（+154：泛型方法 79，其中 24 个同时用到检查转换；普通方法经检查转换 75），零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；4 个原部分体因转换通过后暴露更多阻塞点转为未恢复。首次全量导出曾使 12 个已完整事件访问器改变写法，已令事件访问器不使用派生转换并重跑。Player 范围 174→175；两端各两次启动通过泛型方法探针（FindChildComponent<Camera/Transform> 的命中、缺组件与缺节点，AddMonoBehaviour<T> 两个重载的新增与复用，RmvMonoBehaviour<T> 的延迟移除，以及委托合并/移除后的检查转换），原有五个探针保持；未做原 WASM 差分，资格证明与调用目标构造只由导出和 Player 覆盖。仍未恢复的 120 个泛型方法中：65 个的 MethodSpec 表含值类型实例化、13 个另有值类型专用函数体，均按“只检查了引用共享体”的口径保留；其余为泛型类上的泛型方法、by-ref 参数、接口调用、T[] 元素等形状。回执 Research/recovery/wasm-generic-methods-300411.json。2026-11-18 第八轮（拆箱、虚方法查找、闭合泛型接口调用）：三条规则。其一，拆箱辅助函数按完整函数体识别（空检查、比较元素类、返回对象地址加对象头，否则调用不返回的函数），其结果紧接着按值类型自身宽度在偏移 0 读取一次时还原为 ((T)x)，T 为基本类型或枚举；地址被保存、结构体拆箱保留缺口。其二，虚方法查找辅助函数（ldvirtftn）按完整函数体识别，槽位在接收者静态类型及父类中对应唯一虚方法，结果只能作为同一对象的委托目标，写作 new D(x.M)。上一轮曾把该辅助函数说成接口分派，实为委托创建时的虚方法查找，已在回执中更正。其三，经接口调用辅助函数分派到闭合泛型接口时，按接口定义的槽位取方法并以闭合实参生成签名，接收者须静态上就是该闭合接口或经引用可赋值证明可转换（生成显式转换），仅凭定义相同不采用。完整非空 99,201→99,717（+516：拆箱 201、虚方法查找 160、泛型接口调用 155），零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致。Player 范围 175→178；两端各两次启动通过泛型接口探针（MazeConfigMgr.GetMessBattleRatioConfig 在数组和 List<T> 上经 IReadOnlyCollection<T>.Count 与 IReadOnlyList<T> 索引器取值，结果一致），原有六个探针保持。拆箱与虚方法查找未在 Player 中运行：虚方法查找的 160 个方法全部在 GameLogic；Player 范围内使用拆箱的 4 个方法都先调用项目以第三方 provider 提供的 JSON 解析器，该构建中只有占位实现，探针检测到后报告 unbox=not-run。较大的战斗核心类型加入 Player 范围时会引入范围外程序集的声明而使范围编译失败（全量导出可编译），探针改用依赖较少的类型。未做原 WASM 差分。仍保留的缺口：结构体拆箱、接口方法委托、仅实现泛型接口的接收者、值类型泛型实参的接口签名。回执 Research/recovery/wasm-unbox-virtual-300411.json。2026-11-18 第九轮（try/finally 与值类型枚举器）：两条规则。其一，IL2CPP 把 finally 块表达为方法帧里的 Finally 对象（异常槽加按地址捕获的局部量）和一个析构函数，受保护调用经 invoke 导入并用全局标志记录抛出。恢复不假设块布局：正常路径由把每个抛出标志判断折叠为“未抛出”得到；每个受保护调用的抛出路径用符号执行逐条核对，只能是“把异常存入对象后到达唯一的析构调用”、“经表槽调用同一析构函数后 resume”或再抛出时终止，出现其他副作用即拒绝。try 块从第一条含受保护调用的语句开始（对象构造与该语句之间的语句没有落地块，留在 try 之前），finally 块取自析构函数体并改写到本方法帧槽；invoke 以表槽指明的分配或类初始化辅助函数（含原样转发）按直接调用处理。其二，在该区域之上恢复值类型枚举器的 foreach：GetEnumerator 经返回值指针写入临时区再整块复制到局部量、MoveNext 以局部量地址为 this、Current 被内联为固定偏移的一次读取、Dispose 位于 finally 块，四种形式换成一个枚举器局部量（var e = c.GetEnumerator(); try { e.MoveNext() … e.Current … } finally { e.Dispose(); }），循环保持原控制流，不改写为 foreach 语法。依据：三个调用的 MethodInfo 与被调函数（含转发链，转发函数只可替换被调方不读取的 MethodInfo）逐一对应同一闭合类型的 MethodSpec 实现，每处读取对应枚举器类型上唯一的“返回 this 该偏移”的访问器，集合表达式静态类型即该闭合集合类型；局部量与临时区的帧字节除这四种形式和清零外不得被读写，地址不得传出或跨控制流保留。游戏程序集中使用异常处理的方法共 1,788 个：583 个通过 try/finally 的结构恢复，其中 369 个完整（此前 1 个）。完整非空 99,717→100,086（+369：List<T> 293、Dictionary 的 ValueCollection 56 与 KeyCollection 3、HashSet<T> 14、不含值类型枚举器的 try/finally 3），另有 99 个未恢复体转为部分体；零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；工具回归 5,146 通过、78 跳过。首次全量导出有一个批次崩溃：新增的绑定键与 try/catch 规则已有的键同名，改名后重跑。Player 范围 178→183；两端各两次启动通过枚举器探针（LoopListView.DestroyRes 在五个池上逐个释放并清空列表、空列表、第三个池的资源在释放时显式抛出异常时前两个池已释放而该池与其后两个未释放且列表未清空；XGameStartup.LoadAbCacheConfig 读入三行并完成循环后到达仍未恢复的登记方法 176867），原有七个探针保持。探针最初用空元素并期待 NullReferenceException，这在 Mono 上成立，但 WebGL 构建与原游戏一样不检查该调用，WebGL 首次运行因此失败，已改为显式抛出的异常。XGameStartup 中新恢复的方法紧邻已审阅的启动替身，装配合并出现第二处冲突，已在项目脚本中按形状断言显式解决。探针第二项会创建资源包池单例，其自身协程止于未恢复方法 176908，日志中新增的这一处来自探针。HashSet 与 Dictionary 集合的枚举器未在 Player 中运行（相关方法在 GameLogic，或其被调方法未恢复）；未做原 WASM 差分。仍保留的缺口：约 1,200 个方法的异常结构未恢复（catch 与 finally 组合、一个方法含多个 Finally 对象如嵌套或多个 foreach、析构函数被内联等）；结构已恢复但提升受阻的 214 个中，62 个涉及值类型泛型实例（Dictionary<K,V> 的枚举器与键值对）、27 个为内联的 RGCTX 调用、26 个为结构体字段接收者、8 个为 LinkedList<T> 的 GetEnumerator 实现未对上；返回值未经复制直接写入局部量和 Current 为结构体的枚举器按规则保留。回执 Research/recovery/wasm-try-finally-300411.json。2026-11-19 第十轮（多区域 try/finally、Dictionary 枚举器）：上一轮曾判断剩余最大的一组是含多个 finally 区域的方法，逐项统计后并非如此，本轮按实测原因处理。其一，受保护调用被替换为不会抛出的内联代码（常带分支）后留下的抛出标志读回：自最近一次清零起所有路径上没有任何调用时读回必为零，其后的判断按未抛出折叠；此前只识别直线形态，未折叠的判断使落地块保持可达而整个方法被拒绝。其二，一个方法可含多个区域，以正常路径上的析构调用区分：先后出现的区域各自恢复（复用同一组帧槽时取每个槽在析构调用之前的最后一次写入），嵌套时内层析构调用是外层的受保护调用，穿过的异常须由内向外依次运行各层析构函数，顺序不符或跳过即拒绝。其三，析构调用可经表槽（含供另一模块跳板读取的全局量写入）；析构函数体位于另一模块时只在其不含任何调用时采用；对象构造可位于通向析构调用的若干层块之前。其四，Dictionary<K,V> 的 foreach：键、值直接从枚举器内读取，证明分两步（枚举器访问器的函数体恰为把 this 的一段字节复制到返回位置，再由值类型上唯一的访问器确定成员），写作 e.Current.Key、e.Current.Value；键值对经 64 位临时量整体写入帧槽再复制、读取时，相关帧字在全部使用都可识别且地址未传出时改为局部量。一个方法中的多个枚举器在全部改写后统一核对其帧字节不被其他代码触及。游戏程序集中使用异常处理的 1,788 个方法：完整 369→632，结构仍被拒绝的约 1,200→523。完整非空 100,086→100,349（+263：Dictionary 键值对循环 200、析构函数位于另一模块 70（其中 20 个同时属于前者）、先后多个区域 14、其余 2），另有 134 个未恢复体转为部分体；零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；工具回归 5,154 通过、78 跳过。嵌套区域有规则和单元测试，但本样本中没有嵌套方法通过结构恢复，14 个多区域方法都是先后出现的循环。首次全量导出出现 11 个编译错误：一并放开的提升器通用改动（把 fp - (-N) 接受为帧地址）另外使 212 个与异常无关的方法完整，其中部分调用了项目所供定点数学库支持源里没有的成员；该改动已从本轮撤出，只在异常规则内部规范此写法，支持源缺成员时的守卫留作后续。Player 范围 183→185；两端各两次启动通过多区域探针（HttpRequestParam.ToString 按插入顺序拼接四个键值对并经删除、追加后保持正确；AssetBundleUtil.ReadTextStringList(string) 在带函数体的 finally 中读到首个空行为止；UIWidgetDependMgr.DoCollectDependResult 的两个先后循环在递归重入时得到预期的依赖顺序与集合），原有八个探针保持。未做原 WASM 差分；经另一模块析构函数恢复的方法未专门在 Player 中运行。仍保留的缺口：结构被拒绝的 523 个中，约 310 个为 try/catch 及其与 finally 的组合等未识别的抛出路径，约 55 个为同一区域多处析构调用（循环内 return），约 55 个的对象构造在循环或条件之外，43 个为返回 64 位值的受保护调用；结构已恢复但提升受阻的 627 个中，191 个涉及值类型泛型实例，87 个为内联 RGCTX 调用，76 个把键值对整体传给调用，54 个为经内存复制与清零函数处理的更大枚举器。回执 Research/recovery/wasm-multi-finally-300411.json。2026-11-19 第十一轮（提前离开 try 块）：循环内的 return 在该处先运行析构函数再转移控制，表现为 try 体内多出一处对本区域对象的析构调用。其后的指令只传递局部量与常量、恢复栈指针并跳出时，去掉该调用后它们就是一次跳出 try 块的转移，途中运行 finally 块；其后还有读写内存或调用的指令时拒绝。同一机制的另一面：对象构造位于比析构调用更深的位置（恰在析构调用之前结束的块内部）时，构造之后的指令是 try 块，所有离开它的分支须落在该块末尾且没有其他代码能到达那里，析构调用随之去掉；枚举器的 GetEnumerator 可位于区域所在块之前。提升器相应两处修正：try 块只被跳转离开时其后的 finally 块不再被当作不可达而丢弃，局部量的到达定义按 try 块的每个出口汇入 finally 块（单元测试发现后者此前会以 KeyError 中断）。游戏程序集中使用异常处理的 1,788 个方法：完整 632→666，结构仍被拒绝的 523→452。完整非空 100,349→100,383（+34：含提前离开 13、构造位于更深处或仅被跳转离开的区域 21，其中 11 个含多个区域），另有 27 个未恢复体转为部分体；零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致。上一轮估计这一形态约 55 个，实际结构通过 71 个、完整 34 个，其余止于与异常无关的缺口。首次全量导出有 22 个编译错误（try 之后缺 finally），即上述提升器问题，修正后重跑。Player 范围 185→189（资源管理器及其条目类型）；两端各两次启动通过提前离开探针（资源管理器的检查协程：第一次只让出一帧；四个条目均未到期时不收集并让出间隔；两个条目到期时按集合顺序收集，随后的释放调用进入该构建中仅为占位的类型而停止，已收集的列表保持原样），原有九个探针保持。该协程的第一个循环遍历 HashSet<string> 且属于“构造位于更深处”的形态；带提前 return 的 13 个方法全部在 GameLogic，未在 Player 中运行。未做原 WASM 差分。仍保留的缺口：结构被拒绝的 452 个中约 310 个为 try/catch 及其组合的抛出路径，28 个的落地块运行自己的一份析构调用，24 个为 lock 等带共同出口的区域，约 45 个为抛出标志局部量有多处写入等形态，43 个为返回 64 位值的受保护调用；结构已恢复而提升受阻的 664 个以值类型泛型实例（193）、内联 RGCTX 调用（87）、键值对整体传参（83）为主。回执 Research/recovery/wasm-early-exit-300411.json。2026-11-19 第十二轮（支持源成员守卫）：来源请求的 targetApiBindings 新增可选 sources，列出项目以自有 C# 源码完整提供的依赖类型。生成时按声明读取这些类型的方法、构造函数、属性、事件、运算符与字段名称（不看方法体、不区分重载、partial 跨文件合并），恢复体依赖的原方法若属于这样的类型而源码未声明对应成员，就在使用它的指令处拒绝：完整体保持未恢复并给出原因，部分体只在该处留一个显式缺口；不经逐指令提升得到的恢复形态在写入前复查。一致性约束：每份文件至少定义一个原类型且类型全名在元数据中唯一，不能是本次输出的类型；回放包要求这些文件同时是实际编译的支持源。守卫就位后，上上轮撤出的提升器改动（fp - (-N) 即帧地址 fp + N）重新对全部方法生效。完整非空 100,383→100,595（+212，全部此前止于帧操作数：GameLogic 162、BattleCore 40、Assembly-CSharp 6、GameBase 3、定点库程序集 1），另有 142 个未恢复体转为部分体、8 个部分体因暴露出更多根因转为未恢复；零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；仍止于帧操作数的方法 938→22；工具回归 5,196 通过、78 跳过。守卫在本样本中的实际作用限于部分体：触及定点库支持源所缺成员（TSVector 的 DistanceSquare、RotateTowards、Reflect、IsSameDir）的 20 个方法都另有其他缺口，没有完整体因此被拒绝；不带守卫重新提升这 20 个方法时有 8 个部分体直接调用缺失成员（部分体参与编译，即上上轮 11 个编译错误的来源），带守卫时 2 个保留部分体并在该调用处留缺口，其余把缺失成员列入根因。首次全量导出把检查只放在生成末尾，同样零错误但整个丢弃了 10 个部分体，改为在使用处拒绝后重跑两次全量导出。Player 范围保持 189；两端各两次启动通过帧地址探针（线组控制器的 LateUpdate：头端取第一条至少两点的线的首点并朝向第二点，尾端取最后一条这样的线的第二点并朝向首点，坐标逐位一致，点数不足的线被跳过，只设一端时另一端不被写入，两点重合时取零方向；线控制器的 LateUpdate 仅在两端都设置时进入 SetPosition，后者在该构建中是部分体并止于其第一个缺口），原有十个探针保持。新增完整的 212 个方法中 202 个在 GameLogic 与 BattleCore，未在 Player 中运行；守卫本身在生成期起作用，没有 Player 证据。扫描器按名称判断，不跟随目标中改由基类继承的成员，不检查恢复体直接读取的字段。未做原 WASM 差分。回执 Research/recovery/wasm-support-guard-300411.json。2026-11-19 第十三轮（catch 抛出路径）：上一轮把最大的被拒绝组描述为“约 310 个 try/catch 类抛出路径”，本轮开始时实测为两部分：约 320 个 try/finally 方法，主要因抛出标志的读回之前出现了恢复器不认识的东西而被拒绝；143 个带真正 typed catch 子句的方法，其布局不符合原有的固定形状。针对前者三条规则：其一，标志读回之前是一次普通调用（直接调用或经常量表槽）时，重新核对被调函数之下沿直接调用与常量表槽展开的全部函数都不含导入调用、无法确定目标的间接调用和对标志地址的引用（优化器正是在这种情况下去掉 invoke），通过则读回按零折叠；其二，带 64 位参数或返回值的受保护调用经由一个拆分、合并高低字的包装函数调用导入，函数体恰为该形状且签名与导入 ABI 相符的函数按其被调签名视为 invoke；其三，清零标志与调用操作数之间的语句（按值参数先复制进帧）留在调用之前。针对后者，新增按抛出路径恢复 typed catch：对每个受保护调用，从标志为 1 出发符号执行全部路径，每条必须恰为 IL2CPP catch 方案的一条路径（外来异常 resume；取 catch 类并判断可赋值；压入活动异常并 end_catch 后进入处理体；不可赋值则重新抛出；辅助调用抛出时以 end_catch 清理），有且仅有一条到达处理体时该调用单独成为一个 try，catch 子句去往标志判断在标志为 1 时去的地方（判断为跳转时子句或 try 块以该跳转结束，判断为 if 时两臂改写成两层块），标志判断之后落地块自身的指令沿处理体路径删去、其判断按该路径折叠，其余路径随之不可达。处理体使用异常对象时原代码读取活动异常栈顶，子句写成带变量名的 catch 并把对象赋给新增局部量；catch 类为 object 时生成不带类型的 catch。该规则只在固定形状与 finally 恢复都未完成方法时启用，已恢复方法的输出不变。另新增一种经审阅绑定的辅助函数 metadata-value：编译器在很少执行的路径上就地初始化元数据用途并取其值，绑定后这一调用（直接或经表槽）按对该用途的读取恢复。并修正上一轮引入的一处 KeyError（受阻方法的部分体渲染自身失败时，原因被报成字段名），两轮中没有方法因此改变状态。游戏程序集中使用异常处理的 1,788 个方法：完整 666→740，仍报异常形状未恢复的 452→263；143 个 typed catch 方法中 89 个通过结构恢复、25 个完整，其余止于与异常无关的缺口（以委托调用等经未映射表槽的被调函数为主）。完整非空 100,595→100,669（+74：finally 49、catch 25，其中 12 个同时用到 metadata-value），另有 53 个未恢复体转为部分体；零回退、已完整正文零变化，16 个程序集零错误，两次独立导出一致；工具回归 5,216 通过、78 跳过。Player 范围保持 189；两端各两次启动通过 catch 路径探针（库对象的检查调用抛出时子句接住异常，处理体把其 Message 交给上报实现并返回 false，不抛出时返回调用结果，没有库对象时返回 true；删除文件夹的方法删去三个文件并保留子文件夹，文件夹不存在或路径为空时首个调用抛出而无异常外泄；读取 JSON 列表的方法在该构建中因 JSON 提供方为占位而在 try 块内抛出，子句接住后处理体经引用参数写出其消息并返回空），原有十一个探针保持。新增完整的 74 个方法中 64 个在 GameLogic，未在 Player 中运行，其中包括全部 49 个由 finally 规则完成的方法。未恢复：一个 try 的多个 catch 子句（3）、处理体读取落地块写过的局部量（8）、活动异常栈的其他用法（8）、压栈的其他写法（8）、位于 finally 区域内且落地块还运行析构函数的 catch。未做原 WASM 差分。本轮进行中，保存全部配方固定输入的归档目录从磁盘上消失（非本轮操作所致）；各请求改指向哈希一致的现存副本（上一轮冻结包中的 1,323 项、早先 Player 构建中的启动加载器输入与资源包、按清单逐文件核对重建的基础 Unity 工程），未改动任何哈希。回执 Research/recovery/wasm-catch-paths-300411.json。"
    },
    {
      "id": "grea:T-conversion-closeout-prechecks",
      "title": "转换收尾前置检查：协议覆盖、注册表语义、视觉属性对照与装配审计",
      "workflowStatus": "todo",
      "description": "一个样本项目的收尾阶段共约 43 轮（冒烟、客户端修复、服务端修复），主要弯路是“客户端发现协议缺口 → 服务端修补 → 客户端复验”的串行往返，以及转换阶段本可拦截的系统性错误。按 proposals/design/转换收尾前置检查.md 实现 P1–P7，P8–P9 用新样本验证后再定为默认。",
      "acceptanceCriteria": [
        "P1–P4 各有正例和反例测试，GREA 不含具体项目名称",
        "新样本从转换起启用这些检查，记录收尾轮数、Agent 用时和 token，目标比样本 S1 减少 40% 以上",
        "P7 的探针文本输入在离屏 Player 上实测：输入、结束编辑、提交、冷启动"
      ],
      "sourceRefs": [
        "proposals/design/转换收尾前置检查.md"
      ]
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
  "currentVersionKind": "development",
  "versionPolicy": {
    "standard": "../../Manager/standards/VERSIONING.md",
    "nextFormalVersion": null,
    "nextFormalDisplayVersion": null,
    "testVersionPattern": "X.Y.Z.devN",
    "defaultIncrement": "minor; reset patch to zero",
    "majorIncrement": "very large update; reset minor and patch to zero",
    "patchIncrement": "small correction",
    "currentDateVersion": "historical identity retained, not renamed",
    "newReleaseAuthorized": false,
    "authorization": "2026-11-18 用户指定本地 v1.2.4 开发线与逐功能 Git 提交。最近的正式发布为 v1.2.2。"
  },
  "targetVersion": "1.2.4",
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
  "currentReleaseId": "grea:R1.2.4",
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
  "lastCompletedImplementationTask": "grea:T-cocos-registration-host",
  "latestUserDirection": "2026-11-18 在 v1.2.4 上按优先级补齐从 Cocos 原始资料到可执行 Unity 工程的能力，每完成并验证一个功能提交一次 Git。",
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

## 来源恢复的下一阶段

当前工作以同一冻结清单的净增量计数。先对全部剩余方法按原始指令和首次阻点分组，定向重放整组并记录退回原因。多个已验证的通用改动合并做一次完整导出和双端初启、同档重启。当前组为固定清单的异常控制流和已到达归档类型的普通调用，分别记录正文恢复和装配收益。

1. P0 接回经过授权的登录适配之后的原始启动入口，在 macOS 和 WebGL 的首次进入与重启中观测资源系统初始化、真实资源读取与业务状态。定向探针和自然启动分别记录。 已验证固定版本离线目录下的四次业务读取。新增基类静态初始化守卫、闭合泛型返回含引用的顺序布局结构体，以及已预载包的同步成员读取。相同的 133,490 个来源方法独立导出两遍，新增 33 个完整非空体，既有完整方法正文零变化，16 个程序集最终编译错误均为零。
2. P0 固定 284 个类型、3,493 个启动方法。持续目标起点为 363 个问题方法。第四十三轮固定范围新增 15 个完整方法，来源为 12 个部分正文和 3 个原无正文的方法。其首个技术阻点为布局 9、调用及访问 5、泛型上下文 1。运行选择扩至 4,251 个类型和 38,479 个方法，与上一轮共同的 34,789 个原完整方法均保持。macOS 和 WebGL 首次启动及同档重启均完成第三个活动子系统的两项配置赋值，停在原顺序第 39/162 项。该方法从注册类型、两个维度槽和分配函数取得两个 4×4 整型数组，下一批需恢复这类分配。独立存档控制同时验证无监听器的原聊天分发正常返回。验收时项目实占 98,459,668,480 字节，清理已关闭的构建缓存后为 96,853,422,080 字节。全套工具复测 5,447 项通过、78 项跳过、1,380 个子测试通过。第四十二轮将栈布局的迭代推导、可空字段、接口调用和字典值虚方法装配合为一批。固定清单净增 13，累计 193/363。原运行范围中有 16 个方法补全，扩展后的 4,138 个类型、37,916 个方法独立重放一致，既有完整正文保持原结果。在双端首启及同档重启中，18 个数据模块完成，第 19 个模块登记 162 个子对象。第 3 个子对象首次成功写入前一个配置管理器引用，随后一个单例构造运行到两处剩余指令缺口的第一处。第四十一轮把枚举与空引用的覆盖写入、内联构造、嵌套类型静态成员访问和无用实例参数等规则合并验收。固定清单净增 11 个完整方法，累计 180/363。原运行范围补全 32 个，扩展范围为 4,059 个类型、37,249 个方法。双端首启和同档重启均登记 162 个活动子对象并读回来源枚举 900、901、902。18/136 个数据模块完成，第 19 个模块的子对象初始化调用栈已进入第 3 个来源类型。同档另两次桌面重启到达同一阻点，另留一次提前退出记录。第四十轮合计恢复 169 个，剩余 194 个。新增的 10 个来自同一批 62 个字段或值布局候选。8 个由部分恢复变为完整，2 个由无正文变为完整，另有 2 个开始生成部分正文。独立复测了原始空基类构造、私有值类型成员、经过来源验证的属性访问、浮点栈槽同位宽读写及比较值合并。固定范围还修正了 3 个已有完整方法的整数表示。运行装配新增 54 条构造依赖，原有运行集合中补齐 33 个方法。固定范围和 36,953 个方法的装配各自独立导出两次，9 个程序集均通过编译且对应字节一致。macOS 和 WebGL 首启及同档重启均保留 18 个完整数据模块，第 19 项内部实际登记 150 个子对象，第 151 次创建停在源方法 10369 的成对枚举写入。两端另验有符号与无符号比较的完整排序、真实文本矩形的中心和枢轴偏移。产品回归通过 5,427 项，跳过 78 项，子测试通过 1,380 项。第三十九轮把泛型集合值参数、带前置清零的结构体枚举器、跨普通方法传递的工厂对象接口分派及编译所需声明一起验收。固定清单补齐 10 个完整正文（7 个此前部分恢复、3 个此前无正文），另有 1 个方法从无正文推进到部分恢复。此前完整的 3,019 项逐条一致。原 363 项累计补齐 159 项，含 145 个恢复或复核正文、14 个运行时委托成员。剩 101 个部分和 103 个无正文。扩展范围由 27,109 到 36,944 项，旧运行范围有 26 个方法变完整，其中 10 个与固定清单重叠。两种范围均独立重放两次，9 个程序集字节一致，编译错误 0。原始 136 处模块工厂调用经辅助方法参数映射到 130 个不同实现，其中 129 个有完整正文或确认为原始空实现。macOS 和 WebGL 首次及同档重启均从默认登录和本地资源进入原始启动，加载两张定点数表，保留 152 个界面控制器，在第六个系统内保留 4 个客户端回调、21 个命令，分发表增至 713 行。完成的数据模块由 1 到 18。第 19 项的派生构造 15141 已装入，其隐式调用的基类构造 15132 仅有声明，完整导出已有原始空实现。双端独立控制验过本批 10 个方法对应的输入与结果，聊天数据更新走到通知依赖 25182，资源池协程仅验终止分支。两端设置均可冷重读。产品全套 5,420 项通过、78 项跳过、1,380 个子测试通过。用例验收回执 0062dddf618992f0d957e6a254782ebce331dc7736520e9674df68c5ecd9e8a2，项目实占 98,123,788,288 字节。第三十八轮按原始数据依赖恢复基类构造前的字段写入，保留对象分配和可观测表达式的求值顺序。第 164410 个方法由部分变完整，包含 25 个字段和 4 个复合值的初始化。固定范围累计补齐 149 项，含 135 个翻译或复核正文、14 个运行时委托成员，余 107 个部分正文和 107 个无正文。原运行范围共有 5 项变完整，新增选中 3,616 项，扩展后 27,109 个方法。固定与运行范围各独立导出两次，9 个程序集逐字节一致。原始 136 个模块工厂的具体构造均已随入口装入。两端首启和同档重启均实测到 4 个客户端事件、21 个该系统的命令回调，完成 1 个数据模块；第二项实例化嵌套单例时缺少原始空构造 22458，仍为 5/33 个业务系统。两端的独立存档控制分别真实创建两个组件，核对每个实例的 25 个字段，并冷重读修改后的设置。产品全套 5,414 通过、78 跳过、1,380 个子测试通过。该次验证项目占用 98,954,391,552 字节。第三十七轮将当前这次分配的引用与同一局部量的原始空引用分支合流，仍拒绝未构造的对象和非零整数。固定范围新增 4 个原始正文（160143、164364、164365、176851），累计 148 个，其中 134 个有完整或复核正文、14 个为 CLR 成员。剩 108 个部分正文、107 个无正文。原有运行范围有 8 个方法从部分变完整；扩展选中 250 个方法后共 23,493 个，包含 GameClient 构造、连接工厂原始接口分派和回调注册。固定和运行范围各独立导出两次，9 个程序集逐字节一致。两端的首次及同档重启均越过连接工厂，DataCenterSys.RegCmdHandle 返回；在 InitModule 的首个 LanguageNetMgr 构造（19369）遇到声明占位，已完成 5/33 个系统、152 个控制器、708 个分发条目。设备菜单仍为空，两张定点数表和同档设置读回通过。独立执行空工厂、空返回、异常透传、实际包装及重入，在 Unity 中验证两个池重载、空曲线与迭代器终态；原组件自身的构造 164410 仍在基类调用前的字段写入顺序处部分恢复。外部 WebSocket 程序集用于声明编译。产品全套 5,413 通过、78 跳过、1,380 个子测试通过。验证时项目实占 98,013,040,640 字节。第三十六轮按已注册公开方法的全部原始指令、条件、字段偏移和到达的参数值恢复两个跨程序集输入调用（8357、8358）。两个原无正文的方法转完整，累计 144/363（130 个翻译或复核正文、14 个 CLR 成员），余 219（112 个部分、107 个无正文）。运行装配 23,209 增至 23,243，分别拉入原始被内联的目标方法；安装的 BattleCore 中，两项条件写入各验四种状态，8/8 通过。固定与扩展范围各两次独立重放，九份程序集字节一致、零编译错误。恢复 SDK 菜单查询的两层转发和结果类型构造，保留既有 1,569 个 SDK 成员。macOS 与普通 WebGL 没有微信菜单，原始业务收到 null；受控宿主另外验证六个边界值的原始 JS/C# 转换。两端首启及同档重启继续保持默认登录、离线资源、152 个控制器、708 行订阅，并完成 UISys（系统 5/33）。第六个系统 DataCenterSys 启动时，GameClient 构造调用 GameBase 的 CreateTcpClient（165490），当前仅有声明，macOS IL 012d/012f 和 WebGL 栈帧对应。FuncParamConfig 暂未映射，较早的文本绘制 164507 仍待恢复。产品 5,412 项通过、78 项跳过、1,380 个子测试通过。消费者回执 88e35d5ff40e724bf4fb4c59d1f66fa69ac477a74c87ccc8244deb36e1554ee4。项目实占 97,712,922,624 字节。第三十五轮由原始闭合工厂和接收者的接口槽精确装配四个已归档的注册方法及三个归档的静态初始化器，26 个同类型的无关方法继续归档。固定范围新增 0，累计 142/363（128 个恢复或经核实的正文、14 个 CLR 成员），余 221（112 个部分、109 个无正文）。运行范围从 23,195 到 23,209，固定及扩展范围各独立重放两次，九份程序集字节一致，零编译错误。macOS 与 WebGL 首启和同档重启均从原始 RegistAllController 返回，152 项按原顺序全部注册，事件分派表 708 行；系统已注册 4/33，栈 3、窗口 0。原始 UI 初始化随后调用 Wx 程序集 GetMenuButtonBoundingClientRect（180644），遇到仅声明的方法体。较早的文本绘制 164507 仍待恢复。产品 5,406 项通过、78 项跳过、1,380 个子测试通过。消费者回执 d2c1f41dcc3b1882242b984c78c2a1ccb3b8557ed8c88a233228e3875f78dc6b。项目实占 97,146,490,880 字节。第三十四轮按原始 FieldDef 和委托 Invoke 签名恢复隐藏字段读写与同名重载。固定范围新增 12 个完整正文，涉及 25 个原始字段和 32 条内存指令。累计 142/363，其中 128 个为翻译或经核对的正文，14 个为 CLR 委托成员，余 221（112 个部分、109 个无正文）。运行范围 21,191 增至 23,195，原有范围内另外核对出 140 项转为完整（含固定清单的 12 项）。固定和扩展范围各两次重放，九份程序集字节一致且零编译错误。macOS 与 WebGL 首启及同档重启均观察到两个原始重载分别订阅事件 66、88；原始顺序前 48 项注册完成，列表第 49 项在归档的接口实现处中断，事件分派表 269 行，系统 4/33、栈 3、窗口 0。较早的文本顶点绘制仍有缺口。产品 5,395 项通过、78 项跳过、1,380 个子测试通过。消费者回执 ac09b08336e69cc9f418f73cecd4e929c89da93d4be33f360395b05852e778ba。项目实占 95,521,861,632 字节。第三十三轮从泛型工厂的返回值追踪到接口调用，按原始虚表解析 152 个闭合注册目标，144 个完整、4 个部分，另 4 个归档。自动装入源事件编号的静态初始化器。固定范围新增 0 个，累计 130/363，余 233（124 个部分、109 个无正文）。运行范围从 9,223 增至 21,191，含原 9,223 项，固定及扩展范围双重放，九份程序集均一致且零编译错误。macOS 和 WebGL 的首启、同档重启均实际挂上九个登录回调，九组事件的正反向编号相符，事件分派表已有 93 行，创建 10 个控制器。第十个在绑定重载回调时中断，更早的首次画布绘制停在文本顶点生成，系统注册 4/33，界面栈 3、窗口 0。产品 5,381 项通过、78 项跳过、1,380 个子测试通过。消费者回执 fd25e42fe439dd453c0109916068af9b64492d168689ea652c38b34a0a251ef9。项目实占 98,438,742,016 字节。第三十二轮在原函数入口证明实例参数沿所有可达路径均已消除，从所属类型的原始 WASM 重建可直接调用的静态正文，连同私有成员和所需嵌套类型装入程序集。固定 3,493 项新增 22 个完整正文，累计 130/363，余 233（124 个部分、109 个无正文）。运行范围 9,223 项补齐 27 个，各范围两次重放的源码、引用及九份程序集一致。macOS 和 WebGL 的首启及同档重启均实际挂上七个登录回调，随后九个事件编号同为零，第八个不同签名的回调合并失败。两端独立加双回调、按原两种重载退订后，触发序列为 ABB，最终监听数为零。原始事件编号静态初始化器尚未装入，继续从闭合工厂的实际返回对象追踪接口分派。固定清单摘要 ef05a5cf0abe8b257d61caf30f71c0ecc31b0ba53fdef46f6986c3517d59d6bf，消费者回执 884624da9253324cabf21644c27a57830924e940cc8fc8a97962c079f86c15ae。产品回归通过 5,377 项及 1,380 个子测试，78 项跳过。项目实占 96,747,552,768 字节。第三十一轮依据泛型参数的原始接口约束恢复集合插入，从 152 个闭合工厂调用中自动装入各自的构造。固定范围新增 1 个正文，累计 108 个，余 255 个（146 个部分、109 个无正文）。固定 3,493 项、原运行 7,422 项和扩展运行 9,223 项均双重放，各组九份程序集逐字节一致。两端默认登录首启及同档重启都创建并加入首个登录控制器，随后订阅首个登录界面事件时中断。原始非泛型订阅向分派器传入已消除的实例参数；继续通用化处理死接收者的跨类型调用。系统注册 4/33，界面栈 3、窗口 0。独立存档读回及宿主控件通过；产品 5,376 项通过、78 项跳过、1,380 个子测试通过。项目实占 93,678,682,112 字节。2026-11-20 第三十轮，原始整数配置 getter 的 WASM 导入、JS 条件回退和注册初值可共同恢复，两个原始槽共用同一整数字段更新函数时保留双槽证据。固定及运行范围分别重放两次，3,493 个方法中新增 4 个经来源复核的宿主实现，清单累计 107/363（93 个恢复或复核体、14 个 CLR 委托成员），余 147 个部分体、109 个缺体。运行范围 7,422 的两个额外方法也补全。四个原始 WASM 正文与原 JS 实测七组配置共 28 次，两端独立控制验证配置更新及恢复。真实离线启动保持 SDK 模式关闭；macOS 与 WebGL 首启和同档重启都加载鼠标预制体、执行其原始初始化，在第五项系统的首个 UI 控制器反射构造遇到未装入的声明。macOS 的屏幕效果预制体与两个材质仍缺映射。产品 5,374 通过、78 跳过、1,380 子测试；游戏回执 1249db1a201ff4b78d7521417718f84de3a474ae20e16542307e784c3d8ef01c，原清单账本 eadaa4fbda91caa6f866c673b80c09378fa226b6cc401e571ceebbd4204deaab，项目 97,464,922,112 字节。2026-11-20 第二十九轮，GREA 可核验两个 UTF-8 参数和返回字符串的完整 WASM 宿主封送路径，并将有来源的编译方法合入实际使用的托管程序集。固定 3,493 项及执行范围 7,422 项各重放两次，九份程序集与上一轮逐字节一致。本轮位于固定清单外，累计仍为 103/363，剩余 260。原始 SDK 外观、查询、静态初始化及三种数据类构造已核对；私有 SDK 的来源 JS 在桌面与标准浏览器设备端口上执行。兼容 JSON 库采用单独命名的 LitJSON 0.19.0。已安装 SDK 三个程序集逐成员比较，保留其余 1,753 个方法，补入 2 个、替换 5 个，兼容库门面编译产生 2 个内部编译器特性。macOS 与 WebGL 首启及同档重启各自然查询两次，完成前四个业务系统、275 个事件；第 5 项的鼠标 UI 初始化在 macOS 缺预制体，在 WebGL 已加载相同预制体并到达对异步操作偏移 +8 的写入。项目 97.25 GB。消费回执 startup-device-info-300411.json（SHA-256 1ea7305c1c5e0d98f0c92392c57381c3e035b8ef4bb23b28559fdcc0395bfb9e），固定 363 项台账 6069c39157044c8295b6ff35bb7c06124540357d31483620191b4fbc2a0a0052。2026-11-20 第二十八轮，GREA 依据原始 CLI 实现标志、签名、委托布局与 WASM 分派完整指令验证委托构造与 Invoke。固定范围七种委托的 14 项由运行时实现，累计 103/363（89 个方法体、14 个运行时成员），剩余 260（部分 147、未恢复 113）。原始构造与调用字节在 51 组绑定中逐项核验，并拒绝 7 次空目标。目标端实测七种委托的静态、实例、组合、移除、末项返回及异常中断。固定 3,493 项和运行 7,422 项均重放两次，运行范围 22 个成员取得证据，9 份目标 DLL 与上一轮及重复产物逐字节相同。双端自然首启与同档重启复现 20 个槽、275 个事件、4 个业务系统及界面根，第 5 项继续停在设备查询；离线设置持久化控制通过。项目 95.51 GB。消费回执 startup-runtime-delegates-300411.json（SHA-256 7795c8e0f1864d4ddcfdc352195923c9eb25a9ce92377042fef199f227dc3017），固定 363 项累计台账 6069c39157044c8295b6ff35bb7c06124540357d31483620191b4fbc2a0a0052。2026-11-20 第二十七轮，GREA 支持将有同一后继读取的分支字段地址按原偏移还原，并识别被原函数忽略的引用参数接收者。新增 8 个，累计 89 个、剩余 274 个（154 个部分、120 个无正文）。固定 3,493 项、原运行 7,420 项及补入构造依赖后的 7,422 项各重放两次，九份程序集重复生成逐字节一致。通用资源装配现在可逐字段核对预制体及跨包精灵的几何、像素和采样。项目用原缓存键解出 ASTC，与原生包内 256×512 像素逐字节一致。两端首次和同档重启均自然创建 11 个对象、26 个组件的界面根，确认 Canvas 和四处精灵引用；均已实际读出 6 条资源配置、注册 275 个事件及前 4 个系统。第 5 项调用设备信息宿主声明停止，尚无业务窗口。macOS 另缺两份后处理材质。新增定时器在安装 DLL 中验证四种分配、等时插入顺序、缩放及非缩放时钟和延迟一帧的重入回调。项目 94.48 GB。消费回执 startup-interface-resources-300411.json（SHA-256 2e9941a2ce33eaeda22111ef1bad0973b89adf4e0364c4bd5ad50a39c6d2b10c），固定 363 项累计台账 1b200911ab435644cb4d466c277df107577b8c628f4cc01eb69e5f1a46e3d5b7。接续时从原宿主调用、原始 JavaScript 和受支持目标的真实设备信息验证，并按相同证据批量处理同类方法。第二十六轮按原方法登记核对 8 份实现的槽、ABI、代码哈希及全部泛型实例。引用、长整数和单精度的不同原生转换实现各保留 37 处受保护调用，验证六个原始转换分支、类型默认值、索引边界、类型错误及原异常重抛。新增 3 个，累计 81 个、剩余 282 个（158 个部分、124 个无正文）。固定 3,493 项和运行 7,420 项各重放两次，既有完整方法不变，九份程序集均编译通过，重复导出逐字节一致。两端首启和同档重启均发布 20 项设置；另行将原始枚举 DamageTipNum 从 100 改为 37，macOS 与 WebGL 各自冷重启均实际回填 37 及 MusicPack 2。原验证日志中 volume 为误标，第 11 槽的来源含义为伤害提示数量。两端完成 4 个系统注册；macOS 缺目标平台的界面根，WebGL 已实例化源界面根并加载两份材质，随后到达设备信息宿主接口。通用产品验证 5,344 项通过、78 项跳过、1,380 个子测试通过。验收时项目占用 91,193,593,856 字节。第二十五轮从原生控制流证明分配后局部别名与原始构造、未读取的实例接收者、普通结构体枚举器的原始返回区长度及覆盖前的生命周期。固定方法新增 17 个完整，累计 78 个、余 285 个（158 个部分、127 个无正文）。运行选择另有 7 个旧方法补全，新增装入 80 个方法。固定 3,493 个方法、运行 7,420 个方法（730 个类型）各重放两遍，九个程序集对应逐字节一致。macOS 和 WebGL 首次及同档重启均已实跑，原始 JSON 编解码可往返，独立回读两端各自实际保存的 129 字节，解出第 11 槽的伤害提示数量 37 和全部 20 项；原游戏回填时遇到按键泛型读取，上层异常上报仍挡住原错。WebGL 首次实例化原始界面根、建立画布并加载两份材质，随后停在设备信息宿主接口；macOS 首次停在界面根的离线资源映射。整套产品测试通过 5,336 项、跳过 78 项，子测试 1,380 项；消费项目验收时占用 88,866,082,816 字节。第二十四轮用原 accessor 函数体和两个私有字段的顺序恢复内联选择，按已登记的闭合引用类型共同祖先处理集合汇合，将空值保护后的加载分别绑定到实例字段和登记静态字段，并验证传入普通集合的直接装箱。新增 10 个完整方法，累计 61 个、余 302 个（168 个部分、134 个无正文）。固定 3,493 项和运行 7,340 项各重放两遍，已完成项不变，九个程序集分别逐字节一致。macOS 与 WebGL 首次均成功将原始设置写入，再到达画质分级依赖；同档重启均在存档加载的异常上报停止。另以安装程序集读取实际保存数据确定更早的 JSON 对象构造缺口。隔离写入音量 37 后两端 129 字节哈希一致，尚未能读回。六个外部平台信息读取器只验证了受控宿主输入。全套产品测试 5,332 通过、78 跳过，项目占用 87,588,913,152 字节。第二十三轮逐个核对对象、整数、长整数和单精度的原生代码，包含跨模块的浮点函数表转发、方法上下文的装箱类、暂存字节宽度和相同的原始托管调用。新增 1 个完整方法，累计 51 个、余 312 个（177 个部分、135 个无正文）。双组分别重放 3,493 和 7,340 项，既有完整方法不变，九份程序集各自逐字节相同，零编译错误。安装程序集实测五个原泛型实例、无精度损失的长整数和浮点负零、两个键覆写及对象引用。两端首次和同档重启的设置写入越过字典阶段；之后都在原 JSON 序列化器的跨程序集内联字段选择停止。另行以真实写入／冷重开验证尚无设置数据持久化。产品测试 5,328 通过、78 跳过。项目占用 84,280,352,768 字节。第二十二轮恢复设置读取方法中空字符串检查的嵌套控制流，保留两个存储后端、JSON 反序列化、原虚调用及全部六个有源调用的异常区。固定范围新增 1 个完整方法，累计 50 个、余 313 个（177 个部分、136 个无正文）。3,493 个固定方法和 7,340 个运行方法各重复导出两次，两组中的九份程序集各自字节一致，零编译错误，既有完整方法不变。macOS 和 WebGL 默认登录首启及同档重启均发布一份含 20 项的系统设置，默认音乐 2，LOD 已变为 1。下一阻点为存档序列化中的泛型字典写入；独立写入尝试与冷重开各验证两端均无持久数据，系统仍完成 4 项注册。通用测试 5,318 通过、78 跳过，消费者项目实占 81,815,691,264 字节。第二十一轮对六种已登记的键分别按原始 ABI 翻译，验证条件、委托和字典调用目标一致，保留了重复键分支的明确缺口。对泛型属性返回值上的引用参数转发逐项验证，六份实现绑定到 365 个源方法实例。固定范围新增 1 个完整方法，累计 49 个、余 314 个（177 个部分、137 个无正文）。固定范围和 7,340 项运行范围各重复导出两次，9 个程序集零编译错误且各自逐字节相同。两端首次及同档重启均将原始 8 行写入字典，72 个字段值和 8 个对象引用一致，默认 ID 为 2。随后首次调用本地数据 Load 时中断，尚未发布系统存档缓存。产品全套 5,317 项通过、78 项跳过、1,380 个子测试通过。第二十轮核对各个泛型实例的原始 WASM 槽、局部变量类型、循环退出边和分支后缀。两个读取器的空值和空表出口恢复，非空分支保留明确缺口。固定集保持 2,918 个完整、177 个部分、138 个缺少正文和 260 个抽象声明，累计补齐 48 个。运行集原有 7,335 项中两个由缺失变为部分；以观测到的行构造和解码为入口，通用装配自动带入嵌套类型的五个已有方法。固定、原运行和扩展运行三个范围各独立导出两次，9 个程序集均逐字节一致。两端首启和同档重启均通过离线读取和行构造；安装程序集解码原始 308 字节的 8 行，逐项核对 72 个字段值。真实业务停在非空表的第一次键转换，尚无字典行。产品测试 5,309 项通过、78 项跳过、1,380 个子测试通过。第十九轮新增 4 个完整方法，累计 48 个，余 315 个。固定范围完整 2,918 个、部分 177 个、缺失正文 138 个，另有 260 个抽象声明。工具核对泛型方法的全部登记、原始函数表、ABI、局部量、指令树与元数据初始化效果，允许一次性初始化标记的独立存储地址不同。值类型和引用类型可共同出现在只用于类型令牌或引用容器参数的位置；按值传递仍单独校验。两种字典的资源读取入口及四个不同参数数量的事件订阅入口恢复了原始转发。固定范围与 7,335 个方法的运行范围各重放两次，9 个程序集全部编译通过且重复导出逐字节相同。macOS 与 WebGL 首次和同档重启均从默认音乐查询进入具名二进制读取器，尚未解码记录。安装程序集分别验证两种读取器在 6 类键上的 12 次调用，独立内存副本观测到 12 次均传入从行类型推导的名称。另通过原始事件注册入口实际登记 8 个回调，校验 4 组委托的参数与执行次序。另定位 1 个源函数，其泛型返回值 ABI 待恢复。两端维持 275 个事件、20 项服务、4/33 个业务系统。下一步处理具名读取器中直接参与值传递、装箱和字典插入的不同键宽度。剩余首因有字段或布局 91、调用身份或访问 80、异常控制流 39、泛型上下文 31 项。
3. P1 从固定的原始输入在干净目录重复导出，核对程序集、序列化引用、资源版本和启动行为。具体项目的资源身份、测试入口和结果由项目计划维护。

## 当前约束与实际结果

- grea-recovery 当前主开发线为 `v0.8.0.dev45`。dev44 已交描边和JS 样本工程批量静态成果；WASM 样本工程 300.411 全量工具进展见当前任务的交付索引。
- 本轮用户已验收JS 样本工程四个界面，并明确 B02 只考虑WASM 样本工程工程。JS 样本工程工程正式采用移出本批；此前计划中的先后顺序只作历史记录。WASM 样本工程项目已有 10 个不同根的采用回执，新批次的隔离原生结果另计。
- 旧二进制编译与打包线仍由用户暂停。v1.2.2 通用 Python 插件的发布与本机安装见 `grea:R1.2.2`。
- 旧固定消费者、源码提交、锁、输入和运行时保留；路径型 sourceRefs 以仓库根为基准，私有执行证据不纳入公开源码。

## 历史与本轮整理

旧计划的逐次过程和 49 份继承验收记录已从当前源码树退休，保存在 [继承记录提交](https://github.com/konanw/GREA/commit/1c7e6778c278812cf7cef2651090c65e122e696a) 中。公开历史副本已去除本机用户目录，各 JSON 记录原件 SHA256 和字节数，不能将脱敏副本的字节身份冒充原件。现行能力、合同、回归与失败边界继续保留；36 份无调用方的一次性维护脚本/日志直接删除，不建立新的 archive 或备份目录。


统一任务管理：grea-recovery、grea-development保留内部实现、源码版本和已完成技术历史；六个未完任务归并到上方GREA任务，移除模块活动条目及重复两根采用待办，旧新ID见taskMigration。v1.1.0必须先交JS 样本工程四页、再交WASM 样本工程有源Prefab全量恢复与采用，并经总监验收。
