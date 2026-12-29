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
| L5 交互 | 命令行、全屏 Textual TUI、人工抢占、细粒度经验审批 | `somi.cli`、`somi.cli.review` |
| L4 认知 | LLM 大脑、经验引擎（`somi.topic/v1`）、轨迹回放缓存 | `somi.plugins.brains`、`somi.plugins.memory`、`somi.plugins.memory.reflect` |
| L3 接口与契约 | 能力注册表、`interface.yaml`、运行时绑定契约、OpenAI / MCP Schema 导出 | `somi.contracts`, `somi.core.registry` |
| L2 安全与仲裁 | 确定性 Guard、控制权仲裁、JSONL 审计黑匣子 | `somi.safety.guard`、`somi.safety.arbiter`、`somi.core.audit` |
| L1 执行与控制 | Driver、`body.yaml`、本体感知、纯视觉、Controller 边界、MuJoCo HAL、可选 `SomiBus` | `somi.plugins`、`somi.contracts.driver`、`somi.core.bus` |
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
| **Feasibility（可行性）** | 从当前状态出发，动作能否安全执行？ | 连杆扫掠路径避开禁区；满足轮速、制动距离、负载与宪章约束 |
| **Prediction（行为预测）** | 执行后身体与环境预计如何变化？ | 预期位姿与接触变化、打滑风险、定位误差与置信区间 |

> **学习模型的安全边界：** 统一查询契约支持解析模型、数据驱动模型与混合模型。但学习或统计预测**只能用于规划参考与控制补偿，绝不能单独作为安全放行依据**。最终安全裁决必须保持确定性，由 `Guard`、`Controller` 限位与硬件急停共同保障。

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

| 维度 | 笛卡尔臂 | 六轴刚性臂 | 差速移动底盘 |
| :-- | :-- | :-- | :-- |
| 状态 | XYZ | 关节角与角速度 | 底盘位姿与轮速 |
| 驱动输入 | 直线运动 | 关节位置或力矩 | 左右轮转速 |
| 运动模型 | 线性映射 | 正逆运动学 | 差速驱动运动学 |
| 核心约束 | 行程限位 | 关节限位与连杆碰撞 | 轮速、附着条件与制动距离 |

## 局部优先空间参考系与空间认知置信度

Somi 统一**空间表达协议**，但不强求所有机器人共享统一的全局 `world` 坐标系（见 [RFC-0002](../../rfcs/0002-local-first-spatial-frames-and-epistemic-confidence.md)）：

- **局部优先参考系：** 默认以 `base_link` 作为动作参考系；按需支持 `tool_link`、`camera_optical`、`object/<id>` 以及多机共享局部锚点 `handover_frame`；`world` 为可选项。相同的 `world_id` 或默认 `mount_pose` 不代表已经空间对齐。
- **动态参考系绑定本体状态快照：** 固定相机依赖静态标定版本；`tool_link`、腕部相机与旋转传感器支架等动态参考系必须绑定同一时刻的 `Embodiment Model` 本体状态快照，并将运动学与时序误差并入不确定性边界。
- **定位误差纳入 Guard 安全包络：** 进入 `Guard` 前，`Spatial Model` 须先将目标解析回 `Guard` 所在的 `base_link` 系，并将定位误差上界（ε）外扩到安全检查包络；未知误差绝不按 0 放行。
- **空间认知置信度决定行动权限：** 明确区分 `observed_now`（允许接触与精细操作）、`remembered_recent`（允许非接触接近或复察，接触前须重新确认）、`inferred`（仅允许换视角观察或粗接近）与 `unknown`（拒绝面向目标运动，须重新感知或询问用户）。

## 不变量

