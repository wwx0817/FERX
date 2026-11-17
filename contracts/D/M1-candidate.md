# D 完整M1候选接口（离线WIP）

不改原批准M0和S1字节。新增SecurityApplication是内部候选端口，默认没有身份/权限/仓储/C/L提供方，返回UNAVAILABLE；仅显式DEV/UNIT_TESTS工厂允许模拟调用。所有成功输出SYNTHETIC、runtime_authorization=false。原公开manifest仍OFF/CONTRACT_ONLY；不能以内部候选端口自行启用产品。

十操作：verify_identity复用CX-02；authorize_action复用精确S1规则；revise_security_principal、revise_role_grants、append_audit、query_audit、record_change新增事务端口；validate_approval_binding、validate_secret_reference、evaluate_data_release只校验可信端口引用/元数据，不能领取C、解密凭证或发送数据。请求schema见M1-candidate.schema.json。

管理请求的身份材料仅进入IdentityApplication，不传权限/配置/C/L提供方。身份上下文由当前目录验证获得，不能信客户端tenant/principal。ManagementCommand只含白名单业务字段。当前管理许可精确绑定主体/企业/动作/对象/摘要/id/policy版本与批准变更引用；授权先于请求账本。每份grant单独覆盖所有字段，不合并grant扩大权限；创建主体不赋自动超级权限。

CREATE逻辑目标为企业内create_ref，内部UUID由D生成；PATCH/REVOKE为同企业UUID。账本键(tenant,operation,UUIDkey)，不可变绑定canonical_target与规范化摘要。同键同载荷且当前身份/权限有效，返回原revision/audit_ref；新键缺revision=428、旧值=412、改载荷或对象=409。UNKNOWN不返回完成ID，不允许换新键盲写。撤销/策略版本改变先拒绝，再查询旧回执。规范化版本D-CANONICAL-JSON-v1-PROPOSED尚待C会签，不能成为实际审批摘要。

审计event_id外层与事件体一致，entity_id显式可空；payload仅摘要/reason/change/attempt引用，拒绝任意附加字段。追加审计/变更和请求账本与业务记录共用一个事务Session，退出事务确认提交后才返回完成。审计失败回滚；提交确认异常RESULT_UNKNOWN。查询有界UUID游标且企业限定，失败503而非伪造空结果。TENANT变更记录可模拟；PLATFORM无独立可信上下文，默认UNAVAILABLE。

C审批只读绑定复验执行人/真实USER批准人/现时权限/状态/期限/动作字段资源及版本，不消费、不授予写许可。秘密引用仅接受dref:UUIDv4元数据，检查企业/用途/主体/版本/撤销/期限，不返回值。出域只返回明确非秘密字段及脱敏指令，完整服务端字段分类必填；已知秘密别名和SECRET分类即使列入allowlist也拒绝。无实际出域能力。

2026-10-06自检返修：管理/角色/策略及回执读取严格核对返回tenant、查找主体/目标ID或create_ref，当前主体类型/部门也须一致。AuditRecord摘要必须由event正文重算，仓储行与正文及查询条件有界核对。append_audit/record_change提交确认异常返回已有MutationReceipt(status=UNKNOWN, data_kind=SYNTHETIC)，全部resource_id/revision/audit_ref为空；保留原event_id/change_id恢复，不能把它当确定未写。确定执行/审计失败仍AUDIT_UNAVAILABLE。候选内部接口、未变原M0/S1、真实PG/装配NOT_RUN。

SR-D-05：只校验本次新指派的role_ids是否存在/现时未撤销；主体已有停用角色不妨碍REVOKE或无关PATCH。不会复活已撤销角色或刷新grant，后续授权仍默认拒绝。
