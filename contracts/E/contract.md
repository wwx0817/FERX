# E 系统兼容候选契约

| 项 | 值 |
|---|---|
| module_id | E |
| 代码模块名 | integration |
| contract_version | 0.1.0-proposed |
| status | DRAFT |
| phase | P1 |
| task_id | P1-E-M0-01 |
| owner_epoch | 1 |
| seat | grok-build |
| 对照基线 | 5e5075c7c1de8702cbc48b12f88ebbb55d3a1a71 |

本文是候选设计。统领 T04 明确批准之前，它不冻结，也不表示任一业务能力已经实现或已经模拟运行。能力状态只使用 CONTRACT_ONLY 和 UNAVAILABLE。原第 57 项保持删除，不进入需求列表。

## 范围

系统兼容模块的 P1 候选契约：连接器协议、能力声明、模拟连接器规则、连接状态、字段映射边界，以及失败和未知结果。

本契约覆盖：

- read、write、dry_run、reconcile
- 超时、失败、传输成功但业务不一致
- operation_id 和幂等键
- 未知结果不盲重试
- 凭证只引用 D
- SDK 和 API 只作为候选接口

失败规则：

- 不能证明请求未发出的超时或断连是 UNKNOWN，禁止盲重试，转入对账。
- 能够证明请求未离开 FERX 时是 FAILED_NOT_SENT，不是业务成功。
- HTTP 或传输成功但关键字段或状态不一致时是 BUSINESS_RESULT_MISMATCH。
- 同一幂等键和同一规范载荷只产生一个逻辑操作；不同载荷是冲突。
- 未知结果钉住原 operation_id。对账不得再次发出外部写入。

## 非目标

