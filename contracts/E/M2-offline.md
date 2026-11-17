# E M2 离线边界（P1-E-M2-01，grok-bot/e6）

状态：作者候选，未经独立复现和 T04，不冻结。

## 公开契约不变

- `contract.json` 的 8 个操作、版本 0.1.0-proposed、DRAFT、全部 CONTRACT_ONLY/UNAVAILABLE 都不变。
- `manifest.json` 仍是 CONTRACT_ONLY，enabled_by_default=false，disabled_behavior=UNAVAILABLE。
- 公开的 `write_external`、`reconcile_external`、`dry_run_external` 仍返回 CAPABILITY_UNAVAILABLE。
- E-Q-C-DRY-RUN 仍是 OPEN。

## 新增内部层 `ferx.modules.integration.m2`

- 只供组合根注入端口时使用。产品接线 `product_ports()` 不注入任何适配器、D/G/C 端口或审计端口，所以默认结果是 `CAPABILITY_UNAVAILABLE/CONNECTOR_NOT_WIRED`。
- 门禁顺序和结果码与 M1 `runtime_pg.write_runtime` 相同。区别只有一点：D/G/C/审计答案来自注入端口，而不是 DEV PG。
- E 不开数据库、网络或客户会话，也不新建 E 业务表。

## 结果码（写）

| 情况 | code | detail |
|---|---|---|
| 未注入连接器 | CAPABILITY_UNAVAILABLE | CONNECTOR_NOT_WIRED |
| 连接器未登记（含他企业连接器） | CAPABILITY_UNAVAILABLE | CONNECTOR_UNKNOWN |
| 不是 `ExplicitSyntheticAdapter` 本类（子类和自称 SYNTHETIC 的也算） | CAPABILITY_UNAVAILABLE | ADAPTER_NOT_EXPLICIT_SYNTHETIC |
| G 关闭 | MODULE_DISABLED | – |
| G/D/C 端口缺失、出错或回答未知 | DEPENDENCY_UNAVAILABLE | G_SWITCH_* / G_CONFIG_* / D_PERMISSION_* / C_VIEW_* |
| 配置缺失 | CONFIG_MISSING | – |
| D 拒绝 | OBJECT_FORBIDDEN | D_NO_EXACT_GRANT |
| D 身份无效 | APPROVAL_REQUIRED | D_IDENTITY_INVALID |
| 同操作已有尝试，键或摘要不同 | IDEMPOTENCY_CONFLICT | – |
| 同操作已有尝试，键和摘要相同 | RESULT_UNKNOWN | PRIOR_ATTEMPT_RECONCILE_FIRST（不再发送） |
| 未连接 / 隔离 / 发送点前超时 | CONNECTOR_NOT_CONNECTED / DEPENDENCY_ISOLATED / TIMEOUT | 零发送 |
| revision 不符 | REVISION_CONFLICT | – |
| C 证明缺失或 C 栅栏不符 | APPROVAL_REQUIRED | C_PROOF_MISSING / C_OPERATION_MISSING / C_NOT_CLAIMED / C_INTENT_NOT_DURABLE / C_APPROVAL_INVALID / C_APPROVAL_EXPIRED / C_PROOF_MISMATCH / C_LEASE_EXPIRED / C_TARGET_MISMATCH / C_DIGEST_MISMATCH / C_KEY_MISMATCH / C_ALREADY_SENT |
| 尝试审计失败或未接 | AUDIT_UNAVAILABLE | ATTEMPT_NOT_SENT / AUDIT_NOT_WIRED（零发送） |
| 尝试审计后回读，同 op 第一行不是自己的（并发同键） | RESULT_UNKNOWN | CONCURRENT_ATTEMPT_RECONCILE_FIRST（零发送，自己的尝试行保留） |
| 同上，但第一行键或摘要不同 | IDEMPOTENCY_CONFLICT | CONCURRENT_ATTEMPT_NOT_SENT（零发送） |
| 尝试审计后回读不到自己的行或读不了 | RESULT_UNKNOWN | ATTEMPT_NOT_READ_BACK / ATTEMPT_TRAIL_UNREADABLE（零发送） |
| 尝试审计后、发送前权威变化（过期、租约过期、G 关、配置缺、D 拒绝/无效、C 撤销等） | 与发送前门禁同码 | `<原 detail 或码>;NOT_SENT_AFTER_ATTEMPT_AUDIT`（零发送、零 C 迁移，另记 NOT_SENT_AUTHORITY_CHANGED 结果行） |
| 发送后丢结果、出错、迟到、无回读、回读出错 | RESULT_UNKNOWN | 保留原 operation_id/key |
| 结果审计失败 | RESULT_UNKNOWN | OUTCOME_AUDIT_UNAVAILABLE |
| HTTP 200 但字段不同 | BUSINESS_RESULT_MISMATCH | – |
| 回读全一致 | SIMULATED_READBACK | data_origin=SIMULATED，confirmed_succeeded=false |

