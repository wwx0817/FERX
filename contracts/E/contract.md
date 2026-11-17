# E 系统兼容候选契约

| 项 | 值 |
|---|---|
| module_id | E |
| 代码模块名 | integration |
| contract_version | 0.1.0-proposed |
| status | DRAFT |
| phase | P1 |
| task_id | P1-E-M2-01（当前）；机器契约顶层为检查器兼容仍登记 P1-E-M1-01，见 contract.json 的 base_envelope 与 m2_extension |
| author_id / owner_epoch | grok-bot / 6（当前） |
| 对照基线 | 84164dcaa4a8c89e6137fa7ef7b14c038b009e8c（当前 M2 base） |
| 历史出处 | M0：P1-E-M0-01，grok-build/1，基线 5e5075c7c1de8702cbc48b12f88ebbb55d3a1a71；M1：P1-E-M1-01，antigravity-efl/4，基线 9fff210d3d6403f05c34dfa02aad2ac7fc0acf12 |

本文是候选设计。统领 T04 明确批准之前，它不冻结，也不表示任一业务能力已经实现或已经模拟运行。能力状态只使用 CONTRACT_ONLY 和 UNAVAILABLE。原第 57 项保持删除，不进入需求列表。

## 范围

系统兼容模块的 P1 候选契约：连接器协议、能力声明、模拟连接器规则、连接状态、字段映射边界，以及失败和未知结果。

R1 只修正审批权威、发送前领取时序、连接器局部证据，以及未发出、未知和空状态的文字。版本仍是 0.1.0-proposed，状态仍是 DRAFT。

本契约覆盖：

- read、write、dry_run、reconcile
- 超时、失败、传输成功但业务不一致
- C 的逻辑 operation_id 和幂等键；E 只关联外部幂等引用
- 未知结果不盲重试
- 凭证和权限决定只引用 D；一次性批准和领取证明只引用 C。D 的 allow 不是 C 的批准或消费证明
- SDK 和 API 只作为候选接口

失败规则：

- 不能证明请求未发出的超时或断连是 UNKNOWN，禁止盲重试，转入对账。
- 能够证明请求未离开 FERX 时是 FAILED_NOT_SENT，不是业务成功。只有这时才可按原逻辑操作和去重记录恢复；原授权已消费、失效或撤销时，必须重新预览并取得新的有效授权，仍关联原逻辑操作。
- 回读目标对象后关键字段或状态不一致，或仅有 HTTP、传输成功时，都是 BUSINESS_RESULT_MISMATCH，不得判成业务成功。
- 同一幂等键和同一规范载荷只产生一个 C 的逻辑操作；不同载荷是冲突。E 不另建逻辑去重账。
- 未知结果钉住原 operation_id。对账不得再次发出外部写入。

## 非目标

- 登录或连接真实 ERP、MES、WMS、工厂或客户系统
- 选定真实厂商、协议或测试系统
- 把协议字段示例写成行业标准或已确认语义
- 交付 OpenAPI、最小 SDK、示例工程或多语言套件
- 运行真实熔断器或探测客户网络
- 建立数据库、迁移或产品业务写入
- 代替 A 持有业务数据、代替 D 持有秘密或审计权威、代替 C 持有任务、批准、领取或逻辑执行状态
- 代替 G 持有配置机制、代替 L 持有企业档案、代替 F 持有汇总诊断、代替 I 确认行业含义
- 恢复已删除的原第 57 项异常等级
- 承担 PLC、运动控制、安全联锁、设备急停或硬实时控制

## 原需求映射

跟踪表里 42、43、44、45、46、74 的 P1 实现编号是 P1-E-M1-01。那些实现不是本单。61 的 P1 行就是本任务的公开契约。下表只设计，不把 P2、P3 或延期项提前做成能力。

| 原功能号 | 名称 | 台账阶段 | 本契约 |
|---|---|---|---|
| 42 | Connector Framework | P1 协议与模拟；P2 选定真实连接器 | 只写协议、能力声明和模拟连接器的候选契约。不交付可运行连接器。 |
| 43 | ERP Connector | P2 选定测试系统；实际客户厂商按需求逐渐接入 | 只声明真实 ERP 连接不可用。不选厂商，不登录，不连测试系统。 |
| 44 | MES/WMS等通用连接 | P2 选定一种真实协议路径；其余按需求增加 | 只声明真实 MES/WMS 连接不可用。不选协议路径。 |
| 45 | Connector字段映射 | P1 示例交接；P2 配置映射；行业标准延期 | 只定义协议字段示例的交接边界。示例没有行业含义。 |
| 46 | Connector健康检查 | P1 模拟状态；P2 实际连接状态；P3 查看 | 只定义声明状态。不探测客户系统，不打开会话。 |
| 61 | Open API / SDK | P1 公开契约；P2 公开 API 文档、最小扩展 SDK 与一个示例；不另建多语言套件 | 本任务对应该跟踪行的 P1 公开契约。只交付候选契约，不交付 API 文档或 SDK。 |
| 74 | 第三方故障隔离 / Circuit Breaker | P1 模拟依赖故障；P2 已接外部依赖；P3 渠道状态 | 只定义一个连接器被隔离时停止该路径新请求的契约。不运行熔断器。 |

## 能力

模拟连接器、声明状态和模拟依赖隔离在本里程碑都还是 CONTRACT_ONLY。名称里的 simulated 指预定规则，不是已运行的模拟器。

