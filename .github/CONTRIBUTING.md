# Contributing to Somi

<div align="center">

**English** | [简体中文](https://github.com/Somi-Robotics/somi/blob/main/docs/zh-CN/CONTRIBUTING.md)

</div>

Thanks for your interest in Somi!

## Development workflow

1. Pick a focused change. External contributors can fork Somi. Maintainers can branch in this repository.
2. Start from the latest `main` and create a short-lived branch, for example `git switch -c fix/gripper-contact`.
3. Run `conda env create -f environment.yml`, `conda activate somi` and `make install` from the repository root.
4. Run `make check` and `ruff format --check .`. For VX300S changes, first run `somi asset fetch vx300s` so the asset tests run.
5. Open a PR against `main`. Link related issues, include test results and flag any skipped checks. Keep credentials, private logs and local vaults out of diffs and screenshots.
6. After review and passing checks, prefer **Squash and merge**. Use a Conventional Commit title for the PR. Delete the merged topic branch once no other PR depends on it.

## Branch names

Use lowercase English words, one slash and hyphens. Aim for 30 characters or fewer. Describe the change, not the author. Create branches only when work starts.

| Purpose | Examples |
|---|---|
| Features and fixes | `feat/body-model`, `fix/gripper-contact` |
| Simulation and experiments | `sim/relay-cart`, `exp/wrist-vision` |
| Maintenance | `docs/quickstart`, `test/reachability`, `perf/rendering`, `refactor/runtime` |
| Automated dependencies | `deps/ci-<digest>`, `deps/python-<digest>` |
| Release preparation and urgent patches | `release/0.1`, `hotfix/guard` |

Keep `main` as the default integration branch. Use release branches only for parallel maintenance. Mark published versions with SemVer tags such as `v0.1.0-alpha` and record changes in [CHANGELOG](../CHANGELOG.md).

## Commit messages (Conventional Commits)

```text
feat(guard): support workspace forbidden zones
fix(hal): correct MuJoCo gripper force units
docs(spec): clarify interface.yaml v1 fields
```

## Core principles (checked in review)

- **Single exit** — every action goes through Arbiter → Guard → Backend. Plugins never touch backends directly.
- **Units and frames** — no bare numbers for physical quantities.
- **Versioned formats** — every file carries `schema: somi.<kind>/v<N>`.
- **Safety never calls a model** — no LLM calls inside `somi.safety.guard` or `somi.safety.arbiter`.
- **Typed code** — `mypy --strict` must pass for `src/somi`.

## Documentation & i18n

- English is canonical; Chinese is maintained in [docs/zh-CN/](../docs/zh-CN/README.md).
- Changes to English docs should update the Chinese counterpart or open a `docs-i18n` issue.
- CLI strings live in `src/somi/i18n/locales/*.json`; add keys to `en.json` first.

## Spec / format changes

Changes to `interface.yaml`, `charter.yaml`, experience files or the capability vocabulary require an [RFC](https://github.com/Somi-Robotics/somi/blob/main/docs/rfcs/README.md).

## License

By contributing you agree your contributions are licensed under Apache-2.0.

## Runtime boundaries

- Put replaceable features in plugins. Explain why a new core responsibility or base dependency is necessary in the PR. Keep authorization, arbitration, guard checks and audit on every action path.
- Core, safety, contracts and SDK code must not import concrete plugins or CLI modules. Use contracts and injected factories. The default brain is resolved from the installed Somi distribution only when requested. Refresh editable installs after entry point changes.
- Keep `SomiRuntime.build(space_dir=path, body=driver, minimal=True)` usable with a standalone driver. Minimal mode excludes brain, memory, experience tools and perception services. A driver requiring extra capabilities must fail explicitly.
- Run `pytest -q tests/architecture`. The architecture CI job also installs the base wheel in a fresh environment and checks offline movement, rejection, takeover, audit and shutdown. Add regression coverage for new optional services.

## Runtime boundaries and release checks

Can the host safely load plugins, manage robots and run tasks without this feature?
If yes, start with a provider. Put shared data shapes in contracts. Explain any new
core responsibility in the PR. Keep authorization, arbitration and audit in force.
An interface consumes declared tools and signals. Test missing data, revocation,
partial failure and cleanup using a second device. Never retry a motion to verify it.

Run `pytest -q tests/architecture`. Run `scripts/check_minimal.py`,
`scripts/check_device.py` and `scripts/check_extension.py` with `python -I`
against the installed base wheel outside the checkout. Before committing run
`python scripts/check_public_tree.py`. Before pushing, verify the actual destination
and review `git log -p BASE..HEAD` including authors and messages. Run
`python scripts/check_public_tree.py --range BASE..HEAD` with BASE replaced by the
reviewed upstream commit. The scanner checks snapshots and messages, including
intermediate commits. Review author metadata and binary assets manually.

## Package layout

Start with the [plugin directory guide](../src/somi/plugins/README.md).
Keep manifests, factories and implementation files in the same package. Add
an `__init__.py` at each level. Keep third-party model downloads out of the wheel.
Use `somi.sdk` for external imports. Test the wheel from outside the checkout
and run `python scripts/check_wheel.py PATH_TO_WHEEL` against your source tree.
