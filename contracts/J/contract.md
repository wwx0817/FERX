# 模块 J (部门组织、岗位与协同) - P1-M0 契约文档

## 1. 概览与设计定位
模块 J (departments) 负责部门组织架构只读查询 (`get_department_structure`)、岗位归属解析权威服务 (`resolve_role_department`)、部门进度只读共享服务 (`get_department_progress`)、岗位 Agent 模拟配置查询 (`get_agent_profile`)、部门内全链路监测快照 (`get_pipeline_monitor_snapshot`) 以及部门成员名册查询 (`list_department_members`) 的 M0 候选契约。

- **阶段与状态**：本规范处于 P1 阶段、`0.1.0-proposed` 版本、`DRAFT` 状态。
- **责任边界**：
  - 需求 6 (部门模块化)：P1 提供企业部门组织架构查询与岗位定义解析权威服务；P2 选定岗位行为；P3 开发工作台页面。
  - 需求 7 (部门进度共享) & 需求 59 (部门进度看板)：P1 仅提供部门进度只读汇总服务，明确不授予跨部门写权限或命令权限，无前端 GUI 页面（P3 规划）。
  - 需求 8 (岗位Agent)：P1 仅提供岗位对应 Agent 模拟配置查询，明确标注为模拟模式 (`is_simulated: true`)，不接入真实大语言模型或外部 Bot；P2 选定岗位真实 Agent，P3 实现交互。
  - 需求 9 (岗位权限隔离)：基于 D 模块可信上下文与企业隐蔽原则的岗位与部门可见性数据隔离，杜绝跨部门/跨租户越权。
  - 需求 10 (部门内全链路监测)：P1 提供部门内任务流转与阻塞快照查询骨架，无前端 GUI 页面（P3 规划）。
- **运行边界**：本 M0 没有任何运行时实现。不接入真实大语言模型或自主 Bot，不产生跨部门指挥能力；不建立物理数据库表或迁移脚本。所有操作当前调用结果均为 `CAPABILITY_UNAVAILABLE`。所有测试用例均为 `NOT_RUN`。

## 2. 共享语义与执行判别

### 2.1 可信身份与租户隐蔽
- **可信上下文**：企业 (`tenant_id`) 与执行主体 (`principal_id`) 只能从 D 模块 `verify_identity` 服务端产生的可信上下文中提取。请求中的 `enterprise_id` 仅为客户端声明，与可信企业不一致时直接拒绝（`PERMISSION_DENIED`），绝不可用于构造身份或提权。
- **部门与岗位权威源**：J 模块为企业部门与岗位组织结构的唯一权威源。外部模块（如 H 工作台、D 授权、K 问题分派）必须通过 `resolve_role_department` 公开端口核验岗位与部门归属，严禁自建岗位表或信任请求自报归属。
- **进度只读共享边界**：部门进度共享（需求 7/59）仅为只读汇总服务，绝不因共享进度而授予调用方跨部门写权限、任务修改权限或状态强制流转权限。
- **岗位解析与隐蔽边界 (J-R1-02)**：显式请求的岗位标识 `role_id` 若在当前企业未解析或属外企业，严格统一返回 `RESOURCE_NOT_VISIBLE`（或 `PERMISSION_DENIED`，隐蔽原则，杜绝跨租户枚举嗅探）；仅当 `role_id` 经可信解析为本企业合法岗位但无绑定/无配置记录时，才返回独立无记录规则（`status="NO_RECORD"` 且对应字段为 `null`）。与 H/K 消费方隐蔽边界完全一致。
- **会话与配置权威源 (J-R1-03)**：B 模块为会话引用的唯一权威源；L 模块为企业组织配置与 Agent 模式来源；D 模块为身份与授权边界。J 仅在只读画像中声明岗位会话引用关系与模式来源，B 未就绪时固定返回 `UNAVAILABLE` 且 `session_id=null`，J 不自建会话库，不声称已联通。
- **隐蔽原则 (Concealment)**：跨企业访问部门、岗位或成员信息，或者显式对象未解析/属他企业时，统一返回 `RESOURCE_NOT_VISIBLE`（或 `PERMISSION_DENIED`），响应体中严禁包含他企业的任何标识或正文，杜绝跨租户嗅探。本企业合法对象无数据时返回 `NO_RECORD`，绝不与隐蔽混淆。

