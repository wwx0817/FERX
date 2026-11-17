# 模块 C（任务、批准与一次性执行）P1-M0 契约

任务 `P1-C-M0-01`。版本 `0.1.0-proposed`，状态 `DRAFT`。`owner_epoch=2`。author_id=`cursor`。技术 seat=`claude` 只为门禁兼容。实际作者是 Cursor。

本 M0 只有契约。公开操作都是 `CONTRACT_ONLY`，运行 `UNAVAILABLE`。通过身份、开关和档案检查之后，当前调用才是 `CAPABILITY_UNAVAILABLE`。更早的校验错误不被改写。业务用例全部 `NOT_RUN`。没有数据库、worker 或真实发送。

## 1. 权威

C 拥有任务、逻辑 `operation_id`、人工批准、一次性领取、持久出站意图和逻辑去重账。持久意图行在 `c_claim.intent_id` / `intent_state` 和同一 `c_operation` 上，由领取事务写入。E 在出站前读取这份意图，不更新 C 的行，也不另建意图账。D 拥有现时身份、许可和审计，不拥有这份意图。D 的 ALLOW 不是 C 的批准。`approval_id` 不是领取证明，领取证明也不是已经消费。

E 必须同时有领取证明和同一 operation 的已持久化意图，才可以调用连接器。C 不把外部发送和本地事务说成一个原子成功。关键审计不可写时，不产生新的关键副作用。

## 2. 预览、干跑和发送

`preview_action` 是文字和差异预览。它不消费批准，不写执行幂等账，不发请求。它不是 Dry Run。

`dry_run_action` 返回确定性影响。业务状态、执行幂等账、授权消费和外部请求都不变。官方 TC17 仍是审计或数据库不可写，本契约不把它改名为 Dry Run。`E-Q-C-DRY-RUN` 保持 OPEN。

P1 的 `execution_mode` 只能是 `SIMULATED`。要求真实发送时返回 `NOT_CONNECTED`。模拟记录不是业务成功。HTTP 成功而回读不匹配，也不是 `SUCCEEDED`。

## 3. 幂等、未知和停止

查找键只含可信企业、操作名和幂等键，不含目标。同键同载荷返回第一次的 operation，不新建。同键换目标或 digest 是 `IDEMPOTENCY_CONFLICT`，不写入。先核现时身份、对象和许可。撤权后不回放旧正文。然后才查同键。重放不把当前 revision 退回。

领取不消费。`submit_simulated_result` 核验 holder、`lease_epoch` 和 `lease_expires_at` 后，才把批准和领取改成 `CONSUMED` 一次。重复提交不再消费。旧租约返回 `STALE_LEASE`，状态不变。模拟结果的 `business_success` 是 false，不把网络调用放进本地事务。

`UNKNOWN` 钉住原 operation，不换键，不补发。`NEEDS_HUMAN` 只是处理标记，操作状态仍是 `UNKNOWN`。有可信未发出证据后，`preview_action` 带原 `operation_id` 再预览，不新建操作；新的 `decide_approval` 才产生新批准。旧批准不能复用。

暂停和取消不再发起新的领取或发送。在途结果保留。恢复不复活旧批准。

## 4. 候选只读端口

`get_task_owner` 采用 H 已经写出的候选名，但 `OPEN-H-09` 未会签，所以它不是已实装接口。`get_task_progress` 在未知时 `count=null`，不用 0。`OPEN-J-04` 保持 OPEN。

B 的不可信文本不能形成批准、领取或消费。`OPEN-B-C-BOUNDARY` 保持 OPEN。

## 5. 依赖

装配依赖声明是 `D`、`E`、`G`、`L`。`E` 只表示读回和未发出证据的端口归属，不改 E 的文件，也不表示 E 已经装配。H、J、B 不是初始化依赖。D 的 `OPEN-D-03/04`、E 的 `E-Q-C-CLAIM`、`E-Q-RETRY`、`E-Q-C-DRY-RUN`、G 的 `OPEN-G-03/04`、L 的 `OPEN-L-C-APPROVAL`、`OPEN-L-C-CLAIM`、`OPEN-L-COMMIT` 都保持 OPEN。本契约不代签。

八个固定用例和可用性用例的预期在 JSON 中，结果都是 `NOT_RUN`。

