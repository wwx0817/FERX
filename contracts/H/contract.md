# 模块 H (交互/消息/工作台) - P1-M0 契约文档 (R2 修订版)

## 1. 概览与设计定位
模块 H (interaction) 负责通知消息分发 (`send_notification`)、消息列表只读查询 (`query_notifications`)、岗位 Web 工作台聚合只读服务 (`get_workbench_summary`)、企业管理看板指标汇总只读服务 (`get_management_dashboard`) 以及交互渠道就绪状态查询 (`get_channel_status`) 的 M0 候选契约。

- **阶段与状态**：本规范处于 P1 阶段、`0.1.0-proposed` 版本、`DRAFT` 状态、修复轮次 `R2`。
- **责任边界**：
  - 需求 56 (通知与微信接入)：P1 仅提供消息数据与查询接口骨架，外部渠道及真实微信接入延期至 P2/P3；移动网页不能代替原生微信。
  - 需求 58 (岗位 Web 工作台)：P1 仅提供岗位待办与状态的后端聚合只读接口，无前端页面（P3 规划）。
  - 需求 60 (管理看板)：P1 仅提供跨部门进度与状态的只读汇总接口，不产生超级 Agent 自主经营权限，无前端页面（P3 规划）。
  - 需求 66 (FERX 微信小程序)：P1 阶段账号/资质未就绪保持阻塞，明确返回不可用状态 (`UNAVAILABLE`)，不伪造小程序可用。
- **运行边界**：本 M0 没有任何运行时实现。不连接真实微信开放平台、短信网关或外部推送系统；不建立物理数据库表、消息队列（Kafka/Redis）或迁移脚本。所有操作当前调用结果均为 `CAPABILITY_UNAVAILABLE`。所有测试用例均为 `NOT_RUN`。

## 2. 共享语义与执行判别

### 2.1 可信身份与对象解析
- **可信上下文**：企业 (`tenant_id`) 与执行主体 (`principal_id`) 只能从 D 模块 `verify_identity` 服务端产生的可信上下文中提取。请求中的 `enterprise_id` 仅为客户端声明，与可信企业不一致时直接拒绝（`PERMISSION_DENIED`，不写入、不返回对象正文），绝不可用于构造身份或提权。
- **对象归属自主解析与提供方边界 (H-R2-02, H-R2-03)**：
  - H 模块自主解析 `notification_id` 所属企业；`recipient_id` 必须为本企业已注册成员（经 D 验证），不存在或属他企业返回 `RESOURCE_NOT_VISIBLE`。
  - `related_task_id` 关联 C 审批任务或 K 问题单：当调用者**显式提供非空 `related_task_id`** 时，H 必须通过 C `get_task_owner` 或 K `get_incident_owner` 公开端口获取可信归属后交 D 判权；若关联端口未接入、不可用或归属未决，**必须严格返回 `DEPENDENCY_UNAVAILABLE` 或 `RESOURCE_NOT_VISIBLE` 拒绝请求，绝不得偷偷清空关联后创建另一条无关联通知**；省略或显式传 `null` 时按已定义的无关联消息处理；未确认前该关联路径保持 OPEN (`OPEN-H-09`)。
  - 岗位与部门 (`role_id`, `department_id`) 归 J 模块权威：显式指定的 `role_id` 若未在当前企业可信解析（岗位不存在或属他企业），**必须统一返回 `RESOURCE_NOT_VISIBLE`（或 `PERMISSION_DENIED`），杜绝跨租户探测岗位存在性**；仅当岗位通过 J `resolve_role_department` 确认为本企业有效岗位且主体有权访问、但无工作台记录时，才返回 `NO_RECORD`。
- **隐蔽原则 (Concealment)**：跨企业访问通知、工作台、看板或引用的关联对象时，或者显式指定对象未在当前企业可信解析时，统一返回 `RESOURCE_NOT_VISIBLE`（或 `PERMISSION_DENIED`），响应体中严禁包含他企业的任何标识、正文或存在证明，杜绝跨租户嗅探。

### 2.2 统一错误封装与状态判别矩阵
错误响应采用与已批准 D/E/A 模块对齐的错误封装结构：`code`（必填）、`reason`（可空）、`dependency`（可空，取值 `D|G|L|J|C|F|K|H`）、`field`（可空）、`trace_id`（必填）、`retryable`（必填布尔）。错误响应中绝不包含 `data`、`results` 或业务正文。

