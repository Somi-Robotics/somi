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
> 当前处于 **Phase 1（仿真原型，验收中）**，API 与文件格式可能随时变化，请勿用于真机。

## 架构

```text
L5 交互层        CLI / TUI · 人工接管 · 经验审阅
L4 认知层        Brain(LLM) · 经验引擎 · 轨迹缓存
L3 接口与契约    能力注册表 · 运行时绑定契约 · MCP Tool Server
L2 安全与仲裁    Guard · 仲裁(Human > Guard > Cache > Brain) · 审计
L1 执行与控制    Driver / Capability · Controller · 后端(MuJoCo → ROS 2 → 真机)
                 （可选 SomiBus 支持多机器人节点发现与路由）
横切基础模型     Embodiment Model · Spatial Model（局部优先） · 最小 World Model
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

## 运行抓放示例

从仓库根目录运行。默认笛卡尔臂无需模型密钥或额外资产。VX300S 只需下载一次机械臂模型，重复执行下载命令会校验已有文件。

```bash
python examples/pick_place_demo.py
python sim/mujoco/relay/fetch.py --model vx300s
python examples/pick_place_demo.py --body vx300s
```

脚本会打印越界拒绝与方块终态。桌面环境可加 `--gui`，无窗口环境可设置 `MUJOCO_GL=egl` 或 `osmesa`（需相应驱动或库）。

大模型示例默认使用 VX300S。按 `.env.example` 配置模型服务，运行会向该服务发送请求。以下命令关闭任务步骤提示，并为每次运行创建独立空间。模型回复仍需独立判分，达到轮次上限时返回非零状态。

```bash
python examples/llm_pick_place.py --vision --no-task-hints --space "$(mktemp -d)/space"
```

## 审阅经验和轨迹

在 `somi run` 或 `somi tui` 中输入 `/pending` 查看候选经验和待审动作。重启后仍可按 ID 审阅。

| 命令 | 用途 |
|---|---|
| `/approve grasping/grip` | 审批指定主题下的经验，重名时必须带主题 |
| `/approve all` | 批准全部待审经验，轨迹需要单独审批 |
| `/caches` | 查看轨迹 ID、任务、本体和状态 |
| `/approve cache:ID` | 将 ID 换成列表中的值，批准这条轨迹 |
| `/reject cache:ID` | 拒绝草稿或撤销已审轨迹 |
| `/reject grasping/grip` | 停用指定经验 |

经验保存在 `experience/`，可回放的草稿在 `cache/trajectories/`。
`audit/runs.jsonl` 记录工具参数、返回值和任务摘要，可能包含私人信息。
模型无法写入验证计数。独立评估程序可通过 Python 接口 `ExperienceEngine.record_evidence`
提交当前已审版本的运行结果。三个不同运行 ID 的成功记录且无失败时升级为 verified。
失败后暂停检索并重新送审，修改经验正文后新版本从零计数。
该接口依赖调用方提供真实结果，当前没有自动判定任意任务成功的验证器。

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
| 0 | 骨架、规范 v0.1、MuJoCo 抓放场景 | ✅ |
| 1 | MVP 闭环：接口 → LLM → Guard → 接管 → 经验 | 🚧 |
| 2 | 第二本体、通信总线、插件化、权限与隐私 | ⏳ |
| 3 | 真机、开发者工具、社区 | ⏳ |

## 参与贡献

请阅读 [贡献指南](docs/zh-CN/CONTRIBUTING.md) 与 [行为准则](.github/CODE_OF_CONDUCT.md)。安全漏洞请按 [安全策略](docs/zh-CN/SECURITY.md) 私下报告。

## 许可证

[Apache License 2.0](LICENSE) © 2026 Somi Robotics Contributors
