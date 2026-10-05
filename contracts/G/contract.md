# G 配置机制与模块开关公开契约（M0）

2026-10-05；P1-G-M0-01；owner_epoch=2；base=25999b40ed577e3c28ea8dd833314f3c3447dddc；0.1.0-proposed / DRAFT。

本轮仅契约。所有公开操作 CONTRACT_ONLY，运行 UNAVAILABLE，26项用例 NOT_RUN；DB=NONE，无代码/表/迁移/运行调用。

## 范围与数据权威

47配置机制、48模块启停属于P1；62仅公开扩展预留，AEOS运行延期。G拥有schema/机制版本/控制revision/有效pointer/企业模块开关/原请求结果；L拥有企业实例值和档案；D拥有身份许可/秘密引用与审计；C拥有批准/原子领取；F拥有备份与恢复编排。G持L版本化引用及摘要，消费者经L读取获准值，不复制他方表。

## 类型、边界与统一不变量

- **TrustedContext**：D verify_identity 产生的现时服务端上下文，包含tenant_id/principal_id/principal_kind/department_scope/verified_at/identity_revision/policy_revision/trace_id；原请求tenant_id无权威
- **Scope**：TENANT从TrustedContext取tenant_id；PLATFORM仅为机制元数据/维护预留，独立现时平台许可协议OPEN-G-01/03；D record_change的PLATFORM只记录变更不授权G；未会签时PLATFORM运行UNAVAILABLE；客户端不能自由选择作用域ID
- **ResourceRef**：配置：config_id(UUIDv4)或CREATE(module_id=A..L,config_key,create_ref=UUIDv4)；模块：module_id与可信Scope；G可信解析器返回object_type/object_id/owner_tenant_id/owner_department_id/resource_revision/requested_fields，不把客户端归属当事实
- **Revision**：正整数int64；配置控制行与模块开关分别单调递增；不存在对象无旧revision；有效指针为空不伪造revision=0已生效
- **VersionRef**：G版本UUIDv4、单调version_no、schema_version、不可变parent_version_id；schema_version与控制revision、contract_version、L values_revision分开
- **ValuesRef**：L拥有的不可变values_ref + values_revision + payload_digest + scope证明；G只存引用/验证摘要，不持企业值原文/业务档案
- **ValidationReceipt**：G结构校验回执，绑定scope/module/config_key/schema_version、L引用/版本/摘要及validator_version；不是D许可、C批准或已生效证明
- **RequestKey**：调用者传入UUIDv4 idempotency_key；G持(scope_kind,可信scope_id,operation,key)的不可变结果关联
- **MutationReceipt**：request_id/key、config_id或module_id、committed_revision/version_id/audit_ref；重放返回同一原始回执并另附当前状态，不能把原提交称为当前生效
- **Error**：code/reason/dependency/field/trace_id/retryable；错误无data/results/配置值/跨企业正文；reason脱敏，dependency D|G|L|C|null

所有输入均需D现时可信上下文及明确scope；tenant不可自报，PLATFORM须独立D平台身份；未知对象/跨企业404无正文，未认证401，同scope权限不足403。错误字段：code/reason/dependency/field/trace_id/retryable；无data/results/值/秘密，详情见JSON状态码表。

