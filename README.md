<div align="center">

<img src="docs/assets/somi_logo.svg" alt="Somi Robotics" width="96" />

# Somi Robotics

Let any capable brain safely inhabit any body.

**English** | [简体中文](README.zh-CN.md)

[![CI](https://github.com/somi-robotics/somi/actions/workflows/ci.yml/badge.svg)](https://github.com/somi-robotics/somi/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Status](https://img.shields.io/badge/status-pre--alpha-orange)

</div>

Somi is an open, **local-first**, **self-describing** and **model-untrusted** runtime and plugin ecosystem for embodied AI. It combines the decoupling and determinism of **ROS 2** with the local files and low-barrier plugin ecosystem of **Obsidian**.

- 🧠 **Capabilities grow on the spot** — hardware and algorithms expose self-describing interfaces ("what I can do, with which parameters, under which limits"). An LLM reads them and composes calls to accomplish tasks, with no task-specific code.
- 🛡️ **Safety never depends on the model** — every call passes an independent Guard and a control arbiter. Humans always hold the highest preemption priority.
- 📂 **Files are the soul** — interfaces, charters, experiences and preferences are human-readable Markdown / YAML stored locally, Git-friendly and portable across bodies.
- 🔌 **Swap the body, swap the brain, keep the soul** — drivers, capabilities and brains are plugins; your experience stays yours.

> [!WARNING]
> Somi is in **Phase 0 (skeleton & specs)**. APIs and file formats will change without notice. Do not use on real hardware yet.

## Architecture

```text
L5 Interaction            CLI / TUI · human takeover · experience review
L4 Cognition              Brain (LLM) · Experience Engine · trajectory cache
L3 Interface & Contracts  capability registry · runtime-bound contracts · MCP
L2 Safety & Arbitration   Guard · Arbiter (Human > Guard > Cache > Brain) · Audit
L1 Execution & Control    Driver / Capability · Controller · Body HAL (MuJoCo → ROS 2 → hardware)
                          (+ optional SomiBus for multi-robot node discovery & routing)
Cross-cutting models      Embodiment Model · Spatial Model (local-first) · minimal World Model
```

See [docs/en/architecture](docs/en/architecture/README.md).

## Quick start

Requirements: Ubuntu 22.04 · Python 3.10+ · Conda (recommended)

```bash
conda env create -f environment.yml
conda activate somi
make check          # lint + type check + tests
somi version
somi --lang zh-CN version   # switch CLI language
```

## Review knowledge and trajectories

Use `/pending` to inspect lessons and motion steps across sessions. Review a lesson
with `/approve topic/id` or `/reject topic/id`. Bulk approval (`/approve all`) covers
knowledge only. Use `/caches` to find a trajectory, then `/approve cache:ID` or
`/reject cache:ID` to approve or revoke it. The local `audit/runs.jsonl` may contain
private task summaries, tool arguments and results.

Only trusted Python evaluators should call `ExperienceEngine.record_evidence`.
The caller must supply a real run ID, the current reviewed revision and an independent
verdict. Three distinct successful runs with no failures promote a revision. A failure
suspends it for review. The model cannot submit verdicts.

## Repository layout

```text
src/somi/             core runtime
  core/               errors, config, units, logging (stable foundations)
  i18n/               CLI localisation (en, zh-CN)
  hal/ bus/ plugins/ registry/ guard/ arbiter/
  brain/ memory/ reflect/ audit/ cli/
plugins/              official & example plugins
sim/mujoco/           simulation scenes
somi_space_template/  template of a user's local vault
docs/en, docs/zh-CN   documentation (English is canonical)
docs/rfcs/            spec change proposals
tests/                unit & integration tests
```

## Roadmap

| Phase | Scope | Status |
| :-- | :-- | :-- |
| 0 | Skeleton, specs v0.1, MuJoCo pick-and-place scene | 🚧 |
| 1 | MVP loop: interface → LLM → Guard → takeover → experience | ⏳ |
| 2 | Second embodiment, comms bus, plugins, permissions & privacy | ⏳ |
| 3 | Real hardware, developer tooling, community | ⏳ |

## Contributing

Read [CONTRIBUTING.md](.github/CONTRIBUTING.md) and our [Code of Conduct](.github/CODE_OF_CONDUCT.md). Report vulnerabilities privately per [SECURITY.md](.github/SECURITY.md).

## License

[Apache License 2.0](LICENSE) © 2026 Somi Robotics Contributors