| 能力 | 原功能号 | 状态 | 含义 |
|---|---|---|---|
| connector_protocol | 42 | CONTRACT_ONLY | 连接器协议和能力声明只写在本候选契约里。 |
| simulated_connector | 42 | CONTRACT_ONLY | 模拟连接器只规定了预期规则。本 M0 没有模拟器运行时。 |
| connection_status | 46 | CONTRACT_ONLY | 只规定声明状态的取值。没有活的连接探测。 |
| protocol_field_example_mapping | 45 | CONTRACT_ONLY | 只规定示例交接。不确认行业含义。 |
| simulated_dependency_isolation | 74 | CONTRACT_ONLY | 只规定单个连接器隔离时停止该路径新请求。没有熔断器进程。 |
| public_contract_candidate | 61 | CONTRACT_ONLY | 本文件是公开契约候选。不是 API 文档，也不是 SDK。 |
| real_erp_connector | 43 | UNAVAILABLE | 不登录、不连接 ERP，也不声明任一厂商已兼容。 |
| real_mes_wms_connector | 44 | UNAVAILABLE | 不连接 MES 或 WMS，也不选定真实协议。 |
| industry_semantic_mapping | 45 | UNAVAILABLE | 行业标准延期。E 不能代 I 确认专业含义。 |
| extension_sdk | 61 | UNAVAILABLE | 最小扩展 SDK、示例和多语言套件都不在本单。 |
| real_external_circuit_breaker | 74 | UNAVAILABLE | 没有已接入的外部依赖，也没有真实熔断运行时。 |
| customer_system_session | 43 | UNAVAILABLE | 不创建客户系统或工厂会话。 |

## 操作

调用者不能在请求里指定权威企业。tenant_id 以受信任上下文为准。样例企业只用 tenant_synthetic_a 和 tenant_synthetic_b，分类为 SYNTHETIC。

### describe_connector

输入：

```json
{
  "trusted_context": "企业、调用者和动作许可来自受信任上下文。调用者不能在请求里给自己提权。",
  "tenant_claim": "可选声明。与受信任企业不一致时拒绝，不返回连接器声明正文。",
  "connector_id": "可选。省略时返回该企业可见的候选声明；给出时只返回该标识。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时。能力仍是契约候选时，调用结果是 CAPABILITY_UNAVAILABLE，不是一份成功的连接器清单。",
  "later_shape": "获准实现后返回候选声明：connector_id、protocol_candidate、能力状态、启用引用。不返回凭证材料。",
  "declaration_rule": "声明可以描述模拟连接器的预定行为，不能表示模拟器已经跑通，也不能表示已经连上外部系统。"
}
```


错误：

```json
[
  {
    "code": "CAPABILITY_UNAVAILABLE",
    "when": "尚未有获准实现时的当前结果。"
  },
  {
    "code": "MODULE_DISABLED",
    "when": "模块 E 关闭。不得改报为模拟成功。"
  },
  {
    "code": "CONFIG_MISSING",
    "when": "启用所需要的配置引用缺失。"
  },
  {
    "code": "TENANT_FORBIDDEN",
    "when": "企业声明不一致或越出受信任企业。"
  }
]
```


权限：

```json
{
  "enterprise": "只读受信任企业自己的声明。",
  "object": "连接器声明不是业务单据。无权时不返回声明正文。",
  "action": "describe",
  "decision": "是否可见由 D 决定。决定引用的格式尚未与 D 确认。"
}
```


幂等：不适用写入幂等账。本操作不产生外部副作用，重复调用也不占用 write 的幂等键。


revision：不适用写入前提。返回的 contract_version 只回显本候选版本，不推进对象 revision。


审批绑定：不适用。不消费一次性写入授权，也不能靠本操作获得写入权。

### read_external

输入：

```json
{
  "trusted_context": "企业以受信任上下文为准。",
  "tenant_claim": "可选声明，不一致则拒绝。",
  "connector_id": "要读取的连接器声明标识。",
  "object_ref": "外部对象引用。它不是授权依据。",
  "credential_ref": "只接受 D 发出的不透明凭证引用。请求体不得携带口令、令牌或连接串。",
  "timeout_budget_ms": "单次尝试的时间预算。它不是客户服务协议，具体默认值未冻结。",
  "query": "读取条件。空条件不能被解释成导出全部客户数据。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时。当前调用结果是 CAPABILITY_UNAVAILABLE，不返回伪造记录。",
  "later_shape": "获准实现后，只有已经允许并且连接器可用的读取，才返回 records 与 data_origin。合法无记录时 records 为空，empty_reason 只能是 NO_RECORDS。",
  "empty_rule": "NO_RECORDS 是明确空状态，不是数字零，也不是真实业务结论。未接入、关闭、缺配置、错误和超时都不是 NO_RECORDS，也不是已连接。",
  "sample_rule": "样例只能标 SYNTHETIC 或 PUBLIC_REFERENCE。本契约不嵌入公开资料正文，也不把样例写成工厂事实。",
  "unavailable_rule": "未接入使用 CONNECTOR_NOT_CONNECTED 或状态 NOT_CONNECTED。模块关闭是 MODULE_DISABLED。缺配置是 CONFIG_MISSING。超时和未知结果保持 TIMEOUT 或 RESULT_UNKNOWN。这些结果都不能解释成正常成功读取。"
}
```


错误：

