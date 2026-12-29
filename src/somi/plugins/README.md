# Built-in plugins

Keep each discoverable plugin's `plugin.yaml`, local entrypoints, interfaces and
resources together. A Python package needs an `__init__.py` at every level.
The host finds manifests recursively without importing optional dependencies.
Shared implementation modules such as `learning/qtable.py` do not require a
manifest. The distribution registers trusted defaults in `pyproject.toml`.

| Directory | Responsibility |
| --- | --- |
| drivers | Device declarations, factories and implementations |
| simulators/mujoco | Physics, rendering, replay and bundled scene XML |
| scenes | Scene construction, coordinated skills and local demos |
| controllers | Executable control strategies |
| interfaces | Studio and TUI |
| perception | Visual observations and detectors |
| brains | Brain factories and clients |
| memory | Experience, storage and reflection |
| learning | Optional offline learning and sleep services |
| services | Other opt-in services |
| demos | Shared benchmark and demonstration helpers |

Use `somi plugin create NAME --dir PATH` for external packages. Keep runtime
data outside the package. Downloaded models belong in the local asset store.
Run `pytest tests/architecture` and compare the built wheel to the source with
`python scripts/check_wheel.py dist/somi-*.whl`.
