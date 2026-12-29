<div align="center">

<img src="docs/assets/somi_logo.svg" alt="Somi Robotics" width="96" />

# Somi Robotics

Let any capable brain safely inhabit any body.

**English** | [简体中文](docs/zh-CN/README.md)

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
> Somi is in **Phase 1 (simulation prototype under evaluation)**. APIs and file formats will change without notice. Do not use on real hardware yet.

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

From the repository root, `python -m pip install "."` installs the CLI and runtime for external drivers. For the built-in simulations, model client and TUI together, run `python -m pip install ".[all]"`. Select individual extras with `.[mujoco]`, `.[llm]` or `.[tui]`. The Conda instructions below install `.[dev]`, which includes all three. MCP remains separate.

Use Python 3.10+ (Conda recommended). Linux is the tested baseline. Native Windows and macOS support is experimental pending desktop verification.

Run `somi doctor` to check graphics configuration. This check does not open a window. If a Linux graphics override was copied to another OS, run `unset MUJOCO_GL` on macOS or `Remove-Item Env:MUJOCO_GL` in PowerShell. Windows CI reports skipped rendering tests when the OpenGL probe fails. Hosted macOS checks are temporarily paused.

```bash
conda env create -f environment.yml
conda activate somi
make check          # lint + type check + tests (Linux/macOS)
somi version
somi --lang zh-CN version   # switch CLI language
```

Without `make` (e.g. Windows PowerShell), run `ruff check .`, `mypy`, and `pytest` directly.

Platform notes:
- **macOS (`--gui`)**: MuJoCo's passive viewer requires `mjpython`. Somi automatically re-launches `--gui` commands through `mjpython` when available in your environment, or you can invoke `mjpython -m somi.cli.main ... --gui` directly. Do not set `MUJOCO_GL=egl`/`osmesa` on macOS.
- **Windows**: Use Windows Terminal / PowerShell for `somi tui`. Native WGL handles `--gui` directly when GPU drivers are available; do not set `MUJOCO_GL=egl`/`osmesa`.

## Unified CLI & demos

Use the CLI from any directory after installation. Cartesian pick-and-place works offline without a model key. The default VX300S requires a one-time asset download. Wheel installs store assets under `$SOMI_HOME/assets/menagerie` (default `~/.somi/assets/menagerie`). Editable installs use the checkout’s Relay vendor directory.

```bash
somi doctor
somi robot list
somi plugin list
somi demo run pick_place --body cartesian
somi asset fetch vx300s
somi demo run pick_place --body vx300s
somi demo run dual_handover --gui
```

Add `--gui` on a desktop. Headless Linux runs can use `MUJOCO_GL=egl` or `osmesa` with the corresponding driver or library. Use `somi asset fetch all` for both models. Standalone examples live in `examples/`.

For a natural-language run (configure the provider using `.env.example`):

```bash
# Linux / macOS
somi demo run pick_place --llm --body vx300s --vision --no-task-hints --space "$(mktemp -d)/space"

# Windows PowerShell
somi demo run pick_place --llm --body vx300s --vision --no-task-hints --space "$env:TEMP\somi_clean"
```

### Interface and service plugins

The CLI owns the session. The bundled `tui` interface loads Textual only at launch. Install the `tui` extra for the UI and the `mujoco` extra for built-in simulations. Only built-in interfaces can receive live sessions.

```bash
somi plugin info tui
somi plugin doctor tui
somi plugin disable tui
somi plugin enable tui
somi tui --body cartesian
```

The switch applies to new launches in this Somi home. It does not stop running robots or grant external service permissions. Disabling `body_history` blocks recipes requesting historical speed advice before motion. Ordinary recipes still work. Sleep retains its own opt-in switch. Use `somi plugin uninstall ID` for user-installed plugins only. Static diagnostics check declarations, files and declared dependencies without running the plugin.

## Local Studio

```bash
python -m pip install -e ".[studio,mujoco]"
somi asset fetch vx300s
somi studio
somi studio --body cartesian
somi studio --scene relay
```