请求执行严格按以下 7 步判别顺序求值：
1. **输入合法性/大小**：超限返回 `RESOURCE_LIMIT_EXCEEDED`（默认上限 1MiB）；格式错误返回 `VALIDATION_FAILED`（严格遵循确定性校验：`limit` 必须在 1-100 之间，超限报 `LIMIT_OUT_OF_BOUNDS` 拒绝，严禁隐式截断；`offset` 必须 >= 0，负数报 `OFFSET_INVALID` 拒绝；非法枚举直接报 `VALIDATION_FAILED`）。
2. **可信身份**：无可信上下文返回 `UNAUTHENTICATED`；D 认证端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
3. **模块开关 (G)**：H 模块在 G 中关闭返回 `MODULE_DISABLED`；G 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="G")`。
4. **企业实例配置 (L)**：L 中该企业缺少 H 所需通知渠道配置返回 `CONFIG_MISSING`；L 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="L")`。
5. **能力实现检查**：本操作无获准实现返回 `CAPABILITY_UNAVAILABLE`（本 M0 所有操作均在此步停止）。
6. **对象归属与权限检查**：对象不存在或属他企业返回 `RESOURCE_NOT_VISIBLE`；显式关联任务/岗位解析失败严格返回相应依赖不可用或不可见拒绝；D 判 DENY 返回 `PERMISSION_DENIED`；D 判 UNAVAILABLE 返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
7. **业务执行与状态判别矩阵 (H-R2-01, H-R2-02 确定性规范)**：
   - `send_notification` 站内投递成功：载体 `delivery_status="DELIVERED"`。
   - `send_notification` 进入异步队列（P2）：载体 `delivery_status="PENDING"`。
   - `send_notification` 外部通道未连接（如微信）：载体 `delivery_status="CHANNEL_NOT_CONNECTED"`（诚实记录未接入，绝不虚报为 DELIVERED）。
   - `query_notifications` 命中记录：载体 `status="FOUND"`，返回匹配列表。
   - `query_notifications` 合法无记录：载体 `status="NO_RECORD"`，返回空列表 `items=[]` 且 `total_count=0`（明确空状态，不是业务失败）。
   - `get_workbench_summary` 命中岗位工作台：载体 `status="FOUND"`，`summary` 非空对象，各字段独立报告状态与值；`unread_notifications` 在 `UNAVAILABLE` 时 `count` 必须为 `null`，绝不以 0 冒充测量。
   - `get_workbench_summary` 岗位未解析或属他企业：载体 `error="RESOURCE_NOT_VISIBLE"`（隐蔽原则，杜绝跨租户探测岗位存在性）。
   - `get_workbench_summary` 本企业有效岗位但无工作台记录/未初始化：载体 `status="NO_RECORD"`，`summary=null`。
   - `get_management_dashboard` 命中看板：载体 `status="FOUND"`，`dashboard` 非空对象，各字段独立报告状态与数据。
   - `get_management_dashboard` 看板无配置/记录：载体 `status="NO_RECORD"`，`dashboard=null`。
   - `get_channel_status` 渠道可用性声明：载体 `channels[].availability`，取值 `CONFIGURED | NOT_CONNECTED | UNAVAILABLE`（无顶层 status 歧义；微信小程序在 P1 标为 `UNAVAILABLE`）。
   - 依赖缺失或超时：顶层依赖缺失或超时直接返回错误码 `DEPENDENCY_UNAVAILABLE` 或 `TIMEOUT`；工作台与看板字段级软依赖缺失或超时在对应字段的 `status` 标注 `UNAVAILABLE`、`NOT_CONNECTED` 或 `TIMEOUT` 且数据值为 `null`，绝不假写为已测量的 `0` 或空记录。若 H 内部存储服务整体不可用，顶层返回 `DEPENDENCY_UNAVAILABLE(dependency="H")`。
   - 写入结果未知：`RESULT_UNKNOWN`，按原请求键核对，不得盲目重发。
   - 显式提供 `related_task_id` 但归属未决或端口未接入：严格拒绝（返回 `DEPENDENCY_UNAVAILABLE` 或 `RESOURCE_NOT_VISIBLE`），绝不偷偷清空关联后创建无关联通知。
   - 审计不可用：D 审计不可写返回错误 `AUDIT_UNAVAILABLE`，拒绝新写入。