```json
[
  {
    "code": "CAPABILITY_UNAVAILABLE",
    "when": "没有获准实现，或声明的能力不可用。"
  },
  {
    "code": "CONNECTOR_NOT_CONNECTED",
    "when": "没有外部会话。这是明确不可用，不得用 NO_RECORDS 表示读成功，也不得报成已连接。"
  },
  {
    "code": "MODULE_DISABLED",
    "when": "模块关闭。不得解释成 NO_RECORDS 或已连接。"
  },
  {
    "code": "CONFIG_MISSING",
    "when": "配置引用缺失。不得解释成 NO_RECORDS 或已连接。"
  },
  {
    "code": "TENANT_FORBIDDEN",
    "when": "跨企业或企业声明不一致。响应不含对象正文。"
  },
  {
    "code": "OBJECT_FORBIDDEN",
    "when": "同企业内没有该对象的读许可。"
  },
  {
    "code": "CREDENTIAL_REF_INVALID",
    "when": "凭证引用缺失、不属于该企业，或不是 D 的引用。"
  },
  {
    "code": "DEPENDENCY_ISOLATED",
    "when": "该连接器已被隔离。不得改道读取别的企业或其他连接器的数据来补齐。"
  },
  {
    "code": "RESULT_UNKNOWN",
    "when": "超时或断连且不能证明没有发出请求。不得把未知当成空数据。"
  },
  {
    "code": "TIMEOUT",
    "when": "超过本次尝试预算。超时不是正常成功读取，也不是已连接。不能证明未发出时，不得用空结果掩盖。"
  }
]
```


权限：

```json
{
  "enterprise": "企业 A 的上下文引用企业 B 的对象时拒绝，且不泄露 B 的字段。",
  "object": "对象级读许可由 D 决定。E 不扩大只读投影。",
  "action": "read",
  "decision": "读许可的权威在 D。引用字段形式 OPEN。缺失时拒绝，不用模拟数据填上，也不把拒绝说成 NO_RECORDS。"
}
```


幂等：不适用写入幂等账。重复读不构成外部写入，也不消耗 write 的幂等键。


revision：只回显已知 revision，不用它推进版本。对象没有 revision 时不编造一个成功版本。


审批绑定：读操作不领取、不消费 C 的一次性写入授权。有没有读许可由 D 的权限决定判断；决定引用的字段形式 OPEN。没有许可时不能读。

### write_external

输入：

```json
{
  "trusted_context": "企业、调用者和许可来自受信任上下文。",
  "tenant_claim": "可选声明，不一致则拒绝且不发出外部请求。",
  "connector_id": "目标连接器。",
  "object_ref": "目标对象引用。",
  "credential_ref": "D 的不透明凭证引用。权威在 D。请求体不得携带秘密值。",
  "permission_decision_ref": "D 对企业、对象和动作的权限决定引用。它只表示是否允许，不是 C 的批准，也不是授权已被领取或消费的证明。字段形式 OPEN。",
  "idempotency_key": "逻辑写入的幂等键。去重账的权威在 C。E 只在本企业范围内把外部幂等引用关联到 C 的逻辑 operation_id，不另造授权账。",
  "payload_canonical_hash": "规范载荷的哈希。同一幂等键必须对应同一哈希。",
  "expected_revision": "对象声明了 revision 时必填。没有 revision 来源时不得填一个自造值冒充核对通过。",
  "approval_ref": "C 的一次性执行授权引用。权威在 C，不在 D。字段形式 OPEN。",
  "claim_proof_ref": "C 在外部请求发出前原子领取该一次性授权，并把领取与出站执行意图持久关联到同一逻辑 operation_id 的证明。没有这份证明，E 不调用连接器。证明字段形式 OPEN。",
  "timeout_budget_ms": "单次外部尝试的预算，不是客户服务协议。",
  "payload": "拟写入的业务载荷。本 M0 不定义行业字段。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时。当前不得返回 ACCEPTED、SUCCEEDED 或任何表示已经写入的状态。",
  "later_shape": "获准实现后返回 C 的逻辑 operation_id 和 state。attempt_id 若出现，只标识 E 的一次协议尝试，不是逻辑操作，也不能表示任务成功。state 取 ACCEPTED、SUCCEEDED、FAILED_NOT_SENT、FAILED 或 UNKNOWN。",
  "business_success": "只有回读目标对象并核对关键字段和状态都与请求一致，且 state 为 SUCCEEDED 时，business_success 才为真。HTTP 成功本身不够。尚未回读或回读不一致时不得判成功。E 的回执不能把 C 的逻辑任务判成成功。",
  "not_sent": "FAILED_NOT_SENT 只表示能够证明请求没有离开 FERX。这不是业务成功。只有这种已证明未发出的情况，才可以按原逻辑操作和原去重记录恢复。恢复前要重新核验企业、身份、目标、对象、动作、载荷摘要、revision、重要前置状态、有效期和 D 的权限决定。原授权已经消费、失效或撤销时，不能复用旧授权；必须重新预览并取得新的有效授权，同时继续关联原逻辑操作和原去重记录，不能产生第二次逻辑写入。",
  "claim_rule": "E 只有在拿到有效领取证明和已持久关联的意图证明后，才可以调用获准的连接器。核验这份证明不是领取，也不是消费授权。无法领取、缺少持久记录、批准失效或审计所需条件不满足时，不发出新请求，并保留失败事实。本地数据库事务不能与外部发送假装成同一个原子动作。网络调用不跨越长期数据库事务。"
}
```


错误：

