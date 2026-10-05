# Grok Build：E 模块首 M0 修改文档

日期：2026-10-05。版本：FERX-P1-E-M0-R1。统领 T04 决定：**CHANGES_REQUIRED**。

本文件发给 **Grok Build，不是 Grok Bot**，由用户亲自发送。原提交的范围、DRAFT、NOT_RUN、检查退出 0 和已释放写锁均已核对。问题是审批/执行权威与时序冲突，静态检查不验证这些语义。只修原 E-M0，不启动 F/L、M1 或业务实现。

## 1. 身份、目录与版本

| 项目 | 准确值 |
|---|---|
| 席位/任务/任期 | grok-build / P1-E-M0-01 / owner_epoch=1 |
| 工作区 | `/home/bbj/文档/ChatGPT/FERX工程/workspaces/grok-build`；受控 CLI 内 `/workspace` |
| 分支 | `p1/grok-build/m0-contracts` |
| 原任务 base_commit | `5e5075c7c1de8702cbc48b12f88ebbb55d3a1a71` |
| 被审源提交 | `83c37276e59de75e1e0961bedeb1da899e81a18a` |
| 被检查候选提交 | `02133bd967819558a10a1bed64654f11177241af` |
| 返修产品白名单 | `contracts/E/contract.json`、`contracts/E/contract.md`、`docs/modules/E/M0.md` |
| 报告与 bundle | CLI `/output`，映射主工程 `.control/seats/grok-build/output/` |

最新返修状态为 **READY（R1）**。用户明确三家现在需要修复，统领已恢复原 E-M0 白名单；核对最新 TASK/BASELINE、原规范、HEAD 和任期后即可返修，不需再次宣布或等“文档已发”通知。原版本 T04 仍 CHANGES_REQUIRED，不得自批。不要自行改状态或绕过入口。产品文件和本任务 Git 写入继续经 scripts/ferx-seat grok-build --write 或 scripts/ferx_sandbox.py grok-build 的任务入口；不在宿主直接写产品。不启动子代理，不修改 C/D/A/G/L、公共配置/格式/检查脚本/锁文件/迁移/主线。现有 VPN 不阻断必要任务时不排查。

原任务和规范继续有效，本修订单是原 M0 的 R1，不创建新里程碑。最新实际 TASK/BASELINE 优先；不用旧附件任意替换版本，不自行 reset/rebase/force push。

## 2. 必须修改的问题

### E-R1-01：分清 C 的审批授权与 D 的权限决定

被审源提交中的具体冲突：

- contract.json:169 及 contract.md:267：approval_ref 写成“D 或 C 流程交给 D 记录的一次性写入授权引用”。
- contract.json:249 及 contract.md:365：“E 不签发批准，只引用 D”。
- docs/modules/E/M0.md:64：“D 提供授权和审计”。
- contract.json:539 的 D 调用方说明同样包含“一次性授权”；E-Q-D-REF（:784）把 credential_ref 与 approval_ref 都当成 D 的字段，需同步修正。

主规范模块归属和 STA-003—006 要求：**C 拥有预览、批准、一次性执行授权的原子领取/消费、逻辑任务执行状态与恢复；D 校验企业/对象/动作权限和批准绑定、持有凭证引用与审计；E 负责连接器协议调用、回执与对账证据。**

修正三份文件及 OPEN 项，明确 approval_ref 的权威来自 C，permission_decision/credential_ref 的权威来自 D；E 不能把 D 的 allow 当 C 的批准或消费证明。C/D 的精确传输字段/联合事务接口尚未确认可写 OPEN，缺证明默认拒绝，但已确定的职责归属不能再写“D 或 C 待确认”。不改其他模块文件，不伪造双方签署。

### E-R1-02：在外部请求前原子领取并持久记录意图

位置：contract.json:253、contract.md:376。现有“一次性授权只在尝试实际发出时消费”没有定义发送前的原子领取/持久意图，可能让两个 worker 都走到发送点；本地事务也不能与外部发送假装成一个原子动作。

按 STA-004/005 明确时序及责任：执行前重新核验当前企业/身份/目标/对象/动作/载荷摘要/revision/重要前置状态/有效期和权限；**由 C 的权威在请求发出前原子领取一次性授权，并将领取与出站执行意图持久关联同一逻辑 operation_id**；E 只有获得有效领取/意图证明后才可调用获准的连接器。无法领取、缺持久记录、批准失效或审计所需条件不满足，拒绝发出新请求。

定义重复请求/竞争 worker 只能关联同一逻辑操作；旧 worker 的失效租约/版本令牌不能继续提交或触发第二次副作用。网络调用不跨越长期数据库事务。这里只定义契约，不实现 C、worker、数据库、HTTP 调用或跨模块事务。

### E-R1-03：界定 E 的局部记录，不重复拥有 C 的执行权威

位置：contract.json:505—519、docs/modules/E/M0.md:54。当前 E owns“执行意图、尝试、operation_id 和幂等绑定”，同时又把任务/批准归 C，边界不清。

明确：C 是逻辑操作、审批消费、领取/租约、任务执行状态和恢复的权威；E 可以拥有 connector-local 协议尝试、出站载荷摘要、外部幂等引用、发送事实、回执和对账证据，但这些记录关联 C 的逻辑 operation_id，不能另造独立授权账或把 C 的任务判成成功。若需本地 attempt_id，区分逻辑操作与协议尝试，并写清唯一键/企业范围/关联，不复制秘密或他模块表。

