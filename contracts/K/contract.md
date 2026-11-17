# 模块 K (异常分析、模型分派与责任协同) - P1-M2 契约文档

## 1. 概览与设计定位
模块 K (intelligence) 负责异常发现检测服务 (`detect_incidents`)、异常原因归因分析服务 (`analyze_incident`)、问题分派建议方案生成 (`dispatch_incident`)、问题单责任归属解析权威端口 (`get_incident_owner`) 以及企业异常宏观指标汇总服务 (`get_incident_summary`) 的 M2 契约。

- **阶段与状态**：契约外壳保持基线 `milestone: "M1"`, `status: "DRAFT"`, `task_id: "P1-K-M1-01"` 以兼容既有全局注册检查器（`check_contracts.py`）；契约版本为 `0.3.0-m2` 并与模块 manifest 严格绑定。在 `m2_extension` 元数据中显式声明当前的 M2 扩展：`milestone: "M2"`, `task_id: "P1-K-M2-01"`, `owner_epoch: 2`，完整承载 M2 阶段引入的零幻觉归因与边界防御规约。
- **责任边界**：
  - 需求 11 (异常发现)：P1 提供带 SYNTHETIC 标签的固定示例异常发现只读检测服务，返回结构化事件清单及依据引用；P2 建设生成数据场景；真实行业效果延期至 P3。
  - 需求 12 (问题分析模型)：P1 提供固定示例异常原因分析与依据归因查询服务，未知原因明确返回 `UNKNOWN`，严禁编造；P2 接入真实模型分析生成场景；行业正确性延期至 P3。
  - 需求 13 (问题分派)：P1 提供固定示例问题分派建议，明确标注需人工确认 (`requires_manual_confirmation: true`)，不具备自主跨部门指挥与自动流转效力；P2 选定分析链；P3 提供人员查看页面。
- **运行边界**：本阶段为离线实现里程碑，遵循 `database_scope: NONE`，内存与合成适配器驱动，无物理数据库表或迁移脚本。详见 `docs/modules/K/M2-K-BOUNDARIES.md`。

## 2. 共享语义与执行判别

### 2.1 可信身份与租户隐蔽
- **可信上下文**：企业 (`tenant_id`) 与执行主体 (`principal_id`) 只能从 D 模块 `verify_identity` 服务端产生的可信上下文中提取。请求中的 `enterprise_id` 仅为客户端声明，与可信企业不一致时直接拒绝（`PERMISSION_DENIED`），绝不可用于构造身份或提权。
- **责任归属解析权威端口**：K 模块负责维护问题单归属。H 模块在发送关联通知 (`related_task_id`) 时，必须通过 K `get_incident_owner` 公开端口获取可信归属后交 D 判权，严禁信任自报归属。
- **显式对象解析与隐蔽原则 (K-R1-02)**：显式请求的 `incident_id` 若在当前企业未解析或属外企业，严格统一返回 `RESOURCE_NOT_VISIBLE`（隐蔽原则，杜绝跨租户枚举嗅探）；仅当 `incident_id` 经可信解析为本企业合法可见异常，但尚未指定责任人时，返回独立未分配状态（`status="FOUND"`，`owner_info` 非空，`assigned_role_id=null`，`assignment_status="UNASSIGNED"`），合法无记录时返回 `NO_RECORD`，绝不泄露外企业存在性。
- **合成规则与固定建议边界 (K-R1-03)**：分派建议仅为写死合成固定规则（`SYNTHETIC_FIXED_RULE`）生成的只读辅助建议（`requires_manual_confirmation: true`），P1 严禁声称由真实 AI 模型推理生成。J 未接入或无明确责任人时，部门与岗位建议为 `null` 且状态为 `PENDING_RESOLUTION`，绝不编造有效 ID，绝不产生直接指派或自动流转的强制效力，不发送 H 通知、不发起 C 任务。

### 2.2 统一错误封装与状态判别矩阵
错误响应采用与已批准 D/E/A/H/I/J 模块对齐的统一结构：`code`（必填）、`reason`（可空）、`dependency`（可空，取值 `D|G|L|J|C|F`）、`field`（可空）、`trace_id`（必填）、`retryable`（必填布尔）。错误响应中绝不包含 `data`、`results` 或业务正文。

