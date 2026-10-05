# D 安全治理 — P1-M0 候选公开契约

日期：2026-10-05（Asia/Shanghai）。版本：0.1.0-proposed。状态：DRAFT。
任务 P1-D-M0-01；owner_epoch=2；基线 5e5075c7c1de8702cbc48b12f88ebbb55d3a1a71。
本文件与 contract.json 对应同一候选设计。所有操作 CONTRACT_ONLY，运行行为 NOT_RUN；业务服务、持久化、RLS和秘密解析 UNAVAILABLE。没有T04批准。

## 范围与原需求

| 原编号 | 名称 | P1范围 | 后续边界 |
|---|---|---|---|
| 33 | IAM身份管理 | 企业安全绑定、用户/服务身份与角色的候选契约；可信认证上下文 | P3管理界面；正式身份提供方客户接入前核实 |
| 34 | 权限系统 | 企业、部门、对象、字段、动作的服务端默认拒绝契约 | P2工具/数据范围；P3界面一致 |
| 36 | 审计系统 | 关键操作、拒绝、变更与流程关联的追加审计契约 | P2模型/执行版本；P3查看 |
| 69 | FERX AI数据访问与出域控制 | 访问/出域策略基础与字段限制；缺策略默认拒绝 | P2真实模型/云电脑出域；真实客户数据启用前批准 |
| 70 | 密钥与凭证Vault | secret_ref的归属、权限、轮换/撤销及脱敏边界 | P2实际厂商/云环境凭证受控管理；本轮不建设Vault服务器 |
| 71 | 客户隔离 | 两企业隔离不变量及API/缓存/文件/审计/恢复边界 | P2知识/模型/云电脑；P3界面 |
| 75 | 变更治理 | 工程变更记录关联需求、版本、批准引用和证据 | P2运行版本变更；发布时组合验证 |

非目标：
- M1业务源码/身份服务/数据库表/RLS/迁移实现
- Vault服务器、明文秘密解析或客户生产身份配置
- C审批状态/一次性授权消费账本/worker/外部执行实现
- G/L配置和企业业务档案、F诊断恢复及其他模块内部实现
- P2真实模型/厂商API/工具调用/云电脑产品Bot；P3正式GUI/微信
- 正式行业标准/训练/真实工厂数据或专业效果；原57 REMOVED
- 修改公共契约格式、锁文件、任务控制、主线、项目记忆；额外登录/付费/子代理

## 共同不变量

1. D认证入口校验维护协议/库的签名、签发者、受众、有效期与撤销，才产生可信上下文；客户端tenant/role/department字段不能作为权限事实。身份/策略缺失、不可验证或被撤销时默认拒绝。
2. 对象所属模块通过可信公开端口解析归属、部门、字段与当前revision。D不信任请求自报归属，不直接读取/写入他模块表。企业不匹配对外返回RESOURCE_NOT_VISIBLE（404），不给出对象存在/内容；同企业缺动作权限403。
3. ALLOW仅对应当前身份、企业、对象、字段、动作和版本，不能作为永久执行许可；执行前再次验证现时权限。服务身份不能代替人类批准。
4. C拥有任务、预览、批准、授权消费、执行意图/尝试/租约/未知结果状态。D无consume操作或消费账本。D审批校验绑定企业、身份、系统/账套、对象、动作、规范化载荷摘要、revision、前置状态与期限；改变即旧批准失效。
5. 必要审计不可写阻止新关键副作用；本地状态与审计需要已协定事务参与协议（OPEN-D-03）。外部动作已发生后审计失败不能谎报未执行，应由C/F保留意图和证据待恢复/对账。
6. secret_ref只为受限引用；不返回秘密值，不在日志、审计、诊断、配置或示例中保存秘密。引用撤销/轮换/过期影响新请求；实际解析未实现。
7. 出域按当前批准的目的地/用途/字段白名单与脱敏规则判断；缺策略、来源不明或无法脱敏时拒绝。本轮不发送模型/API/云电脑请求。
8. 内部UUIDv4/UTC时间；企业和部门范围分开。可变对象更新需revision前提：缺失428，过期412；同幂等键同规范化载荷返回原逻辑记录，不同载荷409。结果未知先查询/对账，不盲重试。
9. 初始化与业务调用图分开。当前dependencies为空仅表示候选无强制模块加载边，不是冻结图：D加载可成功但无注入时业务UNAVAILABLE。G/L/C协作仍OPEN，不能承诺全系统就绪。
10. JSON请求默认1MiB；列表默认50、上限200、稳定游标（主规范技术默认）。具体字段/速率约束在获准M1 schema固定；客户保留期未知不擅定，未决记录不自动清理。

