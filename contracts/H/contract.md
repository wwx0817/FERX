# 模块 H (交互/消息/工作台) - P1-M0 契约文档

## 1. 概览与设计定位
模块 H (interaction) 负责通知消息分发 (`send_notification`)、消息列表只读查询 (`query_notifications`)、岗位 Web 工作台聚合只读服务 (`get_workbench_summary`)、企业管理看板指标汇总只读服务 (`get_management_dashboard`) 以及交互渠道就绪状态查询 (`get_channel_status`) 的 M0 候选契约。

- **阶段与状态**：本规范处于 P1 阶段、`0.1.0-proposed` 版本、`DRAFT` 状态。
- **责任边界**：
  - 需求 56 (通知与微信接入)：P1 仅提供消息数据与查询接口骨架，外部渠道及真实微信接入延期至 P2/P3；移动网页不能代替原生微信。
  - 需求 58 (岗位 Web 工作台)：P1 仅提供岗位待办与状态的后端聚合只读接口，无前端页面（P3 规划）。
  - 需求 60 (管理看板)：P1 仅提供跨部门进度与状态的只读汇总接口，不产生超级 Agent 自主经营权限，无前端页面（P3 规划）。
  - 需求 66 (FERX 微信小程序)：P1 阶段账号/资质未就绪保持阻塞，明确返回不可用状态 (`UNAVAILABLE`)，不伪造小程序可用。
- **运行边界**：本 M0 没有任何运行时实现。不连接真实微信开放平台、短信网关或外部推送系统；不建立物理数据库表、消息队列（Kafka/Redis）或迁移脚本。所有操作当前调用结果均为 `CAPABILITY_UNAVAILABLE`。所有测试用例均为 `NOT_RUN`。

## 2. 共享语义与执行判别

### 2.1 可信身份与对象解析
- **可信上下文**：企业 (`tenant_id`) 与执行主体 (`principal_id`) 只能从 D 模块 `verify_identity` 服务端产生的可信上下文中提取。请求中的 `enterprise_id` 仅为客户端声明，与可信企业不一致时直接拒绝（`PERMISSION_DENIED`，不写入、不返回对象正文），绝不可用于构造身份或提权。
- **对象归属自主解析**：H 模块负责对 `notification_id`、`recipient_id`、`channel_id` 自行解析其实际所属企业，再提交 D 模块 `authorize_action` 进行判决。严禁信任请求自报的对象归属。
- **隐蔽原则 (Concealment)**：跨企业访问通知或看板、或者对象不存在时，统一返回 `RESOURCE_NOT_VISIBLE`（或 `PERMISSION_DENIED`），响应体中严禁包含他企业的任何标识、正文或存在证明，杜绝跨租户嗅探。

### 2.2 统一错误封装与状态判别矩阵
错误响应采用与已批准 D/E/A 模块对齐的错误封装结构：`code`（必填）、`reason`（可空）、`dependency`（可空，取值 `D|G|L|J|C`）、`field`（可空）、`trace_id`（必填）、`retryable`（必填布尔）。错误响应中绝不包含 `data`、`results` 或业务正文。