执行严格按 7 步判别顺序求值：
1. **输入合法性/大小**：超限返回 `RESOURCE_LIMIT_EXCEEDED`（默认上限 1MiB）；格式错误返回 `VALIDATION_FAILED`（非法枚举直接报 `VALIDATION_FAILED`）。
2. **可信身份**：无可信上下文返回 `UNAUTHENTICATED`；D 认证端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
3. **模块开关 (G)**：K 模块在 G 中关闭返回 `MODULE_DISABLED`；G 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="G")`。
4. **企业实例配置 (L)**：L 中该企业缺少 K 所需配置返回 `CONFIG_MISSING`；L 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="L")`。
5. **能力实现检查**：本操作无获准实现返回 `CAPABILITY_UNAVAILABLE`（本 M0 所有操作停在此步）。
6. **对象归属与权限检查**：显式异常未解析或属他企业返回 `RESOURCE_NOT_VISIBLE`；D 判 DENY 返回 `PERMISSION_DENIED`；D 判 UNAVAILABLE 返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
7. **业务执行与状态判别 (K-R1-01, K-R1-02, K-R1-03)**：
   - `detect_incidents` 命中：`status="FOUND"`，返回 `incidents` 列表，明确携带 `is_synthetic: true`。
   - `detect_incidents` 无异常：`status="NO_RECORD"`，`incidents=[]`。
   - `analyze_incident` 命中确凿根因：`status="FOUND"`，返回 `analysis` 对象，包含根因假设与证据链引用。
   - `analyze_incident` 可见异常但原因未决/证据不足：`status="FOUND"`，返回 `analysis` 对象，其中 `root_cause_hypothesis="UNKNOWN"`，`confidence_level="UNKNOWN"`。
   - `analyze_incident` 可见异常尚无分析记录：`status="NO_RECORD"`，`analysis=null`。
   - `dispatch_incident` 命中完整方案（J 接入且命中）：`status="FOUND"`，返回 `dispatch_plan`，`dispatch_status="RESOLVED"`，携带 `requires_manual_confirmation: true`。
   - `dispatch_incident` 待决方案（J 未接入或责任人未决）：`status="FOUND"`，返回 `dispatch_plan`，`dispatch_status="PENDING_RESOLUTION"`，`target_department_id=null`，`suggested_assignee_role=null`，绝不编造有效 ID。
   - `dispatch_incident` 无建议/无适用规则：`status="NO_RECORD"`，`dispatch_plan=null`。
   - `get_incident_owner` 命中且已分配：`status="FOUND"`，返回 `owner_info`，`assigned_role_id` 非空。
   - `get_incident_owner` 可见异常尚未指定责任人：`status="FOUND"`，返回 `owner_info`，`assigned_role_id=null`，`assignment_status="UNASSIGNED"`。
   - `get_incident_owner` 可见异常无记录：`status="NO_RECORD"`，`owner_info=null`。
   - `get_incident_summary` 命中：`status="FOUND"`，返回 `summary` 对象。
   - `get_incident_summary` 无记录：`status="NO_RECORD"`，`summary=null`。

### 2.3 依据锚定与人工确认纪律
- 所有异常发现与分析结果必须显式携带 `is_synthetic: true`，明确标为固定合成示例，严禁声明真实大模型实时推理。
- 归因分析必须具备 `evidence_references` 依据链引用。未知原因明确返回 `UNKNOWN`，零幻觉容忍。
- 分派建议必须显式携带 `requires_manual_confirmation: true`，严禁产生自主跨部门命令效力，不发送 H 通知，不发起 C 审批任务。

## 3. 接口操作规范

### 3.1 异常事件检测查询 (`detect_incidents`)
- **用途**：只读检测指定业务范围内的异常事件列表（固定合成示例，携带 SYNTHETIC 标签）。
- **输入**：`enterprise_id` (string)、`source_scope` (枚举: `EQUIPMENT` | `PROCESS` | `QUALITY` | `GENERAL`)、`time_range` (`1D` | `7D` | `30D`, 默认 `7D`)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`incidents` 列表（包含 `incident_id`, `title`, `severity`, `source_scope`, `detected_at`, `is_synthetic`: true, `evidence_references`）。
- **权限**：动作 `k.incident.detect`，由 D 登记并判定（`OPEN-K-02`）。

### 3.2 异常根因归因分析 (`analyze_incident`)
- **用途**：只读查询指定异常的根因假设与证据链归因分析报告（未知标明 UNKNOWN，严禁幻觉推理）。
- **输入**：`enterprise_id` (string)、`incident_id` (string, 1-64字符)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`analysis`（仅 `FOUND` 时非空；合法异常无分析记录时为 `null`）：
  - `incident_id` (string)、`root_cause_hypothesis` (string, 未知标为 `UNKNOWN`)、`evidence_references` (array of string)、`confidence_level` (`SYNTHETIC_HIGH` | `SYNTHETIC_MEDIUM` | `UNKNOWN`)、`is_synthetic`: true。
  - **原因未知判别 (K-R1-01)**：可见异常但证据不足或原因未决时，明确返回 `status="FOUND"` 且 `analysis` 非空，其中 `root_cause_hypothesis="UNKNOWN"` 且 `confidence_level="UNKNOWN"`；仅当合法异常尚无归因分析记录时才返回 `status="NO_RECORD"` 且 `analysis=null`。显式未解析或外企业异常统一返回 `RESOURCE_NOT_VISIBLE`。
- **权限**：动作 `k.incident.analyze`（`OPEN-K-02`）。