Run one command at a time. Studio defaults to the dual-arm scene. Use either `--body ID` or `--scene ID`. Relay needs its own assets (see `somi asset list`). Devices without a view can display declared numeric signals with the base install. Studio opens a private loopback link. Keep the link private. Use `--no-open` to open the printed link manually. Stop the server with Ctrl+C.

Try `/state` or `/move arm_left 0.18 0.15 0.24` (local base frame, metres). Only one tab can control the session. Losing its heartbeat for six seconds interrupts an active task and requests manual takeover. Chat groups share the simulation and are held in memory. Each task starts independently.

Model access is off by default. With the `llm` extra and credentials configured, `somi studio --model flash` enables natural-language tasks. The provider receives task and tool context and may charge for requests.

## Camera access and wrist survey

```bash
somi demo run wrist_survey
somi studio --scene wrist_survey
somi tui --scene dual_handover --cameras arm_left=wrist_cam --cameras arm_right=none
```

The survey moves the simulated arms in sequence and reports visible color and depth estimates in each arm's local frame. The 100° vertical wrist cameras are the only robot camera inputs enabled by default in this scene. Studio's overview is viewer-only.

Use Studio's perception panel or the TUI command `/cameras arm_left=wrist_cam,side_cam`. Use `none` or `all` to block or restore that arm's cameras. Repeat `--cameras` for different robots. Changes apply to the current session and are audited. They cannot retract prior observations or prevent a shared coordinator from using another arm's observations. In Studio, `/look` observes without moving and `/survey` moves the arms.

Use `--signals arm_left=joints,gripper` or TUI `/signals arm_left=none` to restrict body telemetry. The available groups are `end_effector`, `joints` and `gripper`. Studio's perception panel changes them per robot. Safety checks, fault feedback and operator displays retain access. This filters observations and selected motion results, and cannot prevent inference from other tools.

Drag the Studio clock slider to inspect roughly two minutes of simulated history. Playback is read-only. Live work continues and takeover remains available. Select live before issuing commands. Set `SOMI_OVERLAP_OBSERVATION=1` to spend one model turn during a single move choosing a subsequent observation. This is off by default and can incur provider charges.

## Relay and offline learning

With VX300S and G1 assets installed, run `somi demo run relay --gui` for a continuous scripted simulation. The arms use calibrated pickup positions, the receiving arm uses a peer view of the cup rim, and the cart requires visual confirmation along its preset route. Both hands transfer the assembly after docking. See the [scenario and limits](src/somi/plugins/scenes/relay/README.md).

For model coordination, run `somi demo run relay --llm --model flash --max-turns 100` with a configured API key. One model chooses station skills for four runtimes over the local bus. Each robot checks actions and records the shared task ID. Only the simulated contacts, alignment and support determine physical success. Model calls can incur charges.

Run `somi demo run relay_learning` headlessly for an offline view selection comparison. The optional `rl` and `dream` services perform tabular Q-learning and empirical model planning. They run only on explicit invocation, require no model key, and return unverified candidates without executing them. Use `somi plugin disable dream` to block planning, or `somi plugin enable dream` to restore it. See [input format](src/somi/plugins/learning/README.md).

## Workspaces

```bash
somi space info
somi space path
somi space list
somi space create research
somi space use research
somi space use --reset
```

Creating a space leaves the current selection unchanged. `use` saves a name in `~/.somi/config.yaml` for future commands. `--reset` restores automatic selection. The lookup order is `--space PATH`, `SOMI_SPACE`, saved selection, an existing editable checkout’s `somi_space/`, then `~/.somi/spaces/default`. Use `somi init ./my-space` for a separate project. Dual-arm runs keep per-robot data under `scenes/dual_handover/` inside the selected root.

Set `SOMI_HOME` to isolate user data and disable checkout fallback. Shell settings override the selected env file. Somi reads one file, using `SOMI_ENV_FILE`, then `~/.somi/.env`, then the editable checkout’s `.env`. Use absolute paths for directory-independent overrides.