### 2.3 写入请求幂等、副作用与 UNKNOWN 恢复
- **请求去重键**：由 `(trusted_tenant_id, send_notification, request_id)` 三元组严格构成。不同企业的相同 `request_id` 属于不同命名空间，绝不跨企业共享。
- **业务内容唯一性与请求去重严格区分**：去重仅针对同请求键。正常业务允许使用新的 `request_id` 向同一接收人发送相同标题与内容的新消息，正常创建并分发，不作为幂等冲突拒绝。
- **规范化载荷摘要 (Canonical Payload Digest)**：采用 SHA-256，完整覆盖 `trusted_tenant_id`、发起主体 `principal_id`、操作名 `send_notification`、`recipient_id`、`channel_type`、`notification_type`、`title`、`content`、规范化 `canonical_related_task_id`（无值记 "null"）、以及规范化 `canonical_metadata`（按键字典序紧凑 JSON，无值记 "null"）。绝不包含易变的 `request_id`、`trace_id` 或声明 `enterprise_id`。摘要必须准确反映最终获准的原请求语义。
- **重放权限复核**：命中既有逻辑去重键且载荷一致时，每次（包含重放）必须先按可信上下文重新经 D 模块复核当前权限。权限有效时回放原记录（`result_kind="REPLAYED"`，返回原 `notification_id`）；同键异载荷返回 `IDEMPOTENCY_CONFLICT`；若当前权限已被管理员撤销，直接返回 `PERMISSION_DENIED`，绝不回放历史成功正文。
- **副作用生命周期与 UNKNOWN 恢复**：
  - `send_notification` 写入副作用生命周期：1. 预留请求去重记录 (`PENDING`) -> 2. 追加 D 安全审计 (`h.notification.send`) -> 3. 提交内部消息记录 -> 4. 尝试外部通道派发（未连接则诚实记录 `CHANNEL_NOT_CONNECTED`）。D 审计与消息提交一致性协议列为 OPEN (`OPEN-H-08`)，未确认前不启用写。
  - 发生超时或返回 `RESULT_UNKNOWN` 时，客户端必须使用原 `request_id` 与原载荷重新提交查询核对：若已落库则回放，若未决则继续返回 `RESULT_UNKNOWN`；只有确认未到达时才作为首次请求执行。严禁更换新 `request_id` 盲目重发，杜绝产生重复副作用。

## 3. 接口操作规范

### 3.1 发送通知 (`send_notification`)
- **用途**：发送站内业务通知或向指定交互渠道派发消息。
- **输入**：
  - `request_id` (string, UUIDv4, 必填)：去重键核心。
  - `enterprise_id` (string, 必填)：声明值，必须与可信租户一致。
  - `recipient_id` (string, 必填)：接收人标识，H 自行解析归属。
  - `channel_type` (string, 必填, 枚举: `INTERNAL` | `WECHAT_MINIPROGRAM` | `WECHAT_OFFICIAL` | `SMS` | `EMAIL`)。
  - `notification_type` (string, 必填, 枚举: `TASK_ASSIGNED` | `APPROVAL_REQUEST` | `SYSTEM_ALERT` | `PROGRESS_UPDATE`)。
  - `title` (string, 必填, 长度 1-256 字符，禁止控制字符)。
  - `content` (string, 必填, 长度 1-65536 字符)。
  - `related_task_id` (string|null, 选填)：关联业务任务 ID，显式提供非空值时必须通过 C `get_task_owner` 或 K `get_incident_owner` 解析归属并由 D 鉴权，解析失败或未接入必须严格返回 `DEPENDENCY_UNAVAILABLE` 或 `RESOURCE_NOT_VISIBLE` 拒绝请求，绝不得偷偷清空关联后创建无关联通知；省略或显式传 `null` 时按无关联普通通知处理；协议 OPEN (`OPEN-H-09`)。
  - `metadata` (object|null, 选填)：业务扩展元数据，纳入规范化摘要计算。
- **输出**：`result_kind` (`CREATED` | `REPLAYED`)、`notification_id` (UUIDv4)、`delivery_status` (`PENDING` | `DELIVERED` | `CHANNEL_NOT_CONNECTED`)、`created_at` (RFC3339 UTC)。外部未接入通道返回 `CHANNEL_NOT_CONNECTED`，绝不虚报为 `DELIVERED`。
- **错误**：`VALIDATION_FAILED`, `RESOURCE_LIMIT_EXCEEDED`, `UNAUTHENTICATED`, `PERMISSION_DENIED`, `RESOURCE_NOT_VISIBLE`, `MODULE_DISABLED`, `CONFIG_MISSING`, `DEPENDENCY_UNAVAILABLE`, `CAPABILITY_UNAVAILABLE`, `IDEMPOTENCY_CONFLICT`, `AUDIT_UNAVAILABLE`, `RESULT_UNKNOWN`。
- **权限**：动作 `h.notification.send`，由 D 登记并裁决（`OPEN-H-02`）。