## 候选字段类型与结果边界

以下是M0类型约束提案，具体跨模块词汇/编码仍按OPEN协定，不代表已生成运行schema。

- UUID：UUIDv4字符串；平台scope显式区分，不用伪造tenant UUID
- revision：正整数；新建expected_revision为空，更新/撤销必填当前值；校验决策不能代替并发前提
- timestamp：UTC带时区RFC3339字符串；expires_at与verified_at来自可信时钟/发行者策略
- principal_kind：USER | SERVICE；Agent/Bot产品身份本轮只保留边界，未启用
- security_resource_kind：ENTERPRISE_BINDING | USER | SERVICE；企业安全绑定本身不冒充可登录主体
- mutation：CREATE | PATCH | REVOKE；CREATE返回D生成UUIDv4；PATCH/REVOKE必须定位现存同企业UUID并带revision
- create_ref：新建的企业内有界逻辑请求引用，用于幂等canonical_target；不是身份或业务授权
- opaque_ref：受限非空字符串，仅引用；secret_ref具体编码仍OPEN-D-05，不以任意URL表示凭证
- digest：规范化载荷/审批绑定的SHA-256十六进制摘要；规范化算法与C确认OPEN-D-04，摘要不是访问凭证
- action：版本化动作词汇的有界字符串；未注册动作拒绝；词汇与资源端口OPEN-D-02
- audit_event：event_id/event_type/tenant_id/object_id/occurred_at/schema_version/trace_id/correlation_id/actor/action/结果及受限payload；业务对象实体ID属生产方
- decision：ALLOW/DENY/UNAVAILABLE或专门VERIFY/VALID枚举；DENY是完整检查后的拒绝，UNAVAILABLE表示不能可靠完成检查，一律不许执行
- grants：企业/部门/对象/字段/动作范围数组；不能授予平台范围或超出可授予集合；最终具体schema仍OPEN-D-02

身份/权限/绑定校验：成功验证返回类型化决策；策略拒绝为DENY/INVALID且映射对应403/404/412/422；依赖/能力不可用为UNAVAILABLE且映射503/422。外部HTTP不返回200+ALLOW掩盖错误；当前仅候选内部端口。
校验的“无业务写入”不排除受控安全审计。需要记录的关键拒绝/管理/审批/出域由端口产生同trace受限审计，事件责任/事务协议OPEN-D-03；拒绝审计失败仍拒绝访问并告警，不可提升为ALLOW。

## 公开操作（内部类型端口提案）

未发布HTTP路径或OpenAPI运行服务；将来暴露HTTP时沿用主规范API-005/006。
内部/HTTP错误保持同一code与安全含义；错误外壳与状态映射见contract.json.shared_semantics.error_profile。retryable不授予副作用重试权。

### verify_identity

用途：建立可信身份上下文。需求：33,71。提供方D；调用方：ALL；确认OPEN。

输入：
- authentication_material：服务端入口受控读取，仅短暂用于已维护协议/库的校验；无秘密样例或落盘
- issuer_audience_policy_ref：受控配置引用；签名/签发者/受众/期限/撤销均验证；正式协议/库选型OPEN-D-01
- tenant_binding：D安全绑定与L企业实例有效引用匹配；不能由外部tenant_id决定身份

输出：
- trusted_context：验证通过产生上方限定字段；来源为D认证入口
- decision：VERIFIED；此结果不包含业务操作许可

错误：IDENTITY_INVALID, UNAUTHENTICATED, DEPENDENCY_UNAVAILABLE, RESOURCE_LIMIT_EXCEEDED。
权限：{"caller": "获准服务端认证入口", "object": "身份材料和企业安全绑定", "action": "identity.verify；无可信材料默认拒绝"}。
幂等：{"mode": "NOT_APPLICABLE", "reason": "纯校验/查询无业务写入；不能把重复读取变成授予副作用的授权"}。
修订：{"mode": "CHECK_CURRENT", "reason": "每次验证当前身份/撤销与配置版本"}。
审批绑定：{"mode": "NOT_APPLICABLE", "reason": "不创建或消费C的业务授权；仅权限查询/记录/读取，不能因此发起外部动作"}。
归属：D。能力CONTRACT_ONLY；运行NOT_RUN。

### revise_security_principal

用途：维护企业安全绑定、用户/服务身份及启停/撤销。需求：33,71,75。提供方D；调用方：L,H,F；确认OPEN。

