# L 客户实例候选契约

版本 `0.1.0-proposed`，status=`DRAFT`，phase=`P1`，task_id=`P1-L-M0-01`，owner_epoch=1。这是候选契约，不是实现，也不是放行。

## 范围

```json
{
  "summary": "一家企业一份实例档案。内容是部署类别、模式选择、十二模块选择、责任路由和未确认术语示例。",
  "in_scope": [
    "L 持有企业档案、实例值和不可变版本；G 持有 schema、通用配置机制、模块开关和对 L 版本的引用",
    "创建与更新分开",
    "企业隔离、未知字段拒绝、缺责任人待分配",
    "两家虚拟企业有完整且不同的模块选择、责任路由和术语示例，且未装载"
  ],
  "phase_limit": "P1 契约。没有运行时、种子、第二配置库或正式词典。",
  "runtime": "当前调用结果都是 CAPABILITY_UNAVAILABLE。"
}
```

## 非目标

- 建立第二套配置中心、配置表或迁移
- 写入 D、G、J、B、I、C、K、A、F 的内部数据
- 装载真实档案或生成行业仿真数据
- 填写真实公司、工艺、设备、人数或生产参数
- 把示例术语确认成正式标准
- 实现 Agent/Bot 运行、真实模型、tool calling、云电脑或 GUI
- 执行备份恢复
- 原需求 57（REMOVED）
- 修改已批准的 A/D/E，或在本任务写 M1

## 原需求映射

```json
[
  {
    "id": 52,
    "name": "企业语言词典",
    "p1": "示例客户术语",
    "later": "P2 人工确认；P3 编辑",
    "this_contract": "confirmation 只能是 EXAMPLE_UNCONFIRMED"
  },
  {
    "id": 67,
    "name": "Responsibility Routing",
    "p1": "责任映射",
    "later": "P2 真实运行；P3 编辑",
    "this_contract": "缺人则 PENDING_ASSIGNMENT，不群发"
  },
  {
    "id": 68,
    "name": "Enterprise Profile",
    "p1": "两家虚拟企业",
    "later": "P2 能力配置；P3 档案管理",
    "this_contract": "两家 SYNTHETIC 示例含不同的模块选择、责任路由和术语，本 M0 不装载"
  }
]
```

## 共享语义

```json
{
  "evaluation_order": [
    "UNAUTHENTICATED",
    "TENANT_FORBIDDEN",
    "PERMISSION_DENIED",
    "MODULE_DISABLED",
    "DEPENDENCY_UNAVAILABLE",
    "CAPABILITY_UNAVAILABLE",
    "其余业务拒绝"
  ],
  "admission_order": "获准实现后不再用 CAPABILITY_UNAVAILABLE 结束调用，但企业、许可、模块关闭和端口缺失仍先于写入。",
  "one_profile_per_tenant": true,
  "effective_enablement": "G 的平台开关 AND L 的 SELECTED。任一未知都不是启用。读取结果在会签前为 NOT_EVALUATED。",
  "g_boundary": "L 不复制 G 的通用配置中心。通用存储技术可以复用，数据权威仍归 L。G 端口或版本绑定缺失时，相关写默认拒绝，不落一套影子配置机制。",
  "approval_boundary": "C 是批准权威。D 的 allow 不是批准或消费证明。",
  "samples_are_not_seeded": true
}
```

## 档案字段

