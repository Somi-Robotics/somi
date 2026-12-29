<div align="center">

<img src="../assets/somi_logo.svg" alt="Somi Robotics" width="96" />

# Somi Robotics

让任何强大的大脑，安全地拥有任何身体。

[English](../../README.md) | **简体中文**

</div>

Somi 是一个**本地优先、接口自描述、模型不可信假设**的开放具身智能运行时与插件生态，融合 **ROS 2** 的解耦与确定性和 **Obsidian** 的本地文件与低门槛插件生态。

- 🧠 **能力现场生长**：硬件与算法以自描述接口暴露“我能做什么、参数是什么、限制是什么”，大模型读懂后现场组合调用完成任务，无需预写任务代码。
- 🛡️ **安全不依赖模型**：所有调用必经独立的 Guard 与控制权仲裁，人类永远拥有最高抢占权。
- 📂 **文件即灵魂**：接口、宪章、经验、偏好均为本地可读的 Markdown / YAML，可 Git 管理、跨本体迁移。
- 🔌 **换身、换脑，不换魂**：Driver / Capability / Brain 都是插件，经验永远属于你。

> [!WARNING]
> 当前处于 **Phase 1（仿真原型，验收中）**，API 与文件格式可能随时变化，请勿用于真机。

## 架构

```text
L5 交互层        CLI / TUI · 人工接管 · 经验审阅
L4 认知层        Brain(LLM) · 经验引擎 · 轨迹缓存
L3 接口与契约    能力注册表 · 运行时绑定契约 · MCP Tool Server
L2 安全与仲裁    Guard · 仲裁(Human > Guard > Cache > Brain) · 审计
L1 执行与控制    Driver / Capability · Controller · 后端(MuJoCo → ROS 2 → 真机)
                 （可选 SomiBus 支持多机器人节点发现与路由）
横切基础模型     Embodiment Model · Spatial Model（局部优先） · 最小 World Model
```

详见 [架构说明](architecture/README.md)。

## 快速开始

在仓库根目录执行 `python -m pip install "."` 安装基础 CLI 和运行时，可接入外部驱动。使用内置仿真、模型和 TUI 全套功能时，执行 `python -m pip install ".[all]"`。也可单独选用 `.[mujoco]`、`.[llm]` 或 `.[tui]`。下方 Conda 方案使用 `.[dev]`，包含这三项和开发工具。MCP 仍单独选装。

使用 Python 3.10+，推荐 Conda。Linux 已完成本地测试。原生 Windows 和 macOS 处于实验支持阶段，桌面窗口仍待实机验证。

运行 `somi doctor` 检查图形配置。该命令不会打开窗口。若误用了 Linux 的图形环境变量，在 macOS 运行 `unset MUJOCO_GL`，在 PowerShell 运行 `Remove-Item Env:MUJOCO_GL`。Windows CI 的 OpenGL 探测失败时，任务摘要会列出跳过的渲染测试。macOS 托管检查暂时停用。

```bash
conda env create -f environment.yml
conda activate somi
make check                  # 代码检查 + 类型检查 + 测试（Linux/macOS）
somi --lang zh-CN version   # 切换命令行语言（或设置 SOMI_LANG=zh-CN）
```

在没有 `make` 的环境（如 Windows PowerShell）中，可直接依次运行 `ruff check .`、`mypy` 与 `pytest`。

平台说明：
- **macOS（`--gui`）**：MuJoCo 被动窗口需要通过 `mjpython` 启动。Somi 在检测到 `--gui` 且当前环境包含 `mjpython` 时会自动转发运行，也可以手动执行 `mjpython -m somi.cli.main ... --gui`。macOS 上请勿设置 `MUJOCO_GL=egl` 或 `osmesa`。
- **Windows**：建议使用 Windows Terminal / PowerShell 运行 `somi tui`。在有显卡驱动的桌面环境可直接 `--gui`（原生 WGL），请勿设置 `MUJOCO_GL=egl` 或 `osmesa`。

## 统一命令与演示

安装后可在任意目录运行。笛卡尔臂无需密钥或额外资产，默认 VX300S 需先下载模型。wheel 安装使用 `$SOMI_HOME/assets/menagerie`（默认 `~/.somi/assets/menagerie`），可编辑安装沿用源码的 Relay vendor 目录。

