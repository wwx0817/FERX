# F-M2 窄差额：持久化资产包含 B

任务 P1-F-M2-01。角色 grok-build-dev，席位 grok-build，owner epoch 5。原冻结 T01 不改。M1 `contracts/F/contract.json` 的里程碑仍是 M1，需求 27 的 owner 仍是 A。本文件是授权写进 F 合同目录的新增差额，不替换 M1 合同正文。

备份恢复计划范围是已经持久化的 B、C、D、G、L，以及对应审计账本引用 AUDIT 和配置修订引用 CONFIG。不跨写 B 源码，不添加业务表，不改变 0002、0003、0004 的字节、ACL 或 DDL。

`plan_m2_recovery` 只产生离线计划：

- t0 规范摘要绑定企业标识和范围，字段长度前缀避免不同清单得到同一个摘要。不写备份文件。
- t1 描述撤权、已消费批准和配置关闭。批准、租约和模块关闭只从权威端口读取，来源必须是当前绑定。产品端口未绑定是 `AUTHORITY_UNWIRED`。不可读或 `UNKNOWN` 不自动重发。恢复备份、本次摘要或资产校验和都不是当前权威。
- 物理门禁通过后，有界消费者未接入则 `CONSUMER_NOT_WIRED`。消费者不能要求执行或重发。
- t2 把旧摘要对应的恢复计划指到另一个物理目标的隔离区。实例、卷、端点任一项与源相同则拒绝，三者都必须不同。库名相同不是同一物理目标。原 DEV 不覆盖；共享身份和原 DEV 这两类拒绝都不要求清理，也不触碰现有 DEV。
- t2 在请求清理之前必须先证明清理对象已经独立隔离。损坏、摘要不符或坏校验和如果同时落在共享实例、共享卷、共享端点或任一侧原 DEV 上，结果是 `WRONG_TARGET` 或 `REFUSE_COVER_DEV`，`cleanup_required` 为 false。三者都不同且两侧都不是原 DEV 时，缺失、损坏、截断、错版本、部分内容、摘要不符和坏校验和仍拒绝并要求清理。只要调用带了源或目标，t0、t1、t2 都先做这个门禁，不能用阶段名绕过。t0 和 t1 完全没有带端点时，坏校验和与标明的损坏仍要求清理。t2 没有证明隔离端点时不要求清理。已消费批准和旧租约不复活。

`backup_written` 与 `restore_performed` 在本作者路径保持 false。真实源备份和目标恢复由统领在独立实例上执行。

- 已安装的 C 模块身份可以被点名，`live_state` 为 `NOT_READ`。它不是当前批准。L 租约和 G 配置仍是 `NOT_BOUND`。布尔 `True` 不是权威。产品权威端口和消费者端口保持未接入；部分输入返回 `AUTHORITY_NOT_BOUND`，不要求清理。

- 有界接线使用 C 周期的 `approval_state`、`claim_state`、`lease_epoch`，G 的 `ENABLED`/`DISABLED`，以及 L 请求结果的 `code`。没有 `lease_state` 这个字段。批准和认领都已 `CONSUMED` 时，整数租约序号是历史值，不阻止静止计划；其余整数序号是 `AUTHORITY_UNKNOWN`。详见 `contracts/F/M2-field-gap.md`。

