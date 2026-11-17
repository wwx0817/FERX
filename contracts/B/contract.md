# 模块 B（会话与模拟运行）契约

任务 `P1-B-M1-01`。版本 `0.2.0-m1-offline`，状态 `DRAFT`，阶段 P1。`owner_epoch=2`。技术 seat=`claude` 只为门禁兼容。实际作者是 Cursor，`author_id=cursor`。本文件不把作者写成 Grok。

已批准 M0 的规则仍在第 1–9 节。第 10 节是离线 M1：八个操作不再停在 `CAPABILITY_UNAVAILABLE`。进程内仓储不是数据库。真实 PostgreSQL 验证是 `NOT_RUN`。没有真实模型或产品 Bot。

## 1. 范围

B 拥有独立会话、会话消息和模拟运行的标识与归属。P1 留下模拟适配口，以及模型、Prompt、Agent 的版本字段。`AGENT_PLACEHOLDER` 与 `BOT_PLACEHOLDER` 只作为 L 档案上的模式标签。执行环境引用在 P1 必须为空。

不在本里程碑：真实模型、厂商 API、tool calling、产品 Bot、云电脑、模型路由、实际版本、评测、监督、复盘、实际成本、受控学习、歧义确认执行、反馈保存，以及任何界面。需求 57 保持 REMOVED。下一次 M1 不在本文件里设计成可执行任务。

## 2. 可信边界

`tenant_id` 和 `principal_id` 只来自 D `verify_identity`。请求中的企业、所有者或租户声明不能自证权限。声明与可信企业不一致时返回 `PERMISSION_DENIED`，不写对象，不回正文。

`session_id`、`message_id`、`run_id` 由 B 生成，都是 UUIDv4。调用方不能指定会话标识。`run_id` 不是 E 的 `attempt_id`，也不是 C 的 `operation_id`。B 的会话也不是 E 的 `customer_system_session`：P1 不登录外部系统，不创建客户系统或工厂会话。

跨企业引用返回 `RESOURCE_NOT_VISIBLE`，响应里没有对方的标识、正文或存在证明。独立会话之间不串消息。

## 3. 可用、模拟、版本和成本

这些结果必须能分开：

| 结果 | 含义 |
| --- | --- |
| `NO_RECORD` | 本企业对象已解析，但没有会话、消息或运行 |
| `NOT_CONNECTED` | 真实模型、工具、产品 Bot 或非空执行环境没有接入 |
| `MODULE_DISABLED` | G 中 B 关闭 |
| `CONFIG_MISSING` | L 缺少档案，或 B 未被 `SELECTED`，或 mode 缺失 |
| `TIMEOUT` | 这次调用超时。响应里没有运行对象，也不是金额 0 |
| `TIMED_OUT` | 已保存的运行步骤超时。只出现在 `FOUND` 的 `run_status` 里，不能和本次调用的 `TIMEOUT` 混在同一个响应 |
| `CANCELLED` | 已确认没有未知在途步骤后取消 |
| `RESULT_UNKNOWN` | 钉住原标识，不换新键，不补造回复 |
| `CAPABILITY_UNAVAILABLE` | 没有获准实现。它不是 `UNBOUND`，也不是 `NO_RECORD` |
| `DEPENDENCY_UNAVAILABLE` | D、G、L、J 或 C 的所需端口不可用 |

模拟输出的 `output_origin` 是 `SIMULATED`，`data_origin` 是 `SYNTHETIC`，`model_connection` 是 `NOT_CONNECTED`，`completion_text` 是 null。开发工具里的模型调用不是 FERX 已接入模型。

三个版本字段在 P1 都是 null，状态 `NOT_CONNECTED`。适配口名称只允许 `SIMULATED_PLACEHOLDER`。`route_status` 是 `NOT_IN_P1`。用量和成本的状态是 `UNKNOWN`，数量、金额和币种是 null。未知不得写成 0。

## 4. 模式与不可信输入

对 `OPEN-L-B-MODE` 的候选答复：B 可以读取 `AGENT_PLACEHOLDER` 和 `BOT_PLACEHOLDER`。两个标签都不启动真实 Agent 或 Bot。P1 的 `execution_environment_ref` 必须为 null；非空返回 `NOT_CONNECTED`，不创建运行。该问题保持 OPEN，当前调用仍是 `CAPABILITY_UNAVAILABLE`。

消息来源只允许 `USER_TEXT`、`EXTERNAL_TEXT`、`MODEL_OUTPUT`。信任固定 `UNTRUSTED`，效果固定 `NONE`。正文不能授予 D 权限，不能形成或消费 C 批准，不能领取授权。需求 73 在 P1 只要求做这个区分。

写操作都有 `approval_ref` 字段。它只能缺失或为 null。非空返回 `VALIDATION_FAILED`，原因 `APPROVAL_NOT_ACCEPTED`，并且先于幂等查找。未声明字段同样拒绝，不能靠忽略字段绕过。B 不调用 C 的写操作。D 的 ALLOW 不是 C 批准。

## 5. 求值顺序

