# E M1 运行行为（作者提案，DRAFT）

补充 `contract.md`，不改 `contract.json` 状态（DRAFT，`0.1.0-proposed`），不是对方签字。

- 入口：`read_runtime`、`write_runtime`、`dry_run_runtime`、`reconcile_runtime`。
- D 动作：`integration.read` / `integration.write` / `integration.reconcile`；资源 `integration.connector/<connector_id>`；字段 `connector_record`。
- G 配置键：`connector.<connector_id>`。
- C 绑定（只读核对）：target_ref `e.connector:<connector>:<object>`；holder `e.integration`；bound_digest = 载荷规范哈希；origin_idempotency_key 一致；`external_request_sent=false`。拒绝细节：C_OPERATION_MISSING、C_NOT_CLAIMED、C_INTENT_NOT_DURABLE、C_APPROVAL_INVALID、C_APPROVAL_EXPIRED、C_PROOF_MISMATCH、C_LEASE_EXPIRED、C_TARGET_MISMATCH、C_DIGEST_MISMATCH、C_KEY_MISMATCH、C_ALREADY_SENT。
- 审计：`d.audit.v1-proposed`，事件 `e.write.attempt` / `e.write.outcome`，result `RECORDED` 或 `UNKNOWN`。
- 结果永不为 `SUCCEEDED`；`c_transition=NOT_PERFORMED_C_PORT_MISSING`，直到 C 状态迁移端口交付。
- 适配器：只接受精确类型 `ExplicitSyntheticAdapter`（模式 ECHO / HTTP200_BAD / LOSE / NO_READBACK）。

## C 迁移端口（13:15，提案）

`write_runtime(..., c_transitions=None)`；`c_transition` 取值：`NOT_PERFORMED_C_PORT_MISSING`（产品默认）、`NOT_PERFORMED_C_PORT_INCOMPATIBLE`、`NOT_PERFORMED_C_HAS_NO_MISMATCH_TRANSITION`、`C_CONSUMED_SIMULATED_RECORDED`、`C_MARKED_UNKNOWN`、`C_REFUSED:<码>`、`C_TRANSITION_FAILED`。`authorization_consumed` 只在 C 回 `SIMULATED_RECORDED` 时为 true。

## A 对象修订与 D 审计适配（2026-10-09）

- `write_runtime(..., objects=AObjectRevisionPort | None)`、`dry_run_runtime(..., objects=...)`：注入后 `object_ref` 必须是 `a.asset:<uuidv4>`，`expected_revision` 与 A 修订 `a-r<n>` 比较；A 拒绝时返回 `INPUT_REJECTED/A_REF_INVALID`、`OBJECT_FORBIDDEN/A_OBJECT_NOT_VISIBLE|A_PERMISSION_DENIED` 或 `DEPENDENCY_UNAVAILABLE/<A code>`，都发生在尝试审计之前。未注入时行为不变。
- `d_consumer.DConsumerAuditAppender(bound)`：可作为 `RuntimeStore(audit=...)`；交给 D 的事件只含 D `AuditEvent` 字段，失败走 `AUDIT_UNAVAILABLE`。

## G/D/COMMON 提供方端口（2026-10-09 21:40，提案）

- `RuntimeStore.g_module_state: (tenant, "E") -> ENABLED|DISABLED|UNREGISTERED|None`，来源 G `module_state()`；只有 ENABLED/DISABLED 有效，其他 → `DEPENDENCY_UNAVAILABLE/G_SWITCH_NOT_WIRED`。
- `RuntimeStore.g_configuration`：`current(tenant, "E", "connector.<uuid4>")` 返回 G `read()` 的精确当前元数据（无值），`missing(tenant, "E", key)` 仅在 G `CONFIG_MISSING` 时为真 → `CONFIG_MISSING`；否则 `G_CONFIG_UNAVAILABLE`。
- E 连接器 Schema：`e.connector.m1-proposed` / `0.1.0-proposed` / `g.schema.subset.v1-proposed`，字段 `connector_id, resource_type, data_origin`（G 拒绝凭证类字段名，凭证只走 D `credential_ref`），`additionalProperties=false`，≤200。
- D 资源：`integration.connector/<uuid4>` → `{object_type: integration.connector, object_id, resource_revision = G configuration_revision}`。
- A 引用：`a.asset:<uuid4>` → COMMON `resolve(<uuid4>, tenant_id=)`；`revision n` → `a-r<n>`；失败一律 `A_DEPENDENCY_UNAVAILABLE`。

## 持久出站意图归 C，E 只读（2026-10-10，提案）

- 持久出站意图由 C 拥有：`c_claim` 与同一 `c_operation` 的 `intent_id` / `intent_state`，由 C 领取事务写入（Cursor C 0689a5e 作者声明，经 Codex 03:28 转达；C 不是完整固定交付，未独立核验 C 产品字节）。
- E 在发送点之前只读核对 `c_operation.intent_state` 与 `c_claim.intent_state` 均为 `PERSISTED`（否则 `C_INTENT_NOT_DURABLE`），并核对 intent_id/claim_proof_id/lease_epoch/holder/target_ref/bound_digest。
- E 不写、不更新任何 `c_*` 行，也不另建意图账；唯一的 C 状态变化只能经组合根注入的 C 自有迁移端口（`c_transitions`）由 C 执行，产品默认不注入（`NOT_PERFORMED_C_PORT_MISSING`）。
- D 拥有身份、许可和审计（E 的尝试/结果审计在 D），不拥有意图。