```json
[
  {
    "code": "CAPABILITY_UNAVAILABLE",
    "when": "没有获准的写入实现，或真实连接器不可用。"
  },
  {
    "code": "CONNECTOR_NOT_CONNECTED",
    "when": "没有可使用的会话。不建立真实登录。"
  },
  {
    "code": "MODULE_DISABLED",
    "when": "模块关闭，不静默改走模拟写入。"
  },
  {
    "code": "CONFIG_MISSING",
    "when": "配置缺失。"
  },
  {
    "code": "TENANT_FORBIDDEN",
    "when": "跨企业。不发出外部请求，不泄露对象。"
  },
  {
    "code": "OBJECT_FORBIDDEN",
    "when": "没有该对象的写许可。"
  },
  {
    "code": "CREDENTIAL_REF_INVALID",
    "when": "凭证引用无效。E 不回退到自备秘密。"
  },
  {
    "code": "IDEMPOTENCY_CONFLICT",
    "when": "同一幂等键对应了不同的 payload_canonical_hash。"
  },
  {
    "code": "REVISION_CONFLICT",
    "when": "expected_revision 与当前对象不一致。不发出外部请求。"
  },
  {
    "code": "APPROVAL_REQUIRED",
    "when": "没有 C 的有效一次性授权，或没有发送前的有效领取证明。D 的 allow 不能代替这两样。此时外部请求未发出。"
  },
  {
    "code": "APPROVAL_STALE",
    "when": "对象、数量、目标、载荷哈希、revision 或权限前提在批准后发生了变化。旧批准不可执行，不发送。"
  },
  {
    "code": "RESULT_UNKNOWN",
    "when": "可能已经发出但结果丢失。禁止再发一次。"
  },
  {
    "code": "BUSINESS_RESULT_MISMATCH",
    "when": "回读目标对象后关键字段或状态与请求不一致，或传输层成功但业务结果不一致。不得判成 SUCCEEDED。"
  },
  {
    "code": "DEPENDENCY_ISOLATED",
    "when": "该连接器被隔离。只停这条路径的新请求。"
  },
  {
    "code": "TIMEOUT",
    "when": "超过本次预算。未证明未发出时按 RESULT_UNKNOWN 处理。"
  },
  {
    "code": "MAPPING_UNCONFIRMED",
    "when": "载荷依赖尚未确认的行业映射。不得当成映射已通过。"
  }
]
```


权限：

```json
{
  "enterprise": "只写受信任企业。跨企业对象直接拒绝。",
  "object": "对象和动作的权限决定权威在 D。批准、领取和消费的权威在 C。",
  "action": "write",
  "decision": "E 不签发批准，也不把 D 的许可决定当成 C 的批准或消费证明。写入要同时具有 D 的 permission_decision_ref、C 的 approval_ref，以及 C 的有效领取证明。缺任何一项都拒绝，并且不发出外部请求。"
}
```


幂等：去重的权威在 C。E 不另建第二条逻辑去重账；外部幂等引用只是关联到该 operation_id 的连接器局部证据。同一企业范围内，同一幂等键加同一 payload_canonical_hash 只对应一个逻辑 operation_id。同一键不同哈希是 IDEMPOTENCY_CONFLICT，不覆盖前一次。重复请求和竞争的 worker 只能关联这一个逻辑操作；E 不重复发送。旧 worker 持有的失效租约或旧版本令牌不能继续提交，也不能触发第二次副作用。结果 UNKNOWN 或证据不足时，不使用原键或新键盲重发；先按原 operation_id 对账，无法确认则转人工。对账不再次领取或消费授权，也不补发写入。只有证明请求未离开 FERX 时，才按原逻辑操作和原去重记录恢复，并在恢复前重新核验对象和权限。授权已消费、失效或撤销时，FAILED_NOT_SENT 也不能重用旧授权。


revision：对象带 revision 时，expected_revision 不一致就拒绝，且不调用外部系统。对象没有 revision 时，本操作不能发明一个版本号来表示核对已通过；此时是否允许写入仍待对象提供方确认，默认拒绝。


审批绑定：发出外部尝试之前，先重新核验当前企业、身份、目标、对象、动作、载荷摘要、revision、重要前置状态、有效期和 D 的权限决定。C 必须已经在请求发出前原子领取一次性授权，并把这次领取与出站执行意图持久关联到同一个逻辑 operation_id。E 只在核验这份已成立的领取证明之后才调用连接器，自己不领取、不消费、不签发批准。无法领取、缺少持久记录、批准失效，或审计所需条件不满足时，拒绝发出新请求。审计条件的字段形式 OPEN，权威仍在 D。UNKNOWN 期间授权继续钉在原 operation_id 上，E 不拿它做第二次发送。对账不领取、不消费授权，也不补发写入。干跑不在这条绑定里领取授权。

### dry_run_external

输入：

```json
{
  "trusted_context": "企业以受信任上下文为准。",
  "tenant_claim": "不一致则拒绝。",
  "connector_id": "拟检查的连接器。",
  "object_ref": "拟写入对象。",
  "credential_ref": "只作引用检查，不解析出秘密，也不用它登录。",
  "idempotency_key": "若调用者传入，只用于检查冲突，不得写入幂等账。",
  "payload_canonical_hash": "拟写入载荷的哈希。",
  "expected_revision": "有 revision 来源时用于预览冲突。",
  "approval_ref": "可空。干跑不领取、不消费 C 的一次性授权。",
  "payload": "拟写入载荷。不得因此发出外部请求。",
  "permission_decision_ref": "若提供，只按 D 的权限决定做预览。D 的 allow 不会在干跑里变成已批准或已领取。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时。当前结果是 CAPABILITY_UNAVAILABLE。",
  "later_shape": "获准实现后返回检查项清单。business_state_changed 固定为 false。authorization_claimed 固定为 false。authorization_consumed 固定为 false。external_request_sent 固定为 false。",
  "refusal": "预览不能返回 SUCCEEDED，也不能打开 ERP、MES、WMS 或客户会话。"
}
```