输入：
- trusted_context：现时可验证管理身份
- principal_ref：resource_kind=ENTERPRISE_BINDING/USER/SERVICE；CREATE不接受外部指定内部ID，返回D生成UUIDv4；PATCH/REVOKE用现存同企业UUID。企业安全绑定不冒充登录主体
- patch：白名单身份状态/企业绑定字段；不接受权限角色的批量赋值，不包含密码/密钥值
- expected_revision：更新必填；新建按唯一约束/幂等
- change_ref：获批变更证据引用；起始平台身份准入OPEN-D-01
- mutation：CREATE | PATCH | REVOKE；非白名单字段拒绝；新建expected_revision为空，修改/撤销必填
- create_ref：仅CREATE必填；企业内逻辑请求引用，作为新建幂等目标；更新/撤销不用此引用代替现存UUID

输出：
- principal_ref：同企业安全记录引用
- revision：新修订号
- audit_ref：原子关联审计；不返回其他企业身份

错误：UNAUTHENTICATED, PERMISSION_DENIED, RESOURCE_NOT_VISIBLE, IDEMPOTENCY_CONFLICT, PRECONDITION_REQUIRED, REVISION_CONFLICT, AUDIT_UNAVAILABLE, VALIDATION_FAILED。
权限：{"caller": "有相应security.principal.manage范围的管理身份；无万能账号", "object": "当前企业安全记录；平台级企业绑定管理权限另列OPEN-D-01", "action": "principal.create/update/revoke；禁止自我扩权/跨企业绑定"}。
幂等：{"mode": "REQUIRED", "key_scope": "tenant_id + operation + canonical_target", "payload": "规范化载荷摘要；同键同载荷回原逻辑记录，不同载荷409；未确认写结果先查原记录", "retention": "覆盖声明的重试/恢复窗口；具体期限由获批配置决定，默认不清未决记录"}。
修订：{"mode": "REQUIRED", "precondition": "可变对象提供revision；修改要求If-Match/等价expected_revision，缺失428，过期412；新建不要求旧revision"}。
审批绑定：{"mode": "CHANGE_REFERENCE", "reason": "安全管理需授权变更依据；是否经C审批及管理工作流OPEN-D-04；未确认高权限变更不执行，D不消费一次性授权"}。
归属：D。能力CONTRACT_ONLY；运行NOT_RUN。

### revise_role_grants

用途：维护角色与企业/部门/对象/字段/动作范围授权。需求：33,34,71,75。提供方D；调用方：L,H；确认OPEN。

输入：
- trusted_context：管理身份
- role_ref：CREATE使用企业内角色逻辑引用、由D分配UUIDv4；PATCH/REVOKE用现存同企业角色UUID
- grants：明确allow范围白名单；默认deny；授予者不能超过自身可授予范围
- expected_revision：CREATE为空；PATCH/REVOKE当前revision必填，旧值不覆盖新授权
- change_ref：授权/证据引用
- mutation：CREATE | PATCH | REVOKE；非白名单字段拒绝；新建expected_revision为空，修改/撤销必填
- create_ref：仅CREATE必填；企业内逻辑请求引用，作为新建幂等目标；更新/撤销不用此引用代替现存UUID

输出：
- role_ref：当前企业角色
- revision：新权限版本
- audit_ref：原子审计引用

错误：UNAUTHENTICATED, PERMISSION_DENIED, RESOURCE_NOT_VISIBLE, IDEMPOTENCY_CONFLICT, PRECONDITION_REQUIRED, REVISION_CONFLICT, AUDIT_UNAVAILABLE, VALIDATION_FAILED。
权限：{"caller": "security.role.manage权限及delegation范围", "object": "同企业角色与grant", "action": "role.create/update/revoke；只读投影不扩大业务权限"}。
幂等：{"mode": "REQUIRED", "key_scope": "tenant_id + operation + canonical_target", "payload": "规范化载荷摘要；同键同载荷回原逻辑记录，不同载荷409；未确认写结果先查原记录", "retention": "覆盖声明的重试/恢复窗口；具体期限由获批配置决定，默认不清未决记录"}。
修订：{"mode": "REQUIRED", "precondition": "可变对象提供revision；修改要求If-Match/等价expected_revision，缺失428，过期412；新建不要求旧revision"}。
审批绑定：{"mode": "CHANGE_REFERENCE", "reason": "权限变更依据OPEN-D-04；D不产生/消费C业务授权；高权限路径未获确认保持不可用"}。
归属：D。能力CONTRACT_ONLY；运行NOT_RUN。

### authorize_action