```bash
somi doctor
somi robot list
somi plugin list
somi demo run pick_place --body cartesian
somi asset fetch vx300s
somi demo run pick_place --body vx300s
somi demo run dual_handover --gui
```

桌面环境可加 `--gui`，无窗口 Linux 环境可设置 `MUJOCO_GL=egl` 或 `osmesa`（需相应驱动或库）。用 `somi asset fetch all` 获取两套模型。独立示例保留在 `examples/`。

运行大模型抓放示例（按 `.env.example` 配置模型服务）：

```bash
# Linux / macOS
somi demo run pick_place --llm --body vx300s --vision --no-task-hints --space "$(mktemp -d)/space"

# Windows PowerShell
somi demo run pick_place --llm --body vx300s --vision --no-task-hints --space "$env:TEMP\somi_clean"
```

### 界面和服务插件

CLI 负责创建和关闭会话。随包提供的 `tui` 界面插件在启动时加载 Textual。界面需要 `tui` 可选依赖，内置仿真另需 `mujoco`。目前只有内置界面可以接收运行中的机器人会话。

```bash
somi plugin info tui
somi plugin doctor tui
somi plugin disable tui
somi plugin enable tui
somi tui --body cartesian
```

开关对当前 Somi 用户目录下的新启动生效，不会停止运行中的机器人，也不会给外部服务授权。停用 `body_history` 后，依赖历史调速的配方会在运动前被拒绝，普通配方仍可使用。睡眠服务保留独立开关，默认关闭。`somi plugin uninstall ID` 仅卸载用户安装的插件。静态诊断只检查声明、文件和声明的依赖，不启动插件。

## 本地 Studio

```bash
python -m pip install -e ".[studio,mujoco]"
somi asset fetch vx300s
somi studio
somi studio --body cartesian
somi studio --scene relay
```

每次选一条启动命令。默认打开双臂仿真，也可以用 `--body ID` 或 `--scene ID` 二选一。四机 Relay 需另备资产，见 `somi asset list`。只展示数值的设备可用基础安装，无需 MuJoCo。使用 `--no-open` 可手动打开终端打印的完整链接。链接包含临时访问凭据，请勿分享。终端按 Ctrl+C 停止服务。

输入 `/state` 查询状态，或用 `/move arm_left 0.18 0.15 0.24` 移动左臂（本机基座坐标系，单位米）。同一时间只有一个标签页能控制。控制页心跳中断 6 秒时，系统会中断进行中的任务并接管双臂。会话分组共享同一个仿真，消息仅在内存保留，每条任务独立执行。

默认关闭在线模型。安装 `llm` 可选依赖并配置密钥后，用 `somi studio --model flash` 开启自然语言任务。任务与工具上下文会发送给模型服务，可能产生费用。

## 相机权限与双腕巡看

```bash
somi demo run wrist_survey
somi studio --scene wrist_survey
somi tui --scene dual_handover --cameras arm_left=wrist_cam --cameras arm_right=none
```

巡看会依次移动仿真双臂，按各自的基座坐标系汇总颜色与深度估计。此场景默认只允许机器人读取垂直视场 100° 的腕部相机。全景仅供人查看。

Studio 中打开「感知权限」，或在 TUI 输入 `/cameras arm_left=wrist_cam,side_cam`。使用 `none` 屏蔽该臂全部相机，`all` 恢复。启动时可重复使用 `--cameras` 分别配置多台机器人。变更只在本次会话生效并写入审计。已交付的观测无法撤回，共享协调模型仍可利用另一臂提供的信息。Studio 中 `/look` 原地观察，`/survey` 移动巡看。

用 `--signals arm_left=joints,gripper` 或 TUI 的 `/signals arm_left=none` 限制本体读数。可选组为 `end_effector`、`joints`、`gripper`，也可在 Studio 的「感知权限」逐台切换。权限过滤观测及部分动作回执，安全检查、故障反馈和操作员界面保留访问能力，其他工具仍可能间接透露状态。