### 2.2 统一错误封装与状态判别矩阵
错误响应采用与已批准 D/E/A/H 模块对齐的统一结构：`code`（必填）、`reason`（可空）、`dependency`（可空，取值 `D|G|L|C|B|F|H`）、`field`（可空）、`trace_id`（必填）、`retryable`（必填布尔）。错误响应中绝不包含 `data`、`results` 或业务正文。

执行严格按 7 步判别顺序求值：
1. **输入合法性/大小**：超限返回 `RESOURCE_LIMIT_EXCEEDED`（默认上限 1MiB）；格式错误返回 `VALIDATION_FAILED`（严格遵循字段范围：`limit` 必须在 1-100 之间，超限报 `LIMIT_OUT_OF_BOUNDS` 拒绝，严禁隐式截断；`offset` 必须 >= 0，负数报 `OFFSET_INVALID` 拒绝；非法枚举报 `VALIDATION_FAILED`）。
2. **可信身份**：无可信上下文返回 `UNAUTHENTICATED`；D 认证端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
3. **模块开关 (G)**：J 模块在 G 中关闭返回 `MODULE_DISABLED`；G 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="G")`。
4. **企业实例配置检查 (L)**：L 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="L")`；L 端口可用但该企业缺少 J 必需配置返回 `CONFIG_MISSING`。
5. **能力实现检查**：本操作无获准实现返回 `CAPABILITY_UNAVAILABLE`（本 M0 所有操作停在此步）。
6. **对象归属与权限检查**：部门或岗位属他企业或未解析返回 `RESOURCE_NOT_VISIBLE`；D 判 DENY 返回 `PERMISSION_DENIED`；D 判 UNAVAILABLE 返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
7. **业务执行与状态判别 (J-R1-01, J-R1-02, J-R1-03)**：
   - `resolve_role_department` 显式岗位未解析或外企业：返回 `RESOURCE_NOT_VISIBLE`。
   - `resolve_role_department` 命中归属：`status="FOUND"`，返回 `role_info`。
   - `resolve_role_department` 本企业有效岗位无指定部门归属：`status="NO_RECORD"`，`role_info=null`。
   - `get_department_structure` 命中：`status="FOUND"`，返回 `departments` 列表。
   - `get_department_structure` 无记录：`status="NO_RECORD"`，`departments=[]`。
   - `get_department_progress` 命中（C 接入）：`status="FOUND"`，返回 `progress_summary`。
   - `get_department_progress` 命中（C 未接入/缺 C）：`status="FOUND"`，`progress_summary.tasks_summary.status="UNAVAILABLE"` 且各 count 为 null，`status_snapshot="UNAVAILABLE"`，不伪造 0。
   - `get_department_progress` 部门无记录：`status="NO_RECORD"`，`progress_summary=null`。
   - `get_agent_profile` 命中（B 未接入）：`status="FOUND"`，返回 `agent_profile`，明确携带 `is_simulated: true`，`session_binding.status="UNAVAILABLE"` 且 `session_id=null`，`config_source` 指向 L。
   - `get_agent_profile` 岗位无配置：`status="NO_RECORD"`，`agent_profile=null`。
   - `get_pipeline_monitor_snapshot` 命中（C 接入）：`status="FOUND"`，返回 `snapshot`。
   - `get_pipeline_monitor_snapshot` 命中（C 未接入/缺 C）：`status="FOUND"`，`health_status="UNAVAILABLE"`，`tasks_metric.status="UNAVAILABLE"` 且 count 为 null，绝不伪造 HEALTHY 或 0。
   - `get_pipeline_monitor_snapshot` 无记录：`status="NO_RECORD"`，`snapshot=null`。
   - `list_department_members` 命中：`status="FOUND"`，返回 `members` 列表与 `total_count`。
   - `list_department_members` 无记录：`status="NO_RECORD"`，`members=[]` 且 `total_count=0`。

### 2.3 模拟标记与权限纪律
- 所有 Agent 配置与链路监测数据必须显式携带 `is_simulated: true`，明确标为模拟关联配置，严禁谎称真实 Bot 或自主 Agent 运行。
- 模块 J 在 P1 阶段均为只读查询服务，不包含任何外部写入或状态流转副作用。

## 3. 接口操作规范