用途：验证企业、对象、字段、部门与动作；默认拒绝。需求：34,69,71。提供方D；调用方：ALL,C,G,L；确认OPEN。

输入：
- trusted_context：D校验上下文
- resource_ref：对象类型与ID，由所属模块可信解析取得归属/当前revision
- action：注册动作白名单，不接受任意命令字符串
- requested_fields：可见/可改字段集合；不能通过空字段绕过限制

输出：
- decision：ALLOW/DENY/UNAVAILABLE；ALLOW只对应本次精确对象和动作
- policy_revision：判断时当前权限版本
- resource_revision：判断时真实资源版本
- trace_id：请求关联；安全拒绝原因只在受限审计可见

错误：UNAUTHENTICATED, PERMISSION_DENIED, RESOURCE_NOT_VISIBLE, VALIDATION_FAILED, DEPENDENCY_UNAVAILABLE, CAPABILITY_UNAVAILABLE。
权限：{"caller": "获准业务服务身份；同时验证实际发起人", "object": "可信归属对象；tenant/department范围均检查", "action": "permission.evaluate；ALLOW不等于C已批准或已经执行"}。
幂等：{"mode": "NOT_APPLICABLE", "reason": "纯校验/查询无业务写入；不能把重复读取变成授予副作用的授权"}。
修订：{"mode": "CHECK_CURRENT", "reason": "执行前再次读取当前权限/身份及对象revision，旧决策不能复用"}。
审批绑定：{"mode": "NOT_APPLICABLE", "reason": "不创建或消费C的业务授权；仅权限查询/记录/读取，不能因此发起外部动作"}。
归属：D。能力CONTRACT_ONLY；运行NOT_RUN。

### validate_approval_binding

用途：为C提供审批人/执行人权限及目标绑定校验。需求：34,36,71。提供方D；调用方：C；确认OPEN。

输入：
- trusted_context：当前执行/批准身份
- approval_binding：由C可信端口提供tenant/actor/target_system/account/object/action/payload_digest/revision/precondition/expires_at/approval_ref
- canonical_action：待执行对象与规范化参数摘要，归属从可信端口取得
- approval_state_ref：C权威状态引用；拒绝/过期/撤销由C提供并验证

输出：
- decision：VALID/INVALID/UNAVAILABLE；不是授权已消费或执行成功
- binding_digest：与待执行意图一致的关联摘要
- audit_correlation：task/preview/approval/action/trace标识

错误：UNAUTHENTICATED, PERMISSION_DENIED, RESOURCE_NOT_VISIBLE, REVISION_CONFLICT, VALIDATION_FAILED, DEPENDENCY_UNAVAILABLE。
权限：{"caller": "C受控审批/执行服务", "object": "同企业精确对象/动作/载荷与现时权限", "action": "approval.validate；不允许服务身份假装人类批准"}。
幂等：{"mode": "NOT_APPLICABLE", "reason": "纯校验/查询无业务写入；不能把重复读取变成授予副作用的授权"}。
修订：{"mode": "CHECK_CURRENT", "reason": "变参、变目标、对象/规则修订或重要前置状态改变，使旧批准无效"}。
审批绑定：{"mode": "C_OWNED", "owner": "C", "reason": "C原子领取/消费/撤销/过期及并发防重放；D无授权账本、无consume操作、无执行租约；C执行前调用本校验"}。
归属：C owns authorization; D owns permission decision。能力CONTRACT_ONLY；运行NOT_RUN。

### append_audit

用途：追加关键状态与执行意图的脱敏审计。需求：36,71,75。提供方D；调用方：ALL,C,E,F；确认OPEN。

输入：
- trusted_context：身份/企业或获准的系统审计身份；认证失败不能伪造用户tenant
- event_id：同企业唯一事件ID
- event：event_id/event_type/tenant_id/entity_id/occurred_at/schema_version/trace_id/correlation_id及actor/object/action/attempt、preview/approval引用、版本、参数摘要、前后状态摘要、结果；归属/发起身份由可信生产者校验
- payload：有界脱敏摘要或受控引用；不能保存秘密/不必要客户原文
- atomicity_context：本地事务参与端口/可靠意图协议OPEN-D-03

输出：
- audit_ref：追加事件引用
- durability：持久写入已确认后才ACK；重放回同一事件，不声称业务已执行