请求执行严格按以下 7 步判别顺序求值：
1. **输入合法性/大小**：超限返回 `RESOURCE_LIMIT_EXCEEDED`（默认上限 1MiB），格式错误返回 `VALIDATION_FAILED`。
2. **可信身份**：无可信上下文返回 `UNAUTHENTICATED`；D 认证端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
3. **模块开关 (G)**：H 模块在 G 中关闭返回 `MODULE_DISABLED`；G 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="G")`。
4. **企业实例配置 (L)**：L 中该企业缺少 H 所需通知渠道配置返回 `CONFIG_MISSING`；L 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="L")`。
5. **能力实现检查**：本操作无获准实现返回 `CAPABILITY_UNAVAILABLE`（本 M0 所有操作均在此步停止）。
6. **对象归属与权限检查**：对象不存在或属他企业返回 `RESOURCE_NOT_VISIBLE`；D 判 DENY 返回 `PERMISSION_DENIED`；D 判 UNAVAILABLE 返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
7. **业务执行与状态判别矩阵**：
   - **命中记录**：响应 `status="FOUND"`，返回匹配的数据对象或非空列表。
   - **有权但合法无记录**：响应 `status="NO_RECORD"`，返回空列表或默认空结构。此为明确空状态，不是业务结论，不回退模拟数据。
   - **渠道未接入**：外部通知通道（如微信）未连接时返回 `CHANNEL_NOT_CONNECTED`，不伪造发送成功。
   - **模块关闭**：返回错误 `MODULE_DISABLED`。
   - **缺配置**：返回错误 `CONFIG_MISSING`。
   - **依赖不可用**：返回错误 `DEPENDENCY_UNAVAILABLE`（标明具体依赖组件）。
   - **超时**：返回错误 `TIMEOUT`，不得将超时伪装成空数组或正常空结果。
   - **写入结果未知**：返回错误 `RESULT_UNKNOWN`，客户端必须以原请求键核对，不得换新键盲重做。
   - **审计不可用**：D 审计不可写返回错误 `AUDIT_UNAVAILABLE`，阻止新写入。

### 2.3 写入请求幂等、副作用与 UNKNOWN 恢复
- **请求去重键**：由 `(trusted_tenant_id, send_notification, request_id)` 三元组严格构成。不同企业的相同 `request_id` 属于不同命名空间，绝不跨企业共享。
- **重放权限复核**：命中既有逻辑去重键且载荷一致时，每次（包含重放）必须先按可信上下文重新经 D 模块复核当前权限。权限有效时回放原记录（`result_kind="REPLAYED"`，返回原 `notification_id`）；若当前权限已被管理员撤销，直接返回 `PERMISSION_DENIED`，绝不回放历史成功正文。
- **冲突与写入副作用**：同键异载荷返回 `IDEMPOTENCY_CONFLICT`；`send_notification` 创建新通知记录并追加 D 审计，具有写入副作用；操作为新增消息，`expected_revision` 不适用。M0 不提供就地覆盖或更新操作。
- **UNKNOWN 恢复规则**：写入操作若发生超时或结果丢失（返回 `RESULT_UNKNOWN`），客户端保留原 `request_id` 并重新提交原载荷进行查询核对：若原记录已落库成功则回放，若未决则继续返回 `RESULT_UNKNOWN`；只有确认未到达时才作为首次请求执行。禁止更换新 `request_id` 盲目重做。

## 3. 接口操作规范

### 3.1 发送通知 (`send_notification`)
- **用途**：发送站内业务通知或向指定交互渠道派发消息。
- **输入**：`request_id` (UUIDv4)、`enterprise_id` (声明值)、`recipient_id` (接收人)、`channel_type` (`INTERNAL` | `WECHAT_MINIPROGRAM` | `WECHAT_OFFICIAL` | `SMS` | `EMAIL`)、`notification_type` (`TASK_ASSIGNED` | `APPROVAL_REQUEST` | `SYSTEM_ALERT` | `PROGRESS_UPDATE`)、`title` (1-256字符)、`content` (1-65536字符)、`related_task_id` (可空)、`metadata` (可空)。
- **输出**：`result_kind` (`CREATED` | `REPLAYED`)、`notification_id` (UUIDv4)、`delivery_status` (`PENDING` | `DELIVERED` | `CHANNEL_NOT_CONNECTED`)、`created_at` (RFC3339 UTC)。
- **错误**：`VALIDATION_FAILED`, `RESOURCE_LIMIT_EXCEEDED`, `UNAUTHENTICATED`, `PERMISSION_DENIED`, `RESOURCE_NOT_VISIBLE`, `MODULE_DISABLED`, `CONFIG_MISSING`, `DEPENDENCY_UNAVAILABLE`, `CAPABILITY_UNAVAILABLE`, `IDEMPOTENCY_CONFLICT`, `AUDIT_UNAVAILABLE`, `RESULT_UNKNOWN`。
- **权限**：动作 `h.notification.send`，由 D 裁决。