错误：

```json
[
  {
    "code": "CAPABILITY_UNAVAILABLE",
    "when": "没有获准实现。"
  },
  {
    "code": "MODULE_DISABLED",
    "when": "模块关闭。"
  },
  {
    "code": "CONFIG_MISSING",
    "when": "配置缺失。"
  },
  {
    "code": "TENANT_FORBIDDEN",
    "when": "跨企业。"
  },
  {
    "code": "OBJECT_FORBIDDEN",
    "when": "没有对象权限。"
  },
  {
    "code": "CREDENTIAL_REF_INVALID",
    "when": "引用明显无效。仍不读取秘密本身。"
  },
  {
    "code": "IDEMPOTENCY_CONFLICT",
    "when": "发现同键不同哈希。只报告冲突，不写账。"
  },
  {
    "code": "REVISION_CONFLICT",
    "when": "预览发现版本不一致。不写外部系统。"
  },
  {
    "code": "MAPPING_UNCONFIRMED",
    "when": "映射未确认。预览必须指出这一点，不能把它显示成已通过。"
  },
  {
    "code": "DEPENDENCY_ISOLATED",
    "when": "连接器已隔离。"
  }
]
```


权限：

```json
{
  "enterprise": "与写入相同的企业边界。",
  "object": "没有对象权限时，预览也不返回对象正文。",
  "action": "dry_run",
  "decision": "干跑不领取、不消费 C 的一次性授权。是否还要 C 的单独预览批准仍是 OPEN；若需要，权威在 C，不在 D。D 的权限决定缺失时，预览也拒绝，并且不返回对象正文。"
}
```


幂等：不适用写入幂等账。干跑不领取 C 的一次性授权。即使传入幂等键，也不得占用或消费 write_external 的键。


revision：只做预览比较。不一致时报告 REVISION_CONFLICT，不修改外部对象，也不推进本地业务 revision。


审批绑定：不领取、不消费 C 的一次性授权，不占用写入幂等账，不产生外部写入。干跑本身不是批准，也不能把 D 的 allow 显示成已批准或已消费。是否需要一次单独的预览批准仍只向 C 开放，不把这个归属写成待确认。

### reconcile_external

输入：

```json
{
  "trusted_context": "企业以受信任上下文为准。",
  "tenant_claim": "不一致则拒绝。",
  "operation_id": "C 的逻辑 operation_id。对账不能改成一次新的写入，也不能换成 E 自己的授权编号。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时，也没有可对账的操作记录。当前结果是 CAPABILITY_UNAVAILABLE。",
  "later_shape": "获准实现后按 C 的逻辑 operation_id 返回已记录状态、business_success，以及 external_resent=false。对账结果不能把 C 的逻辑任务改判为成功。",
  "unknown_rule": "证据不足时保持 UNKNOWN。未知不是失败后的自动重试许可，也不是成功。无法确认时转人工。对账不领取、不消费授权，不补发写入。"
}
```


错误：

```json
[
  {
    "code": "CAPABILITY_UNAVAILABLE",
    "when": "没有获准实现对账。"
  },
  {
    "code": "TENANT_FORBIDDEN",
    "when": "operation_id 不属于受信任企业。响应不透露该标识在其他企业是否存在。"
  },
  {
    "code": "MODULE_DISABLED",
    "when": "模块关闭时不继续发出外部核对请求。已发生动作的证据保留规则待实现阶段验证。"
  },
  {
    "code": "RESULT_UNKNOWN",
    "when": "仍不能判断外部系统是否执行。"
  },
  {
    "code": "BUSINESS_RESULT_MISMATCH",
    "when": "对上了传输结果，但关键业务字段不一致。"
  },
  {
    "code": "OBJECT_FORBIDDEN",
    "when": "调用者不能读取该操作。不返回载荷。"
  }
]
```


权限：

```json
{
  "enterprise": "只能核对受信任企业自己的 operation_id。",
  "object": "沿用原操作的对象范围，不在对账时扩大。",
  "action": "reconcile",
  "decision": "对账不领取、不消费 C 的授权，也不补发外部写入。谁可以发起对账的调用字段仍 OPEN。C 仍是逻辑操作权威，D 仍是权限和审计权威。确认前不向其他企业泄露 operation_id 是否存在。"
}
```


幂等：对账以 C 的 operation_id 为键。重复对账不得再次发出原来的外部写入，也不得制造第二个逻辑写入。它不领取、不消费授权，也不是一条新的幂等写入。


revision：对账本身不推进业务 revision。若外部状态证明原写入未发生，也只记录这个结论，不自动补写。


审批绑定：不领取、不第二次消费授权，也不把原授权再用于发送。UNKNOWN 时只按原 operation_id 对账。可能已经发出的请求保持待对账，不盲重发。

### get_connection_status

输入：

```json
{
  "trusted_context": "企业以受信任上下文为准。",
  "tenant_claim": "不一致则拒绝。",
  "connector_id": "要查看的连接器。省略时返回该企业可见连接器的声明状态，不探测网络。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时。当前结果是 CAPABILITY_UNAVAILABLE。",
  "later_shape": "获准实现后，状态只取 NOT_CONNECTED、MODULE_DISABLED、CONFIG_MISSING、ISOLATED、DECLARATION_ONLY、UNAVAILABLE。",
  "not_health": "DECLARATION_ONLY 表示只有候选声明。它不是已连接，不是健康，也不是模拟器已运行。",
  "no_session": "读取状态不得登录外部系统，不得创建客户会话。"
}
```