### 3.2 通知查询 (`query_notifications`)
- **用途**：只读查询当前主体所属企业的通知列表与消息详情（严格确定性分页与过滤）。
- **输入**：
  - `enterprise_id` (string, 必填)。
  - `recipient_id` (string|null, 选填，默认当前主体)。
  - `channel_type` (string|null, 选填枚举)。
  - `notification_type` (string|null, 选填枚举)。
  - `status` (string|null, 选填枚举: `PENDING` | `DELIVERED` | `CHANNEL_NOT_CONNECTED`)。
  - `limit` (integer, 选填，默认 20，合法范围 1-100。若 `limit < 1` 或 `limit > 100` 直接报 `VALIDATION_FAILED(field=limit, reason=LIMIT_OUT_OF_BOUNDS)` 拒绝，严禁隐式截断)。
  - `offset` (integer, 选填，默认 0。必须 `>= 0`，若 `offset < 0` 直接报 `VALIDATION_FAILED(field=offset, reason=OFFSET_INVALID)` 拒绝)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`items` (通知列表，无记录时为 `[]`)、`total_count` (匹配总数，无记录时为 0)。
- **权限**：动作 `h.notification.query`（`OPEN-H-02`）。

### 3.3 岗位工作台聚合摘要 (`get_workbench_summary`)
- **用途**：获取指定岗位的 Web 工作台聚合汇总数据（只读服务接口，P1 无前端页面）。
- **输入**：
  - `enterprise_id` (string, 必填)。
  - `role_id` (string, 必填)：通过 J `resolve_role_department` 解析归属，未解析或属他企业严格返回 `RESOURCE_NOT_VISIBLE`。
  - `department_id` (string, 必填)：必须与 `role_id` 归属一致。
- **输出 (H-R2-01 逐字段显式状态与空值规范)**：
  - `status`: `FOUND` | `NO_RECORD`。
  - `summary`: 仅 `status=FOUND` 时为聚合对象，本企业有效岗位但无工作台记录时为 `null`。包含：
    - `role_id`: 岗位标识。
    - `pending_tasks`: 对象 `{ status, count }`。状态取值 `MEASURED | UNAVAILABLE | NOT_CONNECTED | TIMEOUT`。仅 `MEASURED` 时为查得实际非负整数；J 模块未接入/不可用/超时必须为 `null`，绝不可假写为 `0`。
    - `pending_approvals`: 对象 `{ status, count }`。状态取值 `MEASURED | UNAVAILABLE | NOT_CONNECTED | TIMEOUT`。来自 C 模块；未接入/不可用/超时必须为 `null`，绝不可假写为 `0`。
    - `unread_notifications`: 对象 `{ status, count }`。状态取值 `MEASURED | UNAVAILABLE`。`count` 为 `integer|null`。仅 `MEASURED` 时为实际查得非负整数（无未读消息为 0）；H 存储服务不可用或降级时，`status=UNAVAILABLE` 且 `count=null`，绝不以 0 冒充测量。
    - `system_status_snapshot`: 对象 `{ status, snapshot }`。状态取值 `MEASURED | UNAVAILABLE | NOT_CONNECTED | TIMEOUT`。来自 F 模块；未接入/不可用/超时必须为 `null`。
- **权限**：动作 `h.workbench.view`（`OPEN-H-02`）。

### 3.4 管理看板数据汇总 (`get_management_dashboard`)
- **用途**：获取企业级管理看板汇总数据（跨部门进度、系统健康概览、问题分派汇总；只读服务接口，P1 无前端页面）。
- **输入**：
  - `enterprise_id` (string, 必填)。
  - `view_scope` (string, 必填, 枚举: `OVERVIEW` | `DEPARTMENTS` | `HEALTH_STATUS`)。
  - `time_range` (string, 选填, 枚举: `1D` | `7D` | `30D`, 默认 `7D`)。
