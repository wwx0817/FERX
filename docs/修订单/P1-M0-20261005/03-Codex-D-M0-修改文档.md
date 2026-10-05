# Codex 开发聊天：D 首 M0 的局部修改文档

日期：2026-10-05。版本：FERX-P1-D-M0-R1。T04：**CHANGES_REQUIRED**。用户亲自转发；只修原 M0 契约三处问题，不重做、不写业务实现。

## 身份与停止边界

- task_id=P1-D-M0-01，seat=codex，owner_epoch=2；唯一作者仍为用户新开的开发聊天。原聊天只统领，不另开 Codex CLI、第二聊天写入者或子代理。
- 工作区：`/home/bbj/文档/ChatGPT/FERX工程/workspaces/codex`；受控命令内 `/workspace`；分支 `p1/codex/m0-contracts`。
- 原 base：`5e5075c7c1de8702cbc48b12f88ebbb55d3a1a71`；被审原源：`7ad71ec518b065f955861f8ec8757b84589fdbfa`。以最新 TASK/BASELINE 核对任期、基线和当前状态，保留原提交，追加修正，不 reset/rebase/force push。
- 允许产品文件仅 `contracts/D/contract.json`、`contracts/D/contract.md`、`docs/modules/D/M0.md`。报告/原始日志/bundle 写 `/output`，映射统领 `.control/seats/codex/output/`。
- 当前 **READY（R1）**。用户已明确三家现在需要修复，统领恢复原 D-M0 白名单；核对最新 TASK/BASELINE 后即可修改，不需要再次宣布或等“文档已发”通知，不自改控制/权限/公共文件。所有产品、任务 Git 和报告写入仍经根 `scripts/ferx_sandbox.py codex -- <精确命令>`。不需独立 CLI 登录，不查宿主登录资料。
- G/M1、源码/数据库/迁移/公共格式/检查脚本/锁文件/他模块/主线/记忆均不开放。原需求、规范与停止点继续有效。

## 三项局部修复

### D-R1-01：审计实体字段统一

原 contract.json:139 的共享 audit_event 类型使用 object_id，:436 的 append_audit.input.event 使用 entity_id；contract.md:55/:189 同样不同。

明确是否为同一个概念：同一概念用一个准确字段名贯穿所有定义；若事件主体 entity 与受影响对象 object 是不同概念，明确各自类型、必填/可空、归属和关联，不以未说明的别名让调用方猜。同步 JSON、Markdown 和必要的 M0/T03 说明。只修 D 候选，不改公共标准或其他模块。

复验：从共享类型到追加审计操作能唯一确定字段集合；同一事件生产者/消费者用相同约定，无未说明别名。

### D-R1-02：身份成功枚举统一

原 contract.json:140 的通用 decision 写 VERIFY/VALID，而 verify_identity.output.decision (:161) 使用 VERIFIED；Markdown:56/:78 重复此差异。

用同一准确成功枚举，建议保持操作已有 VERIFIED 并修正共享说明。逐项区分身份 VERIFIED、审批/秘密引用 VALID/INVALID、权限 ALLOW/DENY/UNAVAILABLE；身份验证成功不等于业务批准/执行许可。同步三份文档和交付说明，维持原默认拒绝/C权威。

复验：每个操作允许的 decision 值在共享类型里准确列出或有明确操作特例；不把不同枚举当同义文字。

### D-R1-03：明确必须幂等操作的请求键

原 revise_security_principal/role_grants 的 input（JSON:202—209/:263—271）没有请求幂等键或受控元数据入口，而 idempotency（:231—236/:293—298）要求同键同载荷返回原结果。create_ref 只用于 CREATE 的逻辑目标，不能解释 PATCH/REVOKE 请求键。record_change 的 change_id 与 canonical_target/key_scope（:650—654/:672—676）关系也应写清。

为可变管理操作定义请求键的输入字段或明确的受控调用元数据位置，写类型/必填/缺失处理、企业/操作/目标作用域、规范化载荷绑定和保留规则。**目标是键的绑定范围，不是把同一对象一生中的所有更新当成同一个请求。** 同一对象可以用新请求键和当前 revision 进行第二次合法修改；重交原请求返回原结果；原键异载荷409。权限仍复验，不用幂等结果绕过当前企业/对象权限。

CREATE 的 create_ref 与请求键若相关，明确该关系；PATCH/REVOKE 不强制伪造 CREATE 字段。append_audit 已有 event_id，可继续作为明确追加键。record_change 可以明确 change_id 就是逻辑去重键，并区分企业 scope/平台 scope，或定义独立键，不必机械地给所有操作新增同名字段。

至少固定这些文档场景：首次请求；同键同载荷重交；同键不同载荷冲突；同对象新键+当前 revision 再次修改；旧 revision 拒绝；跨企业键/目标拒绝。明确后续验证阶段和当前 NOT_RUN，不实现数据库或业务测试。

## 保留原有正确成果

保留七项原需求 33/34/36/69/70/71/75、十个公开操作、原 TC 与补充用例、C 审批消费/D 权限审计边界、OPEN 和失败恢复。第57项 REMOVED。contract_version=0.1.0-proposed、status=DRAFT、phase=P1；能力 CONTRACT_ONLY/UNAVAILABLE，行为 NOT_RUN。不能把所有 OPEN 提前实现，也不能用文字修正宣称业务通过。

## R1 自检和交付

恢复原任务 READY 后，用受控命令运行统一检查，完整日志写 `/output/P1-D-M0-01-R1-check.log`，保存真实退出码。再逐项核 D-R1-01—03 的共享类型/具体操作/两份 Markdown/用例/T03 一致性；公共检查绿不替代语义核对，无须新增业务测试代码。

只提交三份白名单产品文件，记录真实 base/source/changed_paths；以最新 BASELINE 的真实 base..HEAD 生成新 bundle 并 verify/list-heads，保存原始输出。新文件不得覆盖原 T03/日志/bundle：

- `/output/P1-D-M0-01-R1.T03.md`、`P1-D-M0-01-R1.T03.json`
- `P1-D-M0-01-R1-check.log`、实际退出码、首次任务核对与三项修复对照/语义核对原始记录
- `P1-D-M0-01-R1.bundle`、bundle 验证原始输出

T03 仍使用原 task_id 和当前 owner_epoch=2，轮次 R1 不增造里程碑。含真实版本、路径字符串 bundle、SHA256、实现参与者、原需求/三项问题的预期与实际、证据/命令/时间/退出码、能力/OPEN/NOT_RUN、风险和保全/前向修复、requested_decision=REVIEW_CURRENT_MILESTONE。

完成后退出写入会话、停止后台写入、保全原失败记录，报告“R1 候选完成，等待 T04”。完整独立复核仍待统领安排；不得自批/开 G/M1/push 主线，不因原静态PASS跳过新SHA候选与主线检查。
