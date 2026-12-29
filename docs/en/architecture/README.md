# Architecture

**English** | [简体中文](../../zh-CN/architecture/README.md)

Somi separates high-level task reasoning, verifiable closed-loop capabilities, deterministic safety authority, real-time control, and body-specific physics behind a cross-cutting **Embodiment Model** service.

> For proposed contract details and migration paths, see [RFC-0001](../../rfcs/0001-embodiment-model-and-capability-contracts.md) (Embodiment Model & Capability Contracts, draft) and [RFC-0002](../../rfcs/0002-local-first-spatial-frames-and-epistemic-confidence.md) (Local-First Spatial Frames & Epistemic Confidence, draft).

## Control Stack & Cross-Cutting Models

```text
                    Brain (L4)
        Task understanding, composition & recovery
                        │
                        ▼
        Capability / Driver Interfaces (L3)
     Self-describing tools & capability contracts
                        │
                        ▼
           Guard & Arbiter & Audit (L2)
    Deterministic safety bounds · Human > Guard > Cache > Brain
    Separate lifecycles: task_id · run_id · action_id
                        │
                        ▼
             Controller (L1 - target seam)
          Real-time closed-loop execution
                        │
                        ▼
                 Body / HAL (L1)
       MuJoCo / ROS 2 / physical robot  (+ optional SomiBus)

  ┌──────────────────┐  ┌──────────────────┐  ┌──────────────────┐
  │ Embodiment Model │  │  Spatial Model   │  │   World Model    │
  │  (Can I do it?)  │  │ (Where/reliable?)│  │ (Who owns/holds?)│
  │ State · Kin/Dyn  │  │ Local frames     │  │ held_by          │
  │ Reach · Feasible │  │ Error bounds (ε) │  │ reserved_by      │
  │ Predict & Uncert │  │ Epistemic tier   │  │ (no 2nd truth)   │
  └──────────────────┘  └──────────────────┘  └──────────────────┘
       Queried by Brain · Capability · Guard · Controller · Experience
```

## Layers

| Layer | Responsibility | Package |
| :-- | :-- | :-- |
| L5 Interaction | CLI, full-screen Textual TUI, human takeover, granular review | `somi.cli`, `somi.cli.review` |
| L4 Cognition | LLM brain, Experience Engine (`somi.topic/v1`), trajectory cache | `somi.plugins.brains`, `somi.plugins.memory`, `somi.plugins.memory.reflect` |
| L3 Interface & Contracts | Capability registry, `interface.yaml`, runtime-bound contracts, OpenAI / MCP schema export | `somi.contracts`, `somi.core.registry` |
| L2 Safety & Arbitration | Deterministic Guard, control arbiter, JSONL audit black-box | `somi.safety.guard`, `somi.safety.arbiter`, `somi.core.audit` |
| L1 Execution & Control | Drivers, `body.yaml`, proprioception, vision, Controller boundary, MuJoCo HAL, optional `SomiBus` | `somi.plugins`, `somi.contracts.driver`, `somi.core.bus` |
| Foundation | Errors, versioned schema base, SI units, config, logging, i18n | `somi.core`, `somi.i18n` |

Each `SomiRuntime` works standalone as a single robot. When connected to an optional `SomiBus` (`InMemoryBus` today; cross-process transports later) via `SomiNode`, peers discover each other by `world_id`, aggregate namespaced tools (`<robot_id>__<tool_name>`), and propagate charter-configured task pauses while keeping local `Guard`, `Arbiter`, and `Audit` enforcement independent.

## Five Levels of Body Self-Knowledge

| Level | Question | Somi Mechanism |
| :-- | :-- | :-- |
| Body description | Who am I and what hardware do I have? | Static `body.yaml` (`somi.body/v1`) |
| Capability description | What actions and algorithms can I invoke? | `CapabilityRegistry` & `interface.yaml` |
| Proprioception | What state is my body in right now? | `get_body_state`, joint/EE/gripper contact sensors |
| Behavior prediction | If I act this way, what will likely happen? | `Embodiment Model` prediction & uncertainty (target) |
| Capability boundary | Given current state and limits, can I reliably execute it? | `Embodiment Model` feasibility checks (target) |

### Reachability vs. Feasibility vs. Prediction