允许保留已有幂等和对账设计，补足“哪一层唯一约束、哪个模块权威、E 只能追加什么证据”。本 M0 不建表或写迁移。

### E-R1-04：补足未发出重试、UNKNOWN 与空状态的一致语义

位置：contract.json:251、253；contract.md:370、376。原 FAILED_NOT_SENT 可同键再尝试的规则还需要明确授权条件。

只有能证明未发出时才可按原逻辑操作及去重账恢复；恢复前重新校验对象和权限。授权已经消费/失效/撤销，不能靠 FAILED_NOT_SENT 重用旧授权，应按 STA-006 重新预览/取得有效授权，并继续关联原逻辑操作与去重记录，不能产生第二次逻辑写入。缺证据时 UNKNOWN，先对账，无法确认转人工；不使用原键或新键盲重发；对账不再次领取/消费授权、不补发写入。干跑不领取授权、不占写入幂等账。

顺带核对 read_external 的 empty_reason 与错误/TC01/TC06：合法无记录可以明确空结果；未接入须明确不可用状态；关闭、缺配置、错误、超时不能被解释为正常成功读取或已连接。保持现有拒绝码和 NOT_RUN，修正互相矛盾的文字，不扩张功能。

## 3. 修复对照与验收

三份产品文件保留 contract_version=0.1.0-proposed、status=DRAFT、phase=P1、真实 task_id/owner_epoch。E 的原需求 7/8/9/10/73/74、第 57 项 REMOVED、既有 13 条行为用例及适用 Q/TC 继续保留；新增修复场景可以是任务内用例，不能冒称新增官方 TC。

在 M0.md 和 T03 逐项补充以下预期、提供方/调用方、后续验证阶段、当前 NOT_RUN：

| 场景 | 本次需固定的契约预期 |
|---|---|
| 有 D allow，无 C 有效授权/领取证明 | 拒绝；外部请求未发出 |
| 同一授权两个 worker 竞争 | 一个 C 逻辑操作获得有效领取；E 不重复发送 |
| 领取/持久意图失败 | 不发外部请求；失败事实保留 |
| 领取后进程中断、旧 worker 恢复 | 用原操作/租约版本和发送证据恢复；可能已发出则待对账 |
| 外部已执行，响应丢失 | UNKNOWN；原 operation_id 对账，不重发 |
| FAILED_NOT_SENT，原授权已消费/失效 | 不复用旧授权；重新预览授权且关联原逻辑操作/去重记录 |
| 参数/目标/revision/权限变化 | 旧批准不可执行；不发送 |
| dry_run、reconcile | 不消费第二次授权；不产生外部写入 |

这些是预先固定的文档预期，不是已经跑过的行为。M0 能力保持 CONTRACT_ONLY/UNAVAILABLE，运行行为 NOT_RUN，真实外部写入留 P2 获准环境，不假写 PASS。

统领实际检查了原候选：ruff、mypy、19 项公共 pytest、E 契约静态检查均 PASS。只需要修语义和重交证据，不推倒重写、不加新的实现平台或业务测试代码。

## 4. R1 自检、提交、交付与停止点

只在本任务恢复 READY 后，在受控 CLI 的 /workspace 执行：

```bash
python scripts/ferx-dev check > /output/P1-E-M0-01-R1-check.log 2>&1
FERX_E_CHECK_EXIT=$?
printf '%s\n' "$FERX_E_CHECK_EXIT" > /output/P1-E-M0-01-R1-check.exit
```

再核对 JSON/Markdown/M0 文档的一致性，记录 E-R1-01—04 逐项原问题/修改位置/检查方式/实际结果；失败保留，不能仅用静态退出 0 代替语义核对。原日志和第一次 T03/bundle 保留。

只提交三份白名单产品文件，以最新 BASELINE 真实 base_commit 建立 base..HEAD bundle，验证 bundle 并保存原始输出。新交付：

- `/output/P1-E-M0-01-R1.T03.md`
- `/output/P1-E-M0-01-R1.T03.json`
- `/output/P1-E-M0-01-R1-check.log`、`-check.exit`
- 首次核对、E-R1-01—04 修复对照/语义检查和 bundle 验证原始记录
- `/output/P1-E-M0-01-R1.bundle`

T03 至少含 seat/module/task_id/owner_epoch/base_commit/source_commit/changed_paths/bundle、产物 SHA256、契约版本、原需求与修复对照、实际命令/环境/时间/退出码、能力状态、OPEN/NOT_RUN、风险与保全/前向修复说明、实现参与者、requested_decision=REVIEW_CURRENT_MILESTONE。本次 bundle 字段用**实际路径字符串**；可以另列 sandbox/host 映射，避免把整段对象当成路径。CLI 无权限读取统领私有目录是正常边界。

提交后退出受控写入会话，停止后台写入并释放锁，报告“R1 候选完成，等待 T04”。F/L/M1 仍不启动，不自批，不 push。统领按新 SHA 重新核验、准备候选、检查组合和主线；原检查记录只证明原被审版本。
