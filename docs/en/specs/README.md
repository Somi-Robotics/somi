# Specifications (v0.1 draft)

**English** | [简体中文](../../zh-CN/specs/README.md)

| Spec | Schema id | Location | Status |
| :-- | :-- | :-- | :-- |
| [Plugin dependencies and files](plugins.md) | `somi.plugin/v2` | `plugin.yaml` | draft |
| Interface description | `somi.interface/v1` | `src/somi/plugins/**/interface.yaml` | draft |
| Static body profile | `somi.body/v1` | `src/somi/plugins/drivers/*/body.yaml` | draft |
| Safety charter | `somi.charter/v1` | `somi_space/charter.yaml` | draft |
| Topic knowledge base | `somi.topic/v1` | `somi_space/experience/*.md` | draft |
| Trajectory cache note | `somi.experience/v1` | `somi_space/cache/trajectories/*.md` | draft |
| Memory note | `somi.memory/v1` | `somi_space/memory/*.md` | draft |
| Vault config | `somi.vault/v1` | `somi_space/somi.yaml` | draft |

Examples: [src/somi/templates/workspace/](../../../src/somi/templates/workspace/).

## Instance and execution identity

Optional top-level vault fields are `robot_id` (default `auto`), `world_id` (default
`local`) and `mount_pose` with `xyz_m` and `rpy_rad` triples (default zero).
The mount describes the static pose of base_link in world. It is metadata only.
Tools still use base_link and each simulator has independent physics.

Automatic IDs depend on the absolute vault path and embodiment type. Moving a
vault changes its automatic ID. For multiple robots of the same type in a shared
vault, pass distinct `robot_id` values to `SomiRuntime.build`. Both IDs accept
ASCII letters, digits, underscores and hyphens.

Use `with rt.identity.run(task_id="handover") as ids:` per participant to share
a task ID while generating separate run IDs. Pass `ids=ids` when saving a run
directly. CLI and TUI correlate replay and Brain fallback within a single run.
Manual nudges keep the task ID and start new runs. State snapshots, audit events,
topic revision origins and trajectory metadata carry these IDs. Replay also
matches robot and world. Legacy unbound caches require automatic identity,
the local world and a zero mount.
