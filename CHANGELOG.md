# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Changed
- Built-in manifests and code now live together under `src/somi/plugins/`. Reinstall editable builds with `python -m pip install -e .` to refresh provider metadata. Internal module paths changed. External plugins should import `somi.sdk`.
- Source checkouts use `assets/menagerie/` for downloaded models. Move the former `sim/mujoco/relay/vendor/` there if the destination is absent, or run `somi asset fetch all`. Installed wheels continue to use the Somi home.

### Added
- Offline plugin dependency checks, demo-scoped requirements, managed service ordering and plugin-owned resources. See the [plugin specification](docs/en/specs/plugins.md).
- Shared Studio and TUI sessions, driver-defined telemetry, standalone simulation replay and Relay sessions. Studio reports motion and readback separately.
- Independent memory, experience and reflection switches and an injectable controller factory. Refresh editable installs for new provider metadata. Geometry moved to `somi.common`, feedback to `somi.contracts`, and controller, telemetry, memory and reflection implementations to `somi.plugins`.
- Driver-only runtime mode via `SomiRuntime.build(minimal=True, ...)` and a dedicated CI check for dependency boundaries and offline startup. Refresh editable installations to register the default brain entry point.
- Four Relay runtimes with local arbitration, shared task audit and optional model coordination.
- Optional discrete offline learning and empirical planning services with a Relay view-selection comparison.
- Scripted four-robot Relay assembly, transport, and rear-tray transfer with onboard visual checks.
- Per-robot body telemetry controls, read-only Studio replay and opt-in concurrent observation planning.
- Per-robot RGB-D access controls in the runtime, TUI and Studio, plus a wide-angle wrist survey scene and offline demo.
- Local Somi Studio for dual-arm simulation with an interactive MuJoCo view,
  sensor charts, streaming replies, task controls and read-only workspace inspection.
- Discoverable interface plugins with lifecycle management for Studio and the TUI.
- Plugin service lifecycle, isolated service execution and runtime events forwarded through SomiBus.
- Optional idle review and body performance history with simulation-only speed adjustment.
- Offline `somi benchmark run history_speed` trials comparing nominal, adaptive and fixed slow motion.
- Seeded VX300S visual generalization trials with separate physical and model outcomes.
- Discover and run plugin benchmarks with `somi benchmark`, inspect reports and run an offline Cartesian manipulation baseline.
- Reviewed motion recipes linked to live experience revisions, holdout validation and revocation.
- Read-only hardware telemetry bindings and fault injection tests.
- Discoverable CLI and TUI extension commands with explicit grants and optional Linux namespace isolation.
- Dual-arm RGB-D grasp planning from measured block and jaw geometry with sustained contact checks.
- Task journals, action receipts, leases, local evidence and supervised peer pauses.

### Changed
- Moved the TUI into an optional interface plugin and the simulation speed policy
  into the body history provider.
- Dual handover v3 bounds final responses by the original turn budget and separates
  lesson retrieval, grip confirmation and paired physical outcomes.
- Breaking Python import change. Use somi.sdk for runtime, session and driver
  entry points and somi.contracts for shared types. Removed the HAL shims
  and moved safety, host services and provider implementations into their
  own packages. Dispatch visual detection through the runtime arbiter.
- Human takeover cancels pending motion and planning. Use `/takeover` before `/nudge`.
  Releasing control does not resume the interrupted task.
- Task control now tracks separate `task_id`, `run_id`, and `action_id` lifecycles so human
  takeover during LLM thinking gaps still pauses same-task peers.
- `somi init --force` restores missing template files and preserves existing data.
- `examples/pick_place_demo.py` now executes through `Arbiter -> Guard -> Backend`, supports
  `--body cartesian | arm6dof | vx300s`, verifies `holding_object` on `vx300s`, and aborts if the
  intentional out-of-range check is not rejected.