| Concept | Question Answered | Example |
| :-- | :-- | :-- |
| **Reachability** | Can the target configuration/pose be solved geometrically? | Endpoint IK convergence (`check_reachability`) |
| **Feasibility** | Starting from the current state, can the motion actually run safely? | Swept-link path avoids forbidden zones; wheel speed, stopping distance, payload, and charter limits hold |
| **Prediction** | What state change and uncertainty follow execution? | Expected pose/contact shift, slip risk, or position error |

> **Deterministic safety rule for learned models:** Analytical, data-driven, and hybrid embodiment models can sit behind the same query contract. Learned or statistical predictions may inform planning and control compensation **only** — they are **never** standalone safety clearance. Final safety authority stays strictly deterministic in `Guard`, `Controller` limits, and hardware emergency stops.

## Three-Tier Capability Hierarchy & Capability Contracts

Somi keeps the V3.1 principle of **not introducing a separate task-level `Skill` plugin kind**:

| Tier | Examples | Provider |
| :-- | :-- | :-- |
| Action primitives | `move_to_pose`, `set_gripper`, `get_body_state` | **Driver** |
| Verifiable closed-loop capabilities | `compliant_grasp`, `follow_surface`, `regulate_flow`, RL/VLA policies | **Capability** |
| Task composition & recovery | Pour a cup of water, clear the table, multi-step replanning | **Brain** |

Closed-loop capabilities run high-rate feedback loops internally while honoring `Arbiter` cancellation tokens and `Guard` boundaries.

As `somi.interface` evolves toward **Capability Contracts** (see [RFC-0001](../../rfcs/0001-embodiment-model-and-capability-contracts.md)), interfaces incrementally describe:

- `preconditions`, `effects`, and `requires` (sensors/body features)
- `queries.feasibility` (runtime feasibility check hook)
- `execution` (`mode`: discrete / closed-loop, `cancellable`)
- `completion` criteria, `failure_modes`, `recovery` actions, and `uncertainty`

**Non-decorative invariant:** Every contract field added to the schema must bind to a real runtime check, preflight hook, cancellation token, or structured execution outcome — never decorative YAML alone.

## Six Core Runtime Pillars & Governance Spine

- **Six core pillars:** `Self-description`, `Proprioception`, `Feasibility`, `Prediction`, `Verification`, and `Experience`.
- **Governance spine (across every pillar and `SomiBus` node):** `Guard`, `Arbiter`, and `Audit`.

## Five-Way Local Vault (`somi_space/`)

- **Audit (`audit/`)** — raw append-only JSONL execution traces ("what happened at step level")
- **Cache (`cache/trajectories/`)** — reviewed, digest-bound same-body/instance replay trajectories
- **Experience (`experience/`)** — distilled reusable knowledge organized by topic (`somi.topic/v1`)
- **Memory (`memory/`)** — user preferences and world context (`somi.memory/v1`)
- **Body & Charter (`body.yaml`, `charter.yaml`)** — physical body schema and safety boundaries

## Layered Cross-Embodiment Transfer

"Swap the body, keep the soul" means **Knowledge Transfer + Behavioral Re-adaptation**, not blind replay of old motor trajectories:

| Asset / Knowledge | Transferability | Handling on Body Swap |
| :-- | :-- | :-- |
| User preferences & task goals | High | Retained directly |
| General manipulation & perception principles (`experience/*.md`) | High | Retrieved as context; verified against the new body |
| Capability selection strategies | Conditional | Re-evaluated against new interface contracts |
| Trajectory caches (`cache/trajectories/`) | Low (instance-bound) | Not replayed across different bodies or worlds |
| Dynamics & control parameters | Body-specific | Re-adapted inside the new `Embodiment Model` & `Controller` |

When swapping bodies: keep preferences and semantic experience → inspect the new `BodyProfile` & `InterfaceSpec` → query the new `Embodiment Model` → replan and verify at small scale → record body-specific lessons under `experience/embodiments/<id>.md`.

To prevent rigid serial-link assumptions from leaking into core interfaces, Somi evaluates designs against heterogeneous embodiments:

| Aspect | Cartesian Arm | 6-DOF Rigid Arm | Differential-drive base |
| :-- | :-- | :-- | :-- |
| State | XYZ | Joint angles & velocities | Base pose and wheel speeds |
| Actuation | Linear motion | Joint position or torque | Left and right wheel speeds |
| Model | Linear mapping | Forward / inverse kinematics | Differential-drive kinematics |
| Key Constraints | Axis travel limits | Joint limits & link collisions | Wheel speed, traction, braking distance |

