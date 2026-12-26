# Security Policy

<div align="center">

**English** | [简体中文](https://github.com/Somi-Robotics/somi/blob/main/docs/zh-CN/SECURITY.md)

</div>

Somi controls physical machines. We treat two classes of issues as security-sensitive:

1. **Software vulnerabilities** — code execution, privilege escalation, plugin sandbox escape, data leaks.
2. **Safety bypasses** — any way an LLM, plugin or input can make a robot act outside the Guard / charter limits, or block human takeover.

## Reporting

Please **do not** open public issues. Report privately via GitHub Security Advisories, including steps to reproduce, affected version and backend. We aim to acknowledge within 72 hours.

## Supported versions

Somi is pre-alpha; only `main` receives fixes.

## Safety disclaimer

Pre-1.0 Somi provides **software-level** checks only. It is not a certified safety system. Always use hardware emergency stops and follow applicable standards (e.g. ISO 10218, ISO/TS 15066) on real robots.