- 登录或连接真实 ERP、MES、WMS、工厂或客户系统
- 选定真实厂商、协议或测试系统
- 把协议字段示例写成行业标准或已确认语义
- 交付 OpenAPI、最小 SDK、示例工程或多语言套件
- 运行真实熔断器或探测客户网络
- 建立数据库、迁移或产品业务写入
- 代替 A 持有业务数据、代替 D 持有秘密或审计权威、代替 C 持有任务和批准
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
  "later_shape": "获准实现后返回 records 与 data_origin。records 为空时必须带 empty_reason，取值为 NO_RECORDS、NOT_CONNECTED、CAPABILITY_UNAVAILABLE、MODULE_DISABLED 或 CONFIG_MISSING。",
  "empty_rule": "空结果是明确空状态，不是数字零，也不是真实业务结论。",
  "sample_rule": "样例只能标 SYNTHETIC 或 PUBLIC_REFERENCE。本契约不嵌入公开资料正文，也不把样例写成工厂事实。"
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
    "when": "没有外部会话。不得假装读到了空业务数据。"
  },
  {
    "code": "MODULE_DISABLED",
    "when": "模块关闭。"
  },
  {
    "code": "CONFIG_MISSING",
    "when": "配置引用缺失。"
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
    "when": "超过本次尝试预算。能否证明未发出决定是 FAILED_NOT_SENT 还是 RESULT_UNKNOWN。"
  }
]
```


权限：

```json
{
  "enterprise": "企业 A 的上下文引用企业 B 的对象时拒绝，且不泄露 B 的字段。",
  "object": "对象级读许可由 D 决定。E 不扩大只读投影。",
  "action": "read",
  "decision": "读许可引用格式与 D 尚未确认。缺失时拒绝，不用模拟数据填上。"
}
```


幂等：不适用写入幂等账。重复读不构成外部写入，也不消耗 write 的幂等键。


revision：只回显已知 revision，不用它推进版本。对象没有 revision 时不编造一个成功版本。


审批绑定：读操作不消费一次性写入授权。读许可是否要单独的 D 引用仍待确认；没有许可时不能读。

### write_external

输入：

```json
{
  "trusted_context": "企业、调用者和许可来自受信任上下文。",
  "tenant_claim": "可选声明，不一致则拒绝且不发出外部请求。",
  "connector_id": "目标连接器。",
  "object_ref": "目标对象引用。",
  "credential_ref": "D 的不透明凭证引用。不得携带秘密值。",
  "idempotency_key": "本次逻辑写入的幂等键。调用者提供，E 只在本企业本连接器范围内解释它。",
  "payload_canonical_hash": "规范载荷的哈希。同一幂等键必须对应同一哈希。",
  "expected_revision": "对象声明了 revision 时必填。没有 revision 来源时不得填一个自造值冒充核对通过。",
  "approval_ref": "D 或 C 流程交给 D 记录的一次性写入授权引用。格式尚未确认。",
  "timeout_budget_ms": "单次外部尝试的预算，不是客户服务协议。",
  "payload": "拟写入的业务载荷。本 M0 不定义行业字段。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时。当前不得返回 ACCEPTED、SUCCEEDED 或任何表示已经写入的状态。",
  "later_shape": "获准实现后返回 operation_id 和 state。state 取 ACCEPTED、SUCCEEDED、FAILED_NOT_SENT、FAILED 或 UNKNOWN。",
  "business_success": "只有 state 为 SUCCEEDED 且关键业务字段与请求一致时，business_success 才为真。HTTP 成功本身不够。",
  "not_sent": "FAILED_NOT_SENT 表示能够证明请求没有离开 FERX。这不是业务成功。"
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
    "when": "没有一次性写入授权。"
  },
  {
    "code": "APPROVAL_STALE",
    "when": "批准之后对象、数量、目标或载荷哈希变了。原批准失效。"
  },
  {
    "code": "RESULT_UNKNOWN",
    "when": "可能已经发出但结果丢失。禁止再发一次。"
  },
  {
    "code": "BUSINESS_RESULT_MISMATCH",
    "when": "传输层成功但关键字段或状态不一致。"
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
  "object": "对象和动作都要有 D 的许可决定。",
  "action": "write",
  "decision": "E 不签发批准，只引用 D。没有引用就拒绝。"
}
```


幂等：同一幂等键加同一 payload_canonical_hash 只产生一个逻辑操作和同一个 operation_id。同一键不同哈希是 IDEMPOTENCY_CONFLICT，不覆盖前一次。结果 UNKNOWN 时禁止用原键或新键再发出外部写入；只能按 operation_id 对账。能够证明 FAILED_NOT_SENT 时，同一键和同一哈希可以再尝试一次，仍然是同一个逻辑操作。这个再试规则还要 C 与 D 确认。


revision：对象带 revision 时，expected_revision 不一致就拒绝，且不调用外部系统。对象没有 revision 时，本操作不能发明一个版本号来表示核对已通过；此时是否允许写入仍待对象提供方确认，默认拒绝。


审批绑定：发出外部尝试之前必须有 approval_ref。一次性授权只在尝试实际发出时消费，并绑定到该 operation_id。结果 UNKNOWN 时授权继续钉在这个 operation_id 上，不能拿去发出第二次。拒绝、过期、撤销或无权的批准都不执行。批准后目标、数量或载荷变化则 APPROVAL_STALE。对账不得再次消费它。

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
  "approval_ref": "可空。预览不消费它。",
  "payload": "拟写入载荷。不得因此发出外部请求。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时。当前结果是 CAPABILITY_UNAVAILABLE。",
  "later_shape": "获准实现后返回检查项清单。business_state_changed 固定为 false。authorization_consumed 固定为 false。external_request_sent 固定为 false。",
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
  "decision": "预览是否还要单独的批准，与 C、D 尚未确认。在确认前，预览至少不能越过企业和对象拒绝。"
}
```


幂等：不适用写入幂等账。即使传入幂等键，也不得占用或消费 write_external 的键。


revision：只做预览比较。不一致时报告 REVISION_CONFLICT，不修改外部对象，也不推进本地业务 revision。