## Models and interface language

Set the endpoint and API key in the file shown by `somi space info` or export them in the shell. Aliases select model IDs on the same OpenAI-compatible endpoint. Availability depends on the provider.

```bash
somi model list
somi model info flash
somi demo run dual_handover --llm --model flash --gui
somi tui --scene dual_handover --model pro --lang en --gui
```

Selection order is `--model` (or `-m`), shell `SOMI_LLM_MODEL`, the saved default, `.env`, then the built-in default. The initial aliases are `flash` for `deepseek-flash` and `pro` for `deepseek-v4-pro`.

Use `somi model alias fast provider/model-id` to add an alias, `somi model use fast` to set a default, and `somi model use --reset` to clear it. These settings live in `$SOMI_HOME/models.json` (default `~/.somi/models.json`) without credentials. Running `somi model test flash` sends one short, potentially billable request.

Press F1 for help, F6 to switch languages, and F8 to toggle the sidebar. Type `/`, select with ↑↓, complete with Tab, and confirm with Enter. Use `/model` to inspect the active model, or `/model pro` while idle to change it for this session. Use `/lang en` or `/lang zh-CN` to select a language. Set `SOMI_LANG` for startup. Existing messages and plugin content keep their original text.

## Benchmark CLI

The first three commands work offline with MuJoCo. The manipulation benchmark uses a scripted Cartesian arm and simulation state. Each run varies the red block position by up to 35 mm per axis and checks tray support, full containment and stability over 300 ms. Use `--fixed` to disable variation. This measures script repeatability. The other suites need VX300S assets. Reports default to `~/.somi/benchmarks` or the configured Somi home. Pass a report file or directory to inspect a custom output location. The older `somi demo test` command remains available.

```bash
somi benchmark list
somi benchmark run manipulation --runs 5 --seed 100
somi benchmark report --json
somi benchmark run handover --fixed
somi benchmark run embodiment --fixed
somi benchmark run local_handover
```

### History-based speed control

Run `somi benchmark run history_speed --runs 12 --seed 8100` offline with MuJoCo. Each condition compares normal (0.30), history-based and fixed slow (0.15) motion at identical X offsets of 60–90 mm. Use `--fixed` for 75 mm. Each group starts with three excluded warm-ups and keeps its own feedback across fresh simulations. Conditions cover nominal motion, a −12 mm servo offset, doubled wrist mass and inertia, and 35% X servo gain. PASS indicates complete data with matched history. Check `hits` for endpoint errors within 16 mm in 3D. Compare mean error at return and 300 ms later, and simulation time excluding the hold. No grasp or hardware is involved.

## Single-arm visual generalization

Run the offline visual controller with VX300S assets. Each seed changes the red cube edge (44, 50 or 56 mm), cube and tray positions (±20 mm per horizontal axis), and yaw (±0.35 and ±0.45 rad). The controller uses the top camera and gripper feedback. A separate simulation check measures full containment, support and stability over 300 ms. Reports distinguish model replies, explicit JSON claims and physical outcomes. Each trial starts in a fresh workspace without previous notes or replay. Use unseen seeds for held-out evaluation.

```bash
somi benchmark run generalization --seed 500 --runs 3
somi benchmark report
```

The report counts physical outcomes separately from completed runs. Only explicit boolean claims with a measured outcome enter the error counts. A turn limit can still have a physical result. Unmeasured runs count as unknown.

Add `--model flash --max-turns 40` to enable potentially billable model trials without task hints. Use `--fixed` to restore the original layout.

For paired trials, use `somi benchmark compare experience --suite generalization --model flash --runs 2 --seed 500 --max-turns 40`. This may incur charges for **four model runs**. The source workspace must contain approved universal or VX300S grasping entries in `experience/grasping.md`. Both groups receive the same retrieval instruction, with alternating order. Check `reviewed_with_hits` for actual retrieval and `physical_pairs` for paired outcomes. Missing measurements are excluded from wins. The pre-run `schedule.json` records layouts and order for reproducibility. It does not guarantee blind evaluation.