错误：

```json
[
  {
    "code": "CAPABILITY_UNAVAILABLE",
    "when": "没有获准的状态实现。"
  },
  {
    "code": "TENANT_FORBIDDEN",
    "when": "跨企业。"
  },
  {
    "code": "MODULE_DISABLED",
    "when": "模块关闭。这个结果本身就是明确拒绝，不是健康。"
  },
  {
    "code": "CONFIG_MISSING",
    "when": "没有配置引用。"
  }
]
```


权限：

```json
{
  "enterprise": "只返回受信任企业的状态。",
  "object": "状态不是业务对象导出。",
  "action": "status",
  "decision": "F 可以消费哪些字段尚未确认。默认不带凭证引用和客户原文。"
}
```


幂等：不适用。读取状态没有外部副作用，不写幂等账，也不改变隔离状态。


revision：不适用。状态视图不推进连接器或业务对象的 revision。


审批绑定：不适用。不消费写入授权。

### propose_protocol_mapping

输入：

```json
{
  "trusted_context": "企业以受信任上下文为准。",
  "tenant_claim": "不一致则拒绝。",
  "connector_id": "示例所属的候选连接器。",
  "field_examples": "协议字段示例列表。每项含 protocol_field、example_value、sample_classification。分类只能是 SYNTHETIC 或 PUBLIC_REFERENCE。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时。当前结果是 CAPABILITY_UNAVAILABLE。",
  "later_shape": "获准实现后，disposition 取 EXAMPLE_ONLY、UNCONFIRMED 或 REJECTED。industry_meaning 固定为 UNCONFIRMED。confirmed_by_I 固定为 false。",
  "no_standard": "P1 示例交接不产生行业标准，也不产生已确认语义映射。"
}
```


错误：

```json
[
  {
    "code": "CAPABILITY_UNAVAILABLE",
    "when": "没有获准实现。"
  },
  {
    "code": "MODULE_DISABLED",
    "when": "模块关闭。"
  },
  {
    "code": "TENANT_FORBIDDEN",
    "when": "跨企业。"
  },
  {
    "code": "MAPPING_UNCONFIRMED",
    "when": "这是未确认示例的正常处置，不是已确认映射。"
  },
  {
    "code": "REJECTED",
    "when": "缺少来源分类、把样例标成工厂事实，或要求本操作给出行业定论。"
  }
]
```


权限：

```json
{
  "enterprise": "示例若带企业范围，不能跨企业复用成另一家的已确认字典。",
  "object": "协议字段不是业务对象写入。",
  "action": "map_propose",
  "decision": "I 尚未冻结专业映射。E 不能代 I 确认含义。"
}
```


幂等：同一示例重复提交仍得到未确认处置，不生成第二份官方映射，也不分配权威版本。


revision：不适用正式 revision。未确认映射不占用权威版本号；避免把提案显示成已发布标准。


审批绑定：不消费写入授权。映射提案不是行业语义的批准。

### describe_public_api_candidate

输入：

```json
{
  "trusted_context": "即使只是读取候选契约，也使用受信任上下文，避免把关闭模块说成公开可用。",
  "subject": "固定为 module E 的本候选版本。"
}
```


输出：

```json
{
  "m0_result": "本文件就是候选契约。运行时操作仍是 CAPABILITY_UNAVAILABLE，不能把读到本文当成 SDK 或在线 API 已交付。",
  "later_shape": "获准的描述操作只回显 contract_version 0.1.0-proposed、操作名和未实现状态。",
  "sdk_delivered": false,
  "openapi_delivered": false
}
```


错误：

```json
[
  {
    "code": "CAPABILITY_UNAVAILABLE",
    "when": "把本操作当成可调用的公开 API 时，当前没有该运行时。"
  },
  {
    "code": "MODULE_DISABLED",
    "when": "模块关闭时不能显示为公开可用。"
  }
]
```


权限：

```json
{
  "enterprise": "候选文本不是客户数据。执行其中任一操作仍受该操作自己的企业许可约束。",
  "object": "描述契约不读取业务对象。",
  "action": "describe_api",
  "decision": "读到候选文本不授予 read、write、dry_run 或 reconcile。"
}
```


幂等：不适用。不产生副作用，不占用写入幂等键。


revision：只回显 0.1.0-proposed。本操作不能把契约改成已批准版本，也不能自行升版。


审批绑定：不适用。描述候选契约不是业务批准，也不消费一次性授权。


## 空、拒绝、冲突、未知和取消

- 无数据或未接入：明确空状态或 NOT_CONNECTED，不生成业务结论。
- 跨企业：TENANT_FORBIDDEN，不泄露另一企业的正文或存在性。
- 同企业无权：OBJECT_FORBIDDEN。
- 模块关闭或配置缺失：明确拒绝，不静默模拟成功。
- 同一幂等键载荷不同：IDEMPOTENCY_CONFLICT。
- 版本不一致：REVISION_CONFLICT，不发出外部请求。
- 结果未知：保持 UNKNOWN，不盲重试。
- 暂停或取消：不再发起新的外部步骤；可能已发出的动作保留 operation_id 并对账。

## 数据归属

database_scope 为 NONE。migration 为 NONE。不建表，不写产品库。

E 拟归属：

- 连接器候选声明：协议候选、能力声明、声明状态
- 按企业分开的连接状态和隔离状态
- 连接器局部证据：协议尝试 attempt_id、出站载荷摘要、外部幂等引用、发送事实、回执和对账证据。它们关联 C 的逻辑 operation_id，不另造授权账
- 协议字段示例及其未确认处置