## Local-First Spatial Frames & Epistemic Confidence

Somi unifies the **spatial expression protocol** without forcing every robot into a single global `world` frame (see [RFC-0002](../../rfcs/0002-local-first-spatial-frames-and-epistemic-confidence.md)):

- **Local-first frames:** `base_link` is the default action frame; `tool_link`, `camera_optical`, `object/<id>`, and shared local anchors (`handover_frame`) are supported as needed; `world` is optional. Sharing a `world_id` or default `mount_pose` never implies spatial alignment.
- **Dynamic frame snapshot binding:** static cameras use calibration versions, whereas dynamic links (`tool_link`, wrist cameras, rotating sensor mounts) bind to a contemporaneous `Embodiment Model` body-state snapshot, propagating kinematic and timing error.
- **Uncertainty-inflated `Guard` envelopes:** before `Guard` checks limits or forbidden zones, `Spatial Model` resolves targets back to `Guard`'s `base_link` frame and expands margins by the localization uncertainty bound; unknown error fails closed (never treated as zero).
- **Epistemic confidence tiers → action permissions:** robots distinguish `observed_now` (full contact/precision allowed), `remembered_recent` (non-contact approach/re-observe), `inferred` (view-planning/coarse approach only), and `unknown` (reject motion; re-perceive or ask the user).

## Invariants

1. **Single exit**: Brain/cache → registry → Guard → arbiter → controller/handler/backend. No other path.
2. **Human first & task-scoped control**: arbiter priority `Human > Guard > Cache > Brain`; control authority and chained peer pauses track `task_id` independently of LLM inference pauses, with distinct `run_id` and `action_id` lifecycles.
3. **Deterministic safety authority**: learned embodiment models may inform prediction and compensation, never standalone safety clearance.
4. **Local-first, uncertainty-aware space**: no assumed global `world` origin; unknown localization error never passes as zero into `Guard`.
5. **Self-describing & non-decorative contracts**: plugins register via `interface.yaml` and `body.yaml`, and contract fields must bind to real runtime hooks or structured outcomes.
6. **Files are truth**: all user state lives in the local vault as versioned, human-readable text.
7. **Dependency direction**: higher layers depend on lower ones; `somi.core` depends on nothing internal.

## Runtime assembly and ownership

Single-robot `SomiRuntime.build` and coordinating `SomiSession.shared` share the [Brain contract](../../../src/somi/contracts/brain.py) and [factory](../../../src/somi/plugins/brains/factory.py). Supply `brain_factory(context)` to return a brain implementing `run`, `select_model` and `close`. A custom single-robot factory supplies its own configuration. Dispatch through `context.arbiter.dispatch` with the control token to retain arbitration and audit. The runtime closes its brain, the shared session closes the coordinator, and callers retain ownership of injected SDK clients.

| Single-robot brain_mode | Default provider behavior |
|---|---|
| disabled | Skip model configuration and factory calls. Scripts and state queries use this mode |
| auto | Keep local control if configuration or openai is missing. Client construction errors propagate |
| required | Require configuration and a client. Roll back on failure |

Explicit mode wins. Otherwise legacy `require_brain=True` maps to required and False to auto. Shared sessions without a configuration or factory use local control. On startup failure the runtime releases its own backend and the caller retains an injected `backend_override`. Ownership transfers on successful assembly.

### Trusted capability plugins

An optional `requires_modules` manifest list names top-level Python modules for status reporting. It does not install packages. Factories may still return a handler dictionary. For lifecycle hooks return `somi.sdk.ManagedCapability(handlers, close, start)`. The factory handles failures before return. The runtime registers cleanup before validating handlers and running the optional start hook. The close hook must handle incomplete startup.

Use `rt.revoke_capability(cap_id)` for a local external capability. Active handlers should poll `backend.check_cancelled()`. The runtime waits for execution to drain, withdraws the registry and node declarations and runs cleanup. Requests from clients holding stale tool lists are rejected. Shutdown releases capabilities in reverse order before the backend. Uninstalling affects future loads and cannot terminate instances running elsewhere. Only load trusted Python code. In-process cancellation requires plugin cooperation.

## Simulation drivers and scenes

