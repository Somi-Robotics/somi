# 架构

[English](../../en/architecture/README.md) | **简体中文**

## 分层

| 层 | 职责 | 包 |
| :-- | :-- | :-- |
| L5 交互 | 命令行、人工接管、经验审阅 | `somi.cli` |
| L4 认知 | LLM 大脑、经验检索、反思 | `somi.brain`、`somi.memory`、`somi.reflect` |
| L3 接口 | 能力注册表、`interface.yaml`、MCP 适配 | `somi.registry` |
| L2 安全 | Guard、仲裁、审计 | `somi.guard`、`somi.arbiter`、`somi.audit` |
| L1 执行 | Driver、Capability、后端、通信总线 | `somi.plugins`、`somi.hal`、`somi.bus` |
| 基础 | 错误、schema 基类、单位、配置、日志、多语言 | `somi.core`、`somi.i18n` |

## 不变量

1. **单一出口**：Brain/缓存 → 注册表 → Guard → 仲裁 → 后端，别无他路。
2. **人类优先**：仲裁优先级 `Human > Guard > Cache > Brain`。
3. **自描述**：插件通过 `interface.yaml` 注册能力。
4. **文件即真相**：用户状态均以带版本的文本存于 Vault。
5. **依赖方向**：上层依赖下层；`somi.core` 不依赖任何内部模块。
