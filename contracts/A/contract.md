# 模块 A (数据源/生命周期/知识库) - P1-M0 契约文档

## 1. 概览与设计定位
模块 A 提供数据源登记 (`register_source`)、资料资产元数据与血缘不可变追加 (`import_asset`)、只读数据查询 (`fetch_data`)、企业知识库检索预留入口 (`search_knowledge`) 以及 A 自有系统表与配置备份快照清单生成 (`prepare_backup_manifest`) 的 M0 候选契约。

- **阶段与状态**：本规范处于 P1 阶段、`0.1.0-proposed` 版本、`DRAFT` 状态。
- **运行边界**：本 M0 没有任何运行时实现。不连接真实外部系统或行业数据库，不建立物理数据库表、存储、索引、导入器或备份表。所有公开操作当前的调用结果均为 `CAPABILITY_UNAVAILABLE`。所有测试用例均为 `NOT_RUN`。

## 2. 共享语义与执行判别

### 2.1 可信身份与对象解析
- **可信上下文**：企业 (`tenant_id`) 与执行主体 (`principal_id`) 只能从 D 模块 `verify_identity` 服务端产生的可信上下文中提取。请求中的 `enterprise_id` 仅为客户端声明，与可信企业不一致时直接拒绝（`PERMISSION_DENIED`，不写入、不返回对象正文），绝不可用于构造身份或提权。
- **对象归属自主解析**：A 模块负责对所有的 `source_id`、`asset_id`、`parent_asset_id` 自行解析其实际所属企业与当前修订号 (`revision`)，再将可信上下文与解析后的资源归属提交给 D 模块 `authorize_action` 进行判决。严禁信任请求自报的对象归属。
- **隐蔽原则 (Concealment)**：跨企业访问对象或对象不存在时，统一返回 `RESOURCE_NOT_VISIBLE`（HTTP 404 语义），响应体中严禁包含他企业的任何标识、字段值或目标存在信息，杜绝跨租户嗅探。

### 2.2 统一错误封装与状态判别矩阵
错误响应采用与已批准 D/E 模块对齐的错误封装结构：`code`（必填）、`reason`（可空）、`dependency`（可空，取值 `D|G|L|E`）、`field`（可空）、`trace_id`（必填）、`retryable`（必填布尔）。错误响应中绝不包含 `data`、`results` 或业务正文。

请求执行严格按以下 7 步判别顺序求值：
1. **输入合法性/大小**：超限返回 `RESOURCE_LIMIT_EXCEEDED`（默认上限 1MiB），格式错误返回 `VALIDATION_FAILED`。
2. **可信身份**：无可信上下文返回 `UNAUTHENTICATED`；D 认证端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
3. **模块开关 (G)**：A 模块在 G 中关闭返回 `MODULE_DISABLED`；G 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="G")`。
4. **企业实例配置 (L)**：L 中该企业缺少 A 所需实例配置返回 `CONFIG_MISSING`；L 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="L")`。
5. **能力实现检查**：本操作无获准实现返回 `CAPABILITY_UNAVAILABLE`（本 M0 所有操作均在此步停止）。
6. **对象归属与权限检查**：对象不存在或属他企业返回 `RESOURCE_NOT_VISIBLE`；D 判 DENY 返回 `PERMISSION_DENIED`；D 判 UNAVAILABLE 返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
7. **业务执行与状态判别矩阵**：
   - **有权但合法无记录**：`fetch_data` 响应 `status="NO_RECORD"`，`data=null`，`lineage_id=null`，`revision=null`；`search_knowledge` 响应 `status="NO_RECORD"`，`results=[]`。此为明确空状态，不是业务结论，不回退模拟数据。
   - **连接器未接入**：`fetch_data` 响应 `status="NOT_CONNECTED"`，`data=null`，`lineage_id=null`，`revision=null`。此为明确不可用状态。
   - **命中记录**：`fetch_data` 响应 `status="FOUND"`，`data` 为非空对象；`search_knowledge` 响应 `status="FOUND"`，`results` 为非空数组。
   - **模块关闭**：返回错误 `MODULE_DISABLED`。
   - **缺配置**：返回错误 `CONFIG_MISSING`。
   - **依赖不可用**：返回错误 `DEPENDENCY_UNAVAILABLE`（标明具体依赖组件）。
   - **来源异常**：连接器底层通信返回错误 `SOURCE_ERROR`。
   - **超时**：返回错误 `TIMEOUT`，不得将超时伪装成空数组或正常空结果。
   - **写入结果未知**：返回错误 `RESULT_UNKNOWN`，客户端必须以原请求键核对，不得换新键盲重做。
   - **审计不可用**：D 审计不可写返回错误 `AUDIT_UNAVAILABLE`，阻止新写入。

