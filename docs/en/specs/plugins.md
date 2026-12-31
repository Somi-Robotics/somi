# Plugin dependencies and files

[简体中文](../../zh-CN/specs/plugins.md) · [Specifications](README.md)

Declare shared requirements at the top of plugin.yaml. Scope feature-only requirements to one demo. For example, this fragment leaves the ordinary Relay demo independent of learning services.

```yaml
- id: relay_learning
  entrypoint: scene.py:learning
  dependencies:
    plugins: {rl: ">=0.1,<0.2", dream: ">=0.1,<0.2"}
```

Both somi.plugin/v2 and v1 accept these optional fields. Use PEP 440 ranges or an empty string for any version. Legacy requires_modules checks Python import names.

| Field | Meaning |
| --- | --- |
| dependencies.plugins | Required plugin IDs mapped to version ranges |
| dependencies.optional | Same format. Missing or incompatible providers produce warnings. The plugin handles fallback. |
| dependencies.python | Distribution names mapped to version ranges |
| dependencies.runtime | For example `{somi: ">=0.0.1"}` |
| dependencies.assets | Pinned local model IDs such as `[vx300s]` |
| requires_capabilities | Advertised capabilities such as `[manipulation.move_to_pose]`. Single-body assembly also checks active tools. |

Install dependencies first. Installation and replacement check one version per ID and reject hard dependency cycles. Managed service sessions start dependencies first, once per graph, and unwind in reverse order on failure or close. Each external service needs its own isolated grant. External declarations cannot start built-in services automatically. Diagnostics run offline without executing plugin code.

```bash
somi plugin tree
somi plugin deps relay_learning
somi plugin doctor
somi plugin resources studio
somi plugin config studio
somi plugin cache clean studio
```

Trusted in-process capabilities can read packaged resources via `context.resources.read_yaml("defaults.yaml")`. Use `context.assets.files("vx300s")` and `read_bytes(model, name)` for pinned files of top-level declared models.

| Handle | Default directory | Permissions |
| --- | --- | --- |
| config | ~/.somi/config/plugins/ID | config.read |
| cache | ~/.somi/cache/plugins/ID | cache.read, cache.write |
| storage | workspace/plugins/ID/data | storage.read, storage.write |

Use read_text, read_bytes, read_yaml and write_text with relative paths. Declarations, workspace grants and charter policy must agree. Read-only tools cannot write. Upgrade and removal preserve all three directories. Cache cleanup only removes that plugin's cache. Trusted hosts may use `somi.sdk.PluginFiles(reg, space)`. In-process Python retains host privileges. These helpers provide no sandbox. Isolated workers receive no file handles.
