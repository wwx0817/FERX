# 模块 A (数据源/生命周期/知识库) - P1-M0 契约文档

## 1. 概览与设计定位
模块 A 提供系统底层数据源登记 (`register_source`)、资料导入 (`import_asset`)、只读数据查询 (`fetch_data`)、企业知识库检索预留 (`search_knowledge`)、数据血缘标记以及系统表与配置备份快照清单生成 (`prepare_backup_manifest`) 的核心接口契约。
本 M0 阶段不包含真实数据库表实现、导入器或业务逻辑代码，所有业务能力均标识为 `[CONTRACT_ONLY]`，运行能力标记为 `UNAVAILABLE`，所有测试用例均为 `NOT_RUN`。

## 2. 接口操作规范与状态判别矩阵

### 2.1 状态与错误可判定矩阵
为避免将系统异常或依赖故障伪装成业务成功，所有接口均遵循明确的状态判别矩阵：
1. **合法无记录**：调用者有权访问某合法数据源，但当前尚无业务数据。`fetch_data` 响应 HTTP 200，返回 `{"data": null, "status": "NO_RECORD", "lineage_id": null, "revision": "v1"}`。
2. **外部未接入**：数据源已登记但底层协议连接器未接入或未就绪。`fetch_data` 响应 HTTP 200，返回 `{"data": null, "status": "NOT_CONNECTED", "lineage_id": null, "revision": null}`。
3. **功能关闭**：模块或对应功能开关处于关闭状态，返回明确错误 `ModuleDisabled`。
4. **配置缺失**：L 模块缺少对应企业或实例的挂载配置，返回明确错误 `ConfigurationMissing`。
5. **依赖不可用**：D 鉴权服务、L 配置服务或底层驱动不可用，返回明确错误 `DependencyUnavailable`。
6. **来源异常与超时**：数据源底层通信异常返回 `SourceError`；请求处理或网络超时返回 `Timeout`。写入超时保持 `UNKNOWN` 状态，客户端必须使用原请求键查询核对，绝不盲目更换请求键重试。
7. **无权与跨企业越界**：调用者无权访问或请求跨企业对象，交 D 模块判权后一律返回 `PermissionDenied`，且严格遵循**隐蔽原则**，绝不透露该对象是否存在。

### 2.2 字段名称与可空性规范
- `fetch_data` 的 `data` 字段为可空对象（`nullable: true`），合法无记录或未接入时显式为 `null`，正常命中时为 `object`。
- 版本号字段统一命名为 `revision`，禁止与 `current_revision` 混用。无记录时为 `null`，有记录时回显实际版本字符串。

## 3. 请求作用域、幂等重放与副作用收口

### 3.1 逻辑去重键与目标唯一性解耦
- **逻辑请求去重键**：由 `(trusted_enterprise_id, operation_name, request_id)` 三元组严格构成。客户端传入的 `request_id` 必须与可信服务端企业上下文强绑定，不同企业即使生成相同 UUID 也绝不会跨租户共享请求结果。
- **目标唯一性**：
  - 数据源登记 `register_source` 的目标唯一性由 `(trusted_enterprise_id, source_name)` 二元组确定。同企业下同名冲突返回 `DuplicateSource`。
  - 资料导入 `import_asset` 限定为**不可变追加创建新记录**，生成唯一的 `asset_id`。不支持已有资产的就地覆盖更新，因此创建时不适用 `expected_revision`。

### 3.2 重放权限复核与载荷绑定
- **同键同载荷重放**：在命中既有逻辑去重键且载荷一致时，**必须重新经 D 模块核验调用者当前的权限状态**。若当前权限已被管理员撤销，直接返回 `PermissionDenied`，绝不回放历史成功数据；若权限仍有效，回放原记录（返回既有 ID 与 `revision="v1"`）。
- **同键异载荷**：返回 `Conflict` 错误。
- **写入副作用说明**：创建操作（`register_source`, `import_asset`）具有写入副作用（分配标识与初始 revision v1），不属于无副作用的只读操作；但它们不提供对已有对象的修改端点。

## 4. 元数据校验、分类继承与生命周期责任

