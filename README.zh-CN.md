<div align="center">

<img src="docs/assets/somi_logo.svg" alt="Somi Robotics" width="96" />

# Somi Robotics

让任何强大的大脑，安全地拥有任何身体。

[English](README.md) | **简体中文**

</div>

Somi 是一个**本地优先、接口自描述、模型不可信假设**的开放具身智能运行时与插件生态，融合 **ROS 2** 的解耦与确定性和 **Obsidian** 的本地文件与低门槛插件生态。

- 🧠 **能力现场生长**：硬件与算法以自描述接口暴露“我能做什么、参数是什么、限制是什么”，大模型读懂后现场组合调用完成任务，无需预写任务代码。
- 🛡️ **安全不依赖模型**：所有调用必经独立的 Guard 与控制权仲裁，人类永远拥有最高抢占权。
- 📂 **文件即灵魂**：接口、宪章、经验、偏好均为本地可读的 Markdown / YAML，可 Git 管理、跨本体迁移。
- 🔌 **换身、换脑，不换魂**：Driver / Capability / Brain 都是插件，经验永远属于你。

> [!WARNING]
> 当前处于 **Phase 0（骨架与规范）**，API 与文件格式可能随时变化，请勿用于真机。

## 架构

```text
L5 交互层   CLI · 人工接管 · 经验审阅
L4 认知层   Brain(LLM) · 经验检索 · 反思
L3 接口层   能力注册表 · MCP Tool Server
L2 安全层   Guard · 仲裁(Human > Guard > Cache > Brain) · 审计
L1 执行层   Driver / Capability 插件 · 后端(MuJoCo → ROS 2 → 真机)
```

详见 [docs/zh-CN/architecture](docs/zh-CN/architecture/README.md)。

## 快速开始

环境：Ubuntu 22.04 · Python 3.10+ · Conda（推荐）

```bash
conda env create -f environment.yml
conda activate somi
make check                  # 代码检查 + 类型检查 + 测试
somi --lang zh-CN version   # 切换命令行语言（或设置 SOMI_LANG=zh-CN）
```

## 目录

```text
src/somi/             内核
  core/               错误、配置、单位、日志等稳定基础
  i18n/               命令行多语言（en、zh-CN）
  hal/ bus/ plugins/ registry/ guard/ arbiter/
  brain/ memory/ reflect/ audit/ cli/
plugins/              官方与示例插件
sim/mujoco/           仿真场景
somi_space_template/  用户本地 Vault 模板
docs/en, docs/zh-CN   文档（以英文为准）
docs/rfcs/            规范变更提案
tests/                测试
```

## 路线图

| 阶段 | 内容 | 状态 |
| :-- | :-- | :-- |
| 0 | 骨架、规范 v0.1、MuJoCo 抓放场景 | 🚧 |
| 1 | MVP 闭环：接口 → LLM → Guard → 接管 → 经验 | ⏳ |
| 2 | 第二本体、通信总线、插件化、权限与隐私 | ⏳ |
| 3 | 真机、开发者工具、社区 | ⏳ |

## 参与贡献

请阅读 [贡献指南](docs/zh-CN/CONTRIBUTING.md) 与 [行为准则](.github/CODE_OF_CONDUCT.md)。安全漏洞请按 [安全策略](docs/zh-CN/SECURITY.md) 私下报告。

## 许可证

[Apache License 2.0](LICENSE) © 2026 Somi Robotics Contributors