- **schema_mechanism**：schema_document使用JSON Schema 2020-12候选子集：明确字段/类型/必填/枚举/有界长度/范围，嵌套对象additionalProperties=false；只允许本schema内$ref，无网络/文件/动态代码解析；具体validator/子集兼容OPEN-G-05，M0未提供可执行validator
- **input_limits**：请求最大1MiB；config_key最多128字符；候选max depth16、array最多1024项为P1提案；具体模块限制可更严，不允许客户端提高。消费者/速率数值待会签，未确认不开放入口
- **identity_order**：验证D上下文和可信scope→G资源/明确字段动作当前授权→实际G开关/配置/L引用/能力→适用审批→CAS/事务/审计；只读校验不产生许可；控制读/准备与受开关管制的运行消费分别标识
- **configuration_views**：管理读取可审已关闭模块的机制/历史但需g.read_configuration权限；运行消费一律resolve_runtime_snapshot/get_module_state检查关闭，不因管理读成功运行
- **revision_definition**：控制行revision随新候选/生效/回退递增；不可变版本version_no分配时递增；模块开关另有module_state_revision。L values_revision不归G改写。有效指针null即无生效配置
- **mutation_status**：CANDIDATE/COMMITTED/REJECTED/PENDING/UNKNOWN用于机制/请求记录，不冒充C任务执行成功；重放APPLIED_NOT_CURRENT只描述原提交不再当前
- **secret_rule**：schema只登记获批非秘密字段及D-owned不透明secret_ref字段。瞬时值不落G存储/日志；秘密原文拒绝。D引用形式/撤销尚OPEN时不接纳依赖秘密的配置
- **schema_publication**：P1 schema/manifest来自获准模块公共契约/统领受控版本快照，本M0不设上传任意代码或插件的端口；新增schema公共路径需T02准确白名单

## 版本、请求键与不确定结果

{
  "mode": "REQUIRED",
  "key_field": "input.idempotency_key",
  "scope": "scope_kind + trusted scope_id + operation + UUIDv4 key（不取原请求tenant字段）",
  "canonical_payload": "operation/scope/规范target/mode/expected_revision/desired_state/schema_version/值引用+版本+摘要/生效或回退目标；排除trace、时间、token、日志。字节编码OPEN-G-02，未确认不启用写",
  "order": "先现时D身份和目标/字段/动作许可，核可信scope和G/L引用；再查原键。原键同载荷不重复写、不重复消费C授权；异载荷409。新请求再核CAS/审批/事务/审计；缺关键依赖不产生新状态",
  "replay": "权限/身份撤销后仍拒绝；同键同载荷返回原MutationReceipt + 新读取的current_revision/current_effective_version/current_module_state，replay=true；原提交已非当前时标APPLIED_NOT_CURRENT，不重生效/复开/回退，不再次消费C",
  "new_key": "不能绕CREATE自然唯一键(scope,module,config_key)或同一逻辑版本/操作的唯一关联",
  "uncertain": "超时不等于失败或成功，RESULT_UNKNOWN保留原键；用read_configuration.REQUEST_OUTCOME/get_module_state.request_lookup查询PENDING/COMMITTED/REJECTED/UNKNOWN；没有记录仅NO_RECORD_YET，不证明未写，不用新键盲重试"
}

配置control revision、不可变version_no/UUID、schema_version、L values_revision、contract_version和module_state_revision各自独立。新CREATE不传旧revision；已有对象新写缺前提428、旧值412；回退生成新版本并增加revision，历史字节不改。

原键查询不新写，PENDING/UNKNOWN/NO_RECORD_YET不证明未发生。同键重放复验现时D许可，返回原回执和最新可见状态；若后来已变更标APPLIED_NOT_CURRENT，不重新生效或复开，不再次消费C授权。

## 十个公开操作

### get_schema

读取登记配置schema与机制规则。动作 `g.get_schema`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "module_id": "A..L", "config_key": "明确登记键，最长128 UTF-8字符，禁止空/路径穿越", "schema_version": "必填准确版本，不以latest隐含升级"}

**输出**：{"schema": "批准的schema文档及schema_version/contract_version/validator_version/分类/非秘密机制默认；缺版本CONFIG_MISSING，不臆造默认"}

**前提**：CHECK_CURRENT；审批 NOT_APPLICABLE；只读，不写业务状态；OPEN=OPEN-G-01,OPEN-G-02,OPEN-G-05。

### validate_configuration

