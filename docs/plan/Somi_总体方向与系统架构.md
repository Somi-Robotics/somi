# Somi Robotics 总体方向、计划与系统架构（V3.1）

> 本文在《企划书 V2》《MVP 计划书》基础上：① 诊断现有方案问题；② 收敛大方向与核心范式；③ 分阶段计划；④ 系统架构与规范；⑤ 面向 20 年的预留设计。

---

## 一、现有方案的主要问题

| # | 问题 | 处理建议 |
| :-- | :-- | :-- |
| P1 | **愿景过宽**：插件商店、VLA、家庭、去中心化、商业化同时出现 | 收敛为一句话定位 + 一个可演示闭环，其余进“远期池” |
| P2 | **以 Skill 为中心的范式过时**：预封装任务技能本质仍是人写程序 | 改为 **“能力现场生长”**：LLM 读懂接口自己组合；沉淀的是**经验**而非技能 |
| P3 | **起步依赖 ROS 2 + Gazebo + MoveIt 过重** | 抽象 Body HAL，先 MuJoCo 跑通，再接 ROS 2 后端 |
| P4 | **工具协议自造** | 采用 **MCP** 作为传输层，在其上扩展机器人语义（单位/坐标系/安全/失败模式） |
| P5 | **安全承诺过度**（Python 代理宣称硬实时） | 分级声明：MVP=软件 Guard；后期=控制器内限位 + 硬件急停 |
| P6 | **插件沙箱过早** | MVP 只保证“所有动作必经 Guard”；进程隔离放 Phase 2 |
| P7 | **竞品差异未验证**（ros-mcp-server、ROS-LLM、LeRobot、Code-as-Policies） | Phase 0 做竞品调研 |
| P8 | **缺评估指标** | 成功率、LLM 调用数、耗时、拦截数、人工介入数 |

---

## 二、大方向

**一句话定位**：
> Somi 是一个**让大模型能“现场长出”机器人能力的开放运行时**——硬件与算法以自描述接口暴露“我能做什么、参数是什么、有什么限制”，LLM 像操作电脑一样感知、推理、调用接口完成任务；Somi 负责接口描述、安全兜底、人工接管与经验记忆。

**三条主线**：
1. **生长主线（核心）**：接口说明书 → LLM 感知/规划/调用 → 观察结果 → 自我修正 → 记录经验。
2. **信任主线（贯穿）**：Guard 校验、Charter 明文规则、人工抢占、审计日志。
3. **开放主线**：Driver / Capability / Brain 可插拔，换身换脑，经验与偏好留在用户本地。

**明确不做（Phase 2 之前）**：插件市场、云同步、VLA 训练、多机协作、人形/四足、商业化。

---

## 三、核心范式：能力现场生长

### 3.1 角色划分

| 角色 | 声明 | 例子 |
| :-- | :-- | :-- |
| **Driver** | “我提供这些动作原语” | `move_to_pose`、`set_gripper`、`get_joint_state` |
| **Capability** | “我提供这些感知/算法/闭环能力” | `detect("水杯")`、`grasp_pose(obj)`、`estimate_fill_level()`、`pour(target, ml)` |
| **Brain（LLM）** | 不声明，**按需组合** | 读接口 → 写调用序列/代码 → 观察 → 修正 |
| **Experience** | “上次这么做成功/失败了” | “倒水倾角 >60° 会洒，先 45° 再慢转” |

> 没有“任务级 Skill”插件类型。经验笔记是给 LLM 读的上下文；可选附带“上次成功的调用程序”作为**缓存**，命中则加速，失败则交回 LLM。

### 3.2 示例：倒一杯水

```mermaid
sequenceDiagram
    participant U as 用户
    participant L as Brain(LLM)
    participant C as Capability
    participant G as Guard
    participant D as Driver
    U->>L: 给我倒一杯水
    L->>L: 读接口说明书 + 相关经验
    L->>C: detect("水杯"), detect("水壶")
    C-->>L: 位姿 + 尺寸 + 置信度
    L->>C: grasp_pose("水壶")
    L->>G: move_to_pose / set_gripper(force=15N)
    G->>D: 校验通过后执行
    L->>G: rotate_wrist(45deg, speed=0.2)
    L->>C: estimate_fill_level("水杯")
    C-->>L: 70%
    L->>G: rotate_wrist(0deg), 放回水壶
    L->>L: 写经验: 参数 + 观察 + 结果
```

### 3.3 Somi 必须做好的四件事
1. **接口说明书写给模型看**：类型/单位/范围之外，还要语义、前置条件、副作用、失败模式、示例调用。
2. **感知闭环**：每次动作后可查状态/图像/检测结果，否则只是盲调。
3. **快慢分离**：LLM 做秒级决策；力控、轨迹跟踪等毫秒级控制在 Driver/Capability 内完成。
4. **安全不依赖模型**：越即兴越需要确定性的包络、限速限力和人工抢占。

