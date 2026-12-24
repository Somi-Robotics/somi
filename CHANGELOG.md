# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning: [SemVer](https://semver.org/).

## [Unreleased]

### Changed
- Human takeover cancels pending motion and planning. Use `/takeover` before `/nudge`.
  Releasing control does not resume the interrupted task.
- `somi init --force` restores missing template files and preserves existing data.
- New experience notes embed replay steps and scene observations. Legacy notes remain
  readable. Old task-name JSON caches are ignored. Run and review the task again
  to enable replay. Editing a reviewed note invalidates its replay approval.
- Gripper sequences require observations before and after manipulation. Replay
  stops on a changed object set or position difference over 2 cm. Simulated
  end-effector moves fail at 3 cm error or greater. These simulation tolerances
  do not establish physical safety or verify arbitrary task goals.

### Added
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
- Prevented 6-DOF arm links from interfering with blue-cube RGB-D color segmentation
- Enabled real physical collisions on 6-DOF arm links (`link2`–`link5`, `wrist_palm`) with adjacent joint exclusions and swept-link forbidden-zone preflight checks
- Marked read-only query tools (`check_reachability`, `get_body_state`, etc.) so `Guard` no longer rejects harmless queries while still enforcing all motion bounds
- Switched TUI quit binding from `Ctrl+Q` to `F10` / `Ctrl+C` to avoid VS Code shortcut conflicts
