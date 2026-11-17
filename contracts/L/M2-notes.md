# L 契约 M2 说明（grok-bot / e6）

本轮不改 `contract.json` / `contract.md` 的任何公开操作、字段或错误码；L 产品源与 base 3a6334f4 字节一致（COMMON 钉住）。
M2 补充语义（均为既有行为的显式化，非新增承诺）：

1. 已记 `UNKNOWN` 的请求键再次提交恒返回 `OUTCOME_UNKNOWN`，不调用 C、不写 L、不追加 D 审计。
2. COMMIT 应答丢失返回 `OUTCOME_UNKNOWN`/`COMMIT_ACK_LOST`，仅在独立事务追加该键的 `UNKNOWN` 标记；若原事务实际已提交，唯一约束使标记失败并被忽略，之后同键重放返回原 `COMMITTED` 结果。
3. 同键同载荷重放：`replayed=true`、`c_approval_consumed=false`、`new_revision_created=false`。
4. 路由 `post_ref` 在运行链无解析提供方，按"原约定未接入"返回 `DEPENDENCY_UNAVAILABLE`。
5. GAP-L-M2-01 已在 C3 关闭：重复 route_id/term_id 返回 VALIDATION_FAILED（见 docs/modules/L/M2.md §6）。