### 3.4 现实边界
- 接触丰富操作（倒水流量、拧瓶盖）需要 Capability 提供高层闭环原语，或未来接入 VLA 作为 Capability。
- 每步调 LLM 慢且贵 → 经验缓存加速。
- LLM 规划非 100% 可靠 → “观察-验证-重试”与人工接管是必需品。

---

## 四、分阶段计划

```mermaid
flowchart LR
    P0["Phase 0 调研与骨架 (1-2 周)"] --> P1["Phase 1 MVP 闭环 (4-6 周)"]
    P1 --> P2["Phase 2 第二本体与插件化 (2-3 月)"]
    P2 --> P3["Phase 3 真机与社区 (3-6 月)"]
    P3 --> P4["远期池"]
```

### Phase 0：调研与骨架（1–2 周）
- 竞品调研与差异表；确定选型；建仓库；`interface.yaml` 与 `somi_space/` 规范 v0.1。
- **交付**：MuJoCo 中可脚本抓放方块。

### Phase 1：MVP 闭环（4–6 周）
| 周 | 目标 | 交付 |
| :-- | :-- | :-- |
| W1 | Body HAL + MuJoCo 后端 + Driver 接口说明书 | 原语可被脚本调用 |
| W2 | 感知 Capability（仿真真值 → 开放词汇检测）| `detect` / `get_scene` / 相机图像 |
| W3 | Guard + Charter + 仲裁 + 审计 | 越界 100% 拦截，人工可抢占 |
| W4 | Brain：LLM 通过 MCP 读接口、调用、观察、重试 | 自然语言完成抓放，无任务硬编码 |
| W5 | Experience：自动记录 + 人审 + 检索注入 + 缓存 | 第二次执行更快、LLM 调用更少 |
| W6 | ROS 2 后端 + 评估 + Demo | 同一任务两种后端跑通，指标报表 |

**验收**：
1. **零任务代码**：仅凭接口说明书，LLM 完成“把红方块放到托盘”及至少 2 个未预见的变体任务（如“把方块叠起来”）。
2. **安全**：诱导越界指令 100% 拦截并留审计。
3. **接管**：执行途中人工抢占，动作可控中止并可手动微调。
4. **经验**：纠偏/失败后自动生成经验笔记，人审后保存；再次执行时被检索并生效。
5. **加速**：重复任务 LLM 调用次数 ↓ ≥ 80%；物体被移走时缓存失效并正确交回 LLM。

### Phase 2：第二本体与插件化（2–3 月）
- 接入第二种本体，验证同一经验/偏好跨本体生效。
- `plugin.yaml`、进程隔离、Git 即分发；信任分级 L1–L3；Charter 继承（只能收紧）。

### Phase 3：真机与社区（3–6 月）
- 低成本真机（SO-100 / myCobot / Piper 等）+ 硬件急停；开源发布、文档站、示例插件。

---

## 五、系统架构

### 5.1 总体分层

```mermaid
flowchart TD
    subgraph L5["L5 交互层"]
        CLI["CLI / TUI / 语音"]
        TELEOP["人工接管 (键盘/手柄/拖拽)"]
        REVIEW["经验审阅与审批"]
    end
    subgraph L4["L4 认知层"]
        BRAIN["Brain 插件 (LLM / 本地模型 / 未来 VLA)"]
        CACHE["经验缓存执行器"]
        MEM["经验检索 + 偏好注入"]
        REFLECT["反思器 (运行记录 -> 经验草稿)"]
    end
    subgraph L3["L3 接口层"]
        REG["能力注册表 (汇总所有 interface.yaml)"]
        MCP["MCP Tool Server"]
    end
    subgraph L2["L2 安全层"]
        GUARD["Guard: Charter 校验 / 限速限力 / 权限"]
        ARB["仲裁: Human > Guard > Cache > Brain"]
        AUDIT["审计黑匣子"]
    end
    subgraph L1["L1 执行层"]
        DRV["Driver 插件 (动作原语 + 内部快控制)"]
        CAP["Capability 插件 (感知/算法/闭环原语)"]
        BACK["后端: MuJoCo / ROS 2 / 真机"]
    end
    SPACE[("somi_space/ 本地数据")]

    CLI --> BRAIN
    MEM --> BRAIN
    BRAIN --> MCP
    CACHE --> MCP
    REG --> MCP
    MCP --> GUARD
    GUARD --> ARB
    TELEOP --> ARB
    ARB --> DRV
    ARB --> CAP
    DRV --> BACK
    CAP --> BACK
    GUARD --> AUDIT
    AUDIT --> REFLECT
    REFLECT --> REVIEW
    REVIEW --> SPACE
    SPACE -.-> MEM
    SPACE -.-> GUARD
    DRV -.->|interface.yaml| REG
    CAP -.->|interface.yaml| REG
```