1. **单一出口**：Brain/缓存 → 注册表 → Guard → 仲裁 → 控制器/处理器/后端，别无他路。
2. **人类优先与任务级控制权**：仲裁优先级 `Human > Guard > Cache > Brain`；控制权与同任务联停作用于独立的 `task_id` 生命周期，覆盖大模型推理等待与调用间隙，并与 `run_id`、`action_id` 区分。
3. **确定性安全裁决**：学习型具身模型仅用于行为预测与控制补偿，绝不单独作为安全放行依据。
4. **局部优先与误差保守放行**：不预设全局 `world` 原点；未知定位误差绝不按零进入 `Guard`。
5. **自描述与非装饰性契约**：插件通过 `interface.yaml` 和 `body.yaml` 描述自身，能力契约字段必须绑定真实运行时钩子或结构化输出。
6. **文件即真相**：用户状态均以带版本的人类可读文本存于本地 Vault。
7. **依赖方向**：上层依赖下层；`somi.core` 不依赖任何内部模块。

## 运行时装配与资源归属

单机 `SomiRuntime.build` 和协调会话 `SomiSession.shared` 共用 [Brain 契约](../../../src/somi/contracts/brain.py) 和 [工厂](../../../src/somi/plugins/brains/factory.py)。传入 `brain_factory(context)` 可自行提供实现，单机注入时由工厂管理模型设置。调用 `context.arbiter.dispatch` 执行动作，保留控制令牌和审计。工厂返回的对象提供 `run`、`select_model`、`close`。运行时关闭自己创建的大脑，协调会话关闭协调大脑。外部注入的 SDK 客户端由调用者关闭。

| 单机 brain_mode | 默认工厂的行为 |
|---|---|
| disabled | 跳过模型配置和工厂。脚本任务和状态查询使用此模式 |
| auto | 配置不可用或缺少 openai 模块时保留本地控制。客户端初始化异常仍上报 |
| required | 要求有效设置和客户端，失败则回滚装配 |

显式模式优先。省略时旧参数 `require_brain=True` 映射到 required，False 映射到 auto。共享会话在无配置且未提供工厂时只提供本地控制。启动失败时自建后端由运行时回收，传入的 `backend_override` 仍由调用者负责。成功后由运行时接管。

### 可信能力插件

清单可通过 `requires_modules` 列出用于状态提示的顶层 Python 模块。该字段不安装依赖。旧工厂仍可返回处理器字典。需要生命周期钩子时，返回 `somi.sdk.ManagedCapability(handlers, close, start)`。工厂自行清理返回前的失败。运行时先登记清理钩子，校验处理器，再调用可选的 start。close 必须能处理部分初始化。

用 `rt.revoke_capability(cap_id)` 撤销本运行时的外部能力。正在执行的处理器应轮询 `backend.check_cancelled()`。运行时等待其退出，撤下注册表和总线节点声明，再调用清理钩子。已有客户端可能保留旧工具列表，后续分发仍会被拒绝。关闭时逆序释放能力和后端。卸载只影响后续加载，无法远程终止其他进程中的实例。仅运行可信 Python 插件，同进程取消需要插件配合。

## 仿真驱动与场景边界

`src/somi/plugins/drivers/` 和 `src/somi/plugins/scenes/` 保存可发现的清单和工厂入口。可选的 [MuJoCo 实现](../../../src/somi/plugins/simulators/mujoco/) 随 Python 包分发，Cartesian、Arm6DOF 和 VX300S 共用桌面工具分发。VX300S 驱动独立处理偏航参数。双臂站位、场景 XML、总线和运行时装配集中在 [双臂场景](../../../src/somi/plugins/scenes/dual_handover/world.py)。

基础安装可直接使用 `somi.common.station.StationPose` 和 `somi.safety.guard.shared_zone.SharedZoneCoordinator`。前者只支持静态平移和绕竖直轴的旋转。后者假设调用方已将端点和区域放在同一参考系，按闭线段与轴对齐包围盒求交，边界接触也拒绝。旧参数 `samples` 保留但不影响判定。检查范围限于调用方提交的线段，完整连杆体积与动态碰撞仍需独立验证。

## 自定义能力授权

从 `somi.contracts` 导入身体、接口和插件契约，从 `somi.sdk` 导入扩展入口。以下示例假设插件 sensor_bot 0.1.0 已提供 sample 工具，机器人已引用 sample_sensor。将声明加入清单，后两个配置文件放在工作空间根目录。使用 `somi plugin info sensor_bot` 查看申请项。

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

