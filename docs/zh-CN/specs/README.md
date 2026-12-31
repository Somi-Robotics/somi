# 规范（v0.1 草案）

[English](../../en/specs/README.md) | **简体中文**

| 规范 | Schema 标识 | 存放位置 | 状态 |
| :-- | :-- | :-- | :-- |
| [插件依赖与文件](plugins.md) | `somi.plugin/v2` | `plugin.yaml` | 草案 |
| 接口描述 | `somi.interface/v1` | `src/somi/plugins/**/interface.yaml` | 草案 |
| 静态身体描述 | `somi.body/v1` | `src/somi/plugins/drivers/*/body.yaml` | 草案 |
| 安全宪章 | `somi.charter/v1` | `somi_space/charter.yaml` | 草案 |
| 主题经验知识库 | `somi.topic/v1` | `somi_space/experience/*.md` | 草案 |
| 轨迹回放缓存 | `somi.experience/v1` | `somi_space/cache/trajectories/*.md` | 草案 |
| 记忆笔记 | `somi.memory/v1` | `somi_space/memory/*.md` | 草案 |
| Vault 配置 | `somi.vault/v1` | `somi_space/somi.yaml` | 草案 |

示例见 [src/somi/templates/workspace/](../../../src/somi/templates/workspace/)。

## 机器人实例与任务身份

`somi.yaml` 的新增顶层字段都是可选项。示例为左臂配置。

```yaml
robot_id: arm_left
world_id: bench
mount_pose:
  xyz_m: [0, 0, 0]
  rpy_rad: [0, 0, 0]
```

- `embodiment_id` 表示本体类型。实例由 `world_id` 和 `robot_id` 共同定位，名称支持英文字母、数字、下划线和短横线。默认世界为 `local`。
- 省略 `robot_id` 或使用 `auto` 时，根据 Vault 绝对路径和本体类型派生 ID。移动目录会改变它。同一目录启动同型号的多个实例时须分别指定 ID，可在 `SomiRuntime.build` 传入 `robot_id` 和 `world_id` 覆盖配置。
- `mount_pose` 表示基座在世界中的静态位姿。平移为米，滚转、俯仰、偏航为弧度，默认全零。现阶段仅记录元数据，工具继续使用 `base_link`。相同世界 ID 不会连接物理仿真。
- 一次用户任务使用一个 `task_id`，一次执行使用一个 `run_id`。缓存尝试与同轮模型回退共享这两个 ID，审计中的 source 区分阶段。人工微调沿用任务 ID 并生成新的运行 ID。程序调用可使用 `with rt.identity.run(task_id="handover") as ids:`，同一任务的不同机器人分别进入自己的作用域。独立调用 `reflect_and_save` 时传入 `ids=ids`。
- `get_body_state`、审计事件、运行记录、经验版本来源和轨迹携带这四项身份。共享经验的适用性仍由 scope 判断。轨迹匹配本体、机器人和世界。缺少实例身份的旧轨迹仅在自动 ID、local 世界、零安装位姿下沿用，其他配置需重新生成并审阅。
