# 公共前置 R1：预期、实际与证据

2026-10-05；P1-COMMON-M0-01；原 base/epoch 2 不变，原 source a5083c2 与旧交付保全。候选未自行安装，不作作者自批。精确新 source 和输出摘要见本轮 T03。

| 问题 | 预期 | 实际实现/检查 | 原始证据 |
|---|---|---|---|
| COMMON-01 | 十二模块保留；合法 M1 可过，M0 虚报拒绝 | registry 与实际阶段/契约能力绑定；完整 G/D M1 REAL+默认启用样本走全质量入口通过；M0 虚报拒绝 | 最新统一包 quality-scenarios-final；前轮 quality-scenarios/r2/final 全部保留 |
| COMMON-02 | enabled_by_default 与真实 schema 严格核对 | 真实 ModuleManifest strict 解析；未知/缺失字段、错误版本/模块/阶段/布尔、无能力默认启用、缺 OPEN 关闭声明均拒绝；不使用精简 manifest | test_manifest_binding；完整形状的 integration 与质量入口原始日志 |
| COMMON-03 | 实际 per_task_records 不能降级联合白名单；冻结与返修只恢复本任务 | authoritative map 严格规范化、旧 alias 不授予路径；实际快照接受 COMMON、拒绝 G；双向冻结恢复 Git/文件模式测试通过；固定M1用例必须非空list[str]，字符串/字典拒绝；已安装 COMMON 真实写入保护通过 | COMMON-R1-任务记录快照.json；actual-admission-and-write-protection.json；desktop-physical-final；候选完整宿主 bwrap 为 NOT_RUN/78，见 T08 |
| COMMON-04 | 串行 target 改变不覆盖作者 base/source/包；旧 T04 不可复用 | 显式 --target-base，保全作者原 T03/bundle/三个产品 blob；两份同 base 真实 Git/bundle 顺序 apply；main 变后旧 T04 拒绝，重新 prepare 可核准；M1 组合 tree 变化另要 integrated-source 行为证据且T04/独立报告必须绑定相同path/sha256；仅增T04/独立摘要不同均拒绝 | test_two_same_base_serial_merges_preserve_author_and_reprepare；test_changed_m1_composite_tree_requires_integrated_behavior；完整 check 原始记录 |

最新统一输出目录：/output/P1-COMMON-M0-01-R1-完整复验-20261005；上一轮6a97efa394a3及全部输出原件保留。fixture 只证明公共门禁元数据与文件保护，不是产品业务、真 PG 或统领/独立批准。原19项基线保留，registry 3项按获批范围调整；新增/调整实际计数由本轮 pytest 原始日志与 T03 汇总，不沿用旧110。旧 DB/迁移摘要、受限角色、独立绑定、失败保全、M0 三文件边界测试保留。

公开快照是实际发布 BASELINE/RUNTIME_POLICY 的无秘密投影；只用作格式核对，不是控制记录，也不更新任务状态。候选完整宿主 bwrap、公共独立/G0、实际主线安装/复验、GUI、真 PG/迁移、业务仍未由作者运行。提交成果后申请 REVIEW_CURRENT_MILESTONE，停止本任务产品写入。G 原 f9c385d5 冻结不改；M1 等统领真实放行。

本轮补充修复属于同任务原白名单：严格固定用例表类型、证明与独立意见绑定、namespace探针结果分类。宿主fixture现覆盖COMMON全部十二范围、G三文件、完整互拒与FROZEN启动在build前拒绝；代码已准备，但完整候选host执行仍NOT_RUN。内部Codex只读技术复查不能代替真实Grok独立，计数/原始退出码/准确最终source见新T03。