声明权限的能力在启动时逐项匹配宪章上限、用户授权、能力 ID、插件 ID 和版本。默认上限为空，申请空列表也需要授权。配置变更需重建运行时，当前会话用 `rt.revoke_capability("sample_sensor")` 撤权。只有处理工具调用的线程可在调用期间使用接口。

- `robot.observe` 通过 `observe()` 获取本机状态副本。
- `audit.read` 通过 `read_audit()` 读取当前日志中同机器人、同世界的时间、事件类型、工具名和结果。
- `experience.propose` 通过 `propose(topic, title, lesson)` 提交候选，限非只读工具。审批仍由人工完成。

仅安装可信代码。旧能力省略 permissions 时默认可获得 backend，示例中的开关关闭这条兼容路径。授权限制仅覆盖自定义能力的宿主接口。驱动、场景和其他同进程 Python 代码仍具有当前用户的系统权限，版本匹配也无法验证代码来源。

## 替换 RGB-D 检测器

在启用视觉且配有 RGB-D 的机器人上，向 `SomiRuntime.build` 传入 `vision_detector=my_detector`。检测器遵循 `somi.contracts.RGBDDetector`，接收单帧相机数据，返回包含 `camera` 和 `objects` 的字典。默认实现由 `vision_tabletop` 清单加载。相机访问仍由驱动校验。

调用 `rt.revoke_capability("vision_tabletop")` 会撤下视觉工具，场景真值保持隐藏。视觉工具只通过运行时注册，应用应通过 `rt.arbiter.dispatch` 调用，以使用当前检测器、权限检查和审计。

## 替换经验存储与检索

`SomiRuntime.build` 接受三个可独立注入的参数，类型从 `somi.contracts` 导入。默认沿用本地 Markdown。注入的对象由调用方管理，须使用可信实现。

| 参数 | 契约 | 职责 |
| --- | --- | --- |
| `topic_store` | `TopicStore` | 列举主题、读取独立的 `TopicDocument` 快照、原子保存。写入失败时保留旧版本。 |
| `experience_scorer` | `ExperienceScorer` | 接收查询和只读 `SearchEntry`，返回有限分数。正分按降序排列，其余跳过。 |
| `brain_memory` | `BrainMemory` | 构建大脑上下文，兼容显式保存旧版草稿。 |

普通检索先按审核状态筛选，再调用评分器。包含未审核内容的人工查询固定使用内置检索。修改经验正文会重置审核状态。候选提交接口不提供审批操作。

自定义存储可接触全部主题和审批字段，需按机器人及工作空间隔离。运行时内的人工审核使用注入的主题存储。独立 CLI 默认读取磁盘，轨迹缓存和回放审批仍使用本地文件。注入接口不提供进程隔离。

## 评价器与双臂基准

`somi.contracts.evaluate(checks, evaluator)` 把只读的布尔检查结果交给评价器。双臂基准默认使用 `require_all`，保留空中交接、松手、托盘接触、边界、居中、对齐、平放和稳定八项物理证据。可通过 Python 的 `benchmark.trial(..., evaluator=...)` 替换评价器。判分留在实验端。

报告分别保存 `model_completed`、`checks`、`evaluation` 和最终 `status`。缺失评价器、证据无效或判分异常时，`status` 为 `unverified`，`physical_pass` 为空。此类试验单独计数，不进入成功率或配对比较。没有已验证样本时成功率为空。执行报错或超出轮次仍不能算任务成功。

## SDK 兼容与执行边界

| 声明 | 处理方式 |
| --- | --- |
| `schema: somi.plugin/v1` 且缺省 `sdk_api` | 按旧插件兼容 v1 |
| `sdk_api: somi.sdk/v1` | 当前公共入口为 `somi.sdk` 和 `somi.contracts` |
| 未支持的 API 版本 | 清单校验失败 |
| `requires_modules` 缺依赖 | 可发现，调用入口前拒绝加载 |

工作空间宪章的 `plugin_policy.allow_external_drivers: false` 禁止运行时选择外部驱动。默认兼容旧驱动。场景、演示入口和注入的大脑、记忆、评价器属于可信 Python 代码。能力授权只约束自定义能力使用宿主服务。授权所绑定的插件版本与 SDK API 版本分别校验。

