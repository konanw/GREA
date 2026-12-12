# Cocos AST 解析 provider

Python 编排：`src/grea/tools/cocos_modules.py`；静态语法解析：`index-modules.cjs`。

Acorn 8.15.0 用于语法解析，TypeScript 6.0.3 用于 Creator SDK 成员声明查询。运行 `npm ci --ignore-scripts --prefix tools/cocos` 按锁安装。Acorn 来源 https://www.npmjs.com/package/acorn/v/8.15.0 ，完整许可在安装后的 node_modules/acorn/LICENSE。package-lock.json 固定完整性；安装不执行 lifecycle scripts。node_modules 不纳入 Git 或 Python 插件核心。

本目录不包含 Cocos 引擎源码、原游戏脚本或 VM 执行器。接口、安装与限制见 docs/providers/cocos-static.md。

通过 GREA 执行时，Python 解析入口传入运行源码内固定的 Acorn 8.15.0。单独运行此目录的 Node.js 工具可用 npm ci 安装相同版本。
