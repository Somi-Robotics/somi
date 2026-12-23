# 参与贡献

感谢你对 Somi 的兴趣！

## 开发流程

1. Fork 并创建分支：`feat/xxx`、`fix/xxx`、`docs/xxx`
2. 安装开发环境：`conda env create -f environment.yml && pip install -e ".[dev]"`
3. 提交前运行：`ruff check . && pytest`
4. 提交 Pull Request，说明动机与影响范围

## 提交信息规范（Conventional Commits）

```text
feat(guard): 支持工作空间禁区校验
fix(hal): 修复 MuJoCo 夹爪力反馈单位
docs(spec): 更新 interface.yaml v1 字段说明
```

## 核心原则（Review 时会检查）

- **单一出口**：任何动作必须经 Guard → 仲裁，禁止插件直接操作后端。
- **物理量带单位与坐标系**：禁止裸数字参数。
- **文件格式带 schema 版本**：`schema: somi.xxx/v1`。
- **安全层不依赖模型**：Guard 代码中不得调用 LLM。

## 格式 / 协议变更

`interface.yaml`、`charter.yaml`、经验文件等格式变更需先提交 RFC，见 [docs/rfcs/README.md](docs/rfcs/README.md)。

## 许可

贡献即表示你同意以 Apache-2.0 许可发布你的代码。
