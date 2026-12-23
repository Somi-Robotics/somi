# 参与贡献

[English](../../.github/CONTRIBUTING.md) | **简体中文**

## 开发流程

1. Fork 并创建分支：`feat/…`、`fix/…`、`docs/…`
2. 环境：`conda env create -f environment.yml && conda activate somi && make install`
3. 推送前：`make check`
4. 提交 PR 并填写模板

## 提交信息（Conventional Commits）

```text
feat(guard): 支持工作空间禁区校验
fix(hal): 修复 MuJoCo 夹爪力单位
```

## 核心原则（Review 必查）

- **单一出口**：一切动作经 Guard → 仲裁，插件不得直接操作后端。
- **单位与坐标系**：物理量禁止裸数字。
- **格式带版本**：每个文件含 `schema: somi.<kind>/v<N>`。
- **安全层不调用模型**：`somi.guard`、`somi.arbiter` 中禁止调用 LLM。
- **类型完备**：`src/somi` 需通过 `mypy --strict`。

## 文档与多语言

- 以英文为准，中文维护在 `README.zh-CN.md` 与 `docs/zh-CN/`。
- 修改英文文档时同步中文，或创建 `docs-i18n` issue。
- 命令行文案位于 `src/somi/i18n/locales/*.json`，先在 `en.json` 添加键。

## 规范 / 格式变更

需先提交 [RFC](../rfcs/README.md)。

## 许可

贡献即同意以 Apache-2.0 发布。