### 3.1 岗位归属解析权威端口 (`resolve_role_department`)
- **用途**：解析并核验指定岗位与部门的归属合法性（供 H 工作台、D 鉴权及 K 分派调用的权威端口）。
- **输入**：`enterprise_id` (string)、`role_id` (string, 1-64字符)、`department_id` (string|null)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`role_info` (`role_id`, `department_id`, `role_name`, `is_active`, `permission_level`；仅 `FOUND` 时非空，可信本企业有效岗位不匹配指定部门或没有适用记录时才按 `NO_RECORD` 返回 `null`；未解析/外企业报错 `RESOURCE_NOT_VISIBLE`)。
- **权限**：动作 `j.role.resolve`，由 D 登记并判定（`OPEN-J-02`）。
- **隐蔽与无记录判别 (J-R1-02)**：显式请求的 `role_id` 若在当前企业未解析或属外企业，严格统一返回 `RESOURCE_NOT_VISIBLE`（隐蔽原则，杜绝跨租户枚举嗅探）；仅当 `role_id` 经可信解析为本企业合法岗位但无绑定/无配置记录时，才返回独立无记录规则（`status="NO_RECORD"` 且 `role_info=null`）。与 H/K 消费方隐蔽边界完全一致。

### 3.2 部门组织架构查询 (`get_department_structure`)
- **用途**：只读查询企业部门组织架构树与层级列表。
- **输入**：`enterprise_id` (string)、`parent_department_id` (string|null)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`departments` 列表（包含 `department_id`, `department_name`, `parent_id`, `manager_role_id`, `is_active`）。
- **权限**：动作 `j.department.view`（`OPEN-J-02`）。

### 3.3 部门进度只读汇总查询 (`get_department_progress`)
- **用途**：只读查询指定部门的任务进展与统计指标（共享只读服务，不授予跨部门写权限）。
- **输入**：`enterprise_id` (string)、`department_id` (string)、`time_range` (`1D` | `7D` | `30D`, 默认 `7D`)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`progress_summary`（仅 `FOUND` 时非空，无记录时为 `null`）：
  - `department_id` (string)。
  - `tasks_summary` (object): `status` (`MEASURED` | `UNAVAILABLE` | `NOT_CONNECTED` | `TIMEOUT`), `total_tasks` (integer|null), `completed_tasks` (integer|null), `in_progress_tasks` (integer|null), `blocked_tasks` (integer|null)。明确MEASURED才是实际测量值（允许0）；C软依赖不可用/未接通/超时等状态下计数字段为null，缺C仍UNAVAILABLE，绝不伪造0。
  - `approval_tasks` (object): `status` (`MEASURED` | `UNAVAILABLE` | `NOT_CONNECTED` | `TIMEOUT`), `count` (integer|null)。
  - `status_snapshot` (`MEASURED` | `UNAVAILABLE` | `NOT_CONNECTED` | `TIMEOUT`)。表示整体统计数据的可用状态载体，区别于全链路监测的业务health_status；整体查询超时与软依赖统计不可用如实在此体现。
- **权限**：动作 `j.progress.view`（`OPEN-J-02`）。

### 3.4 岗位 Agent 模拟配置查询 (`get_agent_profile`)
- **用途**：只读查询指定岗位的 Agent 关联配置与模式（固定模拟配置，P1 无真实运行 Bot）。
- **输入**：`enterprise_id` (string)、`role_id` (string)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`agent_profile`（仅 `FOUND` 时非空，无配置时为 `null`）：
  - `role_id` (string)、`agent_name` (string)、`mode` (`COPILOT_ASSIST` | `SUPERVISED_EXECUTION` | `READ_ONLY_SUMMARY`)、`capabilities` (array)。保持 `is_simulated=true`，P1阶段仅只读模拟配置，不引入真实Agent、自主执行或第四种模式。
  - `session_binding` (object): `status` (`BOUND` | `UNBOUND` | `UNAVAILABLE`), `session_id` (string|null), `binding_scope` (string|null)。B 模块为会话引用的唯一权威源；BOUND表示B已确认绑定，UNBOUND表示B已确认无绑定；B 未到位/不可用时固定返回 `status="UNAVAILABLE"` 且 `session_id=null`，J 不自建会话库，不声称已联通。
  - `config_source` (object): `source_module` ("L"), `config_version` (如 "0.1.0-simulated"，仅为L提供版本的示例，非J固定)、`mode_selection_rule`。说明Agent配置严格由L企业配置形成；L端口不可用报`DEPENDENCY_UNAVAILABLE(dependency=L)`，配置缺失报`CONFIG_MISSING`；若需模板也必须由L配置可信引用产生，J不建立第二配置中心。
  - `is_simulated`: true。