只作结构/分类校验，不创建、生效或批准。动作 `g.validate_configuration`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "module_id": "A..L", "config_key": "登记键", "schema_version": "准确版本", "candidate": "L公开端口交付或SYNTHETIC_DEV标记的瞬时有界非秘密值；格式/分类先验证，不持久保存", "values_ref": "可空；空时仅STRUCTURE_ONLY，不能stage/activate"}

**输出**：{"decision": "VALID/INVALID/UNAVAILABLE", "validation_scope": "STRUCTURE_ONLY或BOUND_L_SNAPSHOT；仅后者可进入stage且仍须当前复核", "validation_receipt": "绑定版本/摘要/来源的回执；不含原文", "violations": "字段路径/规则ID，不含值"}

**前提**：CHECK_CURRENT；审批 NOT_APPLICABLE；只读，不写业务状态；OPEN=OPEN-G-01,OPEN-G-02,OPEN-G-05。

### stage_configuration

创建机制控制行或追加不可变候选版本。动作 `g.stage_configuration`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "mode": "CREATE_CONFIG | CREATE_VERSION", "target_ref": "CREATE_CONFIG用CREATE ResourceRef；CREATE_VERSION用config_id；ID由G生成，不接受自造内部ID", "values_ref": "必须L可验证不可变引用与版本/摘要；同scope，不接受纯结构回执", "validation_receipt": "BOUND_L_SNAPSHOT且schema/摘要/目标完全一致；当前再验证", "expected_revision": "CREATE_CONFIG必须不传；CREATE_VERSION必填正整数", "idempotency_key": "RequestKey"}

**输出**：{"receipt": "MutationReceipt", "version_state": "CANDIDATE；无effective pointer改变，不表示已运行", "effective_version_id": "原有效版本或null（null即尚无有效配置）"}

**前提**：CAS_EXISTING_OR_CREATE；审批 CONDITIONAL_REQUIRED；G新记录/C必要消费/L引用验证/D脱敏审计须批准的同事务/可靠协议；OPEN-G-04前无关键写ACK，审计失败无新状态。回执必须指向实际持久提交；OPEN=OPEN-G-01,OPEN-G-02,OPEN-G-03,OPEN-G-04,OPEN-G-05,OPEN-G-08。

### read_configuration

读取机制快照、准确版本或原请求结果。动作 `g.read_configuration`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "target_ref": "config_id/CREATE ResourceRef；REQUEST_OUTCOME还可module ResourceRef，仍核同scope动作权限", "view": "EFFECTIVE | VERSION | REQUEST_OUTCOME", "version_id": "仅VERSION必填；其他view不得携带", "request_operation": "仅REQUEST_OUTCOME，必须本契约写操作名", "idempotency_key": "仅REQUEST_OUTCOME原RequestKey；不创建账"}

**输出**：{"EFFECTIVE": "G config_id/revision/effective_version_id/schema_version/values_ref/values_revision/digest；无有效pointer CONFIG_MISSING；不回L原值", "VERSION": "不可变版本+state=CANDIDATE/曾生效；不能称当前有效", "REQUEST_OUTCOME": "PENDING/COMMITTED/REJECTED/UNKNOWN/NO_RECORD_YET；原回执和可见当前状态，NO_RECORD_YET不证明未提交"}

**前提**：CHECK_CURRENT；审批 NOT_APPLICABLE；只读，不写业务状态；OPEN=OPEN-G-01,OPEN-G-02,OPEN-G-05。

### activate_configuration

将已验证候选设置为实际有效机制版本。动作 `g.activate_configuration`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "config_id": "现存同scope UUIDv4", "version_id": "该config的CANDIDATE，schema/L引用/完整依赖当前有效", "expected_revision": "当前配置控制行revision", "idempotency_key": "RequestKey", "approval_context": "现时策略+C必要证明，形式OPEN-G-03"}

**输出**：{"receipt": "MutationReceipt；durability=CONFIRMED才成功", "effective_snapshot": "新有效version_id/schema/L引用与actual revision；消费者尚未联合时不称全系统就绪"}

