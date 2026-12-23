# Architecture

**English** | [简体中文](../../zh-CN/architecture/README.md)

## Layers

| Layer | Responsibility | Package |
| :-- | :-- | :-- |
| L5 Interaction | CLI, human takeover, experience review | `somi.cli` |
| L4 Cognition | LLM brain, experience retrieval, reflection | `somi.brain`, `somi.memory`, `somi.reflect` |
| L3 Interface | Capability registry, `interface.yaml`, MCP adapter | `somi.registry` |
| L2 Safety | Guard, arbiter, audit | `somi.guard`, `somi.arbiter`, `somi.audit` |
| L1 Execution | Drivers, capabilities, backends, comms bus | `somi.plugins`, `somi.hal`, `somi.bus` |
| Foundation | Errors, schema base, units, config, logging, i18n | `somi.core`, `somi.i18n` |

## Invariants

1. **Single exit**: Brain/cache → registry → Guard → arbiter → backend. No other path.
2. **Human first**: arbiter priority `Human > Guard > Cache > Brain`.
3. **Self-describing**: plugins register capabilities via `interface.yaml`.
4. **Files are truth**: all user state lives in the vault as versioned text.
5. **Dependency direction**: higher layers depend on lower ones; `somi.core` depends on nothing internal.