这些是记录类别，不是已创建的结构。

E 不归属：

- 凭证材料、口令、令牌、连接串、权限决定和审计权威，归 D
- 进入 FERX 后的业务数据，归 A
- 逻辑操作、预览、批准、一次性授权的领取和消费、租约、任务执行状态和恢复，归 C。E 不把 C 的任务判成成功
- 行业含义和专业词典定稿，归 I
- 配置机制和配置版本，归 G
- 企业实例档案，归 L
- 汇总健康、日志和诊断包，归 F

## 依赖和调用方

装配依赖只列候选边 D 和 G。D 提供权限决定、凭证引用和审计权威；G 提供配置机制。批准和领取的权威在 C，C 是调用关系，不新加装配边。这些边都还没有提供方签署。业务流程上的往返调用写在操作和调用方里，不全部塞进装配图。

L 是实例配置的调用关系，不列入装配依赖，以免和 L 对 E 能力声明的依赖形成循环。I 的专业映射未冻结，保持 OPEN，不列成装配依赖。A、C、F 是调用方，不是 E 的加载前提。

脚手架 `src/ferx/modules/integration/manifest.json` 的 dependencies 仍是空数组，capability_state 仍是 CONTRACT_ONLY。本任务不修改 src。

| 模块 | 关系 | 确认 |
|---|---|---|
| A | 消费 E 读取结果的数据引用。A 持有进入后的业务数据。 | OPEN |
| C | 请求执行、干跑和对账。C 是预览、批准、一次性授权的原子领取与消费、逻辑 operation_id、租约、任务执行状态和恢复的权威。传输字段 OPEN。职责归属已固定。confirmation 为 OPEN 只表示传输字段和提供方会签未完成，不表示职责归属待确认。 | OPEN |
| D | 校验企业、对象、动作权限和批准绑定，提供 permission_decision_ref、credential_ref 与审计权威。D 的 allow 不是 C 的批准或消费证明。字段形式 OPEN。职责归属已固定。confirmation 为 OPEN 只表示字段形式和提供方会签未完成，不表示职责归属待确认。 | OPEN |
| F | 消费连接状态和诊断引用。F 持有汇总健康与诊断包。 | OPEN |
| G | 提供模块开关和配置机制。E 只读引用，不拥有配置版本。 | OPEN |
| L | 提供企业实例配置的可读字段。具体字段未确认。 | OPEN |
| I | 将来确认行业映射。当前专业映射未冻结。 | OPEN |

## 验收用例

下列预期在实现之前固定。结果全部是 NOT_RUN。设计文本不是 PASS。C10 至 C13 引用已有官方用例，编号是本任务用例，不是新的官方 TC。

| 用例 | 引用 | 预期 | 结果 |
|---|---|---|---|
| P1-E-M0-01-C01 | TC01 | 合法无记录才用 empty_reason=NO_RECORDS。这是明确空状态，不是业务结论，也不是数字零。未接入必须是明确不可用状态，不得伪装成空成功或已连接。关闭、缺配置、错误和超时都不是正常成功读取。 | NOT_RUN |
| P1-E-M0-01-C02 | TC02 | TENANT_FORBIDDEN。响应没有 B 的业务字段，对账场景也不透露该 operation_id 在 B 是否存在。不发出外部请求。 | NOT_RUN |
| P1-E-M0-01-C03 | TC06 | MODULE_DISABLED 或 CONFIG_MISSING。不得返回 SUCCEEDED，不得自动改用模拟成功，也不得解释成 NO_RECORDS 或已连接。 | NOT_RUN |
| P1-E-M0-01-C04 | TC07 | 哈希相同则只有一个 operation_id。哈希不同则 IDEMPOTENCY_CONFLICT，且不覆盖第一次。dry_run 传入同键也不得写入幂等账。 | NOT_RUN |
| P1-E-M0-01-C05 | TC13 | 状态保持 UNKNOWN，绑定原 operation_id。不得再发外部写入。对账的 external_resent 为 false。对账不再次领取或消费授权。无法确认则转人工。 | NOT_RUN |
| P1-E-M0-01-C06 | TC14 | BUSINESS_RESULT_MISMATCH。business_success 为 false。不得盲重试。 | NOT_RUN |
| P1-E-M0-01-C07 | TC18 | 被隔离连接器的新外部尝试得到 DEPENDENCY_ISOLATED 或 TIMEOUT 后的未知处置。隔离不得关闭其他模块，也不得改写其他连接器的状态。 | NOT_RUN |
| P1-E-M0-01-C08 | TC19 | 输出只有不透明引用或拒绝码。不含口令、访问令牌、连接串和客户原文。凭证材料留在 D。 | NOT_RUN |
| P1-E-M0-01-C09 | TC33 | 不把原系统路径改成必须经过 FERX。新尝试停止。已在途的操作保留 operation_id，恢复后先对账，不盲重试。 | NOT_RUN |
| P1-E-M0-01-C10 | TC10 | 参数、目标、revision 或权限变化后，旧批准不可执行，不发送。APPROVAL_STALE。不消费授权去写新目标。 | NOT_RUN |
| P1-E-M0-01-C11 | TC11 | APPROVAL_REQUIRED 或 OBJECT_FORBIDDEN。external_request_sent 为 false。 | NOT_RUN |
| P1-E-M0-01-C12 | TC12 | 不产生第二次外部执行。UNKNOWN 时只能 reconcile。授权不能换一个新的 operation_id 继续用。 | NOT_RUN |
| P1-E-M0-01-C13 | TC15 | 不再发起新的外部步骤。尚未发出的尝试保持未发出。可能已发出的保留 operation_id 并对账，不盲重试。 | NOT_RUN |
| P1-E-M0-01-C14 | TC11 | 拒绝；外部请求未发出。D 的 allow 不是 C 的批准或领取证明。 | NOT_RUN |
| P1-E-M0-01-C15 | TC08 | 一个 C 逻辑操作获得有效领取；E 不重复发送。 | NOT_RUN |
| P1-E-M0-01-C16 | TC08 | 不发外部请求；失败事实保留。 | NOT_RUN |
| P1-E-M0-01-C17 | TC16 | 用原操作、租约版本和发送证据恢复；可能已发出则待对账。失效租约不能触发第二次副作用。 | NOT_RUN |
| P1-E-M0-01-C18 | TC13 | UNKNOWN；原 operation_id 对账，不重发。 | NOT_RUN |
| P1-E-M0-01-C19 | TC12 | 不复用旧授权；重新预览授权且关联原逻辑操作与去重记录。不能产生第二次逻辑写入。 | NOT_RUN |
| P1-E-M0-01-C20 | TC10 | 旧批准不可执行；不发送。 | NOT_RUN |
| P1-E-M0-01-C21 | TC12 | 不消费第二次授权；不产生外部写入。 | NOT_RUN |