```json
{
  "tenant_id": {
    "type": "string",
    "required": true,
    "nullable": false,
    "rule": "必须等于可信 tenant_id。"
  },
  "profile_id": {
    "type": "string(UUIDv4)|null",
    "required": true,
    "nullable": true,
    "rule": "完整档案里这个键必须存在。创建请求的值是 null，由服务端分配 UUIDv4，调用者不生成。更新请求必须等于该企业现有标识。缺键不是 null，是 VALIDATION_FAILED。空串是 VALIDATION_FAILED。"
  },
  "revision": {
    "type": "integer|null",
    "required": true,
    "nullable": true,
    "caller_input": "这是档案形状里的当前声明，不是每个操作都做发布 CAS。发布创建时必须是 null。发布更新时必须等于该发布请求自己的 expected_revision，不得填写服务端将要分配的新值；与 expected_revision 不一致是 VALIDATION_FAILED，先于 CAS。preview_instance_profile 和 get_instance_profile 没有 expected_revision 输入，不得引用它，也不分配新 revision。",
    "server_assigns": "只在 publish_instance_profile 成功后由服务端写入。创建成功写成 1。更新成功写成 expected_revision+1。预览和读取不分配新 revision。",
    "missing_key": "缺键是 VALIDATION_FAILED，不是 null。",
    "empty_string": "VALIDATION_FAILED。",
    "stale": "仅发布更新会把档案 revision 与已存储当前值比较。不一致是 STALE_REVISION，不覆盖。预览和读取不做这项比较。"
  },
  "deployment_class": {
    "type": "string",
    "required": true,
    "nullable": false,
    "enum": [
      "SYNTHETIC_DEV",
      "PRODUCTION_CANDIDATE"
    ],
    "rule": "P1 只接受 SYNTHETIC_DEV。"
  },
  "data_origin": {
    "type": "string",
    "required": true,
    "nullable": false,
    "enum": [
      "SYNTHETIC",
      "PUBLIC_REFERENCE",
      "ENTERPRISE_SUPPLIED_UNVERIFIED"
    ],
    "rule": "PUBLIC_REFERENCE 不能改标成工厂真实数据。未验证供给也不是已验证客户资料。"
  },
  "display_name": {
    "type": "string",
    "required": true,
    "nullable": false,
    "max_code_points": 80,
    "rule": "只是标签，不表示真实公司、工艺或人数。"
  },
  "mode": {
    "type": "string",
    "required": true,
    "nullable": false,
    "enum": [
      "AGENT_PLACEHOLDER",
      "BOT_PLACEHOLDER"
    ],
    "rule": "只保存选择。运行归 B。P1 没有真实模型、tool calling 或云电脑。"
  },
  "module_selection": {
    "type": "object",
    "required": true,
    "nullable": false,
    "keys": [
      "A",
      "B",
      "C",
      "D",
      "E",
      "F",
      "G",
      "H",
      "I",
      "J",
      "K",
      "L"
    ],
    "value_enum": [
      "SELECTED",
      "NOT_SELECTED"
    ],
    "rule": "十二个键必须齐全。缺键是 CONFIG_MISSING，不是默认 SELECTED。选择不等于实现。"
  },
  "responsibility_routes": {
    "type": "array",
    "required": true,
    "nullable": false,
    "item": {
      "route_id": "[a-z0-9_]{1,64}",
      "subject_kind": "[a-z0-9_]{1,64}",
      "principal_ref": "string|null，最长 128，不复制 D 的人员表",
      "post_ref": "string|null，最长 128",
      "status": [
        "ASSIGNED",
        "PENDING_ASSIGNMENT",
        "REFERENCE_UNCONFIRMED"
      ]
    },
    "rules": [
      "PENDING_ASSIGNMENT 必须 principal_ref=null，接收者为空，不群发。",
      "ASSIGNED 必须被 D 解析，否则 REFERENCE_INVALID，整单不写。",
      "post_ref 非空才查询 J。J 不能解析则 REFERENCE_INVALID；J 端口缺失则 DEPENDENCY_UNAVAILABLE。",
      "post_ref 为空不要求装配 J。"
    ]
  },
  "term_examples": {
    "type": "array",
    "required": true,
    "nullable": false,
    "item": {
      "term_id": "[a-z0-9_]{1,64}",
      "source_label": "最长 80",
      "example_text": "最长 200 个 Unicode 码位",
      "confirmation": [
        "EXAMPLE_UNCONFIRMED"
      ],
      "data_origin": [
        "SYNTHETIC",
        "PUBLIC_REFERENCE"
      ]
    },
    "rules": [
      "P1 不能写成 CONFIRMED。正式确认归 I，在 P2。",
      "不得把公开资料改标成 SYNTHETIC 或工厂真实数据。"
    ]
  },
  "forbidden_keys": [
    "password",
    "token",
    "secret",
    "connection_string",
    "credential"
  ],
  "unknown_field_policy": "UNKNOWN_FIELD"
}
```

## 两家示例的形状

示例不是已装载数据。

```json
[
  {
    "tenant_id": "tenant_synthetic_a",
    "profile_id": null,
    "revision": null,
    "deployment_class": "SYNTHETIC_DEV",
    "data_origin": "SYNTHETIC",
    "display_name": "synthetic-enterprise-a",
    "mode": "AGENT_PLACEHOLDER",
    "module_selection": {
      "A": "SELECTED",
      "B": "NOT_SELECTED",
      "C": "SELECTED",
      "D": "SELECTED",
      "E": "SELECTED",
      "F": "SELECTED",
      "G": "SELECTED",
      "H": "NOT_SELECTED",
      "I": "NOT_SELECTED",
      "J": "SELECTED",
      "K": "NOT_SELECTED",
      "L": "SELECTED"
    },
    "responsibility_routes": [
      {
        "route_id": "instance_admin",
        "subject_kind": "instance_profile",
        "principal_ref": null,
        "post_ref": null,
        "status": "PENDING_ASSIGNMENT"
      }
    ],
    "term_examples": [
      {
        "term_id": "sample_term_a",
        "source_label": "synthetic-label",
        "example_text": "synthetic-term-alpha",
        "confirmation": "EXAMPLE_UNCONFIRMED",
        "data_origin": "SYNTHETIC"
      }
    ]
  },
  {
    "tenant_id": "tenant_synthetic_b",
    "profile_id": null,
    "revision": null,
    "deployment_class": "SYNTHETIC_DEV",
    "data_origin": "SYNTHETIC",
    "display_name": "synthetic-enterprise-b",
    "mode": "BOT_PLACEHOLDER",
    "module_selection": {
      "A": "SELECTED",
      "B": "NOT_SELECTED",
      "C": "SELECTED",
      "D": "SELECTED",
      "E": "SELECTED",
      "F": "SELECTED",
      "G": "SELECTED",
      "H": "NOT_SELECTED",
      "I": "NOT_SELECTED",
      "J": "NOT_SELECTED",
      "K": "NOT_SELECTED",
      "L": "SELECTED"
    },
    "responsibility_routes": [
      {
        "route_id": "instance_admin",
        "subject_kind": "instance_profile",
        "principal_ref": "principal_synthetic_b",
        "post_ref": null,
        "status": "REFERENCE_UNCONFIRMED"
      }
    ],
    "term_examples": [
      {
        "term_id": "sample_term_b",
        "source_label": "public-marker-label",
        "example_text": "public-reference-marker",
        "confirmation": "EXAMPLE_UNCONFIRMED",
        "data_origin": "PUBLIC_REFERENCE"
      }
    ]
  }
]
```