拖动 Studio 秒数旁的滑条可检查最近约两分钟的仿真历史。回放只读，现场任务继续运行，仍可接管。回到实时后才能下发新任务。可选设置 `SOMI_OVERLAP_OBSERVATION=1`，让模型在单次移动期间用一轮预算选择下一次观测。默认关闭，启用后模型调用可能产生费用。

## 四机接力与离线学习

安装 VX300S 和 G1 资产后运行 `somi demo run relay --gui`。脚本使用标定取料位，右臂根据左臂拍到的筒口插装，小车在预设路线获得同伴视觉许可后行驶，停稳后由半身机器人双手接力。[场景和限制](../../src/somi/plugins/scenes/relay/README.md)

配置模型密钥后可运行 `somi demo run relay --llm --model flash --max-turns 100`。一个模型通过本地总线选择四台机器人的工位技能，每台机器人独立仲裁并记录同一任务 ID。仿真根据接触、装配和支撑情况判分。在线调用可能产生费用。

运行 `somi demo run relay_learning` 可离线比较不同选相机策略。可选服务 `rl` 提供表格 Q 学习，`dream` 用观测到的状态转移做虚拟推演。只有显式调用才运行，无需模型密钥，输出的候选策略未经验证，不会自动执行。可用 `somi plugin disable dream` 停用，`somi plugin enable dream` 恢复。[输入格式](../../src/somi/plugins/learning/README.md)

## 工作空间

```bash
somi space info
somi space path
somi space list
somi space create research
somi space use research
somi space use --reset
```

创建空间后仍沿用原空间。`use` 将名称保存到 `~/.somi/config.yaml`，下次启动生效。`--reset` 恢复自动选择。优先级依次为 `--space PATH`、`SOMI_SPACE`、已保存的选择、可编辑安装源码目录中已有的 `somi_space/`、`~/.somi/spaces/default`。也可用 `somi init ./my-space` 初始化独立项目。双臂运行记录按机器人存放在所选空间的 `scenes/dual_handover/` 下。

设置 `SOMI_HOME` 可隔离用户目录并停用源码目录回退。模型配置优先使用环境变量。配置文件按 `SOMI_ENV_FILE`、`~/.somi/.env`、可编辑安装源码目录的 `.env` 顺序只读取一份。建议覆盖路径时使用绝对路径，避免受启动目录影响。

## 模型选择与界面语言

在`somi space info` 显示的 `.env` 中配置服务地址和密钥，或导出环境变量。以下别名只选择模型，沿用当前 OpenAI 兼容服务的连接与密钥。请确认服务提供相应模型。

```bash
somi model list
somi model info flash
somi demo run dual_handover --llm --model flash --gui
somi tui --scene dual_handover --model pro --lang zh-CN --gui
```

模型优先级从高到低为 `--model`（简写 `-m`）、环境变量 `SOMI_LLM_MODEL`、`somi model use` 保存的默认值、`.env` 与内置默认值。别名 `flash` 和 `pro` 分别对应 `deepseek-flash` 和 `deepseek-v4-pro`。

用 `somi model alias fast provider/model-id` 添加别名，`somi model use fast` 设置默认值，`somi model use --reset` 清除默认值。配置写入 `$SOMI_HOME/models.json`（默认 `~/.somi/models.json`），不保存密钥。`somi model test flash` 会发送一次可能计费的短请求。

在 TUI 中按 F1 查看命令，F6 切换中英文，F8 显示或隐藏侧栏。输入 `/` 后用 ↑↓ 选择、Tab 补全、Enter 确认。`/model` 查看当前模型，`/model pro` 在任务空闲时切换，仅影响本次会话。用 `/lang en` 或 `/lang zh-CN` 指定语言，启动默认语言可通过 `SOMI_LANG` 设置。界面切换保留原始消息和插件数据。

## 统一基准测试

前三条命令可在安装 MuJoCo 后离线使用。单臂基准用笛卡尔机械臂脚本读取仿真位置，红块初始位置在两个水平轴各扰动最多 35 mm，放置后连续 300 ms 检查托盘支撑、投影边界和稳定性。可用 `--fixed` 关闭扰动。该指标衡量脚本重复性。其他实验需 VX300S 资产。报告默认写入 `~/.somi/benchmarks`，可通过 SOMI_HOME 更改。使用自定义输出目录时，给 report 传入目录或报告文件。原有 `somi demo test` 继续可用。