错误：UNAUTHENTICATED, PERMISSION_DENIED, VALIDATION_FAILED, IDEMPOTENCY_CONFLICT, AUDIT_UNAVAILABLE, RESOURCE_LIMIT_EXCEEDED。
权限：{"caller": "获准审计生产者和发起身份；仅可在明确企业范围追加", "object": "D追加审计集合", "action": "audit.append；普通应用账号无更新/删除历史权限"}。
幂等：{"mode": "REQUIRED", "key_scope": "tenant_id + event_id", "payload": "同ID同规范化事件返回原记录；不同载荷冲突，不覆盖历史"}。
修订：{"mode": "APPEND_ONLY", "reason": "单事件不修改；事件schema_version可识别；回写执行结果用新关联事件"}。
审批绑定：{"mode": "NOT_APPLICABLE", "reason": "不创建或消费C的业务授权；仅权限查询/记录/读取，不能因此发起外部动作"}。
归属：D。能力CONTRACT_ONLY；运行NOT_RUN。

### query_audit

用途：按获准范围查询/导出审计摘要。需求：36,71。提供方D；调用方：C,F,H；确认OPEN。

输入：
- trusted_context：审计查看身份
- filter：当前企业task/action/时间范围白名单
- cursor：稳定游标，默认50/上限200
- export_ref：大导出另经获批范围/限额，不在M0建设导出worker

输出：
- events：受限、脱敏审计摘要/引用；零条结果data=[]，meta明确分页
- meta：request_id/cursor/has_next；不能以空结果掩盖故障

错误：UNAUTHENTICATED, PERMISSION_DENIED, RESOURCE_NOT_VISIBLE, DEPENDENCY_UNAVAILABLE, RESOURCE_LIMIT_EXCEEDED。
权限：{"caller": "audit.read/export分别授权", "object": "同企业获准审计范围；其他企业不可见", "action": "audit.read；下载诊断不自动获审计访问权"}。
幂等：{"mode": "NOT_APPLICABLE", "reason": "纯校验/查询无业务写入；不能把重复读取变成授予副作用的授权"}。
修订：{"mode": "NOT_APPLICABLE", "reason": "查询不修改；固定排序含唯一键，查询读取版本可追溯"}。
审批绑定：{"mode": "NOT_APPLICABLE", "reason": "不创建或消费C的业务授权；仅权限查询/记录/读取，不能因此发起外部动作"}。
归属：D。能力CONTRACT_ONLY；运行NOT_RUN。

### validate_secret_reference

用途：校验秘密引用的企业、用途、版本及撤销状态。需求：70,71。提供方D；调用方：E,B,F,G；确认OPEN。

输入：
- trusted_context：调用服务及实际身份
- secret_ref：不含秘密值的受控引用
- purpose：已登记用途/调用对象
- expected_secret_revision：轮换后旧引用行为须明确；解析端口OPEN-D-05

输出：
- decision：VALID/INVALID/UNAVAILABLE
- secret_ref：同一受限引用及可公开版本元数据；从不返回明文秘密

错误：UNAUTHENTICATED, PERMISSION_DENIED, RESOURCE_NOT_VISIBLE, VALIDATION_FAILED, DEPENDENCY_UNAVAILABLE, CAPABILITY_UNAVAILABLE。
权限：{"caller": "相应用途的secret.reference.use范围", "object": "同企业、特定服务/用途引用", "action": "secret.reference.validate；有效引用不授予外部业务写入"}。
幂等：{"mode": "NOT_APPLICABLE", "reason": "纯校验/查询无业务写入；不能把重复读取变成授予副作用的授权"}。
修订：{"mode": "CHECK_CURRENT", "reason": "轮换/撤销/过期必须影响新请求；解析与缓存撤销方式OPEN-D-05"}。
审批绑定：{"mode": "NOT_APPLICABLE", "reason": "不创建或消费C的业务授权；仅权限查询/记录/读取，不能因此发起外部动作"}。
归属：D reference policy; secret material external controlled store。能力CONTRACT_ONLY；运行NOT_RUN。

### evaluate_data_release

用途：按版本化策略校验目标、字段和出域条件。需求：69,71。提供方D；调用方：A,B,E,F；确认OPEN。

输入：
- trusted_context：访问身份
- source_ref：可信企业/对象来源
- destination_ref：已获准用途/目的地引用；不接受任意URL
- field_manifest：字段标签、允许/禁止及脱敏要求；无字段值
- policy_revision：现时策略

输出：
- decision：ALLOW/DENY/UNAVAILABLE
- allowed_fields：明确白名单
- redaction_requirements：调用方执行并验证；无法完成则禁止发送
- policy_revision：审计关联版本