完整前置条件、官方语句和后续验证阶段在 `docs/modules/E/M0.md`，并与 contract.json 中的 acceptance_cases 相同。

## R1 返修场景

这些句子是预先固定的文档预期。结果都是 NOT_RUN。真实外部写入留到 P2 获准环境。同轮补正：E 核验 C 的领取证明后才调用连接器，自己不消费授权。返回的 operation_id 属于 C。业务成功前要回读目标对象。

| 场景 | 用例 | 预期 | 提供方 | 结果 |
|---|---|---|---|---|
| 有 D allow，无 C 有效授权/领取证明 | P1-E-M0-01-C14 | 拒绝；外部请求未发出。D 的 allow 不是 C 的批准或领取证明。 | D 提供权限决定；C 提供批准和领取证明；E 拒绝发送。 | NOT_RUN |
| 同一授权两个 worker 竞争 | P1-E-M0-01-C15 | 一个 C 逻辑操作获得有效领取；E 不重复发送。 | C 原子领取并保持一个 operation_id；E 只按该证明发送一次。 | NOT_RUN |
| 领取/持久意图失败 | P1-E-M0-01-C16 | 不发外部请求；失败事实保留。 | C 记录领取失败；E 不调用连接器，只可追加未发送的失败事实。 | NOT_RUN |
| 领取后进程中断、旧 worker 恢复 | P1-E-M0-01-C17 | 用原操作、租约版本和发送证据恢复；可能已发出则待对账。失效租约不能触发第二次副作用。 | C 保持逻辑操作、租约和恢复权威；E 提供发送事实或未发出证据。 | NOT_RUN |
| 外部已执行，响应丢失 | P1-E-M0-01-C18 | UNKNOWN；原 operation_id 对账，不重发。 | C 保持原逻辑 operation_id；E 按该编号核对回执，不补发。 | NOT_RUN |
| FAILED_NOT_SENT，原授权已消费/失效 | P1-E-M0-01-C19 | 不复用旧授权；重新预览授权且关联原逻辑操作与去重记录。不能产生第二次逻辑写入。 | C 重新预览并签发新的有效授权，仍绑定原 operation_id 和去重记录；E 在新证明出现前不发送。 | NOT_RUN |
| 参数/目标/revision/权限变化 | P1-E-M0-01-C20 | 旧批准不可执行；不发送。 | C 使旧批准失效；D 的新权限决定不能复活旧批准；E 不发送。 | NOT_RUN |
| dry_run、reconcile | P1-E-M0-01-C21 | 不消费第二次授权；不产生外部写入。 | C 保持授权消费权威；E 的干跑和对账都不领取、不消费、不发送。 | NOT_RUN |

## 开放问题

| 编号 | 主题 | 状态 |
|---|---|---|
| E-Q-D-REF | D 的 permission_decision_ref 与 credential_ref 字段形式 | OPEN |
| E-Q-C-CLAIM | C 的 approval_ref 与领取证明字段形式 | OPEN |
| E-Q-C-DRY-RUN | 干跑是否还要 C 的单独预览批准 | OPEN |
| E-Q-G-CONFIG | G 的模块开关和连接器配置字段 | OPEN |
| E-Q-L-PROFILE | L 允许 E 读取的实例字段 | OPEN |
| E-Q-I-MAPPING | I 的行业语义映射 | OPEN |
| E-Q-A-FIELDS | A 接收读取引用时要哪些字段 | OPEN |
| E-Q-F-DIAG | F 可以复制哪些状态字段 | OPEN |
| E-Q-DEP-GRAPH | 候选装配依赖 D 与 G | OPEN |
| E-Q-TIMEOUT | 超时预算和客户服务指标 | OPEN |
| E-Q-VENDOR | 第一个真实 ERP 或 MES/WMS 厂商 | OPEN |
| E-Q-RETRY | 证明请求未发出的证据形式 | OPEN |
| E-Q-OPENAPI | P2 公开 API 文档用什么载体 | OPEN |
| E-Q-BREAKER | 隔离的次数和时长阈值 | OPEN |
| E-Q-ERROR-ENVELOPE | 与其他模块共用的错误包络 | OPEN |

未确认的跨模块语义保持 OPEN。本文不代替任何提供方的批准。
