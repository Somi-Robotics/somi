# Architecture

**English** | [简体中文](../../zh-CN/architecture/README.md)

## Layers

| Layer | Responsibility | Package |
| :-- | :-- | :-- |
| L5 Interaction | CLI, full-screen Textual TUI, human takeover, granular review | `somi.cli`, `somi.runtime` |
| L4 Cognition | LLM brain, Experience Engine (`somi.topic/v1`), trajectory cache | `somi.brain`, `somi.memory`, `somi.reflect` |
| L3 Interface | Capability registry, `interface.yaml`, OpenAI / MCP schema export | `somi.registry` |
| L2 Safety | Deterministic Guard, control arbiter, JSONL audit black-box | `somi.guard`, `somi.arbiter`, `somi.audit` |
| L1 Execution | Drivers, `body.yaml`, proprioception, vision, MuJoCo HAL, comms bus | `somi.plugins`, `somi.hal`, `somi.bus` |
| Foundation | Errors, versioned schema base, SI units, config, logging, i18n | `somi.core`, `somi.i18n` |

## Five-way local vault (`somi_space/`)

- **Audit (`audit/`)** — raw append-only JSONL execution traces ("what happened at step level")
- **Cache (`cache/trajectories/`)** — reviewed, digest-bound same-body replay trajectories
- **Experience (`experience/`)** — distilled reusable knowledge organized by topic (`somi.topic/v1`)
- **Memory (`memory/`)** — user preferences and world context (`somi.memory/v1`)
- **Body & Charter (`body.yaml`, `charter.yaml`)** — physical body schema and safety boundaries

## Invariants

1. **Single exit**: Brain/cache → registry → Guard → arbiter → handler/backend. No other path.
2. **Human first**: arbiter priority `Human > Guard > Cache > Brain`, while physical safety bounds still apply to all motion.
3. **Self-describing**: plugins register capabilities via `interface.yaml` and body structure via `body.yaml`.
4. **Files are truth**: all user state lives in the local vault as versioned, human-readable text.
5. **Dependency direction**: higher layers depend on lower ones; `somi.core` depends on nothing internal.