The `src/somi/plugins/drivers/` and `src/somi/plugins/scenes/` packages contain discoverable manifests and factory entrypoints. The Python package ships the optional [MuJoCo implementations](../../../src/somi/plugins/simulators/mujoco/). Cartesian, Arm6DOF and VX300S share tabletop tool dispatch. VX300S handles its own yaw arguments. The [dual-arm scene](../../../src/somi/plugins/scenes/dual_handover/world.py) assembles station poses, scene XML, bus and runtimes.

Minimal installations can use `somi.common.station.StationPose` for static translation and yaw and `somi.safety.guard.shared_zone.SharedZoneCoordinator` for reservations. Supply endpoints and bounds in the same frame. The coordinator checks closed segments against axis-aligned boxes, including boundary contact. The legacy `samples` argument is accepted and ignored. This check covers only the supplied segments. Link volumes and dynamic collisions require separate checks.

## Custom capability permissions

Import schemas from `somi.contracts` and extension entry points from `somi.sdk`. This example assumes sensor_bot 0.1.0 defines the sample tool and a robot references sample_sensor. Extend the manifest and put both policy files in the workspace root. Inspect requests with `somi plugin info sensor_bot`.

```yaml
# plugin.yaml
capabilities:
  - id: sample_sensor
    interface: sensor.yaml
    entrypoint: sensor.py:build
    permissions: [robot.observe]
```

```yaml
# charter.yaml
plugin_policy:
  allow_legacy_capabilities: false
  allowed: [robot.observe]
```

```yaml
# plugin_grants.yaml
sample_sensor:
  plugin: sensor_bot
  version: "0.1.0"
  permissions: [robot.observe]
```

```python
from somi.sdk import CapabilityContext


def build(*, context: CapabilityContext):
    return {"sample": lambda args: context.observe()}
```

At startup every requested permission must match both the charter ceiling (empty by default) and a user grant bound to the capability ID, plugin ID and version. Even an empty list requires a grant. Rebuild after editing policy files. Call `rt.revoke_capability("sample_sensor")` to revoke in a live runtime. Services are available only on the handler thread during a call.

- `robot.observe` gives `observe()` a copy of local state.
- `audit.read` lets `read_audit()` return timestamps, event types, tools and outcomes for this robot and world in the current log.
- `experience.propose` allows writable tools to call `propose(topic, title, lesson)` for human review.

Install trusted code only. Omitting permissions enables legacy backend access by default. The example disables that path. Policy covers custom capability host services only. Drivers, scenes and all in-process Python still run with user privileges. Version matching cannot authenticate code.

## Replacing the RGB-D detector

Pass `vision_detector=my_detector` to `SomiRuntime.build` with vision enabled on an RGB-D body. A `somi.contracts.RGBDDetector` consumes one camera frame and returns a dictionary with `camera` and `objects`. The `vision_tabletop` manifest loads the default adapter. The driver enforces camera access.

Calling `rt.revoke_capability("vision_tabletop")` withdraws detection and keeps scene truth hidden. Vision is registered by the runtime. Use `rt.arbiter.dispatch` for the configured detector, control checks and auditing.

## Replacing experience storage and retrieval

`SomiRuntime.build` accepts three independent, caller-owned adapters. Import their types from `somi.contracts`. Local Markdown remains the default.

| Argument | Contract | Responsibility |
| --- | --- | --- |
| `topic_store` | `TopicStore` | List topics, load independent `TopicDocument` snapshots and save atomically. Preserve the previous version on failure. |
| `experience_scorer` | `ExperienceScorer` | Score a query and immutable `SearchEntry`. Return finite scores. Only positive results appear, highest first. |
| `brain_memory` | `BrainMemory` | Build model context and support explicit legacy draft saves. |

Ordinary searches filter for human approval before scoring. Review queries that include unapproved entries always use built-in search. Editing lesson content resets approval. The proposal interface exposes no approval operations.

Use trusted adapters only. Storage can access every topic and approval field. Isolate it by robot and workspace. In-session review uses the injected topic store. The standalone CLI defaults to disk. Trajectory caches and replay approvals remain file-based. Adapters run in process.

## Evaluators and handover benchmarks

`somi.contracts.evaluate(checks, evaluator)` supplies a read-only mapping of Boolean checks. The handover benchmark defaults to `require_all` for mid-air transfer, release, tray contact, containment, centering, alignment, flatness and stability. Supply an alternative via Python with `benchmark.trial(..., evaluator=...)`. Evaluation stays outside the robot toolset.

