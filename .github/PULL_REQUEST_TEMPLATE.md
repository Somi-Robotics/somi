<!-- Example title / 标题示例  fix(hal): handle empty gripper contacts -->

## Summary / 改动目的

<!-- What changed, why, and related issues / 说明原因、范围和相关 Issue -->

## Verification / 验证

<!-- Commands, results, failed or skipped checks / 命令、结果及失败或跳过项 -->
<!-- For simulations, include body, scene and seed / 仿真请附本体、场景与种子 -->

## Compatibility / 兼容性

<!-- API, assets, configuration, migration or rollback / 接口、资产、配置、迁移或回退 -->

## Checklist / 检查清单

<!-- Mark irrelevant items N/A / 无关项可标注 N/A -->
- [ ] `make check` and `ruff format --check .` pass / 本地检查通过
- [ ] Actions use Arbiter → Guard → Backend / 动作经过仲裁与安全检查
- [ ] Physical quantities include units and frames / 物理量带单位与参考系
- [ ] Format changes include schema versions and RFC links / 格式变更含版本与 RFC
- [ ] Documentation and changelog updated where relevant / 按需更新双语文档和变更日志
- [ ] No secrets or private run data included / 已移除密钥和私人运行数据
- [ ] Justify core changes and test with the optional provider absent / 说明为何必须进入核心，验证移除可选实现后的行为
- [ ] Test a different device and a denied or missing signal / 验证异构设备及缺失、撤权情形
- [ ] Distinguish execution from verification and check for duplicate commands / 区分执行与回读，确认无重复下发
- [ ] Check the index and every outgoing commit before push / 推送前检查暂存内容和全部待推提交