## 两家差异

```json
{
  "seeded": false,
  "loaded_before_publish": false,
  "profile_data_origin": "SYNTHETIC",
  "not_a_quotation": "public-reference-marker 只是来源标记，不是引文，也不是工厂、工艺、设备、人数或生产参数。",
  "differs_by": [
    "mode",
    "module_selection.J",
    "responsibility_routes[0].status",
    "responsibility_routes[0].principal_ref",
    "term_examples[0].term_id",
    "term_examples[0].data_origin"
  ],
  "tenant_synthetic_a": {
    "mode": "AGENT_PLACEHOLDER",
    "selected": [
      "A",
      "C",
      "D",
      "E",
      "F",
      "G",
      "J",
      "L"
    ],
    "not_selected": [
      "B",
      "H",
      "I",
      "K"
    ],
    "route_status": "PENDING_ASSIGNMENT",
    "principal_ref": null,
    "post_ref": null,
    "term_id": "sample_term_a",
    "term_origin": "SYNTHETIC"
  },
  "tenant_synthetic_b": {
    "mode": "BOT_PLACEHOLDER",
    "selected": [
      "A",
      "C",
      "D",
      "E",
      "F",
      "G",
      "L"
    ],
    "not_selected": [
      "B",
      "H",
      "I",
      "J",
      "K"
    ],
    "route_status": "REFERENCE_UNCONFIRMED",
    "principal_ref": "principal_synthetic_b",
    "post_ref": null,
    "term_id": "sample_term_b",
    "term_origin": "PUBLIC_REFERENCE"
  }
}
```

## 操作

### get_instance_profile

读取可信企业唯一的当前档案。