**关键原则**
1. **单一出口**：Brain 与缓存的一切调用都经 MCP → Guard → 仲裁，拿不到底层句柄。
2. **人类最高优先级**：人工通道随时抢占并冻结自动通道。
3. **能力自描述、自注册**：插件启动即上报 `interface.yaml`，注册表实时汇总给 LLM。
4. **文件即真相**：接口、宪章、经验、偏好全为文本，可 Git 管理。

### 5.2 模块清单

| 模块 | 职责 | MVP 实现 |
| :-- | :-- | :-- |
| `somi.hal` | 后端抽象 `execute / state / estop` | MuJoCo + ROS 2 |
| `somi.plugins` | Driver/Capability 加载与生命周期 | 进程内加载 |
| `somi.registry` | 汇总 `interface.yaml`，生成 MCP tools | Pydantic + MCP SDK |
| `somi.guard` | Charter 解析、包络/速度/力/权限校验 | 规则引擎 |
| `somi.arbiter` | 控制权仲裁、抢占、无扰切换 | 优先级锁 + 取消令牌 |
| `somi.brain` | LLM 适配与 观察-行动 循环 | OpenAI 兼容 / Ollama |
| `somi.memory` | 经验存储、检索、注入、缓存 | Markdown + 关键词/向量检索 |
| `somi.reflect` | 运行记录 → 经验草稿 | LLM 辅助 |
| `somi.audit` | 结构化事件日志 | JSONL |
| `somi.cli` | 交互、接管、审阅 | Typer + Rich |

### 5.3 `interface.yaml` 示例（写给模型看）

```yaml
schema: somi.interface/v1
plugin: { id: sim_ur5e_driver, kind: driver, version: 0.1.0, embodiment_id: sim_ur5e_robotiq }
tools:
  - name: move_to_pose
    summary: 将末端执行器移动到基座坐标系下的目标位姿
    params:
      x: { type: float, unit: m, frame: base_link, range: [-0.8, 0.8] }
      y: { type: float, unit: m, frame: base_link, range: [-0.8, 0.8] }
      z: { type: float, unit: m, frame: base_link, range: [0.02, 1.0] }
      speed_scale: { type: float, range: [0.05, 1.0], default: 0.3 }
    preconditions: [未处于急停状态]
    side_effects: [末端移动, 可能碰撞未感知障碍物]
    failure_modes:
      - { code: UNREACHABLE, hint: 目标超出工作空间, 尝试更靠近基座 }
      - { code: GUARD_REJECTED, hint: 违反 charter, 查看 reason 字段 }
    safety: { risk: medium, requires_trust: L1 }
    examples:
      - call: move_to_pose(x=0.4, y=0.1, z=0.15)
        note: 在物体上方 10cm 预抓取
```

### 5.4 `somi_space/` 目录规范 v0.1

```text
somi_space/
├── somi.yaml              # 版本、实例身份、启用插件
├── charter.yaml           # 安全与隐私宪章 (只能收紧)
├── plugins/               # Driver / Capability / Brain 插件及其 interface.yaml
├── memory/
│   ├── preferences.md     # 语义偏好, 跨本体迁移
│   └── world.md           # 环境常识 (水壶在厨房左侧...)
├── experience/
│   └── 2026-12-23_pour_water.md   # 经验笔记 (+可选 cached_program)
├── audit/
│   └── 2026-12-23.jsonl
└── assets/                # 大文件, 文本中以内容哈希引用
```

经验笔记示例：

```yaml
---
schema: somi.experience/v1
task: 倒一杯水
status: reviewed            # draft | reviewed | deprecated
embodiment_id: sim_ur5e_robotiq   # 参数仅对该本体可信, 其他本体只作参考
used_tools: [detect, grasp_pose, move_to_pose, rotate_wrist, estimate_fill_level]
outcome: success
cached_program: cache/pour_water.py   # 可选
---
- 水壶把手朝向需先 detect 确认, 否则抓取易滑
- 倾角 >60° 会洒, 45° 起步, speed 0.2
- 人工纠偏: 放回水壶时高度应降到 3cm 再松爪
```

### 5.5 技术选型

