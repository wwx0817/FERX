# 模块 I (语义体系与行业规范) - P1-M2 契约文档

## 1. 概览与设计定位
模块 I (semantics) 负责电子制造数据翻译骨架 (`translate_term`)、行业规范标准映射定义只读查询 (`get_standard_mapping`)、字段命名语义合规校验 (`validate_semantic_compliance`) 以及受支持标准清单查询 (`list_supported_standards`) 的 M2 契约。

- **阶段与状态**：契约外壳保持基线 `milestone: "M1"`, `status: "DRAFT"`, `task_id: "P1-I-M1-01"` 以兼容既有全局注册检查器（`check_contracts.py`）；契约版本为 `0.3.0-m2` 并与模块 manifest 严格绑定。在 `m2_extension` 元数据中显式声明当前的 M2 扩展：`milestone: "M2"`, `task_id: "P1-I-M2-01"`, `owner_epoch: 2`，完整承载 M2 阶段引入的歧义治理与故障防御规约。
- **责任边界**：
  - 需求 3 (电子制造数据翻译体系)：P1 仅提供字段语义与术语映射查询骨架，支持返回示例映射标记 (`is_example: true`) 与草案版本；未知术语返回明确空状态 (`NO_RECORD`)，绝不猜测或假冒权威；真实标准研究、模型训练及翻译引擎延期至 P2/P3。
  - 需求 4 (行业规范输出)：P1 仅提供行业标准映射定义与语义合规校验只读接口，明确标注为固定示例与草案版本，无专业准确性与法律认证声明；真实输出机制与行业验证延期至 P2/P3。
- **运行边界**：本 M0 没有任何运行时实现。不连接外部翻译 API，不训练或加载深度学习 NLP 模型；不建立物理数据库表或迁移脚本。所有操作当前调用结果均为 `CAPABILITY_UNAVAILABLE`。所有测试用例均为 `NOT_RUN`。

## 2. 共享语义与执行判别

### 2.1 可信身份与租户隐蔽
- **可信上下文**：企业 (`tenant_id`) 与执行主体 (`principal_id`) 只能从 D 模块 `verify_identity` 服务端产生的可信上下文中提取。请求中的 `enterprise_id` 仅为客户端声明，与可信企业不一致时直接拒绝（`PERMISSION_DENIED`），绝不可用于构造身份或提权。
- **隐蔽原则与公共查询区分 (I-R1-02)**：
  - 公共知识库与示例术语字典查询未命中：返回 `status="NO_RECORD"`，`translation=null`，明确表示当前知识库未收录，绝不猜测或编造假数据。
  - 企业私有术语表（P2规划）或跨企业访问非公开术语定义、或对象不存在时：严格按隐蔽原则统一返回 `RESOURCE_NOT_VISIBLE`（或 `PERMISSION_DENIED`），响应体中严禁包含他企业的任何标识或正文，杜绝跨租户嗅探。绝不可将公共未命中与私有隐蔽混淆。

### 2.2 统一错误封装与状态判别矩阵
错误响应采用与已批准 D/E/A/H 模块对齐的统一结构：`code`（必填）、`reason`（可空）、`dependency`（可空，取值 `D|G|L|A`）、`field`（可空）、`trace_id`（必填）、`retryable`（必填布尔）。错误响应中绝不包含 `data`、`results` 或业务正文。

执行严格按 7 步判别顺序求值：
1. **输入合法性/大小 (I-R1-02, I-R1-03)**：
   - 超限返回 `RESOURCE_LIMIT_EXCEEDED`（默认上限 1MiB）。
   - 格式与边界错误返回 `VALIDATION_FAILED`：源术语禁止控制字符；`fields_payload` 必须为非空数组（长度 1-100），空数组或 null 直接报 `VALIDATION_FAILED(field="fields_payload", reason="EMPTY_NOT_ALLOWED")`；数组元素必须包含非空字符串 `field_name` 与 `data_type`，缺失报 `FIELD_REQUIRED`；未收录或不支持的目标标准在合规校验中严格返回 `VALIDATION_FAILED(field="target_standard", reason="STANDARD_NOT_SUPPORTED")`，严禁编造合规或不合规报告。