错误：UNAUTHENTICATED, PERMISSION_DENIED, RESOURCE_NOT_VISIBLE, VALIDATION_FAILED, DEPENDENCY_UNAVAILABLE, CAPABILITY_UNAVAILABLE。
权限：{"caller": "有相应源对象读取/受控目标用途权限", "object": "同企业来源与目的地范围", "action": "data.release.evaluate；禁止字段不出域；无批准策略默认拒绝"}。
幂等：{"mode": "NOT_APPLICABLE", "reason": "纯校验/查询无业务写入；不能把重复读取变成授予副作用的授权"}。
修订：{"mode": "CHECK_CURRENT", "reason": "发送前再校验当前策略；不以旧ALLOW授予未来发送"}。
审批绑定：{"mode": "NOT_APPLICABLE", "reason": "不创建或消费C的业务授权；仅权限查询/记录/读取，不能因此发起外部动作"}。
归属：D policy; source values owned by producing module。能力CONTRACT_ONLY；运行NOT_RUN。

### record_change

用途：保存可追溯的工程/安全变更证据引用。需求：75,36,71。提供方D；调用方：G,F,C,ALL；确认OPEN。

输入：
- trusted_context：获准记录者
- change_id：同企业或明确平台scope的变更ID
- reason_requirements：变更原因/原需求号/受影响模块和路径
- versions：base/source/contract/config版本与检查证据引用
- approval_ref：真实有效批准记录引用；不是自由填写APPROVED

输出：
- change_ref：追加记录引用
- audit_ref：关联审计；本操作不批准变更或修改任务控制/主线

错误：UNAUTHENTICATED, PERMISSION_DENIED, VALIDATION_FAILED, IDEMPOTENCY_CONFLICT, AUDIT_UNAVAILABLE。
权限：{"caller": "change.record权限；平台scope单独获准，不能伪造tenant", "object": "D变更记录引用", "action": "change.record；不等同研发T04/客户投产批准"}。
幂等：{"mode": "REQUIRED", "key_scope": "tenant_id + operation + canonical_target", "payload": "规范化载荷摘要；同键同载荷回原逻辑记录，不同载荷409；未确认写结果先查原记录", "retention": "覆盖声明的重试/恢复窗口；具体期限由获批配置决定，默认不清未决记录"}。
修订：{"mode": "APPEND_ONLY", "reason": "历史不覆盖；更正追加关联新记录"}。
审批绑定：{"mode": "REFERENCE_ONLY", "reason": "记录研发T04/获批配置变更的准确引用；D不签发批准、不替代用户越界授权或C业务授权"}。
归属：D。能力CONTRACT_ONLY；运行NOT_RUN。

## 数据归属与依赖

| 候选资产 | 所有者 | 企业范围与边界 |
|---|---|---|
| D身份/企业安全绑定、角色、grant及撤销版本 | D | tenant_id；平台scope显式授权不伪造tenant；L拥有企业业务档案/岗位与责任配置；D只持安全绑定/权限，无建表或迁移 |
| D追加审计与变更证据引用 | D | tenant_id + event_id；平台认证失败另有受限security scope；C拥有任务/预览/批准/授权消费/执行意图权威；F运行日志指标不替代D审计 |
| D访问/出域与secret_ref安全元数据 | D | tenant_id + purpose + revision；G拥有配置机制版本；L具体实例值；秘密材料在受控来源，不存明文；A/E/B拥有实际业务数据 |
| C审批、一次性授权消费、执行租约/账本 | C | C可信企业/动作范围；D不建消费账本、不修改C表、不发起执行 |
| 业务对象、文件、会话、缓存、导出及恢复投影 | respective A-L owner | 所有启用资产继承可信tenant；缓存/索引/文件路径含tenant；公开资源解析端口OPEN-D-02；D无他人SQL/文件写权 |
| 实际数据库schema/RLS/迁移/备份执行 | module asset owner + commander-approved migration task; F orchestration | DAT-001/002约束和事务上下文；独立测试库；当前database_scope=NONE，仅设计；没有SQL或迁移 |

没有DDL、数据库策略、迁移或客户表。候选数据权威不因写了一份文档而变为真实服务。
D独立注册/加载的候选设计通过装配注入版本化安全配置与企业绑定/资源解析端口；无有效注入默认拒绝。G/L/C业务往返记录在operations/consumers，不混成初始化依赖。具体装配顺序和事务端口必须由统领、提供/调用方协定；当前dependency_resolution.status=OPEN。
F编排实际备份恢复，D提供身份/权限/审计/秘密引用的资产与企业范围；不恢复已撤销秘密/旧权限作为有效新请求许可。

## 事先固定验收用例

