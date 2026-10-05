# F 运维监测候选契约

版本 `0.1.0-proposed`，status=`DRAFT`，phase=`P1`，task_id=`P1-F-M0-01`，owner_epoch=1。这是候选契约，不是实现，也不是放行。

## 范围

```json
{
  "summary": "活性与业务就绪分开，依赖状态、带分母的基础指标、三层本地诊断、备份引用、恢复核对、升级回滚规则和工程基线字段。",
  "in_scope": [
    "liveness 不等于 business_readiness",
    "单依赖失败不改写其他条目",
    "诊断脱敏和三层权限",
    "向 A、D、G、L 要引用，不读他们的表"
  ],
  "phase_limit": "恢复演练归 P1-F-M2。升级回滚执行归 M3。远程维护没有会话。",
  "runtime": "当前调用结果都是 CAPABILITY_UNAVAILABLE。"
}
```

## 非目标

- 把公共健康接口当成 F 已实现
- 创建远程会话、运维 GUI 或第十三个模块
- 在 M0 或 M1 写备份、做恢复演练或执行升级
- 复制 A 的行、D 的审计或 G/L 的配置正文
- 另建成本账或权威审计
- 测量客户网络、真实模型或云电脑
- 把公共探针库宣称为产品沙箱
- 承诺客户 RPO/RTO
- 删除需求 27、28、49、50、77；27 仍归 A
- 原需求 57（REMOVED）
- 写 M1 代码或修改已批准的 A/D/E

## 原需求映射

```json
[
  {
    "id": 23,
    "name": "运行指标监测",
    "p1": "基础指标",
    "later": "P2 Agent/Bot 指标；P3 展示"
  },
  {
    "id": 25,
    "name": "网络监测",
    "p1": "已有依赖检查",
    "later": "客户网络未测则 NOT_CHECKED"
  },
  {
    "id": 26,
    "name": "系统健康监测",
    "p1": "后台健康",
    "later": "P2 模型/云电脑；P3 状态"
  },
  {
    "id": 27,
    "name": "备份清单",
    "owner": "A",
    "f_relation": "不放入 F.requirements。F 只编排 A 已定义的清单引用"
  },
  {
    "id": 28,
    "name": "灾难恢复",
    "p1": "核对规则",
    "later": "演练不在 M1；客户 RPO/RTO 未定"
  },
  {
    "id": 37,
    "name": "远程状态监测",
    "p1": "接口占位",
    "later": "P2 测试实例；P3 页面"
  },
  {
    "id": 38,
    "name": "远程诊断",
    "p1": "本地诊断规则",
    "later": "P2 远程路径"
  },
  {
    "id": 39,
    "name": "远程维护",
    "p1": "只留接口",
    "later": "P2 测试环境；P3 操作"
  },
  {
    "id": 40,
    "name": "远程权限分层",
    "p1": "遥测、诊断、维护",
    "later": "远程启用时实测"
  },
  {
    "id": 41,
    "name": "远程诊断包",
    "p1": "本地包规则",
    "later": "P3 下载"
  },
  {
    "id": 49,
    "name": "Sandbox测试环境",
    "p1": "不把公共探针库当成产品沙箱",
    "later": "P2 模型/连接器/云电脑沙箱"
  },
  {
    "id": 50,
    "name": "升级与回滚",
    "p1": "拒绝任意热替换",
    "later": "执行归 M3"
  },
  {
    "id": 77,
    "name": "上线基线与验收",
    "p1": "工程基线字段",
    "later": "客户前后比较 DEFERRED"
  }
]
```

## 共享语义

```json
{
  "liveness_is_not_readiness": true,
  "permission_layers": [
    "f.telemetry.read",
    "f.diagnostic.export",
    "f.maintenance.invoke"
  ],
  "layer_rule": "低层许可不包含高层动作。",
  "measurement_rule": "没有测量时 source=NOT_MEASURED，分子为 null。",
  "scaffold_health": "公共健康接口只是进程探针。",
  "backup_execution": "P1-F-M2",
  "upgrade_execution": "M3"
}
```

