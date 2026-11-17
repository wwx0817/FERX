# F 最小字段差额：恢复接线还缺的符号

任务 P1-F-M2-01。角色 grok-build-dev。这不是新任务，也不授予数据库或 owner。

已有并已接入的真实字段：

- C `read_cycle` 的 `CycleView`：`approval_state`、`claim_state`、`lease_epoch`、`lease_expires_at`、`operation_id`。F 不导入 C 代码。
- G `module_state` 的 `state`，实值是 `ENABLED` 或 `DISABLED`。
- L 公开 `request_outcome` 的 `code`。本入口不调用会打开连接的实现。只接受已经读出的结果对象。

缺失，因此不发明：

- C 没有 `lease_state`。离线入口没有可信时钟，不能把 `lease_epoch` 判成 `CURRENT` 或 `EXPIRED`。批准和认领都已经是 `CONSUMED` 时，整数序号只是已消费周期留下的历史值，不阻止静止计划。批准或认领有一个不是 `CONSUMED` 时，整数序号保持 `AUTHORITY_UNKNOWN`。
- `lease_expires_at` 有值而 `lease_epoch` 为空，是 `VALIDATION_FAILED`。已消费终态上的到期时间，无论是字符串还是带时区的 datetime，都不拿来判断租约仍有效或已过期。
- G 没有 `ON`/`OFF` 字段。计划词汇里只把 `DISABLED` 收成配置关闭，把 `ENABLED` 收成尚未静止。
- L 的 `code` 不是租约。`COMMITTED` 只表示这个公开结果已提交，不能据此执行或重发。`ABSENT`、`UNKNOWN`、`PENDING` 以及未读到结果，都不打开隔离计划。

产品端口 `product_authority_port` 和 `product_consumer_port` 仍未接入。已安装的 C 模块身份仍不是当前批准。`backup_written` 和 `restore_performed` 保持 false。

`NarrowCallbackPort` 只重读调用方注入的结果，并核对同一个企业、operation、module 和原始 request key。`consider` 还核对同一次调用的 scope、phase 和 digest；结果对象若带了这三项，也必须相同。F 不导入 C、G、L，也不调用会打开数据库的实现。两次公开字段不一致就不是当前权威，`UNKNOWN` 不重发。这两次读取是恢复前的一致性核对。`reread_after_restore` 只接受同一次计划已经看过的企业、scope、phase 和 digest。对不上是 `VALIDATION_FAILED`；对得上仍是 `POST_RESTORE_REREAD_NOT_RUN`，不调用注入回调。静态字段端口把企业记在有界消费者视图上，换一家企业同样是 `VALIDATION_FAILED`。同一原始 key 上 `profile_id`、`revision` 或 `canonical_sha256` 变化时，有界消费者不绑定，不打开隔离计划，也不重发。

`plan_public_restore_check` 列出同一组合法输入。缺 `l_committed_store`、`l_permission`、`g_credentials` 或 UUID 形式的企业/operation 时保持 `POST_RESTORE_REREAD_NOT_RUN`。G 的 `Error` 和未知状态不是 `DISABLED`。静态的 `CONSUMED`/`DISABLED`/`COMMITTED` 字面量不是当前权威。只有隔离目标、相同 digest 和 `restore_claimed is True` 同时成立才重读回调，结果是 `POST_RESTORE_AUTHORITY_REREAD`，F 仍不执行恢复。L 读取之后再读当前 C 和 G。撤权、ENABLED 或对不上的观察不是安静时点，消费者不绑定。

`plan_isolated_restore_audit` 核对比对七项资产的计划引用和操作者读回。审计摘要必须等于这份计划摘要，任务必须是 `P1-F-M2-01`。缺输入不调用提供方。资产不一致、审计未绑定或任务不对都不进入安静权威重读。全部一致并且公开 C/G/L 重读通过时记为 `POST_RESTORE_ASSET_AUDIT_OBSERVED`，F 仍不执行恢复。

`plan_pre_restore_authority` 在恢复前读取当前 C/G/L。tenant、operation 和 original key 必须是非全零 UUID。没有目标证明也可以调用。缺输入是 `PRE_RESTORE_AUTHORITY_NOT_RUN`，不调用提供方。当前权威已经拒绝时不读 L。安静观察才以 `t1` 绑定消费者，并在 L 之后再读 C/G。通过记为 `PRE_RESTORE_AUTHORITY_OBSERVED`，F 仍不执行恢复。

公开 G 的 `describe_modules` 或 `UNREGISTERED` 不是配置关闭，恢复前预检不绑定消费者。省略的 tenant/module 沿用已绑定调用，写明的错身份仍拒绝。

外层和内层都写明的 G `operation` 必须一致。冲突不是配置关闭。

显式无效的 G tenant 或 module 不是已绑定调用的回退。省略才沿用绑定上下文。