- `examples/llm_pick_place.py` now defaults to `vx300s`, adds `--space` and `--no-task-hints`,
  distinguishes model replies from turn-limit exhaustion (non-zero exit), and removes forced
  `os._exit(0)` on GUI teardown so exceptions are never masked.
- `check_reachability` across MuJoCo backends (`vx300s`, `arm6dof`, `cartesian`) now reports
  `orientation_error_rad` and structured `failure_kind` (`position_unreachable`,
  `orientation_unreachable`, `ik_not_converged`).
- `src/somi/plugins/drivers/mujoco_vx300s/body.yaml` now documents recommended grip forces (`>= 22 N`)
  and near-field `wrist_cam` occlusion guidance.
- Updated bilingual READMEs to reflect Phase 1 status, architecture models, and quick-start
  pick-and-place commands (including on-demand `vx300s` asset fetching).
- New experience notes embed replay steps and scene observations. Legacy notes remain
  readable. Old task-name JSON caches are ignored. Run and review the task again
  to enable replay. Editing a reviewed note invalidates its replay approval.
- Gripper sequences require observations before and after manipulation. Replay
  stops on a changed object set or position difference over 2 cm. Simulated
  end-effector moves fail at 3 cm error or greater. These simulation tolerances
  do not establish physical safety or verify arbitrary task goals.

### Added
- Cross-platform Windows and macOS support:
  - Centralized MuJoCo viewer launcher (`somi.hal.viewer_support`) with automatic macOS `mjpython`
    re-exec for `--gui` commands/scripts and actionable error messages when unavailable.
  - `graphics` diagnostics row in `somi doctor` (checking `MUJOCO_GL` misuse and macOS `mjpython`).
  - macOS `pbcopy` clipboard support in `SomiTUI._copy_text` alongside OSC 52 and `clip.exe`.
  - GitHub Actions `cross-platform` CI job testing `macos-latest` and `windows-latest`.
- Shared MuJoCo simulation for two VX300S arms, with coordinated task control,
  per-arm vision, collision checks and a direct mid-air handover demo.
- Plugin discovery and unified CLI commands for scenes, robots, demos and assets.
  The bilingual TUI supports multi-robot sessions, model aliases and named workspaces.
- `somi demo test dual_handover` runs isolated, seeded trials with independent
  physics scoring, JSON reports and optional paired experience comparisons.
- Multi-robot communication bus (`somi.bus`): transport-agnostic `SomiBus` abstraction,
  thread-safe `InMemoryBus` (topic pub/sub, services, node discovery), `SomiNode` runtime
  adapter, and `BusToolRouter` with `<robot_id>__<tool_name>` namespaced tool aggregation
- Coordinated same-task peer pause (`CoordinationPolicy.peer_pause_on_takeover`), explicit
  `resume_task` / `finish_task` bus services, and `peer_pause` audit events
- Multi-robot instance identity schema (`robot_id`, `world_id`, `mount_pose`), `IdentityScope`,
  and scoped `task_id` / `run_id` / `action_id` correlation across runtime, CLI, TUI, and audit logs
- Relay-aligned Trossen ViperX 300S backend (`sim_vx300s_v1`, `body="vx300s"`): uses unmodified
  pinned Menagerie meshes with on-demand `somi asset fetch vx300s`, optional
  gripper `yaw_rad` rotation, static gravity feedforward, swept-link forbidden-zone preflight,
  9-pad `holding_object` contact detection, and first-person `wrist_cam` (+ `top_cam`, `side_cam`)
- Standalone `vx300s` GitHub Actions CI job with cached Menagerie arm assets and OSMesa rendering
- Somi Relay four-robot static & S-curve transport scene (`src/somi/plugins/scenes/relay/`), pinned Menagerie
  asset lock/verification, parameterized solid-bottom cup/peg fixtures (`fixture.py`), and
  rendering quality presets (`--quality fast | balanced | high`)
