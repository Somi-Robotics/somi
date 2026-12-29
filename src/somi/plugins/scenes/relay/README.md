# Somi Relay · MuJoCo 模型资产

在 Somi 项目根目录、已安装 MuJoCo 的 Python 环境下运行。完整下载约 43 MB。仅运行单臂示例时可用 `somi asset fetch vx300s`，仅下载 G1 时用 `somi asset fetch g1`，已有文件离线核对。脚本核对固定上游版本的 Git blob ID，遇到本地修改会停止，定制模型请另存。

```bash
somi asset fetch all
python -m somi.plugins.scenes.relay.check_assets
python -m somi.plugins.scenes.relay.fixture > /tmp/somi-relay-bench.xml
python -m mujoco.viewer --mjcf=/tmp/somi-relay-bench.xml
```

[Menagerie 固定版本](https://github.com/google-deepmind/mujoco_menagerie/tree/0b8773ab17a2472e819ac366cd9f73d4df352435) 的两个模型各自采用 BSD-3-Clause。原始文件、预览图和许可证保存在本地 assets/menagerie/，由 Git 忽略。再分发时保留各自的版权声明、条件与免责声明。

| 资产 | 本地入口 | 适配边界 |
|---|---|---|
| [ViperX 300S](https://github.com/google-deepmind/mujoco_menagerie/tree/0b8773ab17a2472e819ac366cd9f73d4df352435/trossen_vx300s) | assets/menagerie/trossen_vx300s/scene.xml | 六轴加双指，已独立命名两份，需腕部相机和控制适配 |
| [Unitree G1](https://github.com/google-deepmind/mujoco_menagerie/tree/0b8773ab17a2472e819ac366cd9f73d4df352435/unitree_g1) | assets/menagerie/unitree_g1/scene_with_hands.xml | 原始全身模型，派生版已固定骨盆，待验证指尖接触。腰偏航 ±2.618 rad，拟用相对基座 −90° 至 +90° 两个工位，另验臂展和碰撞 |
| 自制静态装配台 | fixture.py | 48 段切向壁，5 mm 实底，80 mm 内深。30 × 120 mm 圆柱。`bench(34)` 默认示例，可改用 31 或 40 mm 内径 生成 XML |
| 托盘车 | assemble.py 平面驱动 | S 弯预设轨迹，未建轮地驱动 |

检查覆盖上游三个场景的编译与单步，以及三档内径下分开放置和预对中自由下落各一秒后的柱底高度，容差 0.5 mm。未验证主动插入、受阻退出、机器人抓持或轮地动力学。两套原始模型均无机载相机。

## 固定半身 G1 与四机弯道布局

从项目根目录运行，三种启动方式均以自由相机展示全景，可直接拖动和缩放，G1 面向来车方向。查看器中用方括号键切换固定相机，overview 仅用于展示，head_rgbd 为头部位置的模拟相机。

```bash
python -m somi.plugins.scenes.relay.assemble
python -m somi.plugins.scenes.relay.assemble --drive
python -m somi.plugins.scenes.relay.assemble --parked
python -m somi.plugins.scenes.relay.assemble --check
```

![装配位](overview.png)
![停车位第一人称](head_view.png)

生成时删除腿部子树、腿部电机与浮动关节，固定骨盆，保留腰、双臂和双手。基座偏航 +90°，启动时腰偏航 +90°，朝向小车。目标工位对应腰偏航 −90°。六个末节触点和相机安装位置待标定。两个 ViperX 共用模型来源，各自有独立名称前缀。原始资产不修改。可用 --xml 导出含本机绝对资源路径的中位几何，启动姿态由 load() 设置。

默认入口为散件装配位，--parked 为预置停车位。--drive 从起点预装载，等待一秒后沿黄线间的 S 弯行驶 14 秒，再保持驻车。小车没有传感器，平面位置伺服按仿真时间接收参考轨迹，车轮仅作外观。白尾橙头方便辨别方向。未接入视觉引导、真实轮地驱动、主动抓持或转身。

![两端与机载视角](views.png)

上排为两处总览，中排为 arm_left__dock 与 arm_right__dock 观察终点，下排为 head_rgbd 观察起点及停车载荷。相机固定在机械臂基座支杆与 G1 头部位置。画面可见性尚未验证连续定位精度。--check 在两种初态各检查一秒接触，再跑载货路线，按 10 ms 采样整车矩形投影与底座净距、倾斜与滑移，并检查末段驻停。仿真真值仅用于判分。

## 渲染性能

默认使用 `--quality fast`，关闭灯光投影。需要阴影时选择 `--quality balanced`（1024）或 `--quality high`（4096）。三档离屏抗锯齿采样分别为 0、2、4，窗口抗锯齿由查看器管理。所有模式共用标线网格、机器人模型、碰撞设置及 0.5 ms 物理步长。改变光照会改变相机像素，视觉对照实验应固定画质。

行驶模式按单调时钟累计物理步数。每次最多补算 0.25 秒，长时间卡顿后仿真会落后于墙钟。运行中的窗口需关闭重启才能应用新设置。

## 机载视觉行车许可实验

在仓库根目录运行 `python -m somi.plugins.scenes.relay.guidance`。需要两套模型和可用的离屏渲染环境。脚本分别验证预置载荷正常驶入和第 7 秒起切断全部观测。装载区、停靠区和头部相机按 5 Hz 仿真时间轮询，使用相机标定及已知托盘高度反投影两条色标。单次失去有效观测即减速，连续失联超过 420 毫秒锁定停车。控制器以标称曲线为参考，视觉只决定速度许可，不修正横向偏差。当前仿真使用已知相机外参，不验证真实标定、网络传输或墙钟实时性。

## 四机连续物理接力

```bash
somi demo run relay
somi demo run relay --gui
```

需 VX300S 和 G1 资产以及离屏渲染。全程使用同一份仿真状态，两个零件是独立自由刚体。左臂放筒后用机载相机测量红色筒口，右臂据此将 30 mm 圆柱插入内径 34 mm 的筒，确认落底再运行视觉许可运输。到站后固定半身的双手从外壁同时夹取，腰部转身，头部画面复核背盘，再松手、撤离并检查支撑。仿真时间步 0.5 ms，完整运行可能需要数分钟。

### 使用模型协调

```bash
somi demo run relay --llm --model flash --max-turns 100
```

需要模型配置，在线调用可能产生费用。默认只给装配与背放目标。一个模型可以查询各机状态并选择工位技能，仿真在等待回复时暂停。脚本与模型共用四个 Runtime、同一条进程内总线和本机仲裁。每台机器在自己的 `audit/session.jsonl` 中记录同一任务 ID。模型模式没有脚本兜底，模型自报完成不能通过物理验收。自定义 `--task` 不改变判分目标。

取料位、工位几何、安装外参和车辆路线预先标定。驱动 `relay_cart` 和 `relay_g1` 仅供共享场景装配。底层轨迹由本地控制器执行。相机许可由各机运行时检查，工位间在同一进程内传递测量。接触和终态检查使用模拟器数据，不向模型提供全局相机。中断动作后需重建仿真。未验证任意摆放、多脑协商或实机。GUI 中可用 `--hold-seconds 3` 在结束后延迟关闭。