Model reports distinguish explicit verdicts, uncertainty, invalid replies, empty replies and turn limits in `claim_kinds`. The `review_candidates` section groups possible lessons by seed and group. They are hypotheses for review, stored only in the report. They do not establish causality or update the experience library.

The v2 single-arm comparison requires approved `grasping` entries with `task_kind=pick_place`, `object_shape=cube` and universal or VX300S scope. Untagged notes remain available outside this comparison. Repeated confirmed grips trigger a reminder. Invalid replies and success claims missing post-release checks may use one remaining turn without tools. The 60 mm visual center check is a conservative screen for this fixture. The physical judge scores independently.

## Offline sleep review

Off by default. Enabling it runs local rules once after each completed single-arm generalization batch. No polling, model calls, or writes to experience. Manual review requires the original report and adjacent audit directories. The switch applies to this Somi home. Set SOMI_SLEEP=off to override it for a process. This controls review only. Explicit model runs can still incur charges.

```bash
somi sleep status
somi sleep on
somi sleep run /path/to/report.json
somi sleep off
```

To opt into TUI review, run `somi sleep on --idle-after 300` before starting a task. Only a standalone VX300S simulator with an idle probe is supported. A fresh, stationary, empty and unreserved session must remain idle for the selected interval. The worker examines only that task’s audit segment (16 MiB maximum, 10 s cooperative deadline). New tasks and takeover cancel the review. Use `somi sleep wake` to discard a pending TUI review, and `somi sleep report` to read the latest published one. Only the latest result is retained per Somi home. No model is called for review. Task execution may still use paid models.

## See the right gripper from the left wrist

~~~bash
somi demo run peer_observation --gui
somi benchmark run embodiment
~~~

This offline simulation uses the VX300S assets. Only the left arm processes images. It locates three coloured markers on a rigid fixture attached to the right gripper. Both arms use an explicit local alignment. The benchmark compares position and yaw with right-arm feedback at the same physics step. It never feeds the estimate back into motion or calibration.

Each batch includes three fixed poses and twelve perturbations. Use `--fixed` for the three fixed samples alone. The JSON report records rejected samples, negative controls, simulated bias and paired errors. The optics and mounting are idealized. These measurements do not establish hardware accuracy.

## Sequential handover using local frames

~~~bash
somi demo run local_handover --gui
somi benchmark run local_handover
~~~

Each arm measures a marked plate in its own base frame. The left arm sets the block down and exits the reserved region. The right arm reobserves it before picking it up. The offline test rotates the right station and plate in three configurations. A separate judge checks the support sequence, alignment and final placement. The original dual_handover demo still transfers the block in midair.

## Handover benchmark

```bash
somi benchmark run handover --fixed
somi benchmark run handover --runs 10 --seed 100
somi benchmark run handover --model flash --runs 10 --seed 100
somi benchmark compare experience --model flash --runs 10 --seed 100
```

Model trials record per-turn UTF-8 message and tool sizes in `context_by_turn`, alongside available provider token and cache counts. `retrieved_experience` identifies returned entries and revisions. Add `--compact-history` to summarize older successful observations while retaining the two latest observation turns per robot, tool and camera. This experimental option applies to both comparison groups. It may reduce prefix cache hits or remove useful details. Check physical scores and provider usage together.

The first two commands are offline. **The last two send potentially billable model requests.** Each layout has a fresh simulation and vault. The seed controls the starting layout only. Each object varies by up to 15 mm per horizontal axis and 15° in yaw. Use `--fixed` for the original scene and `--seed N --runs 1` to repeat layout N. Use `MUJOCO_GL=egl` on supported headless Linux systems.