本企业没有任务或操作时，写操作返回错误码 `NO_RECORD`，成功枚举不承载它，`output` 为 null，不生成标识，不写入。`execution_mode` 不是 `SIMULATED` 时返回 `NOT_CONNECTED`，不领取。不能证明未发出时保持 `UNKNOWN`。`bound_digest` 与预览不一致时不生成 `approval_id`。

## 6. P1-C-M1-01 离线实现

作者 Cursor，`author_id=cursor`。实现位于 `src/ferx/modules/workflow`。前四步求值不变。第 5 步不再把离线实现挡成 `CAPABILITY_UNAVAILABLE`。

`preview_action` 只产生预览文字。`dry_run_action` 计算影响，不改任务状态、不写执行幂等账、不消费批准、不发出请求。当前目标 revision 与绑定值不一致时，干跑返回 `STALE_REVISION`，不返回影响。审计不可写时干跑返回 `AUDIT_UNAVAILABLE`，不写。领取后批准仍是 `APPROVED`。领取时目标 revision 必须仍等于批准绑定值，否则 `APPROVAL_STALE`。`submit_simulated_result` 才消费一次，`business_success` 固定 false。同一证明再次提交返回 `REPLAYED`，不第二次消费。旧租约返回 `STALE_LEASE`。响应丢失把原 operation 留在 `UNKNOWN`，不消费。没有回读证据时对账结果是 `STILL_UNKNOWN`，`handling=NEEDS_HUMAN`，operation 状态仍是 `UNKNOWN`。回读不匹配是 `BUSINESS_RESULT_MISMATCH`，不写成 `SUCCEEDED`。可信未发出之后，带原 `operation_id` 再预览，不新建操作；旧批准不能再领取。任务上仍有 `UNKNOWN` 时，`get_task_progress` 的 `count` 是 null。

固定流程键只有 `fixed.record-only`，动作只有 `record`。

## 8. P1-C-M2-01 离线边界

作者仍是 Cursor，`author_id=cursor`。技术 seat=`claude` 只为门禁兼容。这一节只描述离线合成行为。真实 PostgreSQL、受限角色和重启读回还没有本期运行准入，结果保持 `NOT_RUN`，不能把离线通过写成真实运行。

`expires_at` 小于或等于当前时钟时，`decide_approval` 返回 `APPROVAL_EXPIRED`，不写入批准。`revoke_approval` 把未领取的 `APPROVED` 改成 `REVOKED`，`external_request_sent` 和 `new_steps_started` 都是 false。已消费的批准不能再领取，原因是 `ALREADY_CONSUMED`。暂停、取消和恢复会作废尚未领取的批准；`UNKNOWN` 和已经领取且仍在途的操作保持原状态。恢复之后旧批准不能再领取。没有可信回读时，对账仍是 `STILL_UNKNOWN`，不补发。决定、领取、撤销、提交、暂停、取消、恢复、对账成功和未发出，都只在锁内确认本次迁移仍成立之后才写对应完成审计并落状态。被拒绝的迁移不留下该次成功结果。

## 7. 给 L、E、F 的端口

`RecordOnlyGateway` 在 `src/ferx/modules/workflow/gateway.py`。L 和 E 调用它签发批准、领取和做状态迁移。F 调用 `read_enterprise` 读取本企业全部周期和按状态计数。这些方法由 C 写自己的行，调用方不更新 C 的表。

签发接受调用方的目标、参数摘要、数量和修订号，并据此计算 `bound_digest`。C 不向 `d_principals` 插入主体；`create_task` 只在主体已经存在时写任务。已安装表的 `action` 只能是 `record`。其他动作返回 `RecordOnlyBoundary`，不另造 `publish`。业务目标写在 `target_ref`。

领取核对批准过期时间和修订号，并在同一事务写入持久意图。消费可以接在调用方已经打开的事务上，并核对领取凭证、租约、持有者、目标和摘要。未知和未发出只接受当前持有者。对账比较调用方给出的回读摘要和已绑定的 `bound_digest`；字面量 `MATCH` 不是成功。已领取时摘要不符，操作迁到 `UNKNOWN`，`readback_state=NOT_MATCH`，`handling=NEEDS_HUMAN`。只有未知状态下摘要一致才写成 `SUCCEEDED`。`dry_run` 核对目标和摘要，不写行。`read_cycles` 按任务列出周期；`read_enterprise` 按企业汇总。两者都包含租约和批准的过期时间，并且不写审计。