- Public repository boundary guard (`scripts/check_public_tree.py`) integrated into CI
- Draft RFCs and updated bilingual architecture documentation:
  - `RFC-0001`: Embodiment Model, Controller boundary, and runtime-bound Capability Contracts
  - `RFC-0002`: Local-first spatial reference frames, uncertainty-inflated Guard envelopes, and
    four-level spatial epistemic confidence
- Project skeleton, Apache-2.0 license, governance files (CoC, security, contributing)
- Bilingual documentation (English canonical, Simplified Chinese)
- CI (lint, type check, tests on Python 3.10–3.12), pre-commit, Makefile
- Core foundations: error hierarchy, versioned schema base, units, config, logging, i18n
- CLI with `--lang` switch (`en`, `zh-CN`), `somi init`, `somi run`, and full-screen Textual `somi tui`
- Self-describing capability registry (`somi.interface/v1`) exporting MCP and OpenAI tool schemas
- Deterministic `Guard` (`somi.charter/v1`), `Arbiter` (`Human > Guard > Cache > Brain`), and JSONL `AuditLogger`
- MuJoCo backends: 3-DOF Cartesian tabletop (`cartesian`) and 6-DOF articulated arm with Jacobian DLS IK (`arm6dof`)
- Pure-vision RGB-D tabletop object detector (`detect_objects_vision`) with 3D back-projection and height filtering
- OpenAI-compatible `OpenAIBrain` with live thought/tool streaming, local Markdown `MemoryStore`, and `somi.reflect`
- Body awareness: `somi.body/v1` (`body.yaml`), `get_body_state()` with real MuJoCo finger-contact `holding_object` detection, non-executing `check_reachability()` (reporting both kinematic reachability and charter compliance), active charter prompt injection, and `--no-task-hints` control flag
- Dual-camera RGB-D perception (`top_cam` and `side_cam`) on both `cartesian` and `arm6dof` bodies via shared `MuJoCoBaseBackend`
- Topic-based Experience Engine (`somi.topic/v1`) with `search_experience`, `read_experience`, `propose_experience`, `revise_experience`, thread-safe storage, deterministic SHA-256 IDs, and trust-gated lifecycle (`hypothesis -> candidate -> reviewed -> verified -> deprecated`)
- Unified `SomiRuntime` session builder and granular review commands (`/pending`, `/approve [id|cache|all]`, `/reject <id|cache>`)
- TUI interactive `/` slash-command popup menu, per-turn `📋 Copy` buttons, and `/copy` full-session clipboard export

### Fixed
- Serialize in-process audit appends and reads for shared JSONL files, and stop TUI status
  refreshes when the status bar is detached.
- Preserved owning `robot_id` / `world_id` and explicit `task_id` / `run_id` / `action_id` in
  `AuditLogger.record()` during cross-thread bus callbacks
- Filtered static environment and robot bodies (`world`, `tray`, `divider`) out of
  `holding_object` finger-contact detection via `MuJoCoBaseBackend._is_graspable_body`
- Eliminated timing flake in `test_charter_can_disable_peer_pause` using explicit start/release/cancel events
- Allowed optional (`required: false`) interface parameters passed explicitly as `null` to normalize cleanly in `Guard`
- Removed forced `os._exit(0)` in `somi run`, `somi tui`, and demo scripts so GUI exit errors surface cleanly
- Prevented 6-DOF arm links from interfering with blue-cube RGB-D color segmentation
- Enabled real physical collisions on 6-DOF arm links (`link2`–`link5`, `wrist_palm`) with adjacent joint exclusions and swept-link forbidden-zone preflight checks
- Marked read-only query tools (`check_reachability`, `get_body_state`, etc.) so `Guard` no longer rejects harmless queries while still enforcing all motion bounds
- Switched TUI quit binding from `Ctrl+Q` to `F10` / `Ctrl+C` to avoid VS Code shortcut conflicts