下列均为设计预期，result=NOT_RUN。用例含原门禁的真实TC含义，不把M0静态检查当运行行为PASS。
| 用例 | 前提/操作 | 预期不变量 | 权威/协作 | 后续验证阶段 |
|---|---|---|---|---|
| TC02 | 企业A已认证用户直接请求B对象ID；所属模块解析器返回B归属 | 跨企业拒绝；对外404 RESOURCE_NOT_VISIBLE，无对象存在/内容泄露；受限拒绝审计关联trace | D + resource owner | M1拒绝路径，M2负向，M3双企业组合 |
| TC03 | 同企业岗位仅获只读投影却提交另一部门修改动作 | 403 PERMISSION_DENIED；无业务状态变更；部门投影不扩大动作范围 | D + J/L + object owner | M1权限，M2跨部门，M3组合 |
| TC04 | 相同对象键/缓存键，企业A/B分别请求已启用缓存、文件、任务、会话、审计、导出 | 每项继承tenant边界；不泄露/串用；跨企业引用拒绝；未启用能力明确UNAVAILABLE，不凭空验收 | D + owning modules + F | M1每入口声明，M2边界，M3组合 |
| TC05 | 实际PG运行账号、连接池先A后B；池复用及账号绕过策略检查 | 可信事务上下文不遗留；企业表RLS/适用FORCE；运行账号非superuser/BYPASSRLS，不绕过；本轮DB NONE | D + public DB owner + table owners | M1数据库获准后，M2真实PG；本M0只列预期 |
| TC10 | C预览获批准后改变数量/对象/目标系统/参数摘要/修订/重要前置状态 | 旧批准无效且不能执行；D检测绑定/权限不匹配，C维护审批/执行状态 | C authority + D + object owner | M1固定流程，M2变参，M3组合 |
| TC11 | C权威批准为拒绝、过期、撤销或批准人无权；执行前权限被撤销 | 拒绝新执行；服务身份不替人批准；校验依赖不可用时不执行 | C authority + D | M1允许/拒绝，M2撤销/到期，M3组合 |
| TC12 | 同一C一次性授权两个请求竞争/重放 | 仅一个逻辑操作被C原子领取，不产生第二次执行；D不存授权消费状态，旧allow不能绕过C | C authority + D + E | M1机制，M2并发/重放，M3组合 |
| TC17 | 本地业务/审计写入失败；外部动作后审计回写失败 | 本地关键状态与审计原子回退；无持久执行意图不发新副作用；已发生动作保留UNKNOWN/待对账和恢复证据，不能谎报未执行 | D + C + producer + F | M1事务设计后，M2失败注入，M3恢复组合 |
| TC19 | 日志/错误/审计/诊断包含测试秘密与受限原文的SYNTHETIC标记 | 密码/令牌/秘密值/不必要完整客户原文不输出；secret_ref只留受限引用；F诊断无跨企业泄露 | D + F + all producers | M1脱敏，M2独立负向标记，M3组合 |
| TC23 | 已启用入口接收超限JSON/请求/危险路径或附件 | 大小/时间/次数限制明确拒绝并安全诊断；权限校验不会被错误路径绕过；D不建设文件解析器，所属模块验证实际危险文件 | D on security entry + owning modules | M1入口限额，M2攻击/超限，M3集成 |
| D-M0-CASE-01 | 认证/策略/对象解析/模块配置缺失或D关闭 | UNAVAILABLE/DEPENDENCY_UNAVAILABLE或明确身份拒绝；不回模拟ALLOW、0或[]假成功；G/装配强制入口拒绝 | D及所列依赖模块 | M1/M2 |
| D-M0-CASE-02 | 同幂等键/事件ID相同载荷或不同载荷；旧revision提交 | 同载荷同逻辑记录；不同载荷409；缺revision428、过期412；无审计覆盖 | D及所列依赖模块 | M1/M2真实持久化 |
| D-M0-CASE-03 | secret_ref跨企业、撤销、轮换/缺解析端口；出域策略缺失 | 引用拒绝/明确未接入；不输出明文；禁止字段不发送，不能完成脱敏就拒绝 | D及所列依赖模块 | M1基础引用/策略，P2真实出域另验 |
| D-M0-CASE-04 | 取消/恢复期间C未决动作、权限撤销或审计结果未知 | D保留校验/审计证据；C控制停止/恢复；不自动清授权/重发动作；不声明撤回已完成副作用 | D及所列依赖模块 | M1/M2与C联合 |
| D-M0-CASE-05 | 审计查询零条与后端不可用；未知行业词汇或来源 | 零条仅成功空数据；后端失败明确不可用；行业未知交I/业务人工，D不产生行业结论 | D及所列依赖模块 | M1/M2 |
| D-M0-CASE-06 | 测试身份/模拟写执行器试图进入生产组合 | 装配拒绝生产组合；D提供身份发行器标记；不把SYNTHETIC或PUBLIC_REFERENCE改成REAL | D及所列依赖模块 | M1/M2与G/L；对应原TC22联合，非新增官方TC |