- **输出**：
  - `status`: `FOUND` | `NO_RECORD`。
  - `dashboard`: 仅 `status=FOUND` 时为聚合对象，无记录为 `null`。包含：
    - `tenant_id`: 企业标识。
    - `view_scope`: 视图维度。
    - `department_progress`: 对象 `{ status, items }`。状态取值 `MEASURED | UNAVAILABLE | NOT_CONNECTED | TIMEOUT`。来自 J 模块；未接入/不可用/超时必须为 `null`（查得合法无记录为 `[]`）。
    - `incident_summary`: 对象 `{ status, data }`。状态取值 `MEASURED | UNAVAILABLE | NOT_CONNECTED | TIMEOUT`。来自 K 模块；未接入/不可用/超时必须为 `null`。
    - `system_health`: 对象 `{ status, data }`。状态取值 `MEASURED | UNAVAILABLE | NOT_CONNECTED | TIMEOUT`。来自 F 模块；未接入/不可用/超时必须为 `null`。
- **权限**：动作 `h.dashboard.view`（`OPEN-H-02`），仅限管理角色，严禁产生跨部门超级 Agent 自主经营权限。

### 3.5 交互渠道状态查询 (`get_channel_status`)
- **用途**：查询各交互与通知渠道的配置就绪与可用性状态。
- **输入**：
  - `enterprise_id` (string, 必填)。
  - `channel_type` (string|null, 选填枚举)。
- **输出**：
  - `channels`: 列表，每个元素包含 `channel_type`、`availability` (`CONFIGURED` | `NOT_CONNECTED` | `UNAVAILABLE`)、`readiness_note`。无顶层 status 歧义。微信小程序在 P1 明确标为 `UNAVAILABLE`（微信资质/账号未就绪保持阻塞）。
- **权限**：动作 `h.channel.status`（`OPEN-H-02`）。

## 4. 数据归属与外部边界
- `h_notifications`、`h_notification_requests` 为 H 候选数据资产（M0 不建物理表）。
- `h_workbench_views`、`h_dashboard_views` 仅为服务即时聚合视图，H 不建表、不持有状态。
- 身份、角色、权限判定与审计日志属于 D 模块权威，H 只引用。
- 部门组织结构与岗位 Agent 状态归 J 模块，H 仅只读聚合。
- 业务审批流与一次性授权归 C 模块，H 仅只读聚合并支持消息关联。
- 异常发现与问题分派汇总归 K 模块，H 仅只读看板引用与消息关联。
- 系统健康指标与诊断快照归 F 模块，H 仅只读引用。
- 企业通知偏好配置归 L 模块，H 仅只读读取。

## 5. 依赖拓扑与开放问题
- **装配加载依赖**：`dependencies: ["D", "G", "L"]`。均为单字符、局部无环。
- **提供方清晰区分**：
  - 装配注入提供方：D (认证/权限/审计), G (模块开关), L (企业通知配置)。
  - 运行期只读软依赖提供方：J (岗位/部门进度), C (待审批/任务所有权), F (系统健康快照), K (异常问题汇总/问题所有权)。
  - 软依赖缺失仅将相应字段标为 `UNAVAILABLE` 并返回 `null`，不阻断 H 模块加载，亦不阻断独立通知发送。
- **开放问题 (OPEN-H-01 至 10)**：
  - `OPEN-H-01`: 装配顺序与完整依赖图无环核对（D/G/L/bootstrap）。
  - `OPEN-H-02`: H 全部五大动作词汇（`h.notification.send`, `h.notification.query`, `h.workbench.view`, `h.dashboard.view`, `h.channel.status`）在 D 的统一登记。
  - `OPEN-H-03`: 微信小程序主体资质与账号准入核实（需求 66 在 P1 保持阻塞）。
  - `OPEN-H-04`: 外部推送通道连接器规范与 E 模块职责分工。
  - `OPEN-H-05`: 岗位工作台与 J/C 模块数据结构及枚举对齐。
  - `OPEN-H-06`: 通知历史数据保留周期与归档清除机制。
  - `OPEN-H-07`: 规范化载荷摘要编码与请求去重保留期。
  - `OPEN-H-08`: D 安全审计事务与 H 消息提交的一致性保证协议（未确认前默认禁写）。
  - `OPEN-H-09`: `related_task_id` 关联 C 审批任务与 K 问题单的跨模块归属解析公开端口（C `get_task_owner` / K `get_incident_owner`）。显式提供关联 ID 而未确认归属时严格默认拒绝，绝不静默置空后创建无关联消息；省略或传 `null` 时按无关联消息处理。
  - `OPEN-H-10`: 管理看板聚合 F 系统健康快照与 K 异常问题汇总的只读接口规范。
