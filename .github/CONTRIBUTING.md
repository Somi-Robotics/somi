# Contributing to Somi

**English** | [简体中文](https://github.com/Somi-Robotics/somi/blob/main/docs/zh-CN/CONTRIBUTING.md)

Thanks for your interest in Somi!

## Development workflow

1. Fork and branch: `feat/…`, `fix/…`, `docs/…`
2. Set up: `conda env create -f environment.yml && conda activate somi && make install`
3. Before pushing: `make check`
4. Open a pull request and fill in the template

## Commit messages (Conventional Commits)

```text
feat(guard): support workspace forbidden zones
fix(hal): correct MuJoCo gripper force units
docs(spec): clarify interface.yaml v1 fields
```

## Core principles (checked in review)

- **Single exit** — every action goes through Guard → Arbiter. Plugins never touch backends directly.
- **Units and frames** — no bare numbers for physical quantities.
- **Versioned formats** — every file carries `schema: somi.<kind>/v<N>`.
- **Safety never calls a model** — no LLM calls inside `somi.guard` or `somi.arbiter`.
- **Typed code** — `mypy --strict` must pass for `src/somi`.

## Documentation & i18n

- English is canonical; Chinese is maintained in `README.zh-CN.md` and `docs/zh-CN/`.
- Changes to English docs should update the Chinese counterpart or open a `docs-i18n` issue.
- CLI strings live in `src/somi/i18n/locales/*.json`; add keys to `en.json` first.

## Spec / format changes

Changes to `interface.yaml`, `charter.yaml`, experience files or the capability vocabulary require an [RFC](https://github.com/Somi-Robotics/somi/blob/main/docs/rfcs/README.md).

## License

By contributing you agree your contributions are licensed under Apache-2.0.