`--model` enables model control. `--llm` selects the configured default. The default limit is 40 turns per trial. `--compare` runs twice per layout in alternating order, once without experience and once with access to human-approved reviewed or verified notes from `<space>/scenes/dual_handover/{arm_left,arm_right}/experience`. These notes may be sent to the provider when retrieved. No approved notes means no comparison. The counter tracks retrieval calls, not actual adoption.

MuJoCo checks ordered left, simultaneous and right bilateral contact above 130 mm. After 300 ms of settling, the released block must rest flat and still on the tray, fully within its edges, with center error below 25 mm and yaw error below 5° modulo 90°. Final model responses and physics results are recorded independently. Any failed trial gives a nonzero exit. Reports and per-arm audit files live under `$SOMI_HOME/benchmarks/dual_handover/` or `--output DIR`. Missing token usage is recorded as null. Keep reports private.

Protocol `dual_handover/v3` samples speed throughout the final 100 ms. `goal_rate`, `process_rate` and `unknown_rate` include every run. The process also requires normal termination. `physical_rate` and `success_rate` use judged runs only. `false_success_rate` uses explicit positive JSON claims with a known verdict. A final sensor check may rule out success but cannot prove stable support from one image.

The default dual-arm model demo can switch to a text-only response after release, retreat, fresh empty-gripper readings and a compatible top view. At the turn limit, release and retreat alone permit a final report with uncertainty. No extra turn is added. Custom tasks keep their normal tool loop. In paired trials both groups receive the same lookup request. Check `retrieved_before_close` for reviewed right-arm grasping revisions and `handover_confirmation` for observed hold confirmation before release. Only comparable pairs enter the difference counts. A behavioral change alone cannot establish that a lesson caused it.

## Dual-arm TUI

```bash
somi tui --scene dual_handover --gui
```

Fetch the VX300S assets above. The scene uses both arms in one MuJoCo window. Configure a model provider for natural-language tasks. Use `/robots` and `/focus arm_right` to inspect and select a robot. F2 takes over the focused arm and pauses its shared task. Use `/takeover all` for both arms. F3 releases manual control. After cancellation, use `/resume` and give a new instruction. Interrupted actions are never replayed automatically.

## External plugins (no core changes)

Only run trusted plugins. Check and install inspect files without executing entrypoints. Activation runs Python in your process with your permissions. Dotted Python module references are resolved at activation. List extra capability IDs under `robots[].capabilities` in `plugin.yaml`. Each factory receives `backend=` and must return exactly the handlers declared by its interface.

```bash
somi plugin create my_robot --dir /tmp/plugins
somi plugin check /tmp/plugins/my_robot
somi plugin install /tmp/plugins/my_robot
somi robot info my_robot
somi demo run my_robot_demo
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
src/somi/
  core/               runtime, sessions, access, bus, audit and plugin management
  safety/             arbitration, charter and safety checks
  contracts/          body, tool, control, memory and evaluation contracts
  sdk/                public extension API
  common/             geometry and spatial transforms
  plugins/            built-in plugin packages and their manifests
  cli/ i18n/          command line and localization
  templates/workspace/  template of a user's local vault
assets/menagerie/     downloaded models for source checkouts (ignored)
docs/en, docs/zh-CN   documentation (English is canonical)
docs/rfcs/            spec change proposals
tests/                unit & integration tests
```

## Roadmap

| Phase | Scope | Status |
| :-- | :-- | :-- |
| 0 | Skeleton, specs v0.1, MuJoCo pick-and-place scene | ✅ |
| 1 | MVP loop: interface → LLM → Guard → takeover → experience | 🚧 |
| 2 | Second embodiment, comms bus, plugins, permissions & privacy | ⏳ |
| 3 | Real hardware, developer tooling, community | ⏳ |

## Contributing

Read [CONTRIBUTING.md](.github/CONTRIBUTING.md) and our [Code of Conduct](.github/CODE_OF_CONDUCT.md). Report vulnerabilities privately per [SECURITY.md](.github/SECURITY.md).

## License

[Apache License 2.0](LICENSE) © 2026 Somi Robotics Contributors
