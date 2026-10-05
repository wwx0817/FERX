# Codex：公共前置同任务返修（R1）

2026-10-05；P1-COMMON-M0-01；owner_epoch=2；CHANGES_REQUIRED。用户亲自转发；统领没有代写代码或启动模型。

## 当前入口与范围

工作区：/home/bbj/文档/ChatGPT/FERX工程/workspaces/codex

TASK：/home/bbj/文档/ChatGPT/FERX工程/workspaces/codex/TASK.md

原base：25999b40ed577e3c28ea8dd833314f3c3447dddc。保留原公共source a5083c2bbf4b6e7107d31c12ad12b79b57b6830f、旧失败、完整T03/bundle/日志，当前已经切回 codex/kickoff-20261005/codex/common-m0。同作者、同任期，不reset/amend，不重做已审G契约。公共返修已READY，不等再次宣布。

原09-T01白名单不变，只新增 **tests/test_registry.py**。用户已明确答复“批准，仅增加这个测试文件”；公共白名单登记已同步TASK/BASELINE/RUNTIME_POLICY。COMMON_PATHS等新实现的检查常量也必须承认此获批路径。主工程/.control/shared/bootstrap/业务/迁移/pyproject/锁文件仍只读。产品及任务Git通过主工程已安装的ferx_sandbox.py codex，未审的候选工具不能自行安装/apply。

## 必须关闭的问题

### COMMON-01：真正M1实现会被旧测试挡住

位置：tests/test_registry.py:14，断言所有十二模块都必须CONTRACT_ONLY。

统领仅在私有测试clone把G manifest.capability_state由CONTRACT_ONLY改为IMPLEMENTED_REAL：ruff/mypy仍通过，pytest实际109通过、1失败，失败正是该全体断言。原source未改。这说明110项在全M0基线通过，不能证明门禁能支持真正的M1。

改为按真实阶段/契约/能力核对的测试，保留十二模块、无冒充实现和诚实能力的约束。必须覆盖合法M1已实现、未实现M0不得虚报、错误manifest/契约绑定。不得删除测试、跳过整个测试文件、缩小质量检查范围或靠把真实实现继续标CONTRACT_ONLY过关。用实际完整manifest/契约形状执行质量入口；fixture必须标明不是产品业务证据。

### COMMON-02：启用字段与真实manifest不一致

位置：source a5083c2 中 scripts/ferx_merge.py:257；读取manifest.get("enabled")。现有ModuleManifest字段是enabled_by_default，不存在enabled。

统领用完整现有manifest形状构造UNAVAILABLE + enabled_by_default=true、契约也UNAVAILABLE，verify_contract实际接受了它（仅helper反例，不冒称全门禁已绕过）。修复读取与验证真实字段；未知/不合法字段不得按默认false掩盖；保留模块/版本/阶段/能力/Open约束。增加基于真实schema的合法/拒绝反例，不再用缺name/version/dependencies/disabled_behavior的精简manifest冒充真实集成。

### COMMON-03：实际任务记录被默默忽略

实际控制与BASELINE使用per_task_records；新代码registered_task/current_task/merge只读task_records。对实际记录调用current_task返回None，显式选择COMMON则报“Task is not registered for this seat”，继而可能按legacy联合白名单处理。

兼容/严格规范化当前实际记录，或提出由统领执行的明确控制格式迁移方案；作者不得写控制文件。存在本批多任务记录时不得静默退回联合白名单。使用无秘密的实际任务快照核对TASK/BASELINE、任期、分支、冻结和路径；证明冻结G仍能做COMMON、冻结COMMON仍可做获准G、返修只恢复原范围，所有错误/不完整记录拒绝。真实Bubblewrap选择范围/越界拒写和桌面普通保护要有实际执行证据，不能只测试生成的命令数组；未执行仍写NOT_RUN。

### COMMON-04：串行合并后的作者基线与目标基线要能保全核准

目前delivery_task要求record.base_commit等于spec.base_commit，prepare又要求它等于当前main；同批作者base固定，第一份合入后main已经不同。不要要求覆盖原T03来把作者base伪改为当前main。

在原公共范围内明确并实测受控前向整合路径：保留author_base/source/原bundle，另记录统领target/integrated_source/candidate和控制版本；三个产品blob必须与作者原字节相同。可采用明确的统领重新登记集成记录方案，不能由作者更新控制。测试两份同base交付串行合并、main随后变化旧T04被拒、重新prepare准确新候选可核准。未审作者代码不可自行引导入库。

## 保留成果、交付和停止点

已核原bundle、11文件范围、摘要/日志一致，隔离Linux源检查110通过；真实DB/迁移/跨机和公共独立尚未运行。这些成果和失败均保留，不从零重写。DB准入的受控摘要/受限角色检查、独立绑定、main失败保全、M0三文件边界继续有效。

逐问题写预期→实际→证据；同任务分支提交新source，T03.md/json、UTC起止、实际解释器、前后文件/日志摘要和新bundle写/output。明确旧19基线测试与新增/调整测试实际计数，不能沿用旧110。完成停写，申请REVIEW_CURRENT_MILESTONE。之后仍需真实非Codex独立复核、受控公共入库和main复验，不自动开始M1。

G-M0原source f9c385d5bd3ec05f9413b4469726ef3a0ef6390b目前WAITING_DEPENDENCY，产品只读，无统领返修要求。只等待Grok准确独立报告。
