# 参与贡献

<div align="center">

[English](../../.github/CONTRIBUTING.md) | **简体中文**

</div>

## 开发流程

1. 每个 PR 聚焦一项改动。外部贡献者可先 Fork，维护者可在主仓库创建分支。
2. 从最新的 `main` 创建短期分支，例如 `git switch -c fix/gripper-contact`。
3. 在仓库根目录依次运行 `conda env create -f environment.yml`、`conda activate somi` 和 `make install`。
4. 运行 `make check` 和 `ruff format --check .`。涉及 VX300S 时先运行 `somi asset fetch vx300s`，确保模型测试实际执行。
5. 向 `main` 提交 PR，关联相关 Issue，附测试结果并说明跳过的检查。提交和截图中请移除密钥、私有日志与用户空间数据。
6. 审阅和 CI 通过后优先使用 **Squash and merge**。PR 标题遵循下方提交规范。确认其他 PR 不再依赖已合并的开发分支后清理该分支。

## 分支命名

用小写英文、一个斜杠和短横线，建议不超过 30 个字符。名称描述工作内容，开始开发时再创建分支。

| 用途 | 示例 |
|---|---|
| 功能与修复 | `feat/body-model`、`fix/gripper-contact` |
| 仿真与探索实验 | `sim/relay-cart`、`exp/wrist-vision` |
| 日常维护 | `docs/quickstart`、`test/reachability`、`perf/rendering`、`refactor/runtime` |
| 自动依赖更新 | `deps/ci-<摘要>`、`deps/python-<摘要>` |
| 版本准备与紧急修复 | `release/0.1`、`hotfix/guard` |

日常开发统一合入 `main`。需要并行维护多个版本时再建立发布分支。正式发布使用语义化版本标签，例如 `v0.1.0-alpha`，并维护[变更日志](../../CHANGELOG.md)。

## 提交信息（Conventional Commits）

```text
feat(guard): 支持工作空间禁区校验
fix(hal): 修复 MuJoCo 夹爪力单位
```

## 核心原则（Review 必查）

- **单一出口**：一切动作经 Arbiter → Guard → Backend，插件不得直接操作后端。
- **单位与坐标系**：物理量禁止裸数字。
- **格式带版本**：每个文件含 `schema: somi.<kind>/v<N>`。
- **安全层不调用模型**：`somi.safety.guard`、`somi.safety.arbiter` 中禁止调用 LLM。
- **类型完备**：`src/somi` 需通过 `mypy --strict`。

## 文档与多语言

- 以英文为准，中文文档统一维护在 [docs/zh-CN/](README.md)。
- 修改英文文档时同步中文，或创建 `docs-i18n` issue。
- 命令行文案位于 `src/somi/i18n/locales/*.json`，先在 `en.json` 添加键。

## 规范 / 格式变更

涉及 `interface.yaml`、`charter.yaml`、经验文件格式或能力词汇的改动需先提交 [RFC](../rfcs/README.md)。

## 许可

贡献即同意以 Apache-2.0 发布。

## 运行时架构边界

- 可替换功能优先放进插件。增加核心职责或基础依赖时，在 PR 中说明必要性。动作必须经过权限、仲裁、安全检查与审计。
- 核心、安全层、契约和 SDK 禁止直接导入具体插件或 CLI。通过契约和工厂注入实现。默认大脑仅在需要时从 Somi 安装包声明的入口加载。修改入口后应刷新可编辑安装。
- 使用 `SomiRuntime.build(space_dir=path, body=driver, minimal=True)` 验证独立驱动。最小模式不装配大脑、记忆、经验工具或感知服务。驱动要求额外能力时须明确拒绝启动。
- 提交前运行 `pytest -q tests/architecture`。独立的 architecture 检查还会在干净环境安装基础 wheel，离线验证动作、越界拒绝、人工接管、审计和关闭。新增可选服务时应补充回归测试。

## 核心边界与发布检查

移除该功能后，宿主还能安全加载插件、管理机器人和执行任务吗？若能，优先做成可替换实现。
共用数据格式放入契约，新增核心职责需在 PR 说明理由。权限、仲裁和审计始终生效。
界面只使用设备声明的工具和信号。用另一种设备验证缺失、撤权、部分失败及清理。禁止通过重发动作验证执行结果。

运行 `pytest -q tests/architecture`。在仓库外的基础 wheel 环境用 `python -I` 分别运行
`scripts/check_minimal.py`、`scripts/check_device.py` 和 `scripts/check_extension.py`。
提交前运行 `python scripts/check_public_tree.py`，推送前核对目标，将 BASE 换成已核实的远端基准提交，
检查 `git log -p BASE..HEAD` 并执行 `python scripts/check_public_tree.py --range BASE..HEAD`。
脚本扫描各次提交的文件快照和说明，包括后来被删除的内容。作者信息和二进制资产仍需人工核查。

## 目录约定

内置插件统一放在 [src/somi/plugins](../../src/somi/plugins/README.md)。
清单、工厂和实现放在同一个插件包中，每级 Python 包都有 `__init__.py`。
驱动、仿真器和场景分别放入 drivers、simulators 和 scenes。第三方模型下载到本地资产目录，不随 wheel 发布。
外部插件通过 `somi.sdk` 导入。在仓库外测试安装包，并在源码根目录运行
`python scripts/check_wheel.py PATH_TO_WHEEL` 核对包内容。
