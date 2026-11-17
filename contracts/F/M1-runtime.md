# F M1 运行行为（作者提案，DRAFT）

补充 `contract.md`，不改 `contract.json` 状态，不是对方签字。

- 入口：`observe_runtime`（遥测）、`diagnose_runtime`（诊断）；产品接线 `product_observer()`。
- D 许可：动作 `ops.telemetry.read` / `ops.diagnostic.read`；resource_ref `{object_type: ops.runtime, object_id: <tenant>}`；字段 `runtime_status`；遥测授予不覆盖诊断。
- 成功形态：观察返回 `OBSERVATION`（含 `LIVENESS`、`READINESS`、`DEPENDENCIES`）；诊断返回 `PACKAGE`（脱敏字节 + audit_ref）。
- 拒绝码：`UNAUTHENTICATED`、`TENANT_FORBIDDEN`、`VALIDATION_FAILED`、`IDENTITY_INVALID`、`PERMISSION_DENIED`、`MODULE_DISABLED`、`DEPENDENCY_UNAVAILABLE`、`DIAGNOSTIC_UNSAFE`、`AUDIT_UNAVAILABLE`。
- 条目状态：`UP`、`DEGRADED`、`NOT_CHECKED`、`UNAVAILABLE`；原因前缀 `DEPENDENCY_UNAVAILABLE:`、`CONFIG_MISSING:`、`CONFIG_NOT_EFFECTIVE:`、`REQUIRED_CHECK_NOT_RUN:`、`AUDIT_UNWRITABLE`；有任何原因时 `READINESS.ready=false`。
- 固定 NOT_CHECKED（直到提供方端口）：`a.migration_head`、`c.claim_cycle`、`d.identity_verifier`。
- 审计：`d.audit.v1-proposed`，事件 `f.runtime.diagnostic.read`，`result=RECORDED`，与诊断同事务；拒绝路径不写审计、不给字节。

## D 审计适配（2026-10-09）

- `d_consumer.DConsumerAuditAppender(bound)`：可作为 `RuntimeObserver(audit=...)`；交给 D 的事件只含 D `AuditEvent` 字段（去掉 `_occurred_at`），失败时诊断返回 `AUDIT_UNAVAILABLE`，不返回诊断字节。产品默认仍为 `PgDAuditAppender`。

## G/D/COMMON 提供方端口（2026-10-09 21:40，提案）

- `RuntimeObserver(url, providers=Providers(g_module_state, g_configuration, migration_head))`；不注入即失败闭合。
- `g_module_state(tenant, "F") -> ENABLED|DISABLED|UNREGISTERED|None`（G `module_state()`）；只有 ENABLED/DISABLED 有效。
- `g_configuration.current/missing(tenant, "F", "ops.signals")`（G `read()`）；`CONFIG_MISSING:` 仅来自 G 明确 CONFIG_MISSING，其他为 `DEPENDENCY_UNAVAILABLE:g.config.F`。`CONFIG_NOT_EFFECTIVE:` 不再产生。
- F 的 G 登记：`f_module_definition()`（F / `ops.signals` / `0.1.0-proposed`）。
- D 资源：`ops.runtime/<tenant>` → `{object_type: ops.runtime, object_id: tenant, resource_revision}`。
- 迁移：`refs["a.migration_head.last_admitted"]` = COMMON 最后核准头（`observation_kind=COORDINATOR_VERIFIED_ADMISSION`，`live_database_query=false`）或 `{"unavailable": "MIGRATION_OBSERVATION_UNAVAILABLE"}`；`a.migration_head` 固定 NOT_CHECKED。


## D 身份验证观察（2026-10-10，`ops/d_identity.py`）

`Providers.d_identity: (tenant_id, principal_id) -> (status, reason, ref)`；`DIdentityProbe(bound)` 只调 D `BoundConsumer.verify_identity()`。权限 ALLOW 后才调用。status ∈ UP / DEGRADED（`IDENTITY_INVALID:d.identity_verifier`）/ UNAVAILABLE（`DEPENDENCY_UNAVAILABLE:` 或 `D_IDENTITY_SCOPE_MISMATCH:d.identity_verifier`）；未注入保持 NOT_CHECKED。`refs["d.identity_verifier"] = {source, decision, data_kind[, identity_revision, policy_revision]}`。

## G 读取的真实 D 许可（G f356）

F 作为 G 的消费者只做两种读取：`read_configuration`（目标 `create:F:ops.signals`，字段 `configuration_version`）和 `get_module_state`（目标 `module:F`，字段 `module_state`）。G 通过自己的 `DPermissionAdapter` 向 D 询问；只有 D 当前决定为 ALLOW、runtime_authorization=True、RESTRICTED_DEV、authorized_task_id 等于调用任务时 G 才回答，否则 F 看到的 `g.*` 依赖不为 UP。D ALLOW 不是 C 审批；F 不发起任何 G 变更。