```bash
somi benchmark list
somi benchmark run manipulation --runs 5 --seed 100
somi benchmark report --json
somi benchmark run handover --fixed
somi benchmark run embodiment --fixed
somi benchmark run local_handover
```

### 身体历史调速对照

运行 `somi benchmark run history_speed --runs 12 --seed 8100` 即可离线比较常速（0.30）、历史调速和固定低速（0.15）。三组采用相同的 X 轴位移（60–90 mm，`--fixed` 固定为 75 mm）。每组先预热 3 次，预热不计分。每次重建仿真，仅延续同组反馈。四种条件为正常、X 轴伺服零偏 −12 mm、腕部质量与惯量翻倍、X 轴伺服增益降至 35%。PASS 表示数据完整且历史匹配。请看 `hits` 判断动作结束时三维误差在 16 mm 内的次数，并对比结束时与保持 300 ms 后的平均误差。仿真耗时不含保持时间。仅测空夹爪定位。

## 单臂视觉泛化

需要 VX300S 资产。每个种子选择红块边长（44、50 或 56 mm），同时改变方块和托盘的水平位置（各轴 ±20 mm）及偏航（分别 ±0.35 和 ±0.45 rad）。离线脚本使用顶视相机和夹爪反馈，仿真独立检查 300 ms 内的完整投影、支撑和稳定性。模型是否终答、是否明确声明成功、物理结果分别记录。每次均在无历史笔记的独立空间运行，不回放缓存。正式留出实验应更换未见种子。

```bash
somi benchmark run generalization --seed 500 --runs 3
somi benchmark report
```

报告分开统计流程完成与物理成败。只有明确声明成功或失败且有物理判分的轮次才参与误报、漏报统计。达到轮次上限仍可能有物理结果，未判分的轮次计入未知。

追加 `--model flash --max-turns 40` 会启用可能计费的无步骤提示模型实验。使用 `--fixed` 可恢复原始布局。

经验对照命令为 `somi benchmark compare experience --suite generalization --model flash --runs 2 --seed 500 --max-turns 40`。这会启动 **4 次可能计费的模型任务**。源工作空间的 `experience/grasping.md` 需有人工批准的通用或 VX300S 抓取经验。两组收到相同检索指令，按布局交替先后顺序。`reviewed_with_hits` 统计实际检索命中的经验组轮次，`physical_pairs` 按配对统计物理结果，缺失测量不计胜负。开跑前生成的 `schedule.json` 固定布局和顺序，便于复现。独立盲测仍需另行保管未见布局。

模型报告的 `claim_kinds` 区分明确判断、主动表示不确定、格式无效、空回复和轮次耗尽。`review_candidates` 将同类失败按种子和组别汇总，给出待复核的抓取、放置或终答建议。建议仅保存在实验报告中，不能直接证明失败原因，也不会自动进入经验库。

单臂 v2 对照要求已审抓取条目标明 `task_kind=pick_place` 和 `object_shape=cube`，身体范围为通用或 VX300S。旧条目仍保留，缺少标签时不参加本对照。多次确认抓取后会提示复核。终答格式无效或成功声明缺少释放后的空爪和位置证据时，可用剩余轮次中的一轮进行无工具复核。60 mm 水平中心距离只用于本场景的视觉初筛，最终仍由独立物理判分决定。

## 离线睡眠复盘

默认关闭。开启后，每批单臂泛化实验结束时执行一次本地规则分析，不轮询、不调用模型、不改经验库。手动复盘需保留原始报告及同目录的逐轮审计。开关对当前 Somi 用户目录生效，设置 SOMI_SLEEP=off 可在当前进程强制关闭。此开关仅控制复盘，主动启动模型任务仍可能计费。

```bash
somi sleep status
somi sleep on
somi sleep run /path/to/report.json
somi sleep off
```