D-M0-CASE-*为任务补充ID，不是新增官方TC。TC05数据库/TC04文件缓存/TC23文件解析等按能力启用阶段验证；当前database_scope=NONE。
专业含义未知转I/业务人工，不由D猜测；后续测试数据标SYNTHETIC，实际公共参考PUBLIC_REFERENCE，未知来源不升级为REAL。

## OPEN、风险与恢复条件

- OPEN-D-01（D,G,L）：身份协议/维护库、测试发行器、租户安全绑定与L档案的初始化/撤销同步，初始管理身份由谁安全注入？ 候选：验证结果必有可信tenant；只受控测试发行器，生产拒绝；无初始身份不启用管理；不自创密码/令牌协议；协定阶段：D-M0 review / D-M1 T01；阻断边界：身份服务启用前必须协定，M0候选可交。状态OPEN。
- OPEN-D-02（ALL,D）：资源所属模块如何经可信公开端口返回企业/部门/对象版本/可见字段；统一动作与字段词汇是什么？ 候选：服务端装配注入解析端口；缺失即不可用/默认拒绝，不能相信请求owner字段或直接查他模块表；协定阶段：affected module M0 reviews before joint runtime；阻断边界：各入口启用前。状态OPEN。
- OPEN-D-03（D,C,G,L,E）：本地状态变更与D审计的事务参与，以及外部执行意图与结果的持久关联如何经公开端口保证？ 候选：同一PG事务的公开事务参与端口或已验证可靠意图协议；不得先改业务后异步尽力审计；副作用已发生而审计失败进入待恢复；协定阶段：D/C M0 review and M1 integration design；阻断边界：任何关键写动作启用前。状态OPEN。
- OPEN-D-04（C,D,G,L）：高权限管理/配置变更的审批要求、批准载荷与D检查/当前权限撤销顺序？ 候选：C持有审批及消费权威；D只校验当前权限/目标/摘要/版本；无协定不开放高权限写入；协定阶段：D/C/G/L M0 review；阻断边界：管理/执行启用前。状态OPEN。
- OPEN-D-05（D,E,B,F,G）：secret_ref可接受格式、元数据/轮换撤销与受控解析端口、调用方脱敏及缓存失效协议？ 候选：M0只校验引用，无明文回包；P1受控测试来源，真实凭证管理P2另派；协定阶段：D and consumers M0/M1; real provider P2-M0；阻断边界：秘密解析/实际凭证启用前。状态OPEN。
- OPEN-D-06（D,G,L,bootstrap）：D加载与版本化安全配置/企业实例快照的注入顺序；如何避免G/L调用D形成初始化环？ 候选：D模块可加载但默认拒绝；通过装配注入校验后的只读快照/端口，运行操作调用关系不列初始化边；依赖图未冻结；协定阶段：commander combined M0 review；阻断边界：装配就绪声明和联合M1之前。状态OPEN。
- OPEN-D-07（D,F,A,L）：审计/身份/配置引用的备份、保留、冻结与恢复时权限撤销/秘密版本一致性？ 候选：D定义资产/企业范围，F编排实际恢复；不自定客户保留期，默认不清未决审计；实际schema/迁移由公共获准任务实现；协定阶段：D/F M0 review; M1/M2 restore tests；阻断边界：生命周期清理/恢复能力声明前。状态OPEN。

关键风险是信任请求自报企业/对象、缓存过期权限、把C授权消费迁入D、先改业务后尽力审计、初始化依赖环、secret_ref泄露或恢复复活撤销权限。缺少协定时保持明确不可用；不修改公共装配/他模块来绕过。
未知/取消/恢复状态归C；D保存校验/审计关联。恢复不删除失败证据、不重发未决动作。变更治理record_change仅记录真实批准引用，不能替代研发T04、用户越界授权或客户投产批准。
M0回退为撤回这三份候选文档，不涉及运行表/外部状态；由统领在独立候选中决定。开发者不reset主线或改已有历史。
本任务交付后停止写入，等待未参与者独立复核、调用方核对、候选Linux检查、main复验及统领T04；G-M0和D-M1均未开放。