Linux 上无状态工具可在能力声明中使用 `permissions: []`，再在工作空间的 `plugin_grants.yaml` 中指定以下授权。

```yaml
sample:
  plugin: external_arm
  version: "0.1.0"
  permissions: []
  execution: process
```

设置宪章的 `plugin_policy.require_process: true` 可拒绝全部进程内自定义能力。每次调用重建工厂并要求返回工具函数字典。独立子进程使用临时工作目录和精简环境，限制输入输出、文件大小、文件描述符、内存、CPU 和调用时长。超时或撤权会停止进程组。请求宿主权限或平台不支持时拒绝执行。子进程仍使用同一系统用户，文件系统和网络未隔离，仅运行可信代码。

独立复现时在 Linux 新环境安装最小 wheel，复制 `scripts/check_extension.py` 到仓库外，在该目录运行 `python -I check_extension.py`。记录 wheel 版本、Python 版本、系统及输出。成功时显示 `External SDK acceptance OK`。

## Python 导入迁移

已删除旧模块转发入口。外部代码可使用以下公共导入。创建仿真驱动时，优先向 SomiRuntime.build 传入 body 名称。需要直接操作模拟器的测试可从 somi.plugins.simulators.mujoco 下的具体模块导入实现。命令行、工作空间和经验文件格式保持不变。

```python
from somi.contracts import BodyProfile, BrainConfig, InterfaceSpec, Priority
from somi.sdk import ManagedCapability, RobotBackend, SomiRuntime, SomiSession
```

## 运行时接入与验收边界

第三方接入使用 `somi.sdk` 和 `somi.contracts`。运行 `somi plugin create calc --dir plugins-local` 可查看驱动骨架。无状态命令在插件清单的顶层声明，例如

```yaml
commands:
  - {id: double, capability: calc, tool: twice, zh: 数值翻倍, en: Double value}
```

插件需要另行提供同包的自定义能力 `calc`，声明 `permissions: []` 并在接口中注册只读工具 `twice`。通过 `somi ext list`、`somi ext calc double --help` 查看帮助。工作区的 `plugin_grants.yaml` 按能力 ID 显式授权，例如

```yaml
calc: {plugin: calc, version: "1", permissions: [], execution: isolated}
```

版本与清单一致后可用 `somi ext calc double --args '{"n":3}'` 或 TUI 的 `/ext calc double {"n":3}`。完整样例见 [命令测试](../../../tests/integration/test_ext.py)。Linux 的 isolated 模式依赖 bubblewrap、用户命名空间和系统 Python，仅挂入只读系统目录、工作进程代码和单文件插件，使用独立网络命名空间。不可用时拒绝执行。process 模式仅隔离进程并限制资源，仍有宿主文件与网络访问能力。驱动和任意原生扩展仍要求信任。

`runtime.skills.derive` 只接收本体适用、人工批准并有至少三次不同成功运行的经验版本。导入候选后须另人复核、用独立运行验证并显式激活。运行时重新检查来源。反例降级后停用，恢复需显式选择有效版本。会话重启不继承执行授权。见[控制测试](../../../tests/integration/test_runtime_control.py)。

硬件配置仅开放只读调试。宿主通过 `backend_override` 注入 `TelemetryBackend` 和可信的非阻塞 `HardwareReader`。样本采用宿主单调时间，要求驱动未使能、联锁正常，并核对启动会话、关节数、序号和时效。故障锁定后须检查并重建会话。软件停止仅关闭本地读取通道。真机执行、物理急停与设备看门狗均未实机验证。见[故障测试](../../../tests/integration/test_telemetry.py)。

## 本地服务、事件和身体历史

工作空间初始化属于 `somi.core.workspace.paths`，人工审核命令属于 `somi.cli.review`。空闲调度与资源租约位于 `somi.core.scheduler`，时钟域与事件分发位于 `somi.core.events`。旧内部路径不再提供转发。