2. **可信身份**：无可信上下文返回 `UNAUTHENTICATED`；D 认证端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
3. **模块开关 (G)**：I 模块在 G 中关闭返回 `MODULE_DISABLED`；G 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="G")`。
4. **企业实例配置 (L)**：L 中该企业缺少 I 所需配置返回 `CONFIG_MISSING`；L 端口不可用返回 `DEPENDENCY_UNAVAILABLE(dependency="L")`。
5. **能力实现检查**：本操作无获准实现返回 `CAPABILITY_UNAVAILABLE`（本 M0 所有操作停在此步）。
6. **对象归属与权限检查**：私有术语属他企业返回 `RESOURCE_NOT_VISIBLE`；D 判 DENY 返回 `PERMISSION_DENIED`；D 判 UNAVAILABLE 返回 `DEPENDENCY_UNAVAILABLE(dependency="D")`。
7. **业务执行与状态判别**：
   - `translate_term` 公共或本企业命中：`status="FOUND"`，`translation` 包含映射目标，且 `is_example=true`。
   - `translate_term` 检测到歧义候选：`status="AMBIGUOUS"`，`translation` 包含 `is_ambiguous=true`、`candidates` 与 `pending_manual_review=true`，保留歧义不静默猜测。
   - `translate_term` 公共未命中：`status="NO_RECORD"`，`translation=null`（明确空状态，绝不伪造翻译）。
   - `translate_term` 跨企业访问私有术语：返回 `RESOURCE_NOT_VISIBLE`（隐蔽原则）。
   - `get_standard_mapping` 命中：`status="FOUND"`，`standard` 包含规范条目，且 `is_draft=true`。
   - `get_standard_mapping` 未收录：`status="NO_RECORD"`，`standard=null`。
   - `validate_semantic_compliance` 完成（受支持标准）：`status="COMPLETED"`，`report` 返回合规结论、示例标记 `is_example=true`、草案标记 `is_draft=true`、版本 `rule_version="0.1.0-example-draft"` 与范围说明 `scope_note`。
   - `validate_semantic_compliance` 未收录标准：返回 `VALIDATION_FAILED(field="target_standard", reason="STANDARD_NOT_SUPPORTED")`。
   - `list_supported_standards` 查询：返回 `standards` 列表，明确标注示例与草案状态。

### 2.3 规范标记与真实性约束 (I-R1-01)
- 所有翻译、规范定义与合规报告必须显式携带 `is_example: true`、`is_draft: true`、规则版本与范围说明，明确说明仅用于研发期示例草案规则校验，严禁冒充行业正式认证或专业法律有效表达。`is_compliant` 仅代表与示例规则集的命名匹配。
- 模块 I 在 P1 阶段均为无状态只读操作，不包含就地修改或持久化写入副作用。

## 3. 接口操作规范

### 3.1 术语语义翻译查询 (`translate_term`)
- **用途**：查询电子制造领域字段与术语的语义映射目标（示例骨架，未知术语返回明确空状态）。
- **输入**：`enterprise_id` (string)、`source_term` (string, 1-256字符)、`domain` (string, 枚举: `SMT` | `PCB` | `SEMICONDUCTOR` | `GENERAL_MANUFACTURING`)、`target_standard` (string, 1-64字符，未收录标准在公共查询返回 `NO_RECORD` 或报 `VALIDATION_FAILED`)。
- **输出**：`status` (`FOUND` | `NO_RECORD` | `AMBIGUOUS`)、`translation` (`source_term`, `target_term`, `target_standard`, `standard_version`, `confidence_tag`, `is_example`: true, `is_ambiguous`: boolean, `candidates`: list[string], `pending_manual_review`: boolean；`FOUND` 或 `AMBIGUOUS` 时非空，未命中时为 `null`)、顶层 `candidates` 列表、顶层 `pending_manual_review` 标记。
- **权限**：动作 `i.term.translate`，由 D 登记并判定（`OPEN-I-02`）。

### 3.2 行业标准映射定义查询 (`get_standard_mapping`)
- **用途**：只读查询指定行业标准规范的字段映射定义与草案规则。
- **输入**：`enterprise_id` (string)、`standard_name` (string, 1-64字符)、`version` (string|null)。
- **输出**：`status` (`FOUND` | `NO_RECORD`)、`standard` (`standard_name`, `version`, `domain`, `is_draft`: true, `mapping_entries` 列表；仅 `FOUND` 时非空，未收录时为 `null`)。
- **权限**：动作 `i.standard.view`（`OPEN-I-02`）。

### 3.3 语义合规性校验 (`validate_semantic_compliance`) (I-R1-01, I-R1-02, I-R1-03)
- **用途**：只读校验一组字段定义是否符合指定行业标准命名草案（非行业正式认证）。
- **输入**：
  - `enterprise_id` (string, 必填)。
  - `target_standard` (string, 必填)：必须为系统支持的标准，未支持报 `VALIDATION_FAILED(STANDARD_NOT_SUPPORTED)`。
  - `fields_payload` (列表, 必填)：必须为非空数组（长度 1-100），空数组报 `VALIDATION_FAILED(EMPTY_NOT_ALLOWED)`；元素包含必填非空字符串 `field_name`、`data_type` 与选填 `description`。
- **输出**：
  - `status`: `COMPLETED`。
  - `report`: 对象，包含：
    - `target_standard`: 目标标准标识。
    - `is_example`: `true`（固定为 true，明确声明为示例规则校验）。
    - `is_draft`: `true`（固定为 true，声明所依据标准为草案占位）。
    - `rule_version`: `"0.1.0-example-draft"`（实际采用的示例规则版本）。
    - `scope_note`: 适用范围说明（仅限研发示例测试匹配，非行业法律或准入认证）。
    - `is_compliant`: boolean（仅代表与当前示例草案规则集命名匹配）。
    - `total_checked`: integer。
    - `issues`: 列表（每个包含 `field_name`, `severity`, `message`）。
- **权限**：动作 `i.compliance.validate`（`OPEN-I-02`）。

### 3.4 支持标准清单查询 (`list_supported_standards`)
- **用途**：只读查询系统支持的行业标准草案与示例映射清单。
- **输入**：`enterprise_id` (string)、`domain` (string|null)。
- **输出**：`standards` 列表，包含 `standard_name`, `version`, `domain`, `status_note`, `is_example`: true。
- **权限**：动作 `i.standard.list`（`OPEN-I-02`）。

## 4. 数据归属与外部边界
- `i_semantic_mappings`、`i_standard_definitions` 为 I 候选数据资产（M0 不建物理表）。
- 身份认证与权限判定属于 D 模块权威，I 只引用。
- 模块开关属于 G 模块权威，I 仅只读读取。
- 企业标准偏好配置归 L 模块，I 仅只读读取。
- 数据资产与字段血缘归 A 模块权威，I 在合规校验时可只读软引用。

## 5. 依赖拓扑与开放问题
- **装配加载依赖**：`dependencies: ["D", "G", "L"]`。均为单字符、无循环依赖。
- **开放问题 (OPEN-I-01 至 OPEN-I-07)**：
  - `OPEN-I-01`: 装配顺序与完整依赖图无环核对。
  - `OPEN-I-02`: I 四大动作词汇在 D 的统一登记。
  - `OPEN-I-03`: 电子制造行业标准版权与授权协议确认。
  - `OPEN-I-04`: 模块 A 与 I 在字段清洗导入时的契约对接。
  - `OPEN-I-05`: 企业私有术语表格式与覆盖标准优先级规则。
  - `OPEN-I-06`: 未知新术语发现回流与人工审核入库机制（P2规划）。
  - `OPEN-I-07`: 语义合规报告是否纳入 D 审计规范。