审批绑定：不消费一次性写入授权。是否需要一次单独的预览批准仍是与 C 的开放问题。干跑本身不是批准。

### reconcile_external

输入：

```json
{
  "trusted_context": "企业以受信任上下文为准。",
  "tenant_claim": "不一致则拒绝。",
  "operation_id": "要核对的既有操作。对账不能改成一次新的写入。"
}
```


输出：

```json
{
  "m0_result": "本 M0 没有运行时，也没有可对账的操作记录。当前结果是 CAPABILITY_UNAVAILABLE。",
  "later_shape": "获准实现后按 operation_id 返回已记录状态、business_success，以及 external_resent=false。",
  "unknown_rule": "证据不足时保持 UNKNOWN。未知不是失败后的自动重试许可，也不是成功。"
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
  "decision": "谁可以发起对账要与 C、D 确认。确认前默认不向其他企业泄露存在性。"
}
```


幂等：对账以 operation_id 为键。重复对账不得再次发出原来的外部写入，也不得制造第二个逻辑写入。它不是一条新的幂等写入。


revision：对账本身不推进业务 revision。若外部状态证明原写入未发生，也只记录这个结论，不自动补写。


审批绑定：不消费新的一次性授权，也不把原授权再用于发送。原授权在 UNKNOWN 期间仍然只绑定原来的 operation_id。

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
- 执行意图、尝试、operation_id 和幂等绑定
- 协议字段示例及其未确认处置

这些是记录类别，不是已创建的结构。

E 不归属：

- 凭证材料、口令、令牌、连接串和审计权威，归 D
- 进入 FERX 后的业务数据，归 A
- 任务、流程和批准决定，归 C；E 只保存授权引用
- 行业含义和专业词典定稿，归 I
- 配置机制和配置版本，归 G
- 企业实例档案，归 L
- 汇总健康、日志和诊断包，归 F

## 依赖和调用方

装配依赖只列候选边 D 和 G。D 提供凭证、许可和审计权威；G 提供配置机制。两条都还没有提供方确认。业务流程上的往返调用写在操作和调用方里，不全部塞进装配图。

L 是实例配置的调用关系，不列入装配依赖，以免和 L 对 E 能力声明的依赖形成循环。I 的专业映射未冻结，保持 OPEN，不列成装配依赖。A、C、F 是调用方，不是 E 的加载前提。

脚手架 `src/ferx/modules/integration/manifest.json` 的 dependencies 仍是空数组，capability_state 仍是 CONTRACT_ONLY。本任务不修改 src。

| 模块 | 关系 | 确认 |
|---|---|---|
| A | 消费 E 读取结果的数据引用。A 持有进入后的业务数据。 | OPEN |
| C | 请求执行、干跑和对账。C 持有任务和批准流程。 | OPEN |
| D | 提供凭证引用、许可决定、一次性授权和审计权威。E 只引用。 | OPEN |
| F | 消费连接状态和诊断引用。F 持有汇总健康与诊断包。 | OPEN |
| G | 提供模块开关和配置机制。E 只读引用，不拥有配置版本。 | OPEN |
| L | 提供企业实例配置的可读字段。具体字段未确认。 | OPEN |
| I | 将来确认行业映射。当前专业映射未冻结。 | OPEN |

## 验收用例

下列预期在实现之前固定。结果全部是 NOT_RUN。设计文本不是 PASS。C10 至 C13 引用已有官方用例，编号是本任务用例，不是新的官方 TC。