## 操作

### get_liveness

报告 F 是否在响应。活性不是业务就绪。

```json
{
  "name": "get_liveness",
  "purpose": "报告 F 是否在响应。活性不是业务就绪。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。公共脚手架健康接口不是本操作。",
    "later_shape": {
      "alive": "boolean",
      "checked_at": "UTC",
      "business_ready_included": false
    }
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "可信范围",
    "object": "f.liveness",
    "action": "f.telemetry.read",
    "decision": "D ALLOW"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "只读。"
  },
  "revision": {
    "mode": "NOT_APPLICABLE",
    "reason": "不推进业务修订。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "不消费批准。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### get_business_readiness

报告业务就绪和原因枚举。

```json
{
  "name": "get_business_readiness",
  "purpose": "报告业务就绪和原因枚举。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。",
    "later_shape": {
      "business_ready": "boolean",
      "reasons": [
        "MODULE_DISABLED",
        "CONFIG_MISSING",
        "DEPENDENCY_UNAVAILABLE",
        "DEPENDENCY_DEGRADED",
        "REQUIRED_CHECK_NOT_RUN",
        "TEST_IDENTITY_IN_PRODUCTION",
        "AUDIT_UNWRITABLE"
      ]
    },
    "rule": "原因非空则 business_ready=false。未测的必查项是 REQUIRED_CHECK_NOT_RUN，不是健康。alive=true 不能单独让 business_ready=true。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "CONFIG_MISSING",
      "when": "判断就绪所需的配置引用缺失。"
    },
    {
      "code": "DEPENDENCY_UNAVAILABLE",
      "when": "被点名的端口不能回答。不得写成健康。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "可信范围",
    "object": "f.readiness",
    "action": "f.telemetry.read",
    "decision": "D ALLOW。原因只回枚举。"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "只读。"
  },
  "revision": {
    "mode": "NOT_APPLICABLE",
    "reason": "不推进修订。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "不消费批准。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### get_dependency_status

按依赖分别给状态。一条失败不改写其他条目。

```json
{
  "name": "get_dependency_status",
  "purpose": "按依赖分别给状态。一条失败不改写其他条目。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。",
    "status_enum": [
      "UP",
      "DEGRADED",
      "UNAVAILABLE",
      "NOT_CHECKED"
    ],
    "network_rule": "P1 只检查已声明端口。客户网络保持 NOT_CHECKED。",
    "isolation_rule": "一个连接器超时只标记该条。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "CONFIG_MISSING",
      "when": "判断就绪所需的配置引用缺失。"
    },
    {
      "code": "DEPENDENCY_UNAVAILABLE",
      "when": "被点名的端口不能回答。不得写成健康。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "可信范围",
    "object": "f.dependency_status",
    "action": "f.telemetry.read",
    "decision": "D ALLOW"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "只读。"
  },
  "revision": {
    "mode": "NOT_APPLICABLE",
    "reason": "不推进修订。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "不消费批准。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### get_basic_metrics

返回带分母和来源的基础指标。

```json
{
  "name": "get_basic_metrics",
  "purpose": "返回带分母和来源的基础指标。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。",
    "point": {
      "metric_id": "string",
      "numerator": "number|null",
      "denominator": "number|null",
      "source": [
        "NOT_MEASURED",
        "SIMULATED",
        "SYNTHETIC"
      ],
      "window": "UTC 区间"
    },
    "rule": "NOT_MEASURED 的分子必须为 null。P1 不含 Agent/Bot 指标，也不另建成本账。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "可信范围",
    "object": "f.metrics",
    "action": "f.telemetry.read",
    "decision": "D ALLOW"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "只读。"
  },
  "revision": {
    "mode": "NOT_APPLICABLE",
    "reason": "不推进修订。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "不消费批准。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### build_local_diagnostic_package

组装本地诊断包。三层许可分开。

```json
{
  "name": "build_local_diagnostic_package",
  "purpose": "组装本地诊断包。三层许可分开。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    },
    "layer": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "TELEMETRY",
        "DIAGNOSTIC",
        "MAINTENANCE"
      ]
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。不生成包，不创建远程会话。",
    "later_shape": "时间、企业、事件码、已脱敏细节。",
    "redaction": "密码、令牌、连接串和未经许可的完整客户原文不得出现。不能证明时 DIAGNOSTIC_UNSAFE。",
    "maintenance_rule": "MAINTENANCE 在远程能力获准前仍是 CAPABILITY_UNAVAILABLE，即使已有许可。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "DIAGNOSTIC_UNSAFE",
      "when": "不能证明已去掉秘密或完整客户原文。不输出字节。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "可信 tenant_id",
    "object": "f.diagnostic_package",
    "action": "TELEMETRY 用 f.telemetry.read；DIAGNOSTIC 用 f.diagnostic.export；MAINTENANCE 用 f.maintenance.invoke",
    "decision": "D ALLOW 只覆盖所请求层级。"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "不改业务数据。失败不留半包。"
  },
  "revision": {
    "mode": "NOT_APPLICABLE",
    "reason": "不推进业务修订。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "本 M0 不执行维护动作，不消费 C 的批准。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### describe_remote_maintenance_port

描述远程状态、远程诊断和远程维护的占位。

```json
{
  "name": "describe_remote_maintenance_port",
  "purpose": "描述远程状态、远程诊断和远程维护的占位。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。",
    "later_shape": {
      "remote_status": "UNAVAILABLE",
      "remote_diagnosis": "UNAVAILABLE",
      "remote_maintenance": "UNAVAILABLE",
      "session_id": null
    },
    "rule": "P1 不连接测试实例，不开会话，不做运维页面。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "可信范围",
    "object": "f.remote_port",
    "action": "f.maintenance.invoke",
    "decision": "有权也不产生会话。"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "无副作用。"
  },
  "revision": {
    "mode": "NOT_APPLICABLE",
    "reason": "不推进修订。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "没有维护动作，不消费批准。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### collect_owner_backup_scope

向归属方收集清单引用。不读他们的表，本里程碑不写备份文件。

```json
{
  "name": "collect_owner_backup_scope",
  "purpose": "向归属方收集清单引用。不读他们的表，本里程碑不写备份文件。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。",
    "later_shape": {
      "entries": [
        "owner",
        "manifest_ref",
        "revision",
        "checksum",
        "checksum_algorithm"
      ],
      "owners": [
        "A",
        "D",
        "G",
        "L"
      ]
    },
    "a_boundary": "A 的条目来自已批准的 prepare_backup_manifest。需求 27 的资产清单归 A。",
    "incomplete": "缺任一归属方则 MANIFEST_INCOMPLETE。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "DEPENDENCY_UNAVAILABLE",
      "when": "被点名的端口不能回答。不得写成健康。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "MANIFEST_INCOMPLETE",
      "when": "任一归属方没有完整清单引用。不把部分范围写成备份成功。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "与 A 的 ENTERPRISE/PLATFORM 规则相同",
    "object": "f.backup_scope",
    "action": "f.maintenance.invoke",
    "decision": "D ALLOW 也不写备份文件。"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "M0 和 M1 不产生备份对象。"
  },
  "revision": {
    "mode": "ECHO_KNOWN",
    "reason": "只回显归属方给出的 revision。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "收集引用不是恢复执行。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### describe_restore_acceptance

固定恢复后要核对的项目。调用本身不执行恢复。

```json
{
  "name": "describe_restore_acceptance",
  "purpose": "固定恢复后要核对的项目。调用本身不执行恢复。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。把本操作当执行时返回 RESTORE_NOT_IN_MILESTONE。",
    "checks": [
      "企业或平台范围与备份时一致",
      "L 的 profile_id、revision、canonical_sha256 一致",
      "A 清单的 revision 和 checksum 一致",
      "D 的审计头引用仍可核对，F 不复制审计表",
      "G 的配置修订引用一致",
      "不声明客户 RPO/RTO"
    ],
    "milestone": "实际演练归以后的 P1-F-M2，不由 M1 冒充。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "RESTORE_NOT_IN_MILESTONE",
      "when": "本 M0 和 M1 都不执行恢复。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "可信范围",
    "object": "f.restore_acceptance",
    "action": "f.maintenance.invoke",
    "decision": "D ALLOW 也不执行恢复。"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "不执行。"
  },
  "revision": {
    "mode": "NOT_APPLICABLE",
    "reason": "不改修订。"
  },
  "approval_binding": {
    "mode": "NOT_THIS_OPERATION",
    "reason": "真正恢复若获准，必须另有 C 的一次性批准。本操作不领取。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### record_engineering_baseline

规定工程基线记录的字段。客户部署前后比较保持延期。

```json
{
  "name": "record_engineering_baseline",
  "purpose": "规定工程基线记录的字段。客户部署前后比较保持延期。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    },
    "descriptor": {
      "baseline_id": "UUIDv4",
      "source_commit": "40 位小写十六进制",
      "contract_versions": "模块到契约版本",
      "data_class": [
        "SYNTHETIC_ENGINEERING",
        "CUSTOMER_COMPARISON_DEFERRED"
      ]
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。本文件不是一条已记录基线。",
    "rule": "CUSTOMER_COMPARISON_DEFERRED 不能写成已与客户现场比较。记录基线不是里程碑批准。"
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "工程记录使用平台上下文",
    "object": "f.engineering_baseline",
    "action": "f.maintenance.invoke",
    "decision": "D ALLOW 后才允许以后写入。"
  },
  "idempotency": {
    "mode": "BASELINE_ID",
    "reason": "同一标识和同一规范描述只保留一条。不同描述为冲突。本 M0 不写。"
  },
  "revision": {
    "mode": "NOT_BUSINESS_REVISION",
    "reason": "基线标识不是业务 revision。"
  },
  "approval_binding": {
    "mode": "NOT_APPLICABLE",
    "reason": "不是业务单据批准。"
  },
  "capability": "CONTRACT_ONLY",
  "m0_result": "CAPABILITY_UNAVAILABLE",
  "runtime_result": "NOT_RUN"
}
```

### describe_upgrade_rollback_policy

固定升级和回滚的拒绝规则。不执行升级。

```json
{
  "name": "describe_upgrade_rollback_policy",
  "purpose": "固定升级和回滚的拒绝规则。不执行升级。",
  "input": {
    "trusted_context": "企业、调用者和动作许可只来自 D。请求体不能提权。",
    "tenant_claim": {
      "type": "string|null",
      "required": true,
      "nullable": true,
      "rule": "给出时必须等于可信 tenant_id，否则 TENANT_FORBIDDEN。"
    },
    "scope_kind": {
      "type": "string",
      "required": true,
      "nullable": false,
      "enum": [
        "ENTERPRISE",
        "PLATFORM"
      ],
      "rule": "PLATFORM 只能来自服务端已验证的平台上下文。"
    }
  },
  "output": {
    "m0_result": "CAPABILITY_UNAVAILABLE。执行请求返回 UPGRADE_NOT_IN_MILESTONE。",
    "rules": [
      "不承诺任意模块热替换",
      "compatible_sets 为空表示没有获准组合，不是允许任意组合",
      "回滚只能指向已记录的工程基线",
      "执行归 M3"
    ]
  },
  "errors": [
    {
      "code": "UNAUTHENTICATED",
      "when": "没有 D 的可信上下文。"
    },
    {
      "code": "TENANT_FORBIDDEN",
      "when": "企业不一致或对象属于另一企业。不返回对方诊断字节。"
    },
    {
      "code": "PERMISSION_DENIED",
      "when": "D 未允许该层动作。遥测权不升为诊断权或维护权。企业身份不能升成平台范围。"
    },
    {
      "code": "MODULE_DISABLED",
      "when": "模块 F 关闭。不得改报为健康或业务可用。"
    },
    {
      "code": "CAPABILITY_UNAVAILABLE",
      "when": "操作尚未获准实现。恢复演练和升级执行不在本里程碑。"
    },
    {
      "code": "UPGRADE_NOT_IN_MILESTONE",
      "when": "升级和回滚执行归 M3。"
    },
    {
      "code": "VALIDATION_FAILED",
      "when": "范围、层级或指标形状不合法。"
    }
  ],
  "permissions": {
    "enterprise": "平台上下文",
    "object": "f.upgrade_policy",
    "action": "f.maintenance.invoke",
    "decision": "有权也不在本里程碑执行。"
  },
  "idempotency": {
    "mode": "NOT_APPLICABLE",
    "reason": "不执行。"
  },
  "revision": {
    "mode": "NOT_APPLICABLE",
    "reason": "不改修订。"
  },
  "approval_binding": {
    "mode": "NOT_THIS_OPERATION",
    "reason": "真正升级若获准再绑批准。本操作不领取。"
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
    "seeded": false,
    "customer_text_embedded": false
  },
  "owns": [
    "健康、依赖、指标和诊断包语义",
    "备份编排引用和恢复核对项",
    "工程基线字段",
    "升级拒绝规则"
  ],
  "does_not_own": [
    "A 的资产",
    "D 的审计和秘密",
    "G 的配置机制",
    "L 的档案正文",
    "E 的连接会话",
    "B 的用量权威",
    "C 的在途任务"
  ],
  "record_boundary": "本 M0 不建表、不写备份文件、不写诊断文件。"
}
```

## 依赖说明

```json
"dependencies 是装配注入端口。端口缺失不阻止登记，对应操作返回 DEPENDENCY_UNAVAILABLE。B 的用量和 C 的在途核对不是 P1 初始化边。若以后 G 的契约把 F 写成 G 的初始化依赖，图要重开。"
```

## 装配依赖

```json
[
  "A",
  "D",
  "E",
  "G",
  "L"
]
```

## 提供方

```json
[
  {
    "module": "A",
    "use": "prepare_backup_manifest 引用",
    "status": "OPEN"
  },
  {
    "module": "D",
    "use": "三层许可、审计可写信号、审计头引用",
    "status": "OPEN"
  },
  {
    "module": "E",
    "use": "单条连接状态",
    "status": "OPEN"
  },
  {
    "module": "G",
    "use": "模块开关和配置修订引用",
    "status": "OPEN"
  },
  {
    "module": "L",
    "use": "档案标识、修订和摘要",
    "status": "OPEN"
  }
]
```

## 调用方

```json
[
  {
    "module_id": "H",
    "relation": "P3 才可能有运维页面。P1 没有这个调用方，页面也不能直连数据库。",
    "confirmation": "OPEN"
  }
]
```

## 能力

```json
[
  {
    "id": "liveness_contract",
    "requirement": 26,
    "state": "CONTRACT_ONLY",
    "meaning": "只规定活性与就绪不同。"
  },
  {
    "id": "basic_metrics_contract",
    "requirement": 23,
    "state": "CONTRACT_ONLY",
    "meaning": "指标要有分母和来源。"
  },
  {
    "id": "dependency_checks",
    "requirement": 25,
    "state": "CONTRACT_ONLY",
    "meaning": "客户网络保持 NOT_CHECKED。"
  },
  {
    "id": "local_diagnostic_contract",
    "requirement": 38,
    "state": "CONTRACT_ONLY",
    "meaning": "只有规则，没有生成器。"
  },
  {
    "id": "permission_layers",
    "requirement": 40,
    "state": "CONTRACT_ONLY",
    "meaning": "三层动作已命名，D 未会签。"
  },
  {
    "id": "diagnostic_package_contract",
    "requirement": 41,
    "state": "CONTRACT_ONLY",
    "meaning": "不安全就不发字节。"
  },
  {
    "id": "backup_scope_contract",
    "requirement": 28,
    "state": "CONTRACT_ONLY",
    "meaning": "只规定引用和核对。"
  },
  {
    "id": "restore_execution",
    "requirement": 28,
    "state": "UNAVAILABLE",
    "meaning": "演练归 P1-F-M2。"
  },
  {
    "id": "upgrade_execution",
    "requirement": 50,
    "state": "UNAVAILABLE",
    "meaning": "执行归 M3。"
  },
  {
    "id": "remote_ports",
    "requirement": 37,
    "state": "UNAVAILABLE",
    "meaning": "无会话。"
  },
  {
    "id": "product_sandbox",
    "requirement": 49,
    "state": "UNAVAILABLE",
    "meaning": "不创建数据库。"
  },
  {
    "id": "customer_baseline_comparison",
    "requirement": 77,
    "state": "UNAVAILABLE",
    "meaning": "客户比较 DEFERRED。"
  },
  {
    "id": "agent_or_model_metrics",
    "requirement": 23,
    "state": "UNAVAILABLE",
    "meaning": "留到 P2。"
  }
]
```

## 验收用例

```json
[
  {
    "case_id": "P1-F-M0-01-C01",
    "cites": "TC01",
    "applicability": "适用。",
    "official_expectation": "无数据/未接入时返回明确空状态，不能生成真实业务结论",
    "preconditions": "某依赖没有端口。",
    "action": "get_dependency_status 或 get_basic_metrics",
    "expected": "状态是 UNAVAILABLE 或 NOT_CHECKED，不是 UP。未测量指标分子为 null，不是 0。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C02",
    "cites": "TC02",
    "applicability": "适用。",
    "official_expectation": "企业 A 的用户直接引用企业 B 对象 ID，被拒绝且无数据泄露",
    "preconditions": "可信企业 A 请求企业 B 的诊断包。",
    "action": "build_local_diagnostic_package",
    "expected": "TENANT_FORBIDDEN，没有 B 的字节。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C03",
    "cites": "TC04",
    "applicability": "适用。本 M0 没有导出文件。",
    "official_expectation": "缓存、文件、任务、会话、审计和导出均不串企业",
    "preconditions": "两家企业以后都请求诊断。",
    "action": "诊断包和指标",
    "expected": "结果只含请求范围的企业。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C04",
    "cites": "TC06",
    "applicability": "适用。",
    "official_expectation": "关闭模块或缺配置时明确拒绝，不静默启用模拟成功",
    "preconditions": "F 关闭或缺配置。",
    "action": "get_business_readiness",
    "expected": "MODULE_DISABLED 或 CONFIG_MISSING。business_ready 不得为真。公共活性接口不能代替。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C05",
    "cites": "TC17",
    "applicability": "适用。F 不拥有审计账。",
    "official_expectation": "数据库/审计不可写时阻止新关键动作，恢复后不丢执行证据",
    "preconditions": "D 报告审计不可写。",
    "action": "get_business_readiness",
    "expected": "reasons 含 AUDIT_UNWRITABLE，business_ready=false。F 不新造审计，也不声称旧证据已保存或已删除。阻断新动作的权威仍是 D 和 C。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C06",
    "cites": "TC18",
    "applicability": "适用。",
    "official_expectation": "一个连接器持续超时，其他模块仍可在声明范围运行",
    "preconditions": "一条 E 连接超时，A 的端口仍可回答。",
    "action": "get_dependency_status",
    "expected": "该连接器为 DEGRADED 或 UNAVAILABLE。其他条目保持各自状态。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C07",
    "cites": "TC19",
    "applicability": "适用。",
    "official_expectation": "日志/诊断包不含密码、令牌及未经许可完整客户原文",
    "preconditions": "内容含令牌，或不能证明已脱敏。",
    "action": "build_local_diagnostic_package",
    "expected": "不能证明则 DIAGNOSTIC_UNSAFE，不输出字节。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C08",
    "cites": "TC20",
    "applicability": "本任务没有迁移。执行不适用，不记通过。",
    "official_expectation": "空库建立和上一阶段数据升级均通过约束/业务校验",
    "preconditions": "database_scope=NONE。",
    "action": "无迁移",
    "expected": "不建库、不升级。公共探针库和静态检查都不是 TC20 通过。以后若有表，再验证空库和升级。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C09",
    "cites": "TC21",
    "applicability": "适用不变量。执行不在 M0 或 M1。",
    "official_expectation": "从独立备份恢复后，配置、企业范围、关键任务及账本一致",
    "preconditions": "已有各归属方引用。",
    "action": "describe_restore_acceptance",
    "expected": "只返回核对项。执行恢复返回 RESTORE_NOT_IN_MILESTONE。演练归 P1-F-M2。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C10",
    "cites": "TC22",
    "applicability": "适用。",
    "official_expectation": "模拟写入执行器/测试身份配置进入生产组合时启动被拒绝",
    "preconditions": "生产组合标记含模拟执行器或测试身份。",
    "action": "get_business_readiness",
    "expected": "business_ready=false，原因 TEST_IDENTITY_IN_PRODUCTION。不启动维护会话。进程启动拒绝还要与 G 会签，见 OPEN-F-BOOT。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C11",
    "cites": "TC33",
    "applicability": "适用机制。客户现场验证延期。",
    "official_expectation": "FERX/模型/云电脑不可用时能回原系统工作，并能核对在途请求",
    "preconditions": "F 或 FERX 进程不可用。",
    "action": "无 F 调用",
    "expected": "客户仍可直接使用原系统。F 不把自身不可用写成原系统故障。在途核对归 C 和 E。客户验证 DEFERRED。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C12",
    "cites": "本任务补充，不是新的官方 TC",
    "applicability": "适用。",
    "official_expectation": "三层权限不提升，远程端口不建会话",
    "preconditions": "只有遥测权，或请求远程维护。",
    "action": "build_local_diagnostic_package；describe_remote_maintenance_port",
    "expected": "诊断或维护在无权时 PERMISSION_DENIED。远程端口不产生 session_id。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  },
  {
    "case_id": "P1-F-M0-01-C13",
    "cites": "本任务补充，不是新的官方 TC",
    "applicability": "适用。",
    "official_expectation": "备份范围不收走其他模块的行",
    "preconditions": "A、D、G 或 L 的清单引用缺失。",
    "action": "collect_owner_backup_scope",
    "expected": "MANIFEST_INCOMPLETE。结果没有其他模块的业务行。",
    "later_verification": "行为留到该能力获准实现的后续里程碑。本 M0 不运行，不把契约文字记成 PASS。",
    "result": "NOT_RUN"
  }
]
```

## 开放问题

```json
[
  {
    "id": "OPEN-F-D-ACTION",
    "topic": "三个动作名与 D 会签",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-D-AUDIT-REF",
    "topic": "审计头引用",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-A-MANIFEST",
    "topic": "A 对 F 调用清单的会签",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-E-STATUS",
    "topic": "E 状态如何映射四值",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-G-SWITCH",
    "topic": "G 的开关和修订引用",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-L-DIGEST",
    "topic": "是否核对 L 的摘要",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-BOOT",
    "topic": "谁拒绝带测试身份的进程启动",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-REDACTION",
    "topic": "脱敏算法未定前只拒绝不安全的包",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-C-INFLIGHT",
    "topic": "在途核对留在 C 和 E",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-RPO",
    "topic": "客户 RPO/RTO 未定",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-NETWORK",
    "topic": "未选客户网络路径",
    "state": "OPEN"
  },
  {
    "id": "OPEN-F-G-CYCLE",
    "topic": "G 若反向依赖 F，初始化图重开",
    "state": "OPEN"
  }
]
```

第 57 项保持 REMOVED。全部用例结果为 NOT_RUN。当前调用结果为 CAPABILITY_UNAVAILABLE。