- **权限**：动作 `j.agent.profile`（`OPEN-J-02`）。

### 3.5 部门内全链路监测快照 (`get_pipeline_monitor_snapshot`)
- **用途**：只读查询部门内全链路任务监测与状态快照（骨架服务，无前端 GUI）。
- **输入**：`enterprise_id` (string)、`department_id` (string)、`pipeline_id` (string|null)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`snapshot`（仅 `FOUND` 时非空，无记录时为 `null`）：
  - `department_id` (string)、`pipeline_id` (string)。
  - `health_status` (`HEALTHY` | `WARNING` | `BLOCKED` | `UNAVAILABLE`)。当 C 软依赖或监测源不可用时明确为 `UNAVAILABLE`，绝不伪造为 `HEALTHY`。
  - `tasks_metric` (object): `status` (`MEASURED` | `UNAVAILABLE` | `NOT_CONNECTED` | `TIMEOUT`), `active_tasks_count` (integer|null)。仅 `MEASURED` 为非负整数（允许实测 0）；C 未接入/不可用时为 null，绝不以 0 冒充已测量。
  - `bottlenecks` (array of objects)、`is_simulated`: true。
- **权限**：动作 `j.pipeline.monitor`（`OPEN-J-02`）。

### 3.6 部门成员名册查询 (`list_department_members`)
- **用途**：只读查询指定部门的人员成员与岗位映射列表。
- **输入**：`enterprise_id` (string)、`department_id` (string)、`limit` (integer, 1-100, 默认 20，超限报错拒绝)、`offset` (integer, >=0, 默认 0)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`members` 列表、`total_count`。
- **权限**：动作 `j.member.list`（`OPEN-J-02`）。

## 4. 数据归属与外部边界
- `j_departments`、`j_roles`、`j_agent_configs`、`j_pipeline_monitors` 为 J 候选数据资产（M0 不建物理表）。
- 会话生命周期与会话状态属于 B 模块权威，J 岗位画像只读引用 B 的会话 ID 与状态；J 不持有、不自建会话库。
- 岗位 Agent 配置策略与模式偏好归 L 模块，J 仅只读引用 L 配置生成模式与能力画像。
- 身份、认证、权限判定与审计日志属于 D 模块权威，J 只引用。
- 模块开关属于 G 模块权威，J 仅只读读取。
- 企业组织参数配置归 L 模块，J 仅只读读取。
- 业务审批流与一次性授权归 C 模块，J 全链路监测只读引用。

## 5. 依赖拓扑与开放问题
- **装配加载依赖**：`dependencies: ["D", "G", "L"]`。均为单字符、无循环依赖。
- **提供方拓扑 (Providers)**：
  - D 模块：身份判定、鉴权与审计事件写入。
  - G 模块：模块启停开关查询。
  - L 模块：企业组织配置与岗位 Agent 策略来源。
  - C 模块（Claude席位，WAITING_DEPENDENCY）：审批流与任务状态查询（软依赖）。
  - B 模块（Claude席位，WAITING_DEPENDENCY）：岗位关联会话与会话状态（软依赖）。
- **开放问题 (OPEN-J-01 至 OPEN-J-09)**：
  - `OPEN-J-01`: 装配顺序与完整依赖图无环核对。
  - `OPEN-J-02`: J 全部六项动作词汇在 D 的统一登记。
  - `OPEN-J-03`: 岗位 Web 工作台与 J 岗位 Agent 状态字段对齐协议。
  - `OPEN-J-04`: 全链路监测聚合 C 审批任务状态的只读接口规范。
  - `OPEN-J-05`: K 异常问题分派建议中角色责任人映射协议。
  - `OPEN-J-06`: 企业多级组织部门层级深度与树状遍历上限定义。
  - `OPEN-J-07`: 跨部门临时授权与一次性查阅策略定义。
  - `OPEN-J-08`: 部门全链路健康状态与 F 系统健康快照的联合汇聚机制。
  - `OPEN-J-09`: 岗位 Agent 关联会话引用与状态同步端口规范（B 为会话权威源）。待解默认：B 未到位时 session_binding 固定返回 status=UNAVAILABLE 且 session_id=null，J 不建立自有会话库，不声称已联通。