**前提**：CAS_REQUIRED；审批 CONDITIONAL_REQUIRED；G新记录/C必要消费/L引用验证/D脱敏审计须批准的同事务/可靠协议；OPEN-G-04前无关键写ACK，审计失败无新状态。回执必须指向实际持久提交；OPEN=OPEN-G-01,OPEN-G-02,OPEN-G-03,OPEN-G-04,OPEN-G-05,OPEN-G-06。

### rollback_configuration

以新不可变回退版本恢复既有内容引用。动作 `g.rollback_configuration`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "config_id": "同scope现存UUIDv4", "rollback_to_version_id": "该config曾有效版本；其L引用仍存在、权限当前有效且schema与当前消费者兼容", "expected_revision": "当前控制行revision，不用历史revision", "idempotency_key": "RequestKey", "approval_context": "与activate同等审批，不视为免批准"}

**输出**：{"receipt": "新MutationReceipt及新version_id/version_no/revision", "rollback_from": "来源版本引用；历史原字节不变，不能降低revision/覆盖旧版本", "effective_snapshot": "新回退版本指针；旧schema/撤销值引用不可用时SCHEMA_INCOMPATIBLE/DEPENDENCY_UNAVAILABLE，无变化"}

**前提**：CAS_REQUIRED；审批 CONDITIONAL_REQUIRED；G新记录/C必要消费/L引用验证/D脱敏审计须批准的同事务/可靠协议；OPEN-G-04前无关键写ACK，审计失败无新状态。回执必须指向实际持久提交；OPEN=OPEN-G-02,OPEN-G-03,OPEN-G-04,OPEN-G-05,OPEN-G-06。

### describe_modules

读取静态注册声明及版本。动作 `g.describe_modules`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "module_ids": "可空或A..L子集；无任意插件路径/动态导入", "registry_version": "准确注入registry版本"}

**输出**：{"modules": "module_id/contract_version/manifest_version/declared dependencies/capability_state；原manifest依赖为空不代表整体图已会签", "availability": "REGISTERED不等于ENABLED/IMPLEMENTED_REAL；缺声明CAPABILITY_UNAVAILABLE"}

**前提**：CHECK_CURRENT；审批 NOT_APPLICABLE；只读，不写业务状态；OPEN=OPEN-G-01,OPEN-G-06。

### get_module_state

读企业开关或其原变更结果。动作 `g.get_module_state`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "module_id": "A..L", "request_lookup": "可空；提供时operation必须set_module_state及原idempotency_key"}

**输出**：{"state": "ENABLED/DISABLED；未显式登记生效开关按DISABLED，无虚构成功运行", "module_state_revision": "已登记行返回真实正整数revision；确定行不存在时state=DISABLED/registration_state=UNREGISTERED/revision=null，不能用于写前提；控制后端未接入则DEPENDENCY_UNAVAILABLE，不伪造初始行", "capability_state": "来自准确已审manifest，不因开关改成REAL", "request_outcome": "与read_configuration.REQUEST_OUTCOME规则相同，不改变开关"}

**前提**：CHECK_CURRENT；审批 NOT_APPLICABLE；只读，不写业务状态；OPEN=OPEN-G-01,OPEN-G-06。

### set_module_state

按当前版本设置显式启用/关闭。动作 `g.set_module_state`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "module_id": "A..L，不能任意文件路径或模块名", "desired_state": "ENABLED | DISABLED", "expected_revision": "已登记开关行revision；初次未登记用可信bootstrap初始DISABLED快照对应revision，不接受客户端假造0", "idempotency_key": "RequestKey", "approval_context": "D现时权限/C必要证明", "manifest_version": "准确注册版本；启用核契约/能力/依赖/配置/DEV数据标签"}

