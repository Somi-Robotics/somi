# RFC 0001: Embodiment Model, Controller Boundary, and Runtime-Bound Capability Contracts

- Status: draft
- Author(s): Somi Core Contributors
- Created: 2026-12-25

## Motivation

Two concrete gaps surfaced during Phase 1 validation and architectural review:

1. **Reachability vs. Feasibility gap.** On the 6-DOF rigid arm (`sim_arm6dof_v1`), `check_reachability(x, y, z)` currently verifies endpoint inverse-kinematics convergence and endpoint charter bounds. During actual execution, however, `move_to_pose` interpolates joint motion and rejects trajectories whose intermediate links sweep through a forbidden zone. A target can therefore report `reachable: true` and still be rejected at execution time.
2. **Heterogeneous body constraints exceed parameter boxes.** Static `interface.yaml` parameter ranges describe simple Cartesian bounds, but they cannot capture state-dependent, path-dependent, or dynamic feasibility—especially for non-rigid embodiments such as a Tendon-Driven Continuum Robot (TDCR), where tendon tension, curvature, material strain, friction, and hysteresis determine whether a pose is actually executable.

At the same time, Somi needs a clear place for millisecond-level closed-loop execution (`Controller` and closed-loop `Capability` primitives) without re-introducing a redundant, task-level `Skill` plugin type that conflicts with the V3.1 "capabilities grow on the spot" principle.

## Detailed design

### 1. Cross-cutting `EmbodimentModel` query service

Rather than placing the embodiment model strictly between `Skill` and `Controller` in a single linear chain, Somi defines `EmbodimentModel` as a **cross-cutting query service** consumable by `Brain`, `Capability`, `Guard`, `Controller`, and `ExperienceEngine`:

| Query | Purpose | Primary consumers |
| :-- | :-- | :-- |
| `estimate_state()` | Current body state (beyond raw XYZ: joints, configuration, contact, deformation) | `Brain`, `Capability`, `Controller` |
| `check_reachability(target)` | Geometric / IK endpoint solvability without considering full motion path | `Brain` |
| `check_feasibility(action, state, charter)` | Full-path swept volume, actuation/tension/curvature limits, payload, and charter compatibility | `Brain`, `Capability`, `Guard` |
| `predict_outcome(action, state)` | Expected post-action state change and uncertainty bounds (e.g., slip risk, residual error) | `Brain`, `Capability`, `ExperienceEngine` |

Implementations may be **analytical** (kinematics/dynamics), **data-driven**, or **hybrid** (physics model + learned residual). All share the same query contract, returning structured reasons and constraint margins instead of bare booleans.

Example TDCR feasibility response (illustrative values only):

```json
{
  "feasible": false,
  "reason": "tendon_tension_limit",
  "constraints": {
    "tendon_2_required_n": 18.6,
    "tendon_2_limit_n": 15.0
  },
  "alternatives": [
    "reduce_payload",
    "select_nearer_target"
  ]
}
```

### 2. Explicit `Controller` boundary and three-tier capability hierarchy

The vertical execution stack becomes:

```text
Brain → Capability / Driver → Guard & Arbiter → Controller → Body / HAL
```

- **Driver**: atomic hardware/simulator action and proprioception primitives (`move_to_pose`, `set_gripper`, `get_body_state`).
- **Capability**: composable, verifiable closed-loop primitives (`compliant_grasp`, `follow_surface`, `regulate_flow`, RL/VLA policies) that run internal feedback loops while honoring `Arbiter` cancellation tokens and `Guard` boundaries.
- **Brain**: open-ended task understanding, composition, observation, and recovery.
- **Controller**: replaceable real-time closed-loop execution layer responsible for trajectory tracking, compliance/force regulation, and hardware-near limits.

Somi does **not** add a separate task-level `Skill` plugin type.

### 3. Incremental, runtime-bound Capability Contracts

`somi.interface` evolves additively from signature-only tool specs toward **Capability Contracts** (example concept):

```yaml
name: compliant_grasp
capability: manipulation.grasp
preconditions:
  - target_localized
  - gripper_available
  - target_reachable
effects:
  - object_held
requires:
  sensors:
    - gripper_position
    - contact_feedback
queries:
  feasibility: check_grasp_feasibility
execution:
  mode: closed_loop
  cancellable: true
completion:
  condition: stable_grasp
failure_modes:
  - object_slip
  - contact_lost
  - force_limit_exceeded
recovery:
  - stop_motion
  - request_replanning
uncertainty:
  reported_fields:
    - slip_probability
```

**Non-decorative invariant:** Every contract field accepted by the runtime schema must bind to a real runtime check, preflight query hook, cancellation token, or structured failure/outcome payload. Unbound descriptive prose belongs in `summary` / documentation, not in executable contract fields.

## Compatibility & migration

- All new `Capability Contract` fields are **optional and additive** initially; existing `somi.interface/v1` manifests remain valid without modification.
- If a future revision requires strict enforcement of contract hooks, it will be introduced as `somi.interface/v2` with a converter and dual-read period.
- Existing rigid and Cartesian backends (`MuJoCoTabletopBackend`, `MuJoCoArm6DOFBackend`) can adopt a kinematic-only default `EmbodimentModel` that upgrades `check_feasibility` to include swept-link forbidden-zone checks before tackling dynamic or continuum models.
- Phase 1 runtime behavior and Task Verifier (`P04`) remain unchanged by this draft RFC; implementation is scheduled under Phase 2 (`N07`, `N08`) and long-term heterogeneous validation (`L06`).

## Safety & privacy impact

- **Learned models never grant safety clearance.** Data-driven or residual dynamics models inside `EmbodimentModel` may assist planning, prediction, and control compensation only. Final safety clearance remains strictly deterministic inside `Guard`, `Controller` limits, and hardware emergency stops.
- **No weakening of human preemption.** Closed-loop `Capability` execution and `Controller` loops must poll cancellation state and halt immediately upon `Arbiter.takeover()`.
- **Privacy.** `EmbodimentModel` queries operate locally on robot state and environment descriptors; no external transmission is introduced.

## Alternatives considered

1. **Linear pipeline (`Brain → Skill → Embodiment Model → Controller → Body`).** Rejected because `Brain`, `Capability`, `Guard`, `Controller`, and `ExperienceEngine` each query the embodiment model for different purposes (planning, parameter selection, constraint checking, compensation, and experience applicability).
2. **Adding a separate `Skill` plugin type.** Rejected to avoid overlapping concepts with `Capability` and to preserve the V3.1 principle that task-level routines are composed by `Brain` rather than hard-coded as plugins.
3. **Purely descriptive YAML metadata for contracts.** Rejected because unverified YAML promises drift from runtime reality and mislead the LLM during planning.