如需 TUI 空闲复盘，在任务开始前执行 `somi sleep on --idle-after 300`。首版仅支持独占仿真世界的单台 VX300S。连续空闲达到设定秒数、关节静止、夹爪无接触、没有预约或接管时，才读取刚结束任务的审计片段。每次最多读取 16 MiB，10 秒协作式超时。新任务或接管会取消复盘。使用 `somi sleep wake` 放弃当前等待或正在进行的 TUI 复盘，`somi sleep report` 查看最近一份已发布结果。每个 Somi 用户目录只保留最新一份 TUI 结果。复盘不调用模型，前台模型任务仍可能计费。

## 用左腕相机观察右夹爪

~~~bash
somi demo run peer_observation --gui
somi benchmark run embodiment
~~~

这个离线实验使用 VX300S 仿真资产。只有左臂处理图像，根据右夹爪专用工装上的三个彩色标记估计夹爪位置和偏航。两臂使用明确标定的局部变换，在同一仿真步核对右臂本体反馈。观测结果只供比较，不会修改运动指令或标定。

每批包含 3 次固定姿态和 12 次扰动，使用 `--fixed` 可只跑固定姿态。JSON 报告保留拒绝样本、异常输入、模拟偏差与配对误差。仿真相机和安装条件均经过理想化，结果不能代表硬件精度。

## 局部平台顺序交接

~~~bash
somi demo run local_handover --gui
somi benchmark run local_handover
~~~

两臂分别通过顶视相机测量带方向标记的交接板。左臂放下红块，退出预约区，右臂复察后再抓取。离线测试覆盖右工位和平台的三组角度，由独立判分器核对支撑顺序、对齐误差与最终落盘。原来的 dual_handover 仍是空中交接。

## 双臂接力基准测试

```bash
somi benchmark run handover --fixed
somi benchmark run handover --runs 10 --seed 100
somi benchmark run handover --model flash --runs 10 --seed 100
somi benchmark compare experience --model flash --runs 10 --seed 100
```

模型测试报告的 `context_by_turn` 逐轮记录消息和工具定义的 UTF-8 字节数，以及服务商返回的 Token 和缓存统计。`retrieved_experience` 记录检索返回的经验条目与版本。可选参数 `--compact-history` 按机器人、工具和相机分别保留最近两轮完整观测，将更早的成功观测缩成摘要。此实验选项同时作用于两个对照组，可能降低前缀缓存命中率或丢失有用细节。评估时请同时核对物理判分和实际用量。

前两条离线运行。**后两条会调用模型，可能产生费用。** 每轮重新建立仿真和隔离空间。方块和托盘在水平两轴各随机偏移最多 15 mm，偏航各变化最多 15°。`--fixed` 使用原布局，`--seed N --runs 1` 复现第 N 号布局。种子只控制布局。无窗口 Linux 可按驱动情况设置 `MUJOCO_GL=egl`。

`--model` 直接启用指定模型，`--llm` 使用默认模型，每轮默认最多 40 次决策。`--compare` 在同一布局下交替先后顺序，分别运行空白组和经验组，实际轮数翻倍。经验组可检索 `<space>/scenes/dual_handover/{arm_left,arm_right}/experience` 内经人工批准的 reviewed 或 verified 条目，检索结果可能发给模型服务。没有已批准经验时停止对照。报告统计检索调用次数，无法据此确认模型采纳了经验。

判分器检查方块中心高于 130 mm 时左臂、双臂、右臂依次双指接触。再推进 300 ms 仿真，检查是否松爪、平稳贴盘、完整落在边界内、中心误差小于 25 mm、相对正方形托盘任一边的角度误差小于 5°。模型结束对话与物理判分分别记录。任一轮失败则退出码非零。报告和每臂审计保存在 `$SOMI_HOME/benchmarks/dual_handover/` 或 `--output DIR`，未返回的 Token 用量记为 null。报告可能含本地经验与审计，请勿直接公开。

协议 `dual_handover/v3` 逐步检查最后 100 ms 的速度。目标达成率 `goal_rate`、流程通过率 `process_rate` 和未知率 `unknown_rate` 以全部运行为分母，流程通过还要求正常结束。`physical_rate` 与 `success_rate` 只统计已判定样本。`false_success_rate` 的分母是裁判有结论且模型明确用 JSON 声称成功的次数。传感器复察能发现仍在持物或明显偏离，单帧图像无法证明稳定支撑。

