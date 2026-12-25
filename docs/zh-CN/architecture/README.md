# 架构

[English](../../en/architecture/README.md) | **简体中文**

Somi 将高层任务推理、可验证闭环能力、确定性安全裁决、实时闭环控制与具体本体物理层解耦，并通过横切各层的 **Embodiment Model（具身模型）** 服务统一提供身体认知与可行性查询。

> 关于具身模型、Controller 边界与能力契约见 [RFC-0001](../../rfcs/0001-embodiment-model-and-capability-contracts.md)（草案）；关于局部优先空间参考系、误差安全包络与空间置信度见 [RFC-0002](../../rfcs/0002-local-first-spatial-frames-and-epistemic-confidence.md)（草案）。

## 控制栈与横切基础模型

```text
                    Brain (L4)
            任务理解、自主编排与恢复
                        │
                        ▼
        Capability / Driver 接口层 (L3)
          自描述工具与运行时绑定契约
                        │
                        ▼
           Guard / Arbiter / Audit (L2)
    确定性安全边界 · 人类 > Guard > 缓存 > 大模型
    独立生命周期：task_id · run_id · action_id
                        │
                        ▼
            Controller (L1 · 目标边界)
                 实时闭环控制执行
                        │
                        ▼
                  Body / HAL (L1)
       MuJoCo / ROS 2 / 真机  （可选接入 SomiBus）

  ┌──────────────────┐  ┌──────────────────┐  ┌──────────────────┐
  │ Embodiment Model │  │  Spatial Model   │  │   World Model    │
  │  （我能做到吗？） │  │（在哪/多可靠？） │  │ （谁正在操作？）  │
  │ 状态 · 运动/动力  │  │ 局部参考系解析    │  │ held_by          │
  │ 可达 · 可行性     │  │ 误差包络（ε）     │  │ reserved_by      │
  │ 预测与不确定性    │  │ 空间认知置信度    │  │（不存第二份真值）│
  └──────────────────┘  └──────────────────┘  └──────────────────┘
       供 Brain · Capability · Guard · Controller · Experience 查询
```

## 分层

| 层 | 职责 | 包 |
| :-- | :-- | :-- |
| L5 交互 | 命令行、全屏 Textual TUI、人工抢占、细粒度经验审批 | `somi.cli`、`somi.runtime` |
| L4 认知 | LLM 大脑、经验引擎（`somi.topic/v1`）、轨迹回放缓存 | `somi.brain`、`somi.memory`、`somi.reflect` |
| L3 接口与契约 | 能力注册表、`interface.yaml`、运行时绑定契约、OpenAI / MCP Schema 导出 | `somi.registry` |
| L2 安全与仲裁 | 确定性 Guard、控制权仲裁、JSONL 审计黑匣子 | `somi.guard`、`somi.arbiter`、`somi.audit` |
| L1 执行与控制 | Driver、`body.yaml`、本体感知、纯视觉、Controller 边界、MuJoCo HAL、可选 `SomiBus` | `somi.plugins`、`somi.hal`、`somi.bus` |
| 基础 | 错误体系、带版本 Schema 基类、SI 单位、配置、日志、多语言 | `somi.core`、`somi.i18n` |

每个 `SomiRuntime` 均可作为单机独立运行。通过 `SomiNode` 接入可选的 `SomiBus`（当前为 `InMemoryBus`，后续可扩展跨进程传输）后，节点按 `world_id` 互相发现，以 `<robot_id>__<tool_name>` 命名空间聚合工具，并支持按宪章配置同任务联停，同时保持每台机器人本地 `Guard`、`Arbiter` 与 `Audit` 完全独立。

## 身体认知的五个层次