**输出**：{"receipt": "MutationReceipt与新module_state_revision", "state": "实际持久新state；关闭后新运行请求MODULE_DISABLED；不把关闭当清空值/撤销审批/取消已发生外部副作用", "enable_conditions": "不可启用CONTRACT_ONLY/UNAVAILABLE路径；SYNTHETIC/模拟仅在获准DEV组合且明显标记，PROD拒绝；缺依赖/图未确认不启用"}

**前提**：CAS_REQUIRED；审批 CONDITIONAL_REQUIRED；G新记录/C必要消费/L引用验证/D脱敏审计须批准的同事务/可靠协议；OPEN-G-04前无关键写ACK，审计失败无新状态。回执必须指向实际持久提交；OPEN=OPEN-G-01,OPEN-G-03,OPEN-G-04,OPEN-G-06。

### resolve_runtime_snapshot

给A/E/D等提供一致只读开关/机制/L值引用快照。动作 `g.resolve_runtime_snapshot`；状态 CONTRACT_ONLY / UNAVAILABLE。

**输入**：{"trusted_context": "TrustedContext", "scope": "Scope", "module_id": "A..L", "config_key": "登记配置键", "requested_fields": "D批准的明确字段子集，空不能放宽权限", "expected_versions": "可空；若提供与实际G/L/manifest/schema不一致返回REVISION_CONFLICT"}

**输出**：{"snapshot": "module_state_revision/config_revision/effective_version_id/schema_version/manifest_version/L values_ref+revision+digest；G不输出L企业值正文；调用者按L公开接口取获批字段", "states": "模块关闭MODULE_DISABLED；缺有效配置CONFIG_MISSING；缺D/G/L端口DEPENDENCY_UNAVAILABLE；能力未接入CAPABILITY_UNAVAILABLE；TIMEOUT/RESULT_UNKNOWN不变成功/0/[]", "fence": "快照绑定一次读取；真正关键写前由执行方核当前G/D/L/C版本，不能把快照当永久授权"}

**前提**：CHECK_CURRENT；审批 NOT_APPLICABLE；只读，不写业务状态；OPEN=OPEN-G-01,OPEN-G-02,OPEN-G-05,OPEN-G-06。

## 初始化与调用关系

空数组仅表示无强制静态加载边；不表示运行独立或已冻结全局图。统领批准的只读初始registry/G机制/L绑定/D策略快照先注入；模块可加载但默认不可用。快照装载不调用D/G/L业务服务，不创造登录/批准；具体可信发布和维护OPEN-G-01/06

G注入给D的可信归属/revision解析端口仅读G记录并返回ResourceContext，不在解析器内部反调D authorize，避免调用递归；公开G入口仍需D许可

G/D关闭时运行与控制依赖明确不可用；不绕过D、假造管理员、自动启用。恢复须独立获准公共维护入口及准确快照，会签未完不称自恢复

运行调用G→D（身份/许可/审计）、G→L（值引用）、适用G→C（审批事务）；D读取G安全配置通过启动时只读注入与后续明确版本快照，业务往返不列静态加载边。A/E消费G开关及机制；模块关闭、缺配置、端口缺失分别返回MODULE_DISABLED/CONFIG_MISSING/DEPENDENCY_UNAVAILABLE；不把0、[]、旧snapshot当成功。真正写前执行方重新检查version fence。原已发送外部动作按C/E真实证据处理，关闭不能冒称取消。

## 数据生命周期与备份

schema/机制版本只追加；控制pointer/开关CAS更新；去重结果不可覆盖；PENDING/UNKNOWN和审计引用不清理，保留期OPEN。回退先核L旧引用仍存在且当前schema兼容；无旧值可用/审计事务/审批证明则拒绝。F需要G机制和L值的共同一致快照，协议未会签不宣称备份恢复完成。

## 用例（全部NOT_RUN）