### 4.1 元数据校验与非法处置
- `origin_reference`、`origin_time`、`original_version`、`checksum`、`checksum_algorithm` 为必填元数据，缺失返回 `MissingMetadata`。
- `checksum_algorithm` 仅支持受控算法（如 sha256），不支持算法返回 `UnsupportedChecksumAlgorithm`，内容计算不一致返回 `ChecksumMismatch`。
- `processed_version` 显式可空：未清洗处理资料可省略或显式传 `null`，清洗处理资料必填。
- `parent_asset_id` 显式可空：若指定，A 模块自主解析其真实归属；若跨企业引用，经 D 判权拒绝并返回 `InvalidParentAsset`。
- 资产分类直接继承已登记数据源的 `classification_type`。客户端不得通过参数擅自变更分类或企业归属，分类冲突返回 `ClassificationConflict`。`ENTERPRISE_PRIVATE` 枚举不授权本期接入真实客户资料。

### 4.2 五类资产的生命周期责任
1. `a_data_sources`：数据源元数据表。负责登记、更新元数据与软停用生命周期。
2. `a_assets`：资料资产元数据表。遵循不可变追加生命周期，记录内容指纹与版本。
3. `a_lineage_records`：血缘链路审计表。长期归档留存，用于审计合规。
4. `a_knowledge_index`：知识检索索引元数据。随源数据更新同步失效。
5. `a_backup_metadata`：快照元数据表。负责清单生成与时效管理。
*注：M0 阶段仅定义契约，无物理数据库表与实际存储或删除操作。*

## 5. 备份快照清单与一致性责任（与 F 协作）
- `prepare_backup_manifest` 仅为只读快照清单生成接口，包含 `snapshot_id`、`snapshot_time` 与结构化条目 `asset_list`。
- 每个资产条目必须包含 `asset_ref`、`category`、`scope`、`revision`、`checksum` 与 `location_info`。
- **快照一致性保证**：快照必须具备原子版本来源；若底层无法保证多表及配置在相同时点的一致性，必须返回 `SnapshotInconsistency` 错误，单一时间戳不能作为一致性证明。
- A 模块仅提供自身管理的资产清单，系统的物理存储持久化、归档以及全局灾难恢复由 **F 模块** 统一编排，其他模块资产由原归属方提供。

## 6. 装配依赖与运行期调用边界
- 装配依赖列表保持合法模块字符串数组 `["D", "G", "L", "E"]`。
- 提供方 (Providers)：
  - `D` (Codex)：运行期鉴权与可信身份解析；装配期前置依赖 (OPEN)。
  - `G` (Codex)：装配加载期基础数据模型与通信底座依赖 (OPEN)。
  - `L` (Grok)：运行期获取实例配置；装配期配置注入依赖 (OPEN)。
  - `E` (Grok)：运行期底层数据连接器协议适配与通信驱动委托 (OPEN)。
- **依赖状态说明**：各模块接口尚未全线冻结，系统装配依赖图处于 OPEN 状态；尚未完成跨模块正式接口会签与全局拓扑检测，**不能宣称已确认无循环依赖**。

## 7. 质量门禁与用例验收预期 (全为 NOT_RUN)
- **TC01**：合法无记录返回 `status='NO_RECORD', data=null`；未接入返回 `status='NOT_CONNECTED', data=null`。
- **TC02**：跨企业对象访问由 D 判权拒绝返回 `PermissionDenied`，且严格隐蔽不泄露对象存在性。
- **TC04**：缓存、文件、任务、会话、审计与导出隔离。M0 尚未启用会话/文件缓存；启用后强制按 `enterprise_id` 物理/命名空间隔离。
- **TC06**：关闭返回 `ModuleDisabled`；缺配置返回 `ConfigurationMissing`；依赖不可用返回 `DependencyUnavailable`。
- **TC19**：日志与诊断输出自动脱敏，绝不输出明文 Token、密码或敏感全文。
- **TC23**：包含 `../` 等危险路径或超限载荷直接拒绝并记录安全诊断。配额具体数值标注 OPEN，未定前默认严格限制。
- **TC-NEG-01 至 TC-NEG-06**：重放权限撤销拒绝、同键异载荷冲突、同企业来源名重复冲突、跨企业父资产拒绝、超时保留 UNKNOWN 恢复机制、不可变追加覆盖更新不适用。