| 层次 | 回答的问题 | Somi 机制 |
| :-- | :-- | :-- |
| 身体描述 | 我是谁？我有什么硬件？ | 静态 `body.yaml`（`somi.body/v1`） |
| 能力描述 | 我能调用哪些动作与算法？ | `CapabilityRegistry` 与 `interface.yaml` |
| 本体感知 | 我现在处于什么状态？ | `get_body_state`、关节/末端/夹爪接触传感 |
| 行为预测 | 如果我这样做，会发生什么？ | `Embodiment Model` 预测与不确定性（目标） |
| 能力边界 | 在当前状态和限制下，能否可靠执行？ | `Embodiment Model` 可行性检查（目标） |

### Reachability、Feasibility 与 Prediction 的区分

| 概念 | 回答的问题 | 示例 |
| :-- | :-- | :-- |
| **Reachability（可达性）** | 目标位姿/构型能否几何求解？ | 末端逆运动学收敛（`check_reachability`） |
| **Feasibility（可行性）** | 从当前状态出发，动作能否安全执行？ | 连杆扫掠路径避开禁区；满足腱张力、曲率、负载与宪章约束 |
| **Prediction（行为预测）** | 执行后身体与环境预计如何变化？ | 预期位姿与接触变化、打滑风险、动力学残差与置信区间 |

> **学习模型的安全边界：** 统一查询契约支持解析模型、数据驱动模型与混合模型（物理模型 + 残差学习）。但学习或统计预测**只能用于规划参考与控制补偿，绝不能单独作为安全放行依据**。最终安全裁决必须保持确定性，由 `Guard`、`Controller` 限位与硬件急停共同保障。

## 三层能力分工与能力契约

Somi 延续 V3.1 原则，**不新增独立的任务级 `Skill` 插件类型**：

| 层次 | 示例 | 提供者 |
| :-- | :-- | :-- |
| 动作原语 | `move_to_pose`、`set_gripper`、`get_body_state` | **Driver** |
| 可验证闭环能力 | `compliant_grasp`、`follow_surface`、`regulate_flow`、RL/VLA 策略 | **Capability** |
| 任务级编排与恢复 | 倒一杯水、整理桌面、多步异常重规划 | **Brain** |

闭环能力在内部执行高频反馈控制，同时必须响应 `Arbiter` 取消令牌并受限于 `Guard` 安全边界。

随着 `somi.interface` 向 **Capability Contract（能力契约）** 渐进演进（见 [RFC-0001](../../rfcs/0001-embodiment-model-and-capability-contracts.md)），接口描述逐步覆盖：

- `preconditions`（前置条件）、`effects`（预期效果）与 `requires`（所需传感/本体特性）
- `queries.feasibility`（运行时可行性查询钩子）
- `execution`（执行模式：离散/闭环、`cancellable`）
- `completion`（完成判据）、`failure_modes`（失败模式）、`recovery`（恢复动作）与 `uncertainty`（不确定性）

**非装饰性不变量：** 写入规范的每个契约字段都必须绑定真实的运行时检查、预检钩子、取消机制或结构化执行结果，严禁只写装饰性 YAML。

## 六大核心能力与安全治理主干

- **六大核心能力：** `Self-description`（自描述）、`Proprioception`（本体感知）、`Feasibility`（可行性）、`Prediction`（行为预测）、`Verification`（结果验证）、`Experience`（经验积累）。
- **治理主干（贯穿全部能力与 `SomiBus` 节点）：** `Guard`、`Arbiter`、`Audit`。

## 五类本地 Vault 资产（`somi_space/`）

- **审计（`audit/`）** — 原始 JSONL 执行与拦截流水记录
- **缓存（`cache/trajectories/`）** — 已审阅且绑定摘要的同本体/同实例轨迹回放缓存
- **经验（`experience/`）** — 按主题提炼的可迁移规律知识库（`somi.topic/v1`）
- **记忆（`memory/`）** — 用户偏好与环境常识（`somi.memory/v1`）
- **身体与宪章（`body.yaml`、`charter.yaml`）** — 静态身体结构与安全边界

## 分层跨本体迁移

“换身保留灵魂”的本质是 **知识迁移 + 行为重适配**，而非照搬旧运动轨迹：

