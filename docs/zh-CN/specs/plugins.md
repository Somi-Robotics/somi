# 插件依赖与文件

[English](../../en/specs/plugins.md) · [规范索引](README.md)

在 `plugin.yaml` 顶层声明整个插件必需的条件。只有某个演示需要的服务放在相应的 `demos[]` 条目中。例如下面是 Relay 清单中的片段。

```yaml
- id: relay_learning
  entrypoint: scene.py:learning
  dependencies:
    plugins: {rl: ">=0.1,<0.2", dream: ">=0.1,<0.2"}
```

`somi.plugin/v2` 和现有 v1 清单均支持以下可选字段。版本按 PEP 440 匹配，空字符串表示不限版本。原有 `requires_modules` 继续按 Python 模块名检查。

| 字段 | 含义 |
| --- | --- |
| dependencies.plugins | 插件 ID 到版本范围的映射，必须先安装 |
| dependencies.optional | 同样格式，缺失或不兼容时给出警告，插件自行选择降级路径 |
| dependencies.python | Python 发行包名到版本范围的映射 |
| dependencies.runtime | 例如 `{somi: ">=0.0.1"}` |
| dependencies.assets | 本地固定模型 ID 列表，例如 `[vx300s]` |
| requires_capabilities | 接口能力名列表，例如 `[manipulation.move_to_pose]`。静态检查查看目录，单机装配还会核对实际工具集 |

每个 ID 只允许一个版本。安装和替换检查硬依赖图、版本及循环。缺失的演示依赖只影响对应演示。启动受管服务时先启动依赖，公共依赖在一次装配中启动一次，失败和退出按相反顺序关闭。权限分别检查，外部服务仍需独立隔离授权。外部插件不能借依赖自动启动内置服务。诊断不下载模型、不安装包、不运行插件。

```bash
somi plugin tree
somi plugin deps relay_learning
somi plugin doctor
somi plugin resources studio
somi plugin config studio
somi plugin cache clean studio
```

可信进程内能力通过 `context.resources.read_yaml("defaults.yaml")` 读取随包的 `resources/`。通过 `context.assets.files("vx300s")` 查找插件顶层声明的模型文件，再用 `read_bytes(model, name)` 读取清单内文件。其他位置按插件 ID 分开。

| 句柄 | 默认路径 | 需要的权限 |
| --- | --- | --- |
| config | ~/.somi/config/plugins/ID | config.read |
| cache | ~/.somi/cache/plugins/ID | cache.read、cache.write |
| storage | 工作空间/plugins/ID/data | storage.read、storage.write |

读取使用 `read_text`、`read_bytes` 或 `read_yaml`，写入使用 `write_text`。插件声明、空间授权和宪章必须同时允许。只读工具不能写入。升级和卸载保留这三类数据。清理缓存只删除该插件的缓存。可信宿主可使用 `somi.sdk.PluginFiles(reg, space)`。进程内 Python 具备宿主权限，这些辅助接口无法隔离恶意代码。隔离工作进程不接收文件句柄。
