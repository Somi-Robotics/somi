# Somi Robotics

> **Soma（身体）+ Mind（心智）** —— 让任何强大的大脑，安全地拥有任何身体。

Somi 是一个**本地优先、接口自描述、模型不可信假设**的开放具身智能运行时与插件生态。
它融合 **ROS 2** 的解耦与确定性，以及 **Obsidian** 的本地文件与低门槛插件生态：

- 🧠 **能力现场生长**：硬件与算法以自描述接口暴露“我能做什么”，大模型读懂接口后现场组合调用完成任务，无需预写任务代码。
- 🛡️ **安全不依赖模型**：所有调用必经独立的 Guard 校验与控制权仲裁，人类拥有最高抢占权。
- 📂 **文件即灵魂**：接口、宪章、经验、偏好都是本地可读的 Markdown / YAML，可 Git 管理、可跨本体迁移。
- 🔌 **换身、换脑，不换魂**：Driver / Capability / Brain 均为插件，模型和硬件可替换，用户经验永远留在本地。

> ⚠️ 项目处于 **Phase 0（骨架与规范）** 阶段，API 与格式随时可能变化。

---

## 架构概览

```text
L5 交互层      CLI / 人工接管 / 经验审阅
L4 认知层      Brain(LLM) · 经验检索 · 反思
L3 接口层      能力注册表 · MCP Tool Server
L2 安全层      Guard · 仲裁(Human > Guard > Cache > Brain) · 审计
L1 执行层      Driver / Capability 插件 · 后端(MuJoCo → ROS 2 → 真机)
```

详见 [docs/plan/Somi_总体方向与系统架构.md](docs/plan/Somi_总体方向与系统架构.md) 与 [docs/plan/Somi_生态全景设计.md](docs/plan/Somi_生态全景设计.md)。

---

## 目录结构

```text
somi_robotics/
├── src/somi/              # 内核源码
│   ├── hal/               #   本体后端抽象 (MuJoCo / ROS 2 / 真机)
│   ├── bus/               #   通信总线抽象
│   ├── plugins/           #   插件加载与生命周期
│   ├── registry/          #   能力注册表 + interface.yaml 解析 + MCP 适配
│   ├── guard/             #   安全护盾 (Charter 校验)
│   ├── arbiter/           #   控制权仲裁与人工抢占
│   ├── brain/             #   大模型适配与 观察-行动 循环
│   ├── memory/            #   经验 / 偏好 存储与检索
│   ├── reflect/           #   运行记录 → 经验草稿
│   ├── audit/             #   审计黑匣子
│   └── cli/               #   命令行入口
├── plugins/               # 官方/示例插件 (drivers / capabilities / brains)
├── sim/mujoco/            # MuJoCo 仿真场景
├── somi_space_template/   # 用户本地 Vault 模板
├── docs/                  # 计划、架构、规范 (specs)、RFC
├── tests/                 # 单元 / 集成测试
├── examples/              # 示例
└── scripts/               # 开发脚本
```

---

## 快速开始

**环境要求**：Ubuntu 22.04 · Python 3.10（与 ROS 2 Humble 对齐）· Conda

```bash
# 1. 创建环境
conda env create -f environment.yml
conda activate somi

# 2. 以可编辑模式安装
pip install -e ".[dev]"

# 3. 运行测试
pytest
```

---

## 路线图

| 阶段 | 内容 | 状态 |
| :-- | :-- | :-- |
| Phase 0 | 仓库骨架、规范 v0.1、MuJoCo 抓放场景 | 🚧 进行中 |
| Phase 1 | MVP 闭环：接口 → LLM → Guard → 接管 → 经验 | ⏳ |
| Phase 2 | 第二本体、通信总线、插件化、权限与隐私 | ⏳ |
| Phase 3 | 真机、开发者工具、开源社区 | ⏳ |

---

## 参与贡献

请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。格式与协议变更请走 [RFC 流程](docs/rfcs/README.md)。

## 许可证

[Apache License 2.0](LICENSE) © 2026 Somi Robotics Contributors