| 资产 / 知识 | 可迁移性 | 换身时的处理 |
| :-- | :-- | :-- |
| 用户偏好与任务目标 | 高 | 直接保留 |
| 通用操作与感知规律（`experience/*.md`） | 高 | 作为上下文检索，在新本体上重新验证 |
| 能力选择策略 | 有条件 | 结合新接口契约重新评估 |
| 轨迹缓存（`cache/trajectories/`） | 低（实例绑定） | 默认不跨本体/跨世界回放 |
| 动力学与控制参数 | 本体专属 | 在新的 `Embodiment Model` 与 `Controller` 中重适配 |

换身流程：保留偏好与语义经验 → 发现新 `BodyProfile` 与 `InterfaceSpec` → 查询新 `Embodiment Model` → 重规划并小范围验证 → 将本体特有经验沉淀到 `experience/embodiments/<id>.md`。

为避免核心接口被刚性串联机械臂假设绑定，Somi 以三类异构本体检验架构通用性：

| 维度 | 笛卡尔臂 | 六轴刚性臂 | TDCR（腱驱动连续体机器人） |
| :-- | :-- | :-- | :-- |
| 状态 | XYZ | 关节角与角速度 | 构型、形变与腱长等 |
| 驱动输入 | 直线运动 | 关节位置或力矩 | 腱张力或腱位移 |
| 运动模型 | 线性映射 | 正逆运动学 | 连续体运动学与动力学 |
| 核心约束 | 行程限位 | 关节限位与连杆碰撞 | 张力、曲率、应变与摩擦滞后 |

## 局部优先空间参考系与空间认知置信度

Somi 统一**空间表达协议**，但不强求所有机器人共享统一的全局 `world` 坐标系（见 [RFC-0002](../../rfcs/0002-local-first-spatial-frames-and-epistemic-confidence.md)）：

- **局部优先参考系：** 默认以 `base_link` 作为动作参考系；按需支持 `tool_link`、`camera_optical`、`object/<id>` 以及多机共享局部锚点 `handover_frame`；`world` 为可选项。相同的 `world_id` 或默认 `mount_pose` 不代表已经空间对齐。
- **动态参考系绑定本体状态快照：** 固定相机依赖静态标定版本；`tool_link`、腕部相机与柔性连续体末端等动态参考系必须绑定同一时刻的 `Embodiment Model` 本体状态快照，并将运动学/形变误差并入不确定性边界。
- **定位误差纳入 Guard 安全包络：** 进入 `Guard` 前，`Spatial Model` 须先将目标解析回 `Guard` 所在的 `base_link` 系，并将定位误差上界（ε）外扩到安全检查包络；未知误差绝不按 0 放行。
- **空间认知置信度决定行动权限：** 明确区分 `observed_now`（允许接触与精细操作）、`remembered_recent`（允许非接触接近或复察，接触前须重新确认）、`inferred`（仅允许换视角观察或粗接近）与 `unknown`（拒绝面向目标运动，须重新感知或询问用户）。

## 不变量

1. **单一出口**：Brain/缓存 → 注册表 → Guard → 仲裁 → 控制器/处理器/后端，别无他路。
2. **人类优先与任务级控制权**：仲裁优先级 `Human > Guard > Cache > Brain`；控制权与同任务联停作用于独立的 `task_id` 生命周期，覆盖大模型推理等待与调用间隙，并与 `run_id`、`action_id` 区分。
3. **确定性安全裁决**：学习或残差具身模型仅用于行为预测与控制补偿，绝不单独作为安全放行依据。
4. **局部优先与误差保守放行**：不预设全局 `world` 原点；未知定位误差绝不按零进入 `Guard`。
5. **自描述与非装饰性契约**：插件通过 `interface.yaml` 和 `body.yaml` 描述自身，能力契约字段必须绑定真实运行时钩子或结构化输出。
6. **文件即真相**：用户状态均以带版本的人类可读文本存于本地 Vault。
7. **依赖方向**：上层依赖下层；`somi.core` 不依赖任何内部模块。