| 用例 | 引用 | 预期 | 结果 |
|---|---|---|---|
| P1-E-M0-01-C01 | TC01 | 空记录必须带 empty_reason。状态不得是已连接或健康。不得返回数字零来冒充测量值，不得给出业务结论。 | NOT_RUN |
| P1-E-M0-01-C02 | TC02 | TENANT_FORBIDDEN。响应没有 B 的业务字段，对账场景也不透露该 operation_id 在 B 是否存在。不发出外部请求。 | NOT_RUN |
| P1-E-M0-01-C03 | TC06 | MODULE_DISABLED 或 CONFIG_MISSING。不得返回 SUCCEEDED，不得自动改用模拟成功。 | NOT_RUN |
| P1-E-M0-01-C04 | TC07 | 哈希相同则只有一个 operation_id。哈希不同则 IDEMPOTENCY_CONFLICT，且不覆盖第一次。dry_run 传入同键也不得写入幂等账。 | NOT_RUN |
| P1-E-M0-01-C05 | TC13 | 状态保持 UNKNOWN，绑定原 operation_id。不得再发外部写入。对账的 external_resent 为 false。 | NOT_RUN |
| P1-E-M0-01-C06 | TC14 | BUSINESS_RESULT_MISMATCH。business_success 为 false。不得盲重试。 | NOT_RUN |
| P1-E-M0-01-C07 | TC18 | 被隔离连接器的新外部尝试得到 DEPENDENCY_ISOLATED 或 TIMEOUT 后的未知处置。隔离不得关闭其他模块，也不得改写其他连接器的状态。 | NOT_RUN |
| P1-E-M0-01-C08 | TC19 | 输出只有不透明引用或拒绝码。不含口令、访问令牌、连接串和客户原文。凭证材料留在 D。 | NOT_RUN |
| P1-E-M0-01-C09 | TC33 | 不把原系统路径改成必须经过 FERX。新尝试停止。已在途的操作保留 operation_id，恢复后先对账，不盲重试。 | NOT_RUN |
| P1-E-M0-01-C10 | TC10 | APPROVAL_STALE。不发出外部请求，不消费授权去写新目标。 | NOT_RUN |
| P1-E-M0-01-C11 | TC11 | APPROVAL_REQUIRED 或 OBJECT_FORBIDDEN。external_request_sent 为 false。 | NOT_RUN |
| P1-E-M0-01-C12 | TC12 | 不产生第二次外部执行。UNKNOWN 时只能 reconcile。授权不能换一个新的 operation_id 继续用。 | NOT_RUN |
| P1-E-M0-01-C13 | TC15 | 不再发起新的外部步骤。尚未发出的尝试保持未发出。可能已发出的保留 operation_id 并对账，不盲重试。 | NOT_RUN |

完整前置条件、官方语句和后续验证阶段在 `docs/modules/E/M0.md`，并与 contract.json 中的 acceptance_cases 相同。

## 开放问题

| 编号 | 主题 | 状态 |
|---|---|---|
| E-Q-D-REF | D 的 credential_ref 与 approval_ref 字段 | OPEN |
| E-Q-C-DRY-RUN | 干跑是否需要单独的预览批准 | OPEN |
| E-Q-G-CONFIG | G 的模块开关和连接器配置字段 | OPEN |
| E-Q-L-PROFILE | L 允许 E 读取的实例字段 | OPEN |
| E-Q-I-MAPPING | I 的行业语义映射 | OPEN |
| E-Q-A-FIELDS | A 接收读取引用时要哪些字段 | OPEN |
| E-Q-F-DIAG | F 可以复制哪些状态字段 | OPEN |
| E-Q-DEP-GRAPH | 候选装配依赖 D 与 G | OPEN |
| E-Q-TIMEOUT | 超时预算和客户服务指标 | OPEN |
| E-Q-VENDOR | 第一个真实 ERP 或 MES/WMS 厂商 | OPEN |
| E-Q-RETRY | FAILED_NOT_SENT 是否允许同一幂等键再试一次 | OPEN |
| E-Q-OPENAPI | P2 公开 API 文档用什么载体 | OPEN |
| E-Q-BREAKER | 隔离的次数和时长阈值 | OPEN |
| E-Q-ERROR-ENVELOPE | 与其他模块共用的错误包络 | OPEN |

未确认的跨模块语义保持 OPEN。本文不代替任何提供方的批准。
