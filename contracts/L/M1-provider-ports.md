# L M1 提供方端口（作者提案，DRAFT）

本文件补充 `contract.md` 中 M1 运行行为，不改 `contract.json` 状态（仍为 DRAFT），不是对方签字。

## 当前绑定

`PgLValuesSource.current_reference(tenant_id) -> {values_ref, values_revision, payload_digest} | None`

- `values_ref` = L `profile_id`（UUID 文本），`values_revision` = 指针修订，`payload_digest` = `canonical_sha256`。
- None 只表示该企业没有档案；读取失败是 `L_RUNTIME_STORE_UNAVAILABLE`，不是 None。

## 不可变值（对齐 G 14598a69 `ValuesPort.read`）

`PgLValuesSource.read(context, module_id, config_key, schema_version, reference) -> ValuesSnapshot 形状映射`

| 字段 | 值 |
|---|---|
| source_kind | `SYNTHETIC_L_IMMUTABLE_VALUES` |
| tenant_id | context.tenant_id |
| module_id / config_key / schema_version | `L` / `instance.profile` / `l.instance.profile.m1-proposed` |
| reference | 入参引用原样（三项均需与库中修订一致） |
| values | 该修订已存 `canonical_body`（读取时重算摘要） |
| current | 指针指向同一修订与摘要时为 true |

拒绝（异常 `LValuesRefused.code`）：`VALUES_INPUT_INVALID`、`VALUES_SCOPE_MISMATCH`、`VALUES_NOT_FOUND`、`VALUES_DIGEST_MISMATCH`、`L_RUNTIME_STORE_UNAVAILABLE`。

约束：只读事务、租户 GUC、FORCE RLS；不写任何表；context 只定租户，不代替 D 许可。

## 发布链（M1 运行行为摘要）

- 动作 `l.instance_profile.read` / `l.instance_profile.publish`，资源 `l.instance_profile:<tenant>`。
- C 目标 `l.instance_profile:<tenant>:<profile_id>:<revision>`，`bound_digest` = L payload_hash，`action='record'`。
- 审计 `d.audit.v1-proposed`，结果 CREATED/UPDATED。
- 产品接线缺 D/C 端口时拒绝：`D_PERMISSION_PROVIDER_MISSING`、`C_APPROVAL_PROVIDER_MISSING`。

## 提交模型与 C 网关（13:05）

- `commit_model`：`PENDING_ROW_0003`（默认）或 `COMMITTED_ROW_0004_PENDING_INSTALL`（同事务插入 COMMITTED 行，含 profile_id/revision/canonical_sha256；0004 安装前不可用）。
- C 适配：L 需要 C 提供 `consume_in_transaction(cursor, tenant_id, operation_id, claim_proof_id, holder_id, lease_epoch, target_ref, bound_digest) -> "SIMULATED_RECORDED"`，在 L 栅栏通过后、同一事务内执行；`c_approval_consumed` 只在此适配器成功时为 true。

## D 消费者端口适配（2026-10-09，对应 Codex D b39a76d 本地提交，非固定交付）

- `DConsumerAuditAppender(bound)`：`append(cursor, event) -> str`，交给 D 的事件只含 D `AuditEvent` 的 12 个字段（去掉 `_*` 私有键）；失败抛 `DAuditRefused`（`psycopg.Error` 子类），L 回滚并返回 `STORE_REJECTED/ROLLED_BACK`。
- `DConsumerPermissionAdapter(bound, requested_fields)`：L `PermissionPort`；调用 D `decide(action, resource_ref, requested_fields, tenant_id=UUID, principal_id=UUID)`，只接受 `decision=ALLOW`、`runtime_authorization is False`、`source=SYNTHETIC_D_CURRENT_PERMISSION` 且租户/主体/动作/资源/修订完全对应的结果。
- 产品默认不变：`MissingPermissionProvider` + `PgDAuditAppender`。

## D 0ef4 / G 11a7 消费者接入（2026-10-09 21:40，已核输入）

- `DConsumerPermissionAdapterV2(bound, requested_fields, *, require_runtime, expected_task_id)`：L `PermissionPort`。`require_runtime=True` 只接受 `ALLOW`、`runtime_authorization=true`、`authorization_scope=RESTRICTED_DEV`、`authorized_task_id=expected_task_id`；`False` 只接受 `false/NONE/None`。另需 `source=SYNTHETIC_D_CURRENT_PERMISSION`、租户/主体/动作/资源一致、`requested_fields ⊆ allowed_fields`、整数修订。
- `LProfileResolver(current_reference)`：D `ConsumerResourcePort.resolve_reference(tenant_id, context, resource_ref)`；`l.instance_profile:<tenant>` → `resource{object_type=l.instance_profile, object_id=<tenant>}`、`resource_revision`=当前指针修订（无档案为 1）。提案形状，待 D 词表确认。
- `GModuleState(bound, bound_tenant_id)(tenant_id, module_id)` → `ENABLED|DISABLED|UNREGISTERED|None`；`GConfigurationVersion(bound).current(tenant, module, key)` → 当前配置元数据或 None（`values_verified=false`，不含值）。
- `GSwitchedRuntimePublishStore(url, module_state)`：模块开关只取 G；其余链路与 `RuntimePublishStore` 相同。

## 0004 COMMITTED 组合与原键恢复读（2026-10-10 07:30，`commit_0004.py`，未钉）

- `committed_store(url, module_state=None, *, g_switched=False) -> RuntimePublishStore`：`commit_model = COMMIT_MODEL_0004`，发布事务内直接 INSERT `l_publish_request(state='COMMITTED', profile_id, revision, canonical_sha256)`；无 UPDATE/DELETE。`committed_product_store()` 从私有 runtime-access 构造。
- `request_outcome(trusted, request_key, *, store, permission, tenant_claim=ABSENT) -> RequestOutcome(code, detail, request_key, profile_id, revision, canonical_sha256, profile)`：只读；需 D `l.instance_profile.read` ALLOW 与同一 G/D 事务栅栏。code ∈ `COMMITTED`（已核修订+canonical）/`UNKNOWN`/`PENDING`（0003 旧模型）/`ABSENT`/拒绝码（`UNAUTHENTICATED`、`TENANT_FORBIDDEN`、`PERMISSION_DENIED`、`MODULE_DISABLED`、`DEPENDENCY_UNAVAILABLE`）。
- 恢复语义：`OUTCOME_UNKNOWN/COMMIT_ACK_LOST` 后用**原键**查询；COMMITTED 时原键重试得到 `IDEMPOTENT_REPLAY`；UNKNOWN 保持，不重发、不换键。
- `ADMITTED_HEAD = "0004_l_publish_commit"`，`HEAD_SOURCE = COORDINATOR_LAST_ADMITTED_HEAD_NOT_LIVE_QUERY`。