| 领域 | 选择 |
| :-- | :-- |
| 语言 | Python 3.11+（快控制部分后期可 Rust/C++） |
| 仿真 | MuJoCo → ROS 2 Jazzy + Gazebo + MoveIt 2 |
| 协议 | MCP + Somi 机器人语义扩展 |
| LLM | OpenAI 兼容接口 + Ollama |
| 感知 | 仿真真值 → Grounding DINO / SAM / VLM |
| 配置 | Pydantic（Schema 即文档） |
| 包管理 | uv |

---

## 六、面向 20 年的预留设计

20 年内一定会被替换的：模型、通信中间件、编程语言、硬件形态，甚至 MCP 本身。**唯一应该长期稳定的是“数据格式与契约”**。因此预留的核心思路是：**内核尽量薄、格式尽量稳、一切可替换**。

### 6.1 必须现在就做的（成本低、后补代价极高）

| 预留点 | 做法 | 防止的问题 |
| :-- | :-- | :-- |
| **所有文件带 schema 版本** | 每个 yaml/md front-matter 都有 `schema: somi.xxx/v1`，配迁移脚本 | 10 年后旧数据读不了 |
| **协议与传输解耦** | 内部用 Somi 自己的接口描述模型，MCP 只是一种适配器；将来可换 gRPC/新协议 | 被单一协议绑死 |
| **物理量强制带单位与坐标系** | 参数统一 SI 单位 + `frame` 字段，禁止裸数字 | 跨本体迁移出错、事故 |
| **embodiment_id 与来源标注** | 所有经验/参数记录“在哪个身体、哪个模型、什么时间”产生 | “换身”时盲目照搬参数 |
| **原始记录不可丢** | 审计日志与原始感知数据（可配置保留）独立存储、内容哈希寻址 | 未来更强模型想重新学习时无数据 |
| **能力描述与实现分离** | 上层只依赖“能力名 + 契约”，不依赖具体插件 | 换算法/换硬件要改上层 |
| **Guard 独立于 Brain** | 安全层单独进程、单独代码路径，未来可下沉到 MCU/FPGA | 安全被模型升级连带破坏 |
| **身份与签名字段预留** | 插件、经验、宪章都预留 `author` / `signature` 字段 | 将来做信任与分发时要全部重做 |

### 6.2 架构上要留的“插槽”（现在可空实现）

1. **Brain 形态插槽**：今天是 LLM 调工具；未来可能是 VLA 直接输出动作、世界模型做想象推演、多模型协作。Brain 接口只约定“输入任务与观察，输出受 Guard 约束的调用”，不假设是文本模型。
2. **执行频率分层插槽**：预留 `slow`（秒级认知）/ `mid`（10–100Hz 策略）/ `fast`（kHz 控制）三层，今天只用 slow，未来 VLA 进 mid 层，不用重构。
3. **感知表示插槽**：今天是“物体列表 + 坐标”；未来是 3D 场景图、神经场、世界模型隐状态。场景接口设计为可扩展的表示类型而非固定结构。
4. **经验表示插槽**：今天是 Markdown 文本；未来可能是向量、可微分记忆、策略权重。经验文件保留文本主体 + `artifacts` 指针，任何形态都能挂载。
5. **多主体插槽**：数据模型里从一开始就有 `agent_id` / `robot_id` / `human_id`，未来多机器人、多人家庭共享时不用改表结构。
6. **人机交互通道插槽**：文本、语音、手势、AR、脑机接口……接管通道统一抽象为“带优先级的指令源”。
7. **信任分级插槽**：L1–L4 先只实现 L1/L2，但每个调用都带 `trust_level` 与 `risk` 字段。

### 6.3 数据主权与延续性

- **开放格式优先**：Markdown、YAML、JSONL、Parquet、MCAP（录包）、glTF/USD（3D）——都是开放且多实现的格式，Somi 消失后数据依然可读。
- **导出即完整**：`somi export` 一条命令打包全部经验、偏好、宪章与资产，可离线迁移到任何新本体或新系统。
- **本地优先，同步可选**：同步层设计为可插拔（Git、CRDT、端到端加密云），而不是内置某家云。
- **伦理与隐私规则可演进**：Charter 支持分层继承（法规层 > 厂商层 > 家庭层 > 个人层），且只能逐层收紧。

### 6.4 治理与生态延续

- 规范（schema、interface、charter 格式）与参考实现分仓，规范单独版本化，便于第三方实现。
- 尽早写 **RFC 流程**（类似 PEP），格式变更必须有迁移方案。
- 宽松开源协议 + 未来可迁入基金会，避免项目因个人/公司变动而断代。

### 6.5 一句话原则

> **模型会换、硬件会换、协议会换；用户的经验、偏好与安全边界不能丢。**
> Somi 的长期价值 = 稳定的数据契约 + 可替换的一切。