### 2.3 写入请求幂等、副作用与 UNKNOWN 恢复
- **请求去重键**：由 `(trusted_enterprise_id, operation, request_id)` 三元组严格构成。不同企业的相同 `request_id` 属于不同命名空间，绝不跨企业共享。
- **重放权限复核**：命中既有逻辑去重键且载荷一致时，每次（包含重放）必须先按可信上下文重新经 D 模块复核当前权限。权限有效时回放原记录（`result_kind="REPLAYED"`，返回原目标引用与原 `revision`）；若当前权限已被管理员撤销，直接返回 `PERMISSION_DENIED`（或 `RESOURCE_NOT_VISIBLE`），绝不回放历史成功正文。
- **冲突与目标唯一性**：同键异载荷返回 `IDEMPOTENCY_CONFLICT`；同企业下登记已存在的来源名称返回 `DUPLICATE_SOURCE`；同一来源下重复追加完全相同的资产元组返回 `DUPLICATE_ASSET`。
- **写入副作用**：`register_source` 与 `import_asset` 创建新目标具有写入副作用（分配 ID、初始 `revision=1`、追加 D 审计），不属于无副作用操作；但它们限定为创建新目标，不修改已有对象。创建新目标时 `expected_revision` 不适用，本 M0 也不提供就地覆盖更新端点。
- **UNKNOWN 恢复规则**：写入操作若发生超时或结果丢失（返回 `RESULT_UNKNOWN`），客户端保留原 `request_id` 并重新提交原载荷进行查询核对：若原记录已落库成功则回放，若未决则继续返回 `RESULT_UNKNOWN`；只有确认未到达时才作为首次请求执行。禁止更换新 `request_id` 盲目重做。

## 3. 接口操作规范