Reports separate `model_completed`, `checks`, `evaluation` and final `status`. Missing evaluators, invalid evidence and evaluator errors yield `unverified` with null `physical_pass`. These trials count separately and are excluded from success rates and paired comparisons. Rates are null without verified trials. Execution errors and turn limits prevent task success.

## SDK compatibility and execution boundaries

| Declaration | Behavior |
| --- | --- |
| `schema: somi.plugin/v1` without `sdk_api` | Legacy v1 compatibility |
| `sdk_api: somi.sdk/v1` | Public entry points in `somi.sdk` and `somi.contracts` |
| Unsupported API version | Manifest validation fails |
| Missing `requires_modules` dependency | Discoverable, rejected before entry point loading |

Set `plugin_policy.allow_external_drivers: false` in the workspace charter to prevent runtime selection of external drivers. Legacy drivers are enabled by default. Scenes, demos and injected brains, memory providers and evaluators run as trusted Python. Capability grants govern custom tools' host services only. Plugin version grants and SDK API versions are checked separately.

On Linux a stateless capability declaring `permissions: []` can use the following workspace grant in `plugin_grants.yaml`.

```yaml
sample:
  plugin: external_arm
  version: "0.1.0"
  permissions: []
  execution: process
```

Set `plugin_policy.require_process: true` to reject all in-process custom capabilities. Each call creates a fresh factory returning a handler dictionary in a subprocess with a temporary working directory, reduced environment and limits on I/O, file size, descriptors, memory, CPU and elapsed time. Timeout or revocation stops the process group. Unsupported platforms and host permission requests are rejected. Workers run as the same OS user with filesystem and network access. Use trusted code only.

To reproduce independently, install the minimal wheel in a fresh Linux environment, copy `scripts/check_extension.py` outside the repository and run `python -I check_extension.py` there. Record wheel version, Python version, OS and output. Expect `External SDK acceptance OK`.

## Python import migration

The old forwarding modules have been removed. Use the public imports below. Select a driver by passing its body name to SomiRuntime.build. Tests requiring direct simulator access can import the implementation from its specific module under somi.plugins.drivers or somi.plugins.simulators.mujoco. CLI commands, workspace layout and note formats are unchanged.

```python
from somi.contracts import BodyProfile, BrainConfig, InterfaceSpec, Priority
from somi.sdk import ManagedCapability, RobotBackend, SomiRuntime, SomiSession
```

## Runtime integration and validation

Use `somi.sdk` and `somi.contracts` for external integrations. Run `somi plugin create calc --dir plugins-local` for a driver skeleton. To expose a stateless command, add a custom capability called `calc` with `permissions: []`, a read-only tool named `twice` and a top-level manifest entry like this one.

```yaml
commands:
  - {id: double, capability: calc, tool: twice, zh: 数值翻倍, en: Double value}
```

Inspect metadata with `somi ext list` and `somi ext calc double --help`. Grant the matching plugin version by capability ID in the workspace's `plugin_grants.yaml`.

```yaml
calc: {plugin: calc, version: "1", permissions: [], execution: isolated}
```

Try `somi ext calc double --args '{"n":3}'` or `/ext calc double {"n":3}` in the TUI. See the [complete fixture](../../../tests/integration/test_ext.py). Linux isolated mode requires bubblewrap, user namespaces and system Python. It uses a separate network namespace and mounts read-only system files, the worker and a single plugin file. It fails closed when unavailable. Process mode limits resources but retains host filesystem and network access. Drivers and native extensions still require trust.

`runtime.skills.derive` requires a reviewed, applicable experience revision with at least three distinct successful runs. Imported proposals require a separate reviewer, holdout run and explicit activation. The controller rechecks the source on reuse. A counterexample invalidates the source. Select a valid revision explicitly to roll back. Execution grants expire with the session. See [control tests](../../../tests/integration/test_runtime_control.py).

Hardware profiles allow read-only commissioning via a host-injected `TelemetryBackend` and trusted nonblocking `HardwareReader`. Samples use host monotonic time and require disabled drives, healthy interlocks, matching boot session, joint count, sequence and freshness. Faults latch until inspection and session reconstruction. Stop only disables local reads. Hardware motion, physical emergency stops and device watchdogs remain untested on equipment. See [fault tests](../../../tests/integration/test_telemetry.py).

## Local services, notifications and body history

