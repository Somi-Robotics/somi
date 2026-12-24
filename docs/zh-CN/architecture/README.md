# 架构

[English](../../en/architecture/README.md) | **简体中文**

## 分层

| 层 | 职责 | 包 |
| :-- | :-- | :-- |
| L5 交互 | 命令行、全屏 Textual TUI、人工抢占、细粒度经验审批 | `somi.cli`、`somi.runtime` |
| L4 认知 | LLM 大脑、经验引擎（`somi.topic/v1`）、轨迹回放缓存 | `somi.brain`、`somi.memory`、`somi.reflect` |
| L3 接口 | 能力注册表、`interface.yaml`、OpenAI / MCP Schema 导出 | `somi.registry` |
| L2 安全 | 确定性 Guard、控制权仲裁、JSONL 审计黑匣子 | `somi.guard`、`somi.arbiter`、`somi.audit` |
| L1 执行 | Driver、`body.yaml`、本体感知、纯视觉、MuJoCo HAL、通信总线 | `somi.plugins`、`somi.hal`、`somi.bus` |
| 基础 | 错误体系、带版本 Schema 基类、SI 单位、配置、日志、多语言 | `somi.core`、`somi.i18n` |

## 五类本地 Vault 资产（`somi_space/`）

- **审计（`audit/`）** — 原始 JSONL 执行与拦截流水记录
- **缓存（`cache/trajectories/`）** — 已审阅且绑定摘要的同本体轨迹回放缓存
- **经验（`experience/`）** — 按主题提炼的可迁移规律知识库（`somi.topic/v1`）
- **记忆（`memory/`）** — 用户偏好与环境常识（`somi.memory/v1`）
- **身体与宪章（`body.yaml`、`charter.yaml`）** — 静态身体结构与安全边界

## 不变量

1. **单一出口**：Brain/缓存 → 注册表 → Guard → 仲裁 → 处理器/后端，别无他路。
2. **人类优先**：仲裁优先级 `Human > Guard > Cache > Brain`，同时一切物理运动仍受不可突破的安全边界保护。
3. **自描述**：插件通过 `interface.yaml` 注册能力，通过 `body.yaml` 描述身体结构。
4. **文件即真相**：用户状态均以带版本的人类可读文本存于本地 Vault。
5. **依赖方向**：上层依赖下层；`somi.core` 不依赖任何内部模块。