1. 请求体超过 1MiB 返回 `RESOURCE_LIMIT_EXCEEDED`。未声明字段、null、空串、错误枚举、错误 UUIDv4 或分页错误返回 `VALIDATION_FAILED`。`enterprise_id` 只有整键缺失才按可信企业处理。`limit` 只允许 1 到 100，`offset` 必须大于等于 0。
2. 无可信上下文返回 `UNAUTHENTICATED`。D 不可用返回 `DEPENDENCY_UNAVAILABLE(dependency=D)`。
3. B 关闭返回 `MODULE_DISABLED`。G 不可用返回 `DEPENDENCY_UNAVAILABLE(dependency=G)`。
4. L 不可用返回 `DEPENDENCY_UNAVAILABLE(dependency=L)`。缺档案、B 未被选择或 mode 缺失返回 `CONFIG_MISSING`。mode 不是两个占位值之一返回 `VALIDATION_FAILED`。
5. 无获准实现返回 `CAPABILITY_UNAVAILABLE`。本 M0 只有通过前四步才停在这里。前四步的拒绝仍然有效。
6. 跨企业或未解析对象返回 `RESOURCE_NOT_VISIBLE`。带 `role_id` 时要问 J；J 不可用不得当成无绑定。D 拒绝返回 `PERMISSION_DENIED`。
7. 只有后续获准实现才进入业务结果。写入前核对幂等键和 revision。审计不可写返回 `AUDIT_UNAVAILABLE`，不产生新对象。

幂等范围是可信 `tenant_id`、操作名和 UUIDv4 键。同载荷回原结果。异载荷返回 `IDEMPOTENCY_CONFLICT`。权限撤销后不回放正文。创建会话的载荷是 `role_id` 和 `department_id`；缺失按 null，与可信企业相同的 `enterprise_id` 不算另一份载荷。会话 revision 从 1 开始。追加消息和开始运行必须带当前 `expected_revision`，成功后写成 `expected_revision+1`。重放返回第一次写下的 revision，不再次加 1。缺失是 `REVISION_REQUIRED`，过期是 `STALE_REVISION`。取消不推进 revision。

## 6. 公开操作

字段、错误和权限的完整结构在 `contract.json`。动作名都待 D 登记（`OPEN-B-D-ACTIONS`），未登记前默认拒绝。

| 操作 | 作用 | 幂等 | revision | 审批 |
| --- | --- | --- | --- | --- |
| `create_session` | 创建独立会话 | 必需 | 创建时不适用 | 不接受批准引用 |
| `get_session` | 读取会话和适配声明 | 不适用 | 不适用 | 不适用 |
| `append_message` | 追加不可信消息 | 必需 | 必需 | 不接受批准引用 |
| `list_messages` | 读回该会话的消息正文。会话不存在时 `items=null`；会话存在但没有消息时 `items=[]` | 不适用 | 不适用 | 不适用 |
| `start_simulated_run` | 登记一次模拟运行 | 必需 | 必需 | 不领取、不消费 |
| `get_run` | 读取运行、版本和未知成本 | 不适用 | 不适用 | 不适用 |
| `cancel_run` | 取消没有未知在途步骤的运行 | 必需 | 不适用 | 不消费授权 |
| `resolve_role_session_binding` | 给 J 的候选只读绑定端口 | 不适用 | 不适用 | 不适用 |

`resolve_role_session_binding` 只在获准实现之后才能返回 `BOUND` 或 `UNBOUND`。在此之前，J 按 `OPEN-J-09` 保持 `UNAVAILABLE` 和 `session_id=null`。`CAPABILITY_UNAVAILABLE` 不得被写成 `UNBOUND`。`binding_scope` 只复用 J 已有的 `ROLE_DEDICATED` 与 `DEPARTMENT_SHARED`。

## 9. R1 两处修正

`append_message` 和 `start_simulated_run` 在本企业没有该会话时，返回错误码 `NO_RECORD`，原因 `SESSION_NOT_IN_TENANT`。成功输出里的 `APPENDED`、`REPLAYED`、`SIMULATED_RECORDED` 不承载这个结果。响应没有成功对象，不生成 `message_id` 或 `run_id`，不改 revision，不写入。这发生在同键重放和 `expected_revision` 之前。示例是 `B-M0-R1-01-APPEND-NO-SESSION` 和 `B-M0-R1-01-RUN-NO-SESSION`。

`department_id` 非空而 `role_id` 缺失或为 null 时，返回 `VALIDATION_FAILED`，原因 `DEPARTMENT_REQUIRES_ROLE`。不调用 J，因为 J 的 `resolve_role_department` 必须带 `role_id`。两者都有时，只有 J 返回 `FOUND` 且部门匹配才创建会话。未解析或外企业是 `RESOURCE_NOT_VISIBLE`。不匹配是 `NO_RECORD`，原因 `ROLE_DEPARTMENT_MISMATCH`。J 不可用是 `DEPENDENCY_UNAVAILABLE(dependency=J)`。这些都不生成 `session_id`。示例是 `B-M0-R1-02-DEPARTMENT-ONLY` 和 `B-M0-R1-02-MISMATCH`。

同键同载荷的重放返回第一次的结果，不把当前 revision 退回去。`cancel_run` 的载荷包含 `run_id`。