### 3.3 异常问题分派建议生成 (`dispatch_incident`)
- **用途**：生成指定异常的问题分派建议方案（辅助建议，requires_manual_confirmation=true）。
- **输入**：`enterprise_id` (string)、`incident_id` (string)、`target_department_id` (string|null, 可选，由合成固定规则建议，P1 严禁声称由真实 AI 模型推理)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`dispatch_plan`（仅 `FOUND` 时非空，无建议时为 `null`）：
  - `incident_id` (string)。
  - `suggested_assignee_role` (string|null)。建议岗位标识；J 未接入或责任人未决时为 `null`，绝不编造虚假岗位 ID。
  - `target_department_id` (string|null)。建议目标部门；J 未接入或无匹配部门时为 `null`，绝不编造虚假部门 ID。
  - `dispatch_status` (`RESOLVED` | `PENDING_RESOLUTION` | `UNAVAILABLE`)。J 未接入时标为 `PENDING_RESOLUTION`。
  - `rule_type` (`SYNTHETIC_FIXED_RULE`)。来源为写死合成固定规则，严禁声称 AI 模型推理。
  - `dispatch_rule_id` (string)。
  - `requires_manual_confirmation`: true（固定为 true，必须人工确认，不具备自主指派效力，不发送 H 通知，不发起 C 任务）。
  - `is_synthetic`: true。
- **权限**：动作 `k.incident.dispatch`（`OPEN-K-02`）。

### 3.4 异常责任归属查询权威端口 (`get_incident_owner`)
- **用途**：只读查询异常问题的可信责任人与归属部门（供 H 模块核验 related_task_id 归属使用）。
- **输入**：`enterprise_id` (string)、`incident_id` (string)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`owner_info`（仅 `FOUND` 时非空，无记录时为 `null`）：
  - `incident_id` (string)、`tenant_id` (string)。
  - `assigned_role_id` (string|null)。已分配时为岗位标识；未指定责任人时为 `null`。
  - `department_id` (string|null)。
  - `assignment_status` (`ASSIGNED` | `UNASSIGNED` | `PENDING_RESOLUTION`)。未指定责任人时为 `UNASSIGNED`。
  - `status` (`OPEN` | `INVESTIGATING` | `RESOLVED` | `CLOSED`)。
- **隐蔽与未指定判别 (K-R1-02)**：显式请求的 `incident_id` 若未解析或属外企业，严格统一返回 `RESOURCE_NOT_VISIBLE`（隐蔽原则，杜绝跨租户枚举嗅探）；可见异常尚未指定责任人时，返回 `status="FOUND"` 且 `assigned_role_id=null`，`assignment_status="UNASSIGNED"`；合法可见异常无记录时返回 `status="NO_RECORD"` 且 `owner_info=null`。
- **权限**：动作 `k.owner.resolve`（`OPEN-K-02`）。

### 3.5 企业异常宏观指标汇总 (`get_incident_summary`)
- **用途**：企业异常问题宏观指标汇总查询（供 H 管理看板只读聚合调用）。
- **输入**：`enterprise_id` (string)、`time_range` (`1D` | `7D` | `30D`, 默认 `7D`)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`summary` (`total_incidents`, `critical_incidents`, `resolved_incidents`, `open_incidents`；仅 `FOUND` 时非空，无记录时为 `null`)。
- **权限**：动作 `k.summary.view`（`OPEN-K-02`）。

## 4. 数据归属与外部边界
- `k_incidents`、`k_analysis_reports`、`k_dispatch_plans` 为 K 候选数据资产（M0 不建物理表）。
- 身份、认证、权限判定与审计日志属于 D 模块权威，K 只引用。
- 模块开关属于 G 模块权威，K 仅只读读取。
- 企业异常分析配置参数归 L 模块，K 仅只读读取。
- 组织架构与责任岗位目录归 J 模块权威，K 分派建议只读引用。
- 系统基础设施监控指标归 F 模块，K 异常检测只读引用。

## 5. 依赖拓扑与开放问题
- **装配加载依赖**：`dependencies: ["D", "G", "L"]`。均为单字符、无循环依赖。
- **开放问题 (OPEN-K-01 至 OPEN-K-08)**：
  - `OPEN-K-01`: 装配顺序与完整依赖图无环核对。
  - `OPEN-K-02`: K 全部五项动作词汇在 D 的统一登记。
  - `OPEN-K-03`: H 管理看板聚合 K 异常宏观指标与通知关联问题单的接口字段协议。
  - `OPEN-K-04`: K 分派建议与 J 岗位责任人目录的映射规范与确认流程。待解默认：J 未接入时 dispatch_status 为 PENDING_RESOLUTION 且部门/岗位为 null，仅提供固定合成规则建议，由人工在工作台确认。
  - `OPEN-K-05`: 系统底层监控指标与业务层异常发现的多源关联算法规范。
  - `OPEN-K-06`: 高危异常分派是否需自动触发 C 一次性审批流程。
  - `OPEN-K-07`: 企业自定义异常等级与告警阈值配置格式。
  - `OPEN-K-08`: 异常分析报告的访问控制策略与审计记录要求。