### 3.2 通知查询 (`query_notifications`)
- **用途**：只读查询当前主体所属企业的通知列表与消息详情。
- **输入**：`enterprise_id`、`recipient_id` (可空，默认当前主体)、`channel_type` (可空)、`notification_type` (可空)、`status` (可空)、`limit` (1-100，默认20)、`offset` (>=0)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`items` (通知摘要列表，无记录时为 `[]`)、`total_count` (匹配总数，无记录时为 0)。
- **权限**：动作 `h.notification.query`。

### 3.3 岗位工作台聚合摘要 (`get_workbench_summary`)
- **用途**：获取指定岗位的 Web 工作台聚合汇总数据（只读服务接口，P1 无前端页面）。
- **输入**：`enterprise_id`、`role_id`、`department_id`。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`summary` (`role_id`, `pending_tasks_count`, `pending_approvals_count`, `unread_notifications_count`, `system_status_snapshot`；仅 `FOUND` 时为非空对象，`NO_RECORD` 时为 `null`)。
- **权限**：动作 `h.workbench.view`。

### 3.4 管理看板数据汇总 (`get_management_dashboard`)
- **用途**：获取企业级管理看板汇总数据（跨部门进度、系统健康概览、问题分派汇总；只读服务接口，P1 无前端页面）。
- **输入**：`enterprise_id`、`view_scope` (`OVERVIEW` | `DEPARTMENTS` | `HEALTH_STATUS`)、`time_range` (`1D` | `7D` | `30D`)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`dashboard` (`tenant_id`, `view_scope`, `department_progress_list`, `incident_summary`, `system_health`；仅 `FOUND` 时为非空对象，`NO_RECORD` 时为 `null`)。
- **权限**：动作 `h.dashboard.view`，仅允许管理角色访问，严禁产生超级 Agent 自主经营。

### 3.5 交互渠道状态查询 (`get_channel_status`)
- **用途**：查询各交互渠道的配置与可用性状态。
- **输入**：`enterprise_id`、`channel_type` (可空)。
- **输出**：`channels` 列表，明确微信小程序为 `UNAVAILABLE`（资质未就绪保持阻塞）。
- **权限**：动作 `h.channel.status`。

## 4. 数据归属与外部边界
- `h_notifications`、`h_notification_requests` 为 H 候选数据资产（M0 不建物理表）。
- 身份、权限判定与审计日志属于 D 模块权威，H 只引用。
- 部门组织结构与岗位 Agent 状态归 J 模块，H 仅只读聚合。
- 业务审批流与一次性授权归 C 模块，H 仅只读聚合并支持消息关联。
- 企业通知偏好配置归 L 模块，H 仅只读读取。

## 5. 依赖拓扑与开放问题
- **装配加载依赖**：`dependencies: ["D", "G", "L"]`。均为单字符、无循环依赖。
- **开放问题 (OPEN-H-01 至 07)**：
  - `OPEN-H-01`: 装配顺序与完整依赖图无环核对。
  - `OPEN-H-02`: H 动作词汇在 D 的统一登记。
  - `OPEN-H-03`: 微信小程序主体资质与账号准入核实（需求 66 在 P1 保持阻塞）。
  - `OPEN-H-04`: 外部推送通道连接器规范与 E 模块职责分工。
  - `OPEN-H-05`: 岗位工作台与 J/C 模块数据结构对齐。
  - `OPEN-H-06`: 通知历史数据保留周期与归档清除机制。
  - `OPEN-H-07`: 规范化载荷摘要编码与请求去重保留期。