默认双臂模型演示在交接、释放、撤离后，若两爪均复查为空、顶视位置和姿态符合预期，会切换到仅能作答的终答轮。最后一轮若已释放并撤离，可直接报告不确定性。总轮数不增加，自定义任务沿用原工具循环。配对实验要求两组先检索相同主题。`retrieved_before_close` 记录右臂闭合前命中的已审抓取经验版本，`handover_confirmation` 记录左臂松手前右臂是否确认持物。仅可比配对计入差异统计，行为变化本身无法证明因果。

## 双臂交互

```bash
somi tui --scene dual_handover --gui
```

先按上面的命令下载 VX300S 资产。两台机械臂共用一个 MuJoCo 窗口，自然语言任务需要配置模型服务。用 `/robots` 查看成员，`/focus arm_right` 选中右臂。F2 接管选中的机械臂并暂停协作任务，`/takeover all` 接管双臂。F3 交还控制权。等待原任务取消后，输入 `/resume` 再下达新指令，系统不会自动重放中断动作。

## 外部插件（无需修改内核）

只运行可信插件。检查与安装静态读取文件，启动时才解析 Python 模块并以当前用户权限执行。此机制没有进程隔离。可在 `plugin.yaml` 的 `robots[].capabilities` 声明额外能力 ID。能力工厂接收 `backend=` 参数，返回的处理函数必须与接口工具一一对应。

```bash
somi plugin create my_robot --dir /tmp/plugins
somi plugin check /tmp/plugins/my_robot
somi plugin install /tmp/plugins/my_robot
somi robot info my_robot
somi demo run my_robot_demo
```

## 审阅经验和轨迹

在 `somi run` 或 `somi tui` 中输入 `/pending` 查看候选经验和待审动作。重启后仍可按 ID 审阅。

| 命令 | 用途 |
|---|---|
| `/approve grasping/grip` | 审批指定主题下的经验，重名时必须带主题 |
| `/approve all` | 批准全部待审经验，轨迹需要单独审批 |
| `/caches` | 查看轨迹 ID、任务、本体和状态 |
| `/approve cache:ID` | 将 ID 换成列表中的值，批准这条轨迹 |
| `/reject cache:ID` | 拒绝草稿或撤销已审轨迹 |
| `/reject grasping/grip` | 停用指定经验 |

经验保存在 `experience/`，可回放的草稿在 `cache/trajectories/`。
`audit/runs.jsonl` 记录工具参数、返回值和任务摘要，可能包含私人信息。
模型无法写入验证计数。独立评估程序可通过 Python 接口 `ExperienceEngine.record_evidence`
提交当前已审版本的运行结果。三个不同运行 ID 的成功记录且无失败时升级为 verified。
失败后暂停检索并重新送审，修改经验正文后新版本从零计数。
该接口依赖调用方提供真实结果，当前没有自动判定任意任务成功的验证器。

## 目录

```text
src/somi/
  core/               运行时、会话、权限、总线、审计与插件管理
  safety/             控制权仲裁、宪章与安全检查
  contracts/          身体、工具、控制、记忆与评价契约
  sdk/                第三方开发入口
  common/             几何与空间变换
  plugins/            内置插件包及其清单
  cli/ i18n/          命令行与本地化
  templates/workspace/  用户本地 Vault 模板
assets/menagerie/     源码环境按需下载的模型（Git 忽略）
docs/en, docs/zh-CN   文档（以英文为准）
docs/rfcs/            规范变更提案
tests/                测试
```

## 路线图

| 阶段 | 内容 | 状态 |
| :-- | :-- | :-- |
| 0 | 骨架、规范 v0.1、MuJoCo 抓放场景 | ✅ |
| 1 | MVP 闭环：接口 → LLM → Guard → 接管 → 经验 | 🚧 |
| 2 | 第二本体、通信总线、插件化、权限与隐私 | ⏳ |
| 3 | 真机、开发者工具、社区 | ⏳ |

## 参与贡献

请阅读 [贡献指南](CONTRIBUTING.md) 与 [行为准则](CODE_OF_CONDUCT.md)。安全漏洞请按 [安全策略](SECURITY.md) 私下报告。

## 许可证

[Apache License 2.0](../../LICENSE) © 2026 Somi Robotics Contributors