Vault initialization lives in `somi.core.workspace.paths`, human review commands in `somi.cli.review`, idle work and leases in `somi.core.scheduler`, and clock domains and event delivery in `somi.core.events`. Internal imports have moved without forwarding modules.

PluginCatalog discovers each service manifest alongside its implementation under `src/somi/plugins/`. Only built-in services run in the host. External stateless services require isolated execution and a separate grant. Only switchable services support enable and disable. Sleep starts off. Enabling it runs offline review only. TUI idle review requires a separate `somi sleep on --idle-after 300`.

```bash
somi plugin info sleep
somi plugin enable sleep
somi plugin disable sleep
somi robot history
somi robot history --space /path/to/benchmark-output
```

Subscribe before the activity of interest and poll from the consumer's own loop.

```python
stream = rt.events.subscribe("action.rejected", "human.takeover", "sleep.interrupted")
for event in stream.poll():
    print(event.sequence, event.name, event.run_id)
print(stream.dropped)
```

Each runtime retains 512 notifications in memory by default. Pass `replay=True` for retained events. The dropped count covers evictions before filtering. Events omit tool parameters and replies. Never use them for control authorization, durable audit or physical scoring. A normal task context exit emits `task.ended` regardless of physical success.

Body history scans existing audit logs under the selected directory. It separates worlds, robots and embodiments and deduplicates action receipts within runs. Daily and 10 cm grid summaries use target and reached positions in base_link. Missing measurements remain unknown. Grip confirmation and fingertip contact are separate counts. Peer residuals are grouped by observer, sensor, subject and calibrations. Ordinary motion records may lack payload and calibration context. These summaries are descriptive only. Calibration and validation still use PerformanceKey and never automatically change control settings.

## Isolated services, event forwarding and historical speed control

Use `with catalog.open_service(plugin_id, space) as session` for lifecycle management. Built-ins may implement start and close. Startup failure triggers cleanup. Each external invocation runs a single file with system Python inside Linux bubblewrap, with JSON input and no host permissions. The service receives no workspace, robot, network or model credentials. Missing isolation or grants fail closed.

Save these as plugin.yaml and worker.py, and add the grant to the workspace plugin_grants.yaml.

```yaml
schema: somi.plugin/v1
id: count_local
kind: service
version: "1"
name: Counter
service:
  entrypoint: worker.py:build
  commands: [count]
  permissions: []
```

```python
def build(*, context):
    return {"count": lambda args: {"n": len(args["values"])}}
```

```yaml
count_local: {plugin: count_local, version: "1", execution: isolated, permissions: []}
```

```bash
somi plugin install ./count_local
somi plugin run count_local count --args '{"values":[1,2]}'
```

Connected nodes forward notifications on an independent thread to `worlds/<world_id>/robots/<robot_id>/events`. Payloads contain event, generation, dropped and errors. Use node generation and event sequence to identify reconnects and gaps. Delivery is best effort. Authorization and coordinated stops use separate paths. Tests use the in-memory bus.

Reviewed MotionSkill recipes may opt into `history_speed=True` for built-in unloaded simulation only. Within each PerformanceKey and 10 cm target cell, take the worst residual from each of the latest five distinct runs. With at least three runs and a median at or above 75% of tolerance, halve the speed with a floor of 0.05. Preflight and execution use the same speed. Preflight checkpoints retain the evidence. This experimental heuristic has no demonstrated benefit yet. Direct tool calls remain unchanged.

## Optional providers and operator displays

`SomiRuntime.build(brain_mode="disabled", experience=False, memory_enabled=False)`
keeps driver arbitration and audit. Reflection defaults to the conjunction of
experience and memory. Set `reflection=False` to disable replay while keeping both.
`minimal=True` selects driver-only mode. Inject a trusted `controller_factory(runtime)`
to replace the lazy default. Built-in provider names resolve from host distribution metadata.

Use [the SDK device fixture](../../../scripts/check_device.py) as a minimal example.
Return a tuple of `somi.sdk.Signal` from `display_signals()` and a nonblocking snapshot
from `display_state()`. Each group names a top-level state field. Use key for nested
values, scale for display units and axes for vectors. Never advance the device to read it.
An optional `ViewSource` supplies frames and its own clock. Without one Studio samples
host elapsed time and disables replay. Robot signal grants filter tool feedback.
Operator views are privileged and must never be fed back into the model.