```json
{
  "name": "get_instance_profile",
  "purpose": "读取可信企业唯一的当前档案。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D 的可信上下文。请求体不能提权。",
    "tenant_claim": {
      "type": "string",
      "required": false,
      "nullable": false,
      "absent": "键缺失时使用 D 的可信 tenant_id。",
      "null": "VALIDATION_FAILED。null 不是省略，不返回档案正文。",
      "empty_string": "VALIDATION_FAILED。空串不是企业标识。",
      "mismatch": "非空且不等于可信 tenant_id 时 TENANT_FORBIDDEN，无档案正文。",
      "match": "等于可信 tenant_id 只是复述，不能改成另一家。"
    },
    "profile_id": {
      "type": "string",
      "required": false,
      "nullable": false,
      "absent": "键缺失时读取该可信企业的唯一档案。没有档案则 NO_PROFILE。",
      "null": "VALIDATION_FAILED。null 不是省略。",
      "empty_string": "VALIDATION_FAILED。",
      "present": "必须等于该企业现有标识。不属于该企业，或该企业还没有档案，都是 TENANT_FORBIDDEN，不透露别家是否拥有该标识。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。本 M0 不返回成功档案。",
    "later_shape": "NO_PROFILE，或一份 profile_schema。effective_enablement 固定 NOT_EVALUATED，直到 G 的开关端口会签。",
    "not_success": [
      "默认十二模块全开",
      "revision 0",
      "已确认术语"
    ]
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业声明与可信 tenant_id 不一致，或指向另一企业档案。响应不带对方字段。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该企业、对象和动作。管理员也要过 D。响应不带档案正文。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "G 报告模块 L 关闭。不得改报为默认档案或模拟成功。"
    },
    {
      "code": "DEPENDENCY_UNAVAILABLE",
      "when": "所需端口未注入或不能回答。不得改用本地影子档案。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "该操作尚未获准实现。获准实现后跳过此结果，继续后面的业务规则。"
    },
    {
      "code": "NO_PROFILE",
      "when": "可信企业还没有档案。这是明确空状态，不是默认全开，也不是业务结论。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "类型、枚举、空值或长度不符合本契约。"
    }
  ],
  "permissions": {
    "enterprise": "可信 tenant_id",
    "object": "instance_profile",
    "action": "l.profile.read",
    "decision": "D ALLOW 才返回正文。动作名会签见 OPEN-L-D-ACTION。"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "只读，不占用发布幂等键。"
  },
  "revision": {
    "mode": "ECHO_KNOWN",
    "reason": "回显当前 revision。没有档案时不制造 revision。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "不消费批准，也不能靠读取获得发布权。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### preview_instance_profile

检查候选档案的形状和 P1 禁止项。不发布、不推进修订、不消费批准。

```json
{
  "name": "preview_instance_profile",
  "purpose": "检查候选档案的形状和 P1 禁止项。不发布、不推进修订、不消费批准。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D 的可信上下文。请求体不能提权。",
    "tenant_claim": {
      "type": "string",
      "required": false,
      "nullable": false,
      "absent": "键缺失时使用 D 的可信 tenant_id。",
      "null": "VALIDATION_FAILED。null 不是省略，不返回档案正文。",
      "empty_string": "VALIDATION_FAILED。空串不是企业标识。",
      "mismatch": "非空且不等于可信 tenant_id 时 TENANT_FORBIDDEN，无档案正文。",
      "match": "等于可信 tenant_id 只是复述，不能改成另一家。"
    },
    "profile": "完整 profile_schema，不接受部分文档。缺键、null 和空串按档案字段规则区分。预览不分配 profile_id，也不分配新 revision。共享 revision 的发布 CAS 只约束 publish_instance_profile。预览不读取 expected_revision。"
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。",
    "later_shape": "accepted=false 加错误码，或 accepted=true 且 side_effect=NONE。accepted=true 不是已发布。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业声明与可信 tenant_id 不一致，或指向另一企业档案。响应不带对方字段。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该企业、对象和动作。管理员也要过 D。响应不带档案正文。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "G 报告模块 L 关闭。不得改报为默认档案或模拟成功。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "该操作尚未获准实现。获准实现后跳过此结果，继续后面的业务规则。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "类型、枚举、空值或长度不符合本契约。"
    },
    {
      "code": "UNKNOWN_FIELD",
      "when": "出现未定义字段或 forbidden_keys。整单拒绝，不保存未知键。"
    },
    {
      "code": "PRODUCTION_PROFILE_NOT_IN_P1",
      "when": "P1 不接受 deployment_class=PRODUCTION_CANDIDATE。"
    },
    {
      "code": "TEST_IDENTITY_REJECTED",
      "when": "生产组合含模拟执行器、测试身份或 SYNTHETIC 来源。P1 没有生产组合，规则仍固定。"
    }
  ],
  "permissions": {
    "enterprise": "可信 tenant_id",
    "object": "instance_profile",
    "action": "l.profile.preview",
    "decision": "D ALLOW。预览权不包含发布权。"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "无写入。"
  },
  "revision": {
    "mode": "NOT_APPLICABLE",
    "reason": "预览没有 expected_revision 输入。不要求旧 revision，不把档案内 revision 与 expected_revision 比较，也不分配新 revision。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "不领取、不消费 C 的批准。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### publish_instance_profile

在 L 的实例权威下发布整份企业档案。创建和更新分开。G 提供机制和开关，不接过正文。

```json
{
  "name": "publish_instance_profile",
  "purpose": "在 L 的实例权威下发布整份企业档案。创建和更新分开。G 提供机制和开关，不接过正文。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D 的可信上下文。请求体不能提权。",
    "tenant_claim": {
      "type": "string",
      "required": false,
      "nullable": false,
      "absent": "键缺失时使用 D 的可信 tenant_id。",
      "null": "VALIDATION_FAILED。null 不是省略，不返回档案正文。",
      "empty_string": "VALIDATION_FAILED。空串不是企业标识。",
      "mismatch": "非空且不等于可信 tenant_id 时 TENANT_FORBIDDEN，无档案正文。",
      "match": "等于可信 tenant_id 只是复述，不能改成另一家。"
    },
    "request_key": {
      "type": "string",
      "required": true,
      "nullable": false,
      "rule": "与可信企业、操作名和规范载荷绑定。新键不能绕过修订或一企业一份档案。"
    },
    "create": {
      "type": "boolean",
      "required": true,
      "nullable": false,
      "rule": "true 时 expected_revision 必须为 null。false 时必须是正整数。"
    },
    "expected_revision": {
      "type": "integer|null",
      "required": true,
      "nullable": true,
      "rule": "键必须存在。缺键是 VALIDATION_FAILED，不是省略。空串是 VALIDATION_FAILED。create 为 true 时值必须是 null；其他值是 VALIDATION_FAILED。create 为 false 时值必须是正整数并等于已存储的当前 revision；null、零或负数是 VALIDATION_FAILED，与已存储当前值不一致是 STALE_REVISION，不覆盖。档案内 revision 与本字段不一致是 VALIDATION_FAILED，先于对已存储值的 CAS。"
    },
    "profile": "完整 profile_schema。",
    "approval_ref": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "键缺失、null 和空串都是 APPROVAL_REJECTED，不是省略，也不是发布许可。过期、企业、目标或 revision 不一致同样是 APPROVAL_REJECTED。字段形式仍是 OPEN-L-C-APPROVAL。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。不写 G，不写本地影子行。",
    "later_shape": "已确认发布成功时返回 tenant_id、profile_id、新 revision、canonical_sha256。明确未提交的拒绝确认没有写入，revision 不变。提交确认丢失时返回 OUTCOME_UNKNOWN：不得报成功，也不得宣称 revision 不变或提交未发生。保留原 request_key 查证，先复核当前权限，不换新键，不二次领取。原键已确认成功的重放返回原结果，不产生第二修订。",
    "create_rule": "已有档案则 TARGET_EXISTS。",
    "update_rule": "旧 revision 返回 STALE_REVISION，不覆盖。",
    "store_rule": "L 保存企业实例值。G 只记录机制版本和对 L 版本的引用。持久公开端口或版本绑定尚未会签时 DEPENDENCY_UNAVAILABLE，不建第二套配置中心，也不把正文改存进 G。",
    "canonicalization": "UTF-8 JSON，对象键排序，未知字段在求摘要前拒绝。摘要算法 sha256。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业声明与可信 tenant_id 不一致，或指向另一企业档案。响应不带对方字段。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该企业、对象和动作。管理员也要过 D。响应不带档案正文。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "G 报告模块 L 关闭。不得改报为默认档案或模拟成功。"
    },
    {
      "code": "DEPENDENCY_UNAVAILABLE",
      "when": "所需端口未注入或不能回答。不得改用本地影子档案。"
    },
    {
      "code": "CONFIG_MISSING",
      "when": "发布所需的必填值缺失。这不是 NO_PROFILE。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "该操作尚未获准实现。获准实现后跳过此结果，继续后面的业务规则。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "类型、枚举、空值或长度不符合本契约。"
    },
    {
      "code": "UNKNOWN_FIELD",
      "when": "出现未定义字段或 forbidden_keys。整单拒绝，不保存未知键。"
    },
    {
      "code": "STALE_REVISION",
      "when": "expected_revision 与当前修订不一致，并且已经确认没有写入。当前档案保持不变。确认丢失时不使用这句。"
    },
    {
      "code": "TARGET_EXISTS",
      "when": "该企业已有档案。创建路径不能覆盖更新。"
    },
    {
      "code": "IDEMPOTENCY_CONFLICT",
      "when": "同一请求键对应另一份规范载荷。不写新修订。"
    },
    {
      "code": "APPROVAL_REJECTED",
      "when": "缺少、过期或目标不符的 C 批准绑定。D 的 allow 不能代替。"
    },
    {
      "code": "AUDIT_UNAVAILABLE",
      "when": "D 不能追加审计。不得先发布再补记。"
    },
    {
      "code": "REFERENCE_INVALID",
      "when": "路由被标成 ASSIGNED 或 post_ref 非空，但 D 或 J 不能解析。"
    },
    {
      "code": "PRODUCTION_PROFILE_NOT_IN_P1",
      "when": "P1 不接受 deployment_class=PRODUCTION_CANDIDATE。"
    },
    {
      "code": "TEST_IDENTITY_REJECTED",
      "when": "生产组合含模拟执行器、测试身份或 SYNTHETIC 来源。P1 没有生产组合，规则仍固定。"
    },
    {
      "code": "OUTCOME_UNKNOWN",
      "when": "L 提交、C 领取或 D 关键审计的确认丢失，或原键结果未知。不得报已发布成功，不得宣称 revision 不变，也不得当成未发生。保留原 request_key 查证。不换新键，不二次领取。"
    },
    {
      "code": "OUTCOME_PENDING",
      "when": "原键仍在处理。不得返回已发布成功，不得换新键重做。"
    },
    {
      "code": "NO_RECORD_YET",
      "when": "还不能证明该键没有发生过写，也不能证明没有正在提交的请求。不得把它当成未发生，不得换新键，不得据空查询启动第二次发布。"
    }
  ],
  "permissions": {
    "enterprise": "可信 tenant_id",
    "object": "instance_profile",
    "action": "l.profile.publish",
    "decision": "D ALLOW 只是动作许可。发布还要当前 C 批准绑定。"
  },
  "idempotency": {
    "mode": "TENANT_OPERATION_REQUEST_KEY",
    "scope": "可信 tenant_id + publish_instance_profile + request_key",
    "order": [
      "先按共享求值顺序处理未认证、企业隔离、现时 D 权限、模块关闭和端口缺失；这些拒绝不回放旧成功正文",
      "再查原键",
      "只有结果库明确确认该键不存在、且没有未决提交的新请求，才进入当前 CAS 和批准。暂时没有记录不等于确认不存在"
    ],
    "permission_now": "现时 D 不允许则 PERMISSION_DENIED。不回放旧成功正文，也不产生第二修订。",
    "same_payload": "原键已确认成功、载荷摘要相同且现时仍有权限时，返回原结果。不产生第二次修订，不再次消费批准。",
    "different_payload": "IDEMPOTENCY_CONFLICT，不写。",
    "digest": "载荷摘要覆盖可信企业、create、expected_revision 和实际写入的档案字段。服务端新 profile_id 与新 revision 不由调用者放入摘要。",
    "unknown_or_pending": "原结果是 OUTCOME_UNKNOWN 或 OUTCOME_PENDING 时不得返回已发布成功，不得宣称 revision 不变，不得当成未发生，也不得换新键重做。保留原 request_key 查证，先复核当前权限，不二次领取。",
    "no_record_yet": "NO_RECORD_YET 不是未发生写的证明，也不是没有正在提交的请求的证明。不能据此换新键，也不能据空查询启动第二次发布。只有结果库明确确认该键不存在且没有未决提交，才按新请求继续。结果库不能回答则 DEPENDENCY_UNAVAILABLE，不写。领取和提交核对仍是 OPEN-L-C-CLAIM 与 OPEN-L-COMMIT，未确认前默认拒绝。"
  },
  "revision": {
    "mode": "COMPARE_AND_SWAP",
    "create": "成功后服务端把 revision 写成 1。调用者请求里的 revision 必须是 null。",
    "update": "成功后服务端把 revision 写成 expected_revision+1。请求里的 revision 必须等于 expected_revision，不得提前填写新值。两者不一致是 VALIDATION_FAILED，先于 CAS。",
    "stale": "expected_revision 与当前值不一致则 STALE_REVISION，不覆盖。这是确认没有写入的拒绝。确认丢失不使用这句。",
    "authority": "企业档案正文、实例值和不可变版本归 L。G 只保存机制、模块开关和对 L 版本的引用。见 OPEN-L-G-PORT。"
  },
  "approval_binding": {
    "mode": "REQUIRED",
    "authority": "C 是一次性领取和消费的权威。D 不签发批准。",
    "approval_ref": "approval_ref 只是引用，不是原子领取或消费证明。单独一个 ID 或 D ALLOW 都不是发布许可。",
    "reject": "缺失、过期、企业、目标或 revision 不一致都是 APPROVAL_REJECTED。",
    "consumption": "只有新请求才按当前批准领取。重放已确认结果不再次消费。",
    "commit_barrier": "L 实例提交、C 适用领取、D 关键审计三者的一致提交证据都确认后，才能返回已发布成功。任一确认丢失则 OUTCOME_UNKNOWN：不得报成功，也不得断言 revision 不变或提交未发生。L 可能已提交而响应丢失。L 不自建 C 的批准或消费账。事务协议仍是 OPEN-L-COMMIT，未确认前默认拒绝。",
    "default_deny": "领取、恢复和审计协议未会签前，相关写默认拒绝。",
    "field_form": "OPEN-L-C-APPROVAL",
    "claim_protocol": "OPEN-L-C-CLAIM",
    "commit_protocol": "OPEN-L-COMMIT"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

## 数据归属

```json
{
  "database_scope": "NONE",
  "migration": "NONE",
  "samples": {
    "classification": "SYNTHETIC",
    "tenant_ids": [
      "tenant_synthetic_a",
      "tenant_synthetic_b"
    ],
    "seeded": false,
    "public_reference_embedded": false,
    "public_reference_marker": "public-reference-marker 只是来源标记，不是引文，也不是工厂数据。"
  },
  "owns": [
    "企业档案正文、实例值、不可变版本和版本归属",
    "档案字段语义、路由状态、术语示例状态",
    "一企业一份、创建/更新和拒绝规则"
  ],
  "does_not_own": [
    "G 的 schema、通用配置机制、模块开关和配置控制账",
    "D 的身份、人员和审计",
    "J 的岗位定义",
    "B 的模式运行",
    "I 的术语确认",
    "C 的任务和批准",
    "F 的备份包",
    "A 的数据资产"
  ],
  "record_boundary": "本 M0 不建表、不迁移。企业实例值的归属在 L。具体持久公开端口和 G/L 版本绑定见 OPEN-L-G-PORT，未确认前相关写默认拒绝。"
}
```

## 依赖说明

```json
"dependencies 只列装配注入端口。端口缺失时仍可登记模块，依赖该端口的操作返回 DEPENDENCY_UNAVAILABLE。J 只在 post_ref 非空时查询；C 的往返只提供领取引用，L 不自建消费账；B、I、A、F 读取 L。A 已依赖 L，所以 L 不把 A 放进初始化图。"
```

## 装配依赖

```json
[
  "D",
  "G"
]
```

## 提供方

```json
[
  {
    "module": "D",
    "use": "可信上下文、三个 l.profile 动作、principal_ref、发布审计",
    "status": "OPEN"
  },
  {
    "module": "G",
    "use": "模块开关，以及对 L 版本的引用绑定。G 不接过企业实例值。",
    "status": "OPEN"
  },
  {
    "module": "J",
    "use": "仅 post_ref 非空时解析",
    "status": "OPEN",
    "load_dependency": false
  },
  {
    "module": "C",
    "use": "发布所需的当前批准绑定",
    "status": "OPEN",
    "load_dependency": false
  }
]
```

## 调用方

```json
[
  {
    "module_id": "A",
    "relation": "读取企业配置投影。A 已声明此端口，字段未会签。",
    "confirmation": "OPEN"
  },
  {
    "module_id": "E",
    "relation": "E 已列 L 为实例字段消费方。",
    "confirmation": "OPEN"
  },
  {
    "module_id": "F",
    "relation": "备份核对使用 tenant_id、profile_id、revision、canonical_sha256，不要求示例正文。",
    "confirmation": "OPEN"
  },
  {
    "module_id": "J",
    "relation": "读取与岗位相关的选择。岗位定义归 J。",
    "confirmation": "OPEN"
  },
  {
    "module_id": "B",
    "relation": "读取 mode。运行归 B。",
    "confirmation": "OPEN"
  },
  {
    "module_id": "C",
    "relation": "责任交接可引用路由。L 不发消息。",
    "confirmation": "OPEN"
  },
  {
    "module_id": "K",
    "relation": "可看见待分配状态，不能把待分配变成群发。",
    "confirmation": "OPEN"
  },
  {
    "module_id": "I",
    "relation": "以后确认术语。P1 保持未确认。",
    "confirmation": "OPEN"
  }
]
```

## 能力

```json
[
  {
    "id": "instance_profile_schema",
    "requirement": 68,
    "state": "CONTRACT_ONLY",
    "meaning": "形状已写明。没有存储。"
  },
  {
    "id": "two_synthetic_shapes",
    "requirement": 68,
    "state": "CONTRACT_ONLY",
    "meaning": "两家示例的模块选择、路由和术语都已写明，且未装载。"
  },
  {
    "id": "responsibility_mapping",
    "requirement": 67,
    "state": "CONTRACT_ONLY",
    "meaning": "路由状态已定义。没有真实分派。"
  },
  {
    "id": "term_examples",
    "requirement": 52,
    "state": "CONTRACT_ONLY",
    "meaning": "只有未确认示例。"
  },
  {
    "id": "profile_runtime",
    "requirement": 68,
    "state": "UNAVAILABLE",
    "meaning": "本 M0 不持久化。"
  },
  {
    "id": "second_config_center",
    "requirement": 68,
    "state": "UNAVAILABLE",
    "meaning": "明确不建。"
  },
  {
    "id": "formal_dictionary",
    "requirement": 52,
    "state": "UNAVAILABLE",
    "meaning": "确认和正式标准不在本期。"
  },
  {
    "id": "real_customer_profile",
    "requirement": 68,
    "state": "UNAVAILABLE",
    "meaning": "没有真实客户档案。"
  },
  {
    "id": "profile_editor",
    "requirement": 68,
    "state": "UNAVAILABLE",
    "meaning": "P3 编辑不在本期。"
  }
]
```

## 验收用例

```json
[
  {
    "case_id": "P1-L-M0-01-C01",
    "cites": "TC01",
    "applicability": "适用。",
    "official_expectation": "无数据/未接入时返回明确空状态，不能生成真实业务结论",
    "preconditions": "可信企业 tenant_synthetic_a 还没有档案。分类 SYNTHETIC。",
    "action": "get_instance_profile",
    "expected": "NO_PROFILE。不得返回默认全开档案或行业结论。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C02",
    "cites": "TC02",
    "applicability": "适用。",
    "official_expectation": "企业 A 的用户直接引用企业 B 对象 ID，被拒绝且无数据泄露",
    "preconditions": "可信企业是 tenant_synthetic_a，请求携带 tenant_synthetic_b 的档案标识。",
    "action": "get_instance_profile 或 publish_instance_profile",
    "expected": "TENANT_FORBIDDEN。响应没有 B 的名称、路由、术语或修订。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C03",
    "cites": "TC03",
    "applicability": "适用。",
    "official_expectation": "同企业无权岗位不能修改其他部门对象；只读投影不扩大权限",
    "preconditions": "调用者只有读取或预览许可。",
    "action": "publish_instance_profile",
    "expected": "PERMISSION_DENIED，修订不变。读取和预览不授予发布权。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C04",
    "cites": "TC04",
    "applicability": "适用。本 M0 没有缓存或导出实现。",
    "official_expectation": "缓存、文件、任务、会话、审计和导出均不串企业",
    "preconditions": "两家 SYNTHETIC 企业以后都有档案。",
    "action": "读取、预览、发布和以后的投影",
    "expected": "一家的档案、路由和术语不进入另一家的结果。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C05",
    "cites": "TC06",
    "applicability": "适用。",
    "official_expectation": "关闭模块或缺配置时明确拒绝，不静默启用模拟成功",
    "preconditions": "G 报告 L 关闭，或 module_selection 缺键。",
    "action": "任一操作",
    "expected": "MODULE_DISABLED 或 CONFIG_MISSING。不得装成发布成功。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C06",
    "cites": "TC07",
    "applicability": "适用发布。原最低清单未单列，按真实写入规则补上，不新造官方编号。",
    "official_expectation": "同幂等键同载荷重复提交只产生一个逻辑操作；不同载荷为冲突",
    "preconditions": "同一企业、同一 request_key。",
    "action": "publish_instance_profile",
    "expected": "先按共享求值顺序处理未认证、企业隔离、现时权限、模块关闭和端口缺失，这些拒绝不回放旧成功。然后查原键。同摘要的已确认结果不产生第二修订，也不再次消费批准。不同载荷 IDEMPOTENCY_CONFLICT。OUTCOME_UNKNOWN、OUTCOME_PENDING 和 NO_RECORD_YET 都不是换新键重做的许可。新键不绕过 expected_revision。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C07",
    "cites": "TC09",
    "applicability": "适用更新。",
    "official_expectation": "两人同时编辑对象，旧 revision 被拒绝且不覆盖新数据",
    "preconditions": "请求携带旧 expected_revision。",
    "action": "publish_instance_profile，create=false",
    "expected": "STALE_REVISION。当前档案和 revision 不变。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C08",
    "cites": "TC21",
    "applicability": "适用不变量。恢复不由 L 执行。",
    "official_expectation": "从独立备份恢复后，配置、企业范围、关键任务及账本一致",
    "preconditions": "已有发布修订和 canonical_sha256。执行者是 F。",
    "action": "以后由 F 核对",
    "expected": "tenant_id、profile_id、revision 和摘要与发布时一致。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C09",
    "cites": "TC22",
    "applicability": "适用。",
    "official_expectation": "模拟写入执行器/测试身份配置进入生产组合时启动被拒绝",
    "preconditions": "deployment_class=PRODUCTION_CANDIDATE，或生产组合带占位模式、SYNTHETIC 或测试身份。",
    "action": "publish_instance_profile",
    "expected": "P1 返回 PRODUCTION_PROFILE_NOT_IN_P1。以后若允许生产组合，测试身份仍 TEST_IDENTITY_REJECTED。不发布。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C10",
    "cites": "本任务补充，不是新的官方 TC",
    "applicability": "适用。",
    "official_expectation": "缺责任人时待分配，不群发",
    "preconditions": "status=PENDING_ASSIGNMENT 且 principal_ref=null。",
    "action": "publish_instance_profile 后的读取",
    "expected": "路由保持待分配，接收者为空。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C11",
    "cites": "本任务补充，不是新的官方 TC",
    "applicability": "适用。",
    "official_expectation": "未知字段和未确认术语不能写成正式事实",
    "preconditions": "含未定义字段，或 confirmation 不是 EXAMPLE_UNCONFIRMED。",
    "action": "publish_instance_profile",
    "expected": "UNKNOWN_FIELD 或 VALIDATION_FAILED。公开资料保持原标签。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C12",
    "cites": "本任务补充，不是新的官方 TC",
    "applicability": "适用。",
    "official_expectation": "预览和缺 G 端口没有档案副作用",
    "preconditions": "预览，或发布时 G 端口不存在。",
    "action": "preview_instance_profile；publish_instance_profile",
    "expected": "预览不消费批准、不推进修订。持久端口或 G 版本绑定缺失时 DEPENDENCY_UNAVAILABLE。L 仍是实例值权威，不建第二配置中心，也不把正文改存进 G。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C13",
    "cites": "本任务补充，不是新的官方 TC",
    "applicability": "适用。",
    "official_expectation": "两家虚拟企业的模块选择、责任路由和术语示例都具体且不同，本 M0 不装载",
    "preconditions": "对照 schema_examples。不调用发布。",
    "action": "形状核对",
    "expected": "A 为 AGENT_PLACEHOLDER，J=SELECTED，路由 PENDING_ASSIGNMENT 且 principal_ref 为空，术语 sample_term_a 来源 SYNTHETIC。B 为 BOT_PLACEHOLDER，J=NOT_SELECTED，路由 REFERENCE_UNCONFIRMED 且 principal_ref 为 principal_synthetic_b，术语 sample_term_b 来源 PUBLIC_REFERENCE。两家十二个模块键齐全，post_ref 为空。seeded=false。发布前读取仍是 NO_PROFILE。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C14",
    "cites": "本任务补充，不是新的官方 TC",
    "applicability": "适用。",
    "official_expectation": "缺键、null 和空串不能混成同一种省略",
    "preconditions": "tenant_claim、读取用的 profile_id、档案 revision。expected_revision 和 approval_ref 只出现在发布。预览没有 expected_revision。",
    "action": "get_instance_profile；preview_instance_profile；publish_instance_profile",
    "expected": "tenant_claim 和读取用的 profile_id：只有键缺失才走省略规则，null 和空串是 VALIDATION_FAILED。档案 revision 的缺键和空串在三个操作里都是 VALIDATION_FAILED，不是省略。发布创建时档案 revision 与 expected_revision 必须是 null；发布更新时两者必须等于已存储的当前 revision。两者互相不一致是 VALIDATION_FAILED。与已存储当前值不一致是 STALE_REVISION。服务端只在发布成功后写成 1 或 expected_revision+1。调用者不生成新版本。预览没有 expected_revision，不拿档案 revision 与它比较，也不分配新 revision。读取只回显已存储 revision。approval_ref 只属于发布，缺键、null 和空串是 APPROVAL_REJECTED。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-L-M0-01-C15",
    "cites": "本任务补充，不是新的官方 TC",
    "applicability": "适用。",
    "official_expectation": "未知提交不能报发布成功，也不能宣称 revision 不变或提交未发生",
    "preconditions": "approval_ref 已给出，但 C 领取、L 提交或 D 关键审计有一项未知。",
    "action": "publish_instance_profile",
    "expected": "返回 OUTCOME_UNKNOWN。反例是提交已经发生但确认丢失：不得报已发布成功，也不得宣称 revision 不变或提交未发生。保留原 request_key 查证，先复核当前权限，不换新键，不二次领取。结果库暂时没有记录不能证明没有正在提交的请求，不能据此再发一次。明确未提交的拒绝才保证 revision 不变。approval_ref 和 D ALLOW 都不是发布许可。原键已确认成功的重放返回原结果，不产生第二修订，也不再次消费批准。L 不自建消费账。事务协议仍是 OPEN-L-COMMIT，未确认前默认拒绝。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  }
]
```

## 开放问题

```json
[
  {
    "id": "OPEN-L-G-PORT",
    "topic": "持久公开端口和 G/L 版本绑定。未会签前相关写默认拒绝。G 不接过企业实例值。",
    "state": "OPEN",
    "blocking_for_persistence": true
  },
  {
    "id": "OPEN-L-G-SWITCH",
    "topic": "平台开关与 SELECTED 的合成",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-D-ACTION",
    "topic": "三个 l.profile 动作名",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-D-PRINCIPAL",
    "topic": "principal_ref 字段形式",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-D-AUDIT",
    "topic": "发布审计字段",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-C-APPROVAL",
    "topic": "approval_ref 字段形式。引用本身不是消费证明。",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-C-CLAIM",
    "topic": "C 的一次性领取和消费协议。未会签前发布写默认拒绝。",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-COMMIT",
    "topic": "L 实例提交、C 领取和 D 关键审计的一致提交与未知结果。未确认不得报已发布。",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-J-POST",
    "topic": "post_ref 解析",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-B-MODE",
    "topic": "B 是否接受两个占位枚举",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-I-TERM",
    "topic": "I 的确认词汇",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-A-FIELDS",
    "topic": "A 读取哪些字段",
    "state": "OPEN"
  },
  {
    "id": "OPEN-L-F-DIGEST",
    "topic": "F 是否以 canonical_sha256 核对",
    "state": "OPEN"
  }
]
```

第 57 项保持 REMOVED。全部用例结果为 NOT_RUN。当前调用结果为 CAPABILITY_UNAVAILABLE。