PluginCatalog 在 `src/somi/plugins/` 中按目录发现服务清单及同目录实现。宿主进程仅加载内置服务。第三方无状态服务必须通过隔离进程执行。清单列出权限需求和资源上限，不能给外部代码授权。只有声明可切换的服务支持 enable 和 disable。睡眠复盘默认关闭，启用后仅本地运行；TUI 的空闲等待仍须通过 `somi sleep on --idle-after 300` 单独开启。

```bash
somi plugin info sleep
somi plugin enable sleep
somi plugin disable sleep
somi robot history
somi robot history --space /path/to/benchmark-output
```

每个运行时都有独立的内存事件流。先订阅，再在消费者自己的执行循环里读取。

```python
stream = rt.events.subscribe("action.rejected", "human.takeover", "sleep.interrupted")
for event in stream.poll():
    print(event.sequence, event.name, event.run_id)
print(stream.dropped)
```

默认保留最近 512 条。订阅默认只读后续事件，加 `replay=True` 可读保留记录。dropped 统计过滤前被覆盖的事件。事件不携带工具参数或回复正文。它们用于观测，不能代替仲裁、审计或物理判分。`task.ended` 仅表示任务上下文正常退出。

身体历史按世界、机器人和本体分组，按运行和动作去重。命令只读扫描所选目录下的审计，用 base_link 中目标与到位反馈的距离生成每日及 10 cm 网格统计。未测量的旧记录单列。抓取确认、指尖接触回执和同伴观测残差分别统计。同伴数据按观察者、传感器、目标和标定版本分组。普通动作没有负载和标定信息时，只能做描述性分析。正式技能标定与复验继续使用 PerformanceKey，不会自动写回控制参数。

## 服务隔离、事件转发与历史调速

应用通过 `with catalog.open_service(plugin_id, space) as session` 管理服务。内置服务可提供 start 和 close，启动异常会清理已获得的资源。外部服务每次调用单独启动 Linux bubblewrap 工作进程，仅接收 JSON 输入。工作空间、机器人、网络和模型密钥不传给服务。只支持单文件、零宿主权限和系统 Python 标准库。没有对应授权或隔离运行条件时拒绝执行。

以下分别保存为插件的 plugin.yaml、worker.py 和工作空间的 plugin_grants.yaml 条目。已有授权文件只追加相应条目。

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

接入 SomiBus 后，节点通过独立线程把运行时通知送到 `worlds/<world_id>/robots/<robot_id>/events`。消息包含 event、节点 generation、累计 dropped 和 errors。按节点代次和事件序号区分重连与缺口。通知可能丢失，不能用于授权或联停。当前验证使用进程内总线。

已复核的 MotionSkill 可声明 `history_speed=True`，默认关闭。首版仅限内置空爪仿真控制器。按 PerformanceKey 和目标所在的 10 cm 网格读取最近至多五个不同运行，每次取最大位置残差。至少三次且中位数达到容差的 75% 时，速度减半，最低 0.05。调整后的速度同时用于预检和执行。阈值属于仿真实验策略，未验证实际收益。任务日志 preflight 保留依据，普通工具调用不启用此策略。

## 可选装配与操作者视图

`SomiRuntime.build(brain_mode="disabled", experience=False, memory_enabled=False)` 保留驱动仲裁和审计。
反思默认要求经验和记忆同时启用，也可以单独用 `reflection=False` 关闭反思及回放复用。
`minimal=True` 只装配驱动。可通过受信的 `controller_factory(runtime)` 替换按需装配的控制器。
内置实现通过宿主安装包的入口元数据解析。

参考 [SDK 外部设备夹具](../../../scripts/check_device.py)。在 `display_signals()` 返回一组
`somi.sdk.Signal`，在 `display_state()` 提供非阻塞快照。group 对应顶层状态字段，
key 选取子字段，scale 换算显示单位，axes 标注向量分量。读数不能推进设备。
可选的 `ViewSource` 提供帧和时钟。没有视图时使用宿主经过时间，禁用回放。
机器人授权过滤工具反馈，操作者拥有独立查看权限，禁止把操作者画面作为模型的观测补值。