## 7. 归属与依赖

装配初始化端口是 `D`、`G`、`L`。岗位与部门解析归 `J`，本次只写入依赖声明，不改 J 的文件，也不表示 J 已经装配。C、E、F、H 不是初始化依赖。

B 不拥有身份和审计（D）、开关（G）、企业档案和 mode（L）、岗位（J）、批准和领取（C）、通知（H）、连接器尝试（E）、运维指标（F）。候选表 `b_session`、`b_message`、`b_run` 本次不创建。

## 8. 用例与仍开放的问题

`B-M0-ISOLATION`、`B-M0-AVAILABILITY`、`B-M0-TRUST`、`B-M0-CONSUMERS`、`B-M0-DB-PLAN` 的输入和预期在 JSON 中。全部 `NOT_RUN`。`B-M0-DB-PLAN` 只引用 TC05 和 TC20 的原义，本里程碑不建库，也不把这两条标成通过。TC17 仍是数据库或审计不可写，本模块不把它改名为 Dry Run。

保持 OPEN，且不代签：`OPEN-J-09`、`OPEN-L-B-MODE`、`OPEN-B-D-ACTIONS`、`OPEN-B-C-BOUNDARY`、`OPEN-B-AUDIT`、`OPEN-B-F-METRIC`、`OPEN-G-08`。

上面 M0 用例的数据库重启和真实 PostgreSQL 仍然是 `NOT_RUN`。离线行为见第 10 节。

## 10. P1-B-M1-01 离线实现

作者 Cursor，`author_id=cursor`。实现位于 `src/ferx/modules/ai_runtime`。求值顺序的前四步不变。第 5 步不再把获准的离线实现挡成 `CAPABILITY_UNAVAILABLE`。

成功的模拟运行返回 `SIMULATED_RECORDED`。`completion_text` 仍是 null，三个版本字段仍是 null，`status=NOT_CONNECTED`，用量和成本仍是 `UNKNOWN` 且数量、金额、币种为 null。调用超时是错误 `TIMEOUT`，响应里没有运行对象，也没有金额 0。模拟步骤超时会记下 `run_status=TIMED_OUT`，这次调用本身仍是错误 `TIMEOUT`，原因 `SIMULATED_STEP_TIMED_OUT`。`RESULT_UNKNOWN` 钉住原运行，取消不能把它改成 `CANCELLED`。

`AGENT_PLACEHOLDER` 和 `BOT_PLACEHOLDER` 只是档案标签。非空 `execution_environment_ref` 返回 `NOT_CONNECTED`，不创建运行。跨企业引用返回 `RESOURCE_NOT_VISIBLE`，响应不含对方标识或正文。独立会话的消息不互通。

写操作在审计端口拒绝时返回 `AUDIT_UNAVAILABLE`，并且不产生对象。数据库重启后的保留、RLS 和单迁移执行都是 `NOT_RUN`。提案在 `docs/modules/B/M1-pg-migration-proposal.md`，没有执行。有岗位的会话绑定范围是 `ROLE_DEDICATED`。当前创建入口没有部门共享开关，所以不另造第三种范围。

## 11. P1-B-M2-01 离线边界

作者仍是 Cursor，`author_id=cursor-dev`。技术 seat=`claude` 只为门禁兼容。这一节只描述离线合成行为。真实 PostgreSQL、新连接读回和重启仍是 `NOT_RUN`。

岗位绑定只返回本企业会话。他企业查询同一个 `role_id` 得到 `NO_RECORD`，响应里没有本企业会话标识。消息修订不符返回 `STALE_REVISION`，不写消息。`deadline_at` 早于或等于离线时钟时，新的模拟开始返回 `TIMEOUT` / `DEADLINE_PASSED`，不新建运行，也不把已有 `TIMED_OUT` 改成成功。`RESULT_UNKNOWN` 取消后仍是未知。已取消的运行再次取消不新建运行，`new_steps_started` 和 `external_request_sent` 都是 false。当前许可已拒绝时，同键重放返回 `PERMISSION_DENIED`，不回放旧成功正文。消费者边界保持 `NOT_CONNECTED`，调用数是 0，不新建主体。创建会话、追加消息、开始运行和取消，都只在锁内确认仍可写入之后才写完成审计。输掉修订的开始不留下 `SIMULATED_RECORDED`。调用超时和取消一个不存在的运行都不新建运行。步骤超时和结果未知会留下失败运行，但不推进会话修订；随后另一次成功运行不能改写那条失败运行。模块关闭后，同键重放不返回旧会话正文。他企业不能追加消息，也读不到本企业运行。成功的模拟运行仍不发出外部请求，消费者状态是 `NOT_CONNECTED`。取消之后另一次显式开始留下新运行，旧运行保持 `CANCELLED`。创建和追加在当前许可拒绝、或模块未被选择时，不回放旧正文。模拟步骤把时钟推进到截止时间之后时，不记成功运行，不推进修订，也不写 `SIMULATED_RECORDED` 审计。提交落库前当前许可已经拒绝时，同样不新建运行。创建会话、追加消息和取消使用同一规则。
