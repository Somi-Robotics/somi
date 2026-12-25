# RFC 0002: Local-First Spatial Reference Frames, Uncertainty-Aware Safety Envelopes, and Spatial Epistemic Confidence

- Status: draft
- Author(s): Somi Core Contributors
- Created: 2026-12-25

## Motivation

Earlier multi-robot discussions assumed every tool would eventually converge on a shared `world` coordinate frame. In physical environments outside calibrated factory cells—mobile robots, home assistants, tendon-driven continuum robots (TDCR), or ad-hoc multi-robot encounters—a global origin, shared map, or pre-calibrated extrinsic chain is rarely available.

Instead, robots and humans naturally reason from **first-person relative frames** (`base_link`, `tool_link`, `camera_optical`, `object/<id>`, or a shared local `handover_frame`), and must explicitly know **how reliable** each spatial estimate is before acting on it.

Three concrete safety and correctness gaps motivate this RFC:

1. **Dynamic frames drift from static extrinsics.** A fixed overhead camera uses static extrinsics (`calibration_version`), whereas `tool_link` and wrist-mounted cameras depend on the instantaneous joint angles or continuum deformation state.
2. **Point-only safety checks ignore localization uncertainty.** Passing a target with $\pm 2\text{ cm}$ uncertainty directly to a `Guard` checking exact box boundaries risks entering a forbidden zone; unknown uncertainty must never be treated as zero.
3. **Binary "detected / not detected" loses epistemic nuance.** Robots must distinguish directly observed targets from recently remembered, inferred, or unknown poses—and bind action permissions accordingly.

## Detailed design

### 1. Orthogonal triad: `Embodiment Model`, `Spatial Model`, and minimal `WorldModel`

```text
                    Brain
                      │
      ┌───────────────┼───────────────┐
      ▼               ▼               ▼
 Embodiment        Spatial          World
   Model            Model           Model
      │               │               │
 Can my body    Where is it      Who holds or
   do it?     relative to whom?  reserves it?
              & how reliable?
```

- **`Embodiment Model`** ([RFC-0001](0001-embodiment-model-and-capability-contracts.md)): body state estimation, kinematics/dynamics, reachability, feasibility, and prediction.
- **`Spatial Model`**: read-only frame resolution, typed `Point` vs. `Displacement` transforms, calibration/timestamp validity, localization uncertainty propagation, and epistemic confidence tracking.
- **Minimal `WorldModel`**: coordination ownership (`held_by`, `reserved_by`) only—**never** a second ungrounded coordinate truth detached from timestamped observations.

### 2. Local-first reference frame protocol

Every spatial value declares its unit, reference frame, and provenance. `world` is optional.

| Frame | Purpose | Prerequisite |
| :-- | :-- | :-- |
| `base_link` | Default single-robot action frame (`<robot_id>/base_link` on the bus) | Always available |
| `tool_link` | Approach/retract along tool axis | Valid TCP, axis convention, and contemporaneous body-state snapshot |
| `camera_optical` | Raw pixel+depth observations | Camera intrinsics, depth units, and timestamped extrinsics |
| `object/<id>` | Relative manipulation around an object | Unique object identity; orientation is not assumed when unobserved |
| `handover_frame` | Ad-hoc multi-robot local anchor | Shared oriented anchor ID, origin, axes, scale, and calibration version |
| `world` | Optional calibrated global frame | Explicit, traceable transform chain |

Three distinct facts must never be conflated: `world_id` (logical environment membership), `mount_pose` (static mounting metadata), and a **verified transform chain** (runtime spatial alignment).

Reference **origin** and motion **axes** are decoupled (e.g., `origin: top_center` of `object/cup_01` with `axes: arm_left/base_link` and `offset_m: [0, 0, 0.10]`), and **points** transform via $p_B = R_{B \leftarrow A} p_A + t_{B \leftarrow A}$ while **displacements** transform via $\Delta p_B = R_{B \leftarrow A} \Delta p_A$.

### 3. Dynamic frame snapshot binding

Static sensor links (e.g., fixed overhead camera) validate against `calibration_version`. Dynamic frames (`tool_link`, wrist cameras, deformable continuum tips) **must bind to a contemporaneous `Embodiment Model` body-state snapshot** (timestamp / state sequence number). Forward-kinematics or deformation uncertainty (e.g., TDCR hysteresis) propagates into the returned pose error bound.

### 4. Uncertainty-inflated `Guard` safety envelopes

Before `Guard` evaluates workspace limits or `ForbiddenZone` clearance:

1. `Spatial Model` resolves the target point/path into the local frame anchored by `Guard` (currently `base_link`).
2. Safety checks inflate the checked volume/margin by the combined localization uncertainty bound $\epsilon$ (from sensor noise, extrinsic error, dynamic body state, and observation age).
3. If transform validity is missing or uncertainty is unknown, the motion is **rejected** and re-perception or calibration is requested—unknown error is never treated as `0`.

### 5. Spatial epistemic confidence and action permissions

| Confidence level | Meaning | Permitted action class |
| :-- | :-- | :-- |
| `observed_now` | Fresh, unique, direct observation within tolerance | Full precision manipulation and contact |
| `remembered_recent` | Short-horizon prior without live view; bounded drift | Non-contact approach or re-observation motion; contact requires re-verification |
| `inferred` | Indirect/relational deduction (e.g., occluded behind divider) | Exploratory viewpoint change or coarse approach only |
| `unknown` | Stale, conflicting, missing transform, or disturbed while unobserved | Reject target-directed motion; re-perceive or ask the user |

### 6. Relative actions and retry idempotency

Relative commands bind to an explicit observation snapshot (`binding: snapshot`, `observation_id`). Retrying a timed-out relative step (`move_relative`) must **not** apply the displacement a second time without first verifying current body state or checking action completion (`action_id`).

## Compatibility & migration

- Existing single-robot tools (`move_to_pose`, `detect_objects_vision`, `get_body_state`) retain `base_link` semantics without breaking changes.
- Existing `mount_pose` fields in `somi.yaml` remain valid metadata.
- Runtime rollout is staged in the project plan under `N09` (single-robot frame transforms, dynamic snapshot binding, relative action idempotency) and `N10` (local anchor alignment without a global map), after `N06` and Phase 1 baseline (`P01`/`P02`).

## Safety & privacy impact

- **Conservative failure behavior:** missing transforms, unverified axes, stale observations, conflicting estimates, or unknown uncertainty fail closed (reject motion while keeping local `stop_motion` and `takeover` available).
- **No silent global assumptions:** sharing a `world_id` never authorizes coordinate transfer or simultaneous entry into an unaligned zone.
- **Privacy:** local spatial resolution avoids constructing or transmitting permanent global maps when a task only requires local observations.

## Alternatives considered

1. **Require every robot to expose `world` coordinates.** Rejected because mobile robots, home environments, continuum robots, and ad-hoc multi-robot teams often lack global localization or pre-calibrated extrinsics.
2. **Store canonical object coordinates inside `WorldModel`.** Rejected because a second ungrounded coordinate copy drifts silently from live perception and invites ghost collisions.
3. **Treat missing/unknown uncertainty as zero error.** Rejected as unsafe when translating probabilistic or deformable perceptions into deterministic `Guard` envelopes.