- 上下文和输入类拒绝（UNAUTHENTICATED、TENANT_FORBIDDEN、INPUT_REJECTED、CREDENTIAL_REF_INVALID、PROJECTION_REFUSED）不回显 operation_id/key。
- 任何结果都不是 SUCCEEDED。

## 审计端口要求（E-C2 起）

- `append` 返回事件 id；`trail` 按追加顺序返回该 operation 的行，每行带同一个 id（`AuditRecord.event_ref`）。
- E 靠这个顺序在同 tenant/op/key 的并发调用里只选一个发送者。端口给不出 id 时 E 失败关闭，不发送。
- 这是对注入端口的要求，不是 E 的新表或第二份意图台账；D/C/G 产品不改。

## 对账（只读）

- 按原 operation_id 读 D 审计轨迹。不发送、不写审计、不领取、不消费。
- 他企业的操作返回 OPERATION_NOT_FOUND。
- 目标、基准 revision、摘要和字段四项都一致，才算 SIMULATED_READBACK。
- 缺回读保持 RESULT_UNKNOWN。
- 有回读但任一项不一致（含非 200）记为 BUSINESS_RESULT_MISMATCH。

## C 迁移

- 只经注入的 C 端口（`c_gateway.apply_c_transition`）。
- SIMULATED_READBACK 请求 consume 一次，RESULT_UNKNOWN 请求 mark_unknown。重放不再请求。
- E 不写 C 状态。

## E-C3：机器契约同步（DS E-M2-CONTRACT-ENVELOPE-01 / E-M2-CONTRACT-CODE-01）

- `contract.json` 顶层 author_id/owner_epoch/base_commit 改为当前 grok-bot / 6 / 84164dc。
- 原 M1 信封（antigravity-efl/4/P1-E-M1-01/9fff210d）原样移入 `base_envelope`，作为历史出处。
- 新增 `m2_extension`（milestone M2、task P1-E-M2-01、status PROPOSED、T01 sha），并在其中按上表登记全部 M2 结果码与 detail。
- `write_external` 与 `reconcile_external` 的 errors 增加 `AUDIT_UNAVAILABLE`（reasons：AUDIT_NOT_WIRED、TRAIL_UNREADABLE，写入另有 ATTEMPT_NOT_SENT）。
- 顶层 milestone/task_id 仍是 M1/P1-E-M1-01。原因：已安装的共享检查器只接受 M0/M1，且 task_id 前缀须与之匹配；写成 M2 会让 check_contracts 失败。这与 I 的处置相同。
- `test_e_m2_contract.py` 用 AST 扫描 m2.py 发出的全部 code/detail，断言每一项都在契约中声明。
- 公开 contract_version、8 个操作、能力状态和 manifest 不变。

## E-C4：发送点后的意外错误（DS E-M2-BATCH-LABEL-01，P3）

- `write_offline` 发送之后的全部步骤（回读判定、结果审计、C 迁移）都包在一个保护层里。任何意外错误都返回 `RESULT_UNKNOWN/UNEXPECTED_ERROR_AFTER_SEND_POINT`，并且：
  - 保留原 operation_id/key，`synthetic_adapter_called=true`；
  - 若注入了 C 端口，请求一次 mark_unknown；
  - 不重发。同键之后仍是 PRIOR_ATTEMPT_RECONCILE_FIRST。
- 因此从 `write_offline` 漏出的异常只可能发生在发送点之前，批量层的 `DEPENDENCY_ISOLATED/ITEM_FAILED_ISOLATED` 只表示“未发送”，与实际一致。

## E-C5：发送后 C 端口绑定读取失败（GPT E-M2-AFTER-SEND-PORT-LOOKUP-01，P2）

- `c_gateway.apply_c_transition` 读取端口方法（`getattr`）这一步不在它自己的 try 里。若属性读取本身抛错，C4 的发送后保护层在兜底时又调用一次同样会失败的 mark_unknown，异常就逃到批量层，被标成发送前的 DEPENDENCY_ISOLATED。
- 修法：保护层的兜底 C unknown 补记改走 `_c_transition`，它从不抛出，失败只记 `C_TRANSITION_FAILED`，不消费。于是正常、回读丢失、结果审计失败、求摘要失败这几条路径上，只要 C 绑定读不出来，单条和批量都返回 RESULT_UNKNOWN/UNEXPECTED_ERROR_AFTER_SEND_POINT，保留原 operation_id/key，synthetic_adapter_called=true，不重发。
- C4 原有的方法体失败正例（SIMULATED_READBACK + C_TRANSITION_FAILED）保持不变。
- 我逐一检查了整条发送后路径：发送、迟到判定、回读、求摘要、结果审计、C 迁移、结果构造，现在全部被保护层覆盖，并且兜底分支自身不会再抛出。
- c_gateway.py 和 M1 runtime_pg 不改。