| 工作号 | 输入或触发 | 预期 | 原TC参考 |
|---|---|---|---|
| G-M0-CASE-01 | schema读取与未知版本 | 准确版本返回规则；未知CONFIG_MISSING | TC06 |
| G-M0-CASE-02 | 纯结构校验 | VALID仅结构；缺L引用无BOUND_L_SNAPSHOT，不能stage | TC06 |
| G-M0-CASE-03 | 非法字段/类型/秘密原文 | 拒绝且无值/秘密入日志和持久状态 | TC06 |
| G-M0-CASE-04 | CREATE_CONFIG请求 | 不传旧revision，唯一键命中拒绝；G生成ID，候选不生效 | TC09 |
| G-M0-CASE-05 | 追加候选缺前提/旧revision | 分别428/412，无新版本/审计成功ACK | TC09 |
| G-M0-CASE-06 | 同scope同键同载荷 | 同原回执、无新写/C消费；带真实current状态 | TC09 |
| G-M0-CASE-07 | 同键异载荷/新键重复CREATE | 409/自然唯一拒绝，新键不绕过 | TC09 |
| G-M0-CASE-08 | 权限撤销后重放 | 现时D拒绝，无原配置正文/复开 | TC02/TC03 |
| G-M0-CASE-09 | 跨企业同ID/值引用/开关 | 统一不可见404且无正文；client tenant不可信 | TC02/TC03 |
| G-M0-CASE-10 | 生效缺L/schema/依赖 | CONFIG_MISSING/SCHEMA_INCOMPATIBLE/DEPENDENCY_UNAVAILABLE，无pointer变化 | TC06 |
| G-M0-CASE-11 | 真实生效 | 当前CAS、D/C适用证明与审计同事务，durability确认，consumer版本fence | TC06/TC09 |
| G-M0-CASE-12 | 审计/提交失败 | 无新关键状态或成功ACK；UNKNOWN保全原键，不猜失败 | TC17/TC19 |
| G-M0-CASE-13 | C缺批准或领取形式未会签 | 高权限生效/回退/启用拒绝，G不自建批准/消费账 | TC22 |
| G-M0-CASE-14 | 合法回退 | 新version/revision递增，旧字节/历史不改，回退目标引用保持 | TC09 |
| G-M0-CASE-15 | 回退旧schema/失效值引用/跨scope目标 | 拒绝且无新有效pointer | TC06/TC09 |
| G-M0-CASE-16 | 模块关闭 | 持久提交后新运行请求MODULE_DISABLED，无模拟成功/零/空结果 | TC06 |
| G-M0-CASE-17 | 关与写并发 | 执行前version fence检测新关闭；已发生副作用按C/E真实证据处理，不能称取消 | TC09 |
| G-M0-CASE-18 | 启用CONTRACT_ONLY/缺配置/缺端口 | CAPABILITY_UNAVAILABLE/CONFIG_MISSING/DEPENDENCY_UNAVAILABLE，保持关闭 | TC06 |
| G-M0-CASE-19 | 加载循环/缺注入 | 静态加载与业务边分离；无快照默认拒绝，不称装配就绪 | TC06 |
| G-M0-CASE-20 | DEV模拟组合进入PROD | 拒启动/拒启用，数据标记保持SYNTHETIC，绝不转REAL | TC22 |
| G-M0-CASE-21 | 结果超时未知/查原请求 | 保留PENDING/UNKNOWN/NO_RECORD_YET；原键查询，不盲重试新键 | TC09 |
| G-M0-CASE-22 | 配置读取三状态 | MODULE_DISABLED/CONFIG_MISSING/DEPENDENCY_UNAVAILABLE分开，无结果不等于未接入 | TC06 |
| G-M0-CASE-23 | PLATFORM范围 | 独立平台上下文才可操作；tenant管理员不能自报平台scope | TC02/TC03 |
| G-M0-CASE-24 | 备份/恢复与历史 | G机制及L值权威分开，无一致性/保留期证明不清理或称恢复完成 | TC20 |
| G-M0-CASE-25 | 真实持久与重启/迁移 | 获准专用PG/RLS/空库/旧数据升级、重启后开关/版本一致；非内存Mock | TC20 |
| G-M0-CASE-26 | 62扩展保留 | 只公布握手待会签边界，AEOS运行UNAVAILABLE | NOT_APPLICABLE |