### 3.1 数据源登记 (`register_source`)
- **用途**：登记一个数据源逻辑目标。
- **输入**：`request_id`（UUIDv4）、`enterprise_id`（声明值）、`source_name`（非空，禁止包含控制字符、`/`、`\`、`..`）、`connector_type`（引用 E 连接器类型）、`classification_type`（`PUBLIC_REFERENCE` | `SYNTHETIC` | `ENTERPRISE_PRIVATE`，其中 `ENTERPRISE_PRIVATE` 在 P1 不启用，返回 `CAPABILITY_UNAVAILABLE`）。
- **输出**：`result_kind` (`CREATED` | `REPLAYED`)、`source_id` (UUIDv4)、`revision` (初始为 1)。
- **目标唯一性**：`(trusted_enterprise_id, 规范化 source_name)`。同企业下同名冲突返回 `DUPLICATE_SOURCE`。

### 3.2 资料资产导入 (`import_asset`)
- **用途**：在已登记数据源下不可变追加一份资料资产元数据与处理血缘。
- **输入**：
  - `request_id`（UUIDv4）、`enterprise_id`、`source_id`。
  - `classification_claim`（可选，若提供必须与数据源分类一致，否则返回 `VALIDATION_FAILED(reason="CLASSIFICATION_CONFLICT")`）。
  - `asset_metadata`：
    - `origin_reference`（必填出处引用，缺失报 `METADATA_MISSING`）。
    - `origin_time`（必填 RFC3339 UTC 时间）。
    - `original_version`（必填来源原始版本）。
    - `processed_version`（必填键：未处理时显式传入 `null`，处理后传入字符串；键缺失报 `METADATA_MISSING`）。
    - `checksum`（必填小写十六进制 64 位 sha256 摘要）。
    - `checksum_algorithm`（必填 `sha256`，其他算法报 `CHECKSUM_ALGORITHM_UNSUPPORTED`）。
    - `parent_asset_id`（必填键：无父资产传 `null`；非空时由 A 解析归属，跨企业或不存在均返回 `RESOURCE_NOT_VISIBLE`）。
  - `content`：M0 不接收文件或正文；`checksum_state` 固定回显为 `DECLARED_UNVERIFIED`。
- **输出**：`result_kind` (`CREATED` | `REPLAYED`)、`asset_id` (UUIDv4)、`lineage_id` (UUIDv4)、`classification_type`（继承自数据源）、`checksum_state`、`revision` (初始为 1)。
- **模式**：限定不可变追加，新版本资料作为新资产导入并通过 `parent_asset_id` 关联。不提供覆盖更新，因此旧 revision 覆盖场景不适用。

### 3.3 只读资产查询 (`fetch_data`)
- **用途**：只读查询某数据源下的单份结构化资产。
- **输入**：`enterprise_id`、`source_id`、`query`（定位单份资产，空条件不得解释为全量导出）。
- **输出**：`status` (`FOUND` | `NO_RECORD` | `NOT_CONNECTED`)、`data`（`FOUND` 时为 object，其他为 `null`）、`lineage_id`（`FOUND` 时非空，其他为 `null`）、`revision`（回显资产实际修订号，`FOUND` 时非空，其他为 `null`）。
- **特性**：纯只读无业务写入，回显已知 revision，不推进版本。

### 3.4 知识库检索预留 (`search_knowledge`)
- **用途**：企业知识库检索只读入口边界（P1 检索能力 `UNAVAILABLE`）。
- **输入**：`enterprise_id`、`query_text`。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`results`（数组，`NO_RECORD` 时为 `[]`，结果仅限可信企业）。

### 3.5 备份快照清单生成 (`prepare_backup_manifest`)
- **用途**：生成 A 自有系统表的一致性备份清单（只读），交由 F 模块进行持久化与恢复编排。
- **输入**：`scope_kind` (`ENTERPRISE` | `PLATFORM`)、`enterprise_id`（`ENTERPRISE` 时必填且等于可信企业；`PLATFORM` 时必须为 `null`，平台范围必须来自服务端独立验证的平台管理上下文 `platform_scope_ref`，填企业 ID 无法提升权限）。
- **输出**：
  - `manifest_id` (UUIDv4，标识本次快照清单读取结果，A 不持久保存)。
  - `scope` (`scope_kind`, `scope_id`)。
  - `snapshot` (`snapshot_id`, `snapshot_source`, `snapshot_time`, `config_revision_ref`)。
  - `entries`（条目数组，每项必须包含 `asset_ref`, `asset_class`, `scope_kind`, `scope_id`, `revision`, `checksum`, `checksum_algorithm`, `location_ref`, `rebuildable` 共 9 个字段）。
- **一致性限制**：无法在同一原子一致性读视图下取得全部条目时返回 `SNAPSHOT_INCONSISTENT`，任一条目缺失必要信息返回 `MANIFEST_INCOMPLETE`，绝不输出部分清单冒充完整。单一时间戳不作为版本一致性证明。
- **分工边界**：A 仅提供自身拥有的资产清单，F 负责编排保存与恢复，其他模块资产由原归属方提供，G/L 配置值由 G/L 提供。原需求 27 的 P1 系统表/配置备份责任由此落实，不延期至 P2。

## 4. 数据归属与资产生命周期
A 模块仅定义自身管理的资产契约规范（M0 阶段无实际存储与删除）：
1. `a_data_sources`：数据源元数据，归属可信租户，负责登记与软停用生命周期。
2. `a_assets`：资料资产元数据，继承数据源租户，不可变追加，新版本作为新资产以 `parent_asset_id` 关联。
3. `a_lineage_records`：血缘链路审计，继承资产租户，只追加不修改，长期归档。
4. `a_knowledge_index`：知识检索派生索引，由资产派生可重建，随源资产同步更新。
5. `a_backup_metadata`：即时快照读取结果，A 不建表持久保存，由 F 编排留存。
6. **请求去重记录**：按 `(tenant_id, operation, request_id)` 留存，未决记录不清理。
7. **外部权威**：身份/权限/审计归 D，连接器声明/会话归 E，备份物理文件/恢复归 F，A 绝不越权持有或复制。

## 5. 装配依赖与运行期调用边界
- **装配依赖列表**：`["D", "G", "L", "E"]`（保持单字符数组格式以通过统一检查脚本）。未注入对应端口时操作返回 `DEPENDENCY_UNAVAILABLE`，默认拒绝。
- **依赖边方向与提供方**：
  - `D` (Codex)：注入身份验证、权限判定与审计追加端口。
  - `G` (Codex)：注入模块开关与配置只读快照端口。
  - `L` (Grok)：注入企业实例配置只读端口。
  - `E` (Grok)：注入数据读取与连接状态端口（仅 `fetch_data` 使用）。
- **依赖拓扑状态**：未确认。已知 D=[]、E=[D, G]，A 依赖它们无局部环；但 G、L 契约未就绪，全局装配依赖图尚未全线冻结，**明确不宣称已确认无循环依赖**。
- **消费方**：B（知识检索）、I（字段映射只读引用）、K（血缘追溯只读引用）、F（备份清单调用）、D（对象归属与版本解析端口 OPEN-D-02），当前状态全为 `OPEN`。

## 6. 质量门禁与用例验收预期 (全为 NOT_RUN)
- **官方质量门禁映射**：
  - `P1-A-M0-01-C01` (TC01)：无数据返回 `status="NO_RECORD", data=null`；未接入返回 `status="NOT_CONNECTED", data=null`；超时返回 `TIMEOUT` 错误，绝不伪装为业务空结果。
  - `P1-A-M0-01-C02` (TC02)：跨企业引用或对象不存在均返回 `RESOURCE_NOT_VISIBLE`，响应完全一致，绝不泄露他企业信息。
  - `P1-A-M0-01-C03` (TC04)：缓存/文件/会话/任务 M0 暂不适用；审计与导出严格按租户隔离，请求去重记录与血缘绝不跨租户共享。
  - `P1-A-M0-01-C04` (TC06)：关闭返回 `MODULE_DISABLED`；缺配置返回 `CONFIG_MISSING`；依赖不可用返回 `DEPENDENCY_UNAVAILABLE`。三者严格区分。
  - `P1-A-M0-01-C05` (TC19)：日志与诊断仅记录 code、trace_id、对象 ID 与摘要；绝不包含口令、令牌、连接串、请求原文或资产内容。
  - `P1-A-M0-01-C06` (TC23)：路径类输入拒绝控制字符与 `..`；超限载荷拦截（默认 1MiB 上限）；配额未定前入口按严格默认拒绝。
- **任务内负例清单**：
  - `A-NEG-01` ~ `A-NEG-03`：重放返回同一目标、同键异载荷冲突、跨企业相同 `request_id` 独立命名空间隔离。
  - `A-NEG-04`：同企业同数据源名称重复返回 `DUPLICATE_SOURCE`。
  - `A-NEG-05`：权限撤销后重放返回 `PERMISSION_DENIED`，不回放原成功正文。
  - `A-NEG-06`：同内容不同合法出处可独立导入，完全相同元组返回 `DUPLICATE_ASSET`。
  - `A-NEG-07`：写入超时返回 `RESULT_UNKNOWN`，使用原键核对，不产生第二逻辑请求。
  - `A-NEG-08`：覆盖更新不适用，资产不可变追加。
  - `A-NEG-09`：元数据缺失、算法不支持或分类冲突直接拒绝。
  - `A-NEG-10`：跨企业父资产血缘引用返回 `RESOURCE_NOT_VISIBLE`。
  - `A-NEG-11`：备份清单条目不全报 `MANIFEST_INCOMPLETE`，无法保证一致性报 `SNAPSHOT_INCONSISTENT`，企业身份越权申请平台范围报 `PERMISSION_DENIED`。
  - `A-NEG-12`：同一查询置于 6 种场景（有权无记录、未接入、关闭、缺配置、依赖不可用、超时）分别得出 6 种明确且互不相同的可判定结果。

## 7. 开放问题与审查状态
- 列出 `OPEN-A-01` 至 `OPEN-A-10` 共 10 项开放问题，涵盖装配顺序、动作词汇、文件通道、连接器关联、长度速率限额、保留期、快照机制、载荷编码、审批绑定与消费方接口。未解决前均保持默认拒绝或能力不启用。
- 审查状态：Q07 接口双方核对为 `NOT_RUN / OPEN`（列出待核对接口与负责方，不替对方签署）；Q14 候选/main 为 `NOT_RUN`（作者工作区检查通过不等于 main 合并）；独立复核与 T04 为 `NOT_RUN`。
EOF
