# GREA 文档

[English](en/README.md) | 简体中文

把你有权使用的游戏包还原成可以继续开发的 Unity 工程，再接着开发、测试和发布。

## 从哪里开始

| 你想做什么 | 看这里 |
| --- | --- |
| 先试一试，大约十分钟 | [快速开始](../README.zh-CN.md#快速开始) |
| 判断它适不适合手里的包 | [支持的来源](../README.zh-CN.md#支持的来源)、[不能做什么](../README.zh-CN.md#不能做什么) |
| 安装成 Codex 或 Claude 的插件，或者离线使用 | [安装与平台](安装与平台.md) |
| 完成一件具体的事，例如转换、换皮、测试、出包 | [使用指南](使用指南.md) |
| 遇到报错 | [故障排查](故障排查.md) |

## 弄懂背后的道理

专题讲问题是什么、为什么这样做、代价和限制在哪里，不用 GREA 也能参考：

- [Cocos 到 Unity 是怎样对应的](专题/从Cocos到Unity.md)
- [从 IL2CPP 和 WebAssembly 恢复 C#：能做到什么，做不到什么](专题/恢复CSharp代码.md)
- [支付与补单：怎样保证不少发、不多发](专题/支付与补单.md)

其余计划中的文章见[专题目录](专题/README.md)。

## 做一个完整的游戏

![《萤火渡口》的主界面、船坞和战斗](images/tutorial/game.jpg)

[教程](教程.md)用仓库自带的小游戏《萤火渡口》走完整个过程：改数值、加窗口、存进度、自动测试、卖东西、联网、出包、更新。装好 Unity 6000.7.1f1，在 GREA 源码目录运行一条命令就能得到它的工程，用 Unity 打开就能玩：

```sh
uv run python examples/firefly-ferry/create.py --output outputs/firefly-ferry
```

## 查资料和参与

- [接口与结果说明](接口与证据说明.md)：接入脚本或其他程序时看
- [路线图](路线图.md)、[维护与发布](维护与发布.md)
- [参与贡献](../CONTRIBUTING.zh-CN.md)、[问题反馈](https://github.com/konanw/GREA/issues)

GREA 只能用于你自己拥有，或已经获得权利人许可的游戏和素材。文档中的例子和图片全部自制。