这些G工作号不是新增官方TC；结果全NOT_RUN。持久/RLS/重启/并发副作用等须真M1/M2适用环境，不以M0静态检查代替。

## OPEN与门禁

- **OPEN-G-01**（D,G,L,bootstrap）：只读启动快照的发布/装配顺序、D资源解析注册与动作词汇；D OPEN-D-02/06。默认：无可信快照/资源解析/已注册动作：默认拒绝，不声明组合就绪。
- **OPEN-G-02**（D,G,L）：G机制版本与L不可变企业值引用/租户归属/当前revision/摘要、规范化编码会签。默认：值引用不可验证或规范化未确认：不stage/activate，不复制L表。
- **OPEN-G-03**（D,C,G,L）：高权限配置/开关变更的C审批绑定/原子领取和D当前权限；D OPEN-D-04。默认：未知审批要求按REQUIRED；C证明/事务缺失时不生效、不启用。
- **OPEN-G-04**（D,G,L）：G状态、L引用检查和D审计的同事务公开参与；D OPEN-D-03。默认：审计/一致性未确认即AUDIT_UNAVAILABLE/DEPENDENCY_UNAVAILABLE，无新状态。
- **OPEN-G-05**（G,A,E,D）：schema版本兼容、字段/速率/请求预算的各消费者会签；A OPEN-A-05/E-Q-G-CONFIG。默认：未知/超限/不支持schema拒绝；不靠默认值暗启路径。
- **OPEN-G-06**（G,A,D,E,L,bootstrap）：模块依赖图、开关version fence与实际调用端强制检查；G/D自身关闭后的受控维护恢复。默认：无联合证据不启用；关闭不声称取消已发生外部副作用；恢复需获准公共维护。
- **OPEN-G-07**（D,G,L,F）：配置/开关/去重历史保留、备份一致性快照和恢复协议。默认：不清未决/历史；无一致性证据不宣称备份/恢复可用。
- **OPEN-G-08**（D,G,E,B,L）：secret_ref形式/元数据/轮换撤销；D OPEN-D-05。默认：不返回明文；无有效引用证明不接纳该配置。
- **OPEN-G-09**（G,AEOS-owner）：62扩展版本握手、兼容策略和移交责任（P2/P3）。默认：扩展运行UNAVAILABLE，不调用AEOS，不猜协议。

D/A/E版本均0.1.0-proposed，准确字节摘要见JSON provider_contract_comparison；已批准公开内容已只读比较，未改原作者契约。新G接口Q07双方会签NOT_RUN/OPEN，不伪造提供方签字。L/C未获批接口用候选形式，缺失时默认拒绝。所有适用OPEN在运行启用前关闭并给真实证据。

作者本G-M0停在交付；Grok独立/统领准确T04 APPROVED及公共G0、实际M1 TASK READY后才实现，无需用户再次宣布。M2/P2未授权。

## 准备/平台/初始版本补充

manifest_version取公开manifest.version，contract_version匹配公开契约；registry_version是可信组合快照标识，其发布形式OPEN-G-01。module_state初始记录由获准G初始化写入并审计，真实revision从1开始；快照不能代替实际行或允许客户端提交0。D既有record_change.PLATFORM只提供记录语义。独立平台许可/对象类型未会签，所有PLATFORM运行拒绝/UNAVAILABLE，不扩大D公开契约或伪造tenant/object_id。候选准备也不自动豁免审批；只在现时可信策略明确NOT_REQUIRED并审计理由时不领取C，未知要求按REQUIRED拒绝。
