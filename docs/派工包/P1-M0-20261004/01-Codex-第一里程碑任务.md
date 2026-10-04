# FERX — Codex 第一里程碑任务

日期：2026-10-04（Asia/Shanghai）。派工包版本：`FERX-20261004-P1-M0-v1`。角色：主力开发。指挥：当前Codex统领。owner_epoch：1。

## 1. 开始前先执行这段指令

你收到的是完整派工文档，严格按本单及工程开工规范执行，不自行扩任务。当前 `WAITING_USER_START`，只读核对并报告准备情况，不开始模块写入。用户本人宣布开工，且统领任务/BASELINE更新为READY之后，才开始本单第一个模块 **D-M0**。核对失败就报告具体失败，不修改权限、控制或原始证据。

实际工作文件夹：`/home/bbj/文档/ChatGPT/FERX工程/workspaces/codex`。CLI内部视图为`/workspace`；桌面版使用上述真实路径。执行方式：当前Codex聊天及受控写入命令；无需独立CLI登录。

当前Codex统领兼D/G唯一实现者。不要另开一个Codex会话同时写同一任务。统领主工程操作与D/G克隆写入分开；交付自身实现后由未参与者独立审查，不能唯一自批。

本单首里程碑仅是 **M0：范围、接口契约、数据归属、依赖与验收用例**，不是M1业务实现。Codex/Antigravity/Grok同期开工是同一主力团队；另一条实现线为通常暂停的替补团队，不按AI人数限制主力。Claude到位后加入主力。

## 2. 规范、身份与实际基线

先全文读取自己工作区的AGENTS.md、PROJECT_MEMORY.md、TASK.md、BASELINE.json、RUNTIME_POLICY.json、`docs/tasks/codex-P1-M0-T01.md`、`docs/开工总控.md`及`docs/P1里程碑计划.md`。再按`docs/standards/AI开工文件/00-先读我.md`、`01-开发执行入口.md`阅读r3/隔离补充、主规范、追踪表、质量门禁和T01—T05模板。用户最新修订优先；规范资料快照不自行改。

首次回复及交付目录中的“首次核对”至少包含：真实模型标识（无法取得写UNKNOWN）、实际pwd、Git HEAD、当前分支、task_id/owner_epoch、BASELINE的base_commit、任务状态和允许写入目录。不得输出密码、令牌或个人登录文件。

已检查的公共程序基线为`9f22f93944028886788dd4b417992c833e4bed46`，主机/真实Linux容器19项pytest及ruff/mypy通过。这是环境/公共代码机械检查证据，不是模块M0通过。**本次实际开发base取最新版BASELINE.json；派工文档入库后SHA会更新，不使用旧检查SHA伪造当前HEAD。** 剩余账号额度未知可标UNKNOWN，不代表无限，不购买或切付费。

| 里程碑 | 精确任务 | 模块 |
|---|---|---|
| P1-D-M0 | P1-D-M0-01 | D 安全治理 |
| P1-G-M0 | P1-G-M0-01 | G 平台配置 |

只按上述任务逐模块执行，任期不一致或基线/分支不一致时停止并交统领协调。

## 3. 允许和禁止修改的范围

本批分配的候选目录（按模块逐一开放）：`contracts/D/**`、`docs/modules/D/**`, `contracts/G/**`、`docs/modules/G/**`。本地`.git`仅用于自己的任务提交；报告、检查日志、bundle写`/output`。数据库范围：**NONE**。

本次开工只开放`contracts/D/**`和`docs/modules/D/**`；其余已分配模块是队列，须当前模块交付/合并检验后由统领更新范围才可写。实际允许目录取RUNTIME_POLICY/TASK，不自行改权限。

根目录、共享配置、pyproject/uv.lock、公共scripts/tests、src业务代码、Alembic迁移、公共契约格式、其他模块、统领.control、主线和PROJECT_MEMORY不属于本单写入范围。工作区记忆是只读基线，进度写自己的交付目录。未列白名单的文件只读；不要`git add .`。

不接真实模型进FERX、不接厂商API/云电脑产品Bot/tool calling、不做正式GUI/微信接入、不训练、不建设正式行业翻译标准，不把公开参考资料当真实工厂数据。开发工具自身调用模型与FERX产品接入模型必须分清。不能顺手升级依赖、添加平台或替别人修公共代码。

出现确实需要越界/改公共接口语义的情况，保留WIP，在交付目录写T02（原因、精确路径/接口、影响、检查/恢复），仅暂停该任务交统领和用户，不自行扩权。已授权范围内的设计和自检直接做，不重复申请。未经本单授权不启动子代理或后台爬虫。

## 4. 各模块要完成的内容

### D — 安全治理：P1-D-M0-01

**本轮目标**：企业/身份/用户/角色、企业-对象-动作权限、审计、密钥引用与出域控制、变更治理契约。只设计服务端验证边界；不实现本轮身份服务、Vault服务器或数据库策略。

**契约必须写清**：可信身份上下文、权限拒绝语义、企业与对象绑定、审计关联/脱敏、secret_ref而非明文秘密。一次性授权消费状态归C，D只提供所需校验/审计契约。

**提供方/调用方及归属**：C负责审批与授权消费；G/L提供配置和企业实例；全部业务模块作为权限/审计调用方，未协定接口标OPEN。

原功能台账主责映射（这里只设计本工程范围；下表P2/P3或DEFERRED项不提前实现）：

| 原功能号 | 原功能名称 | 原台账阶段范围 |
|---|---|---|
| 33 | IAM身份管理 | P1 身份和服务账号；P3 界面 |
| 34 | 权限系统 | P1 服务端权限；P2 工具/数据范围；P3 显示一致 |
| 36 | 审计系统 | P1 关键流程审计；P2 模型与执行；P3 查看 |
| 69 | FERX AI数据访问与出域控制 | P1 策略基础；P2 模型/云电脑出域；真实数据前批准 |
| 70 | 密钥与凭证Vault | P1 凭证引用；P2 实际厂商/云环境凭证受控管理 |
| 71 | 客户隔离 | P1 两企业机制；P2 知识/模型/云电脑；P3 界面 |
| 75 | 变更治理 | P1 工程变更记录；P2 运行版本变更；发布时验证 |

本模块至少对 `TC02, TC03, TC04, TC05, TC10, TC11, TC12, TC17, TC19, TC23` 写适用性、事先固定的预期及后续验证阶段。引用原门禁中的真实TC含义；本轮M0运行行为均标NOT_RUN，不能凭设计稿写PASS。可补充本任务用例，但不能冒称新增官方TC编号。

### G — 平台配置：P1-G-M0-01

**本轮目标**：配置读写/版本、模块注册与启停、实例装配边界；原62号AEOS升级接口只保留公开扩展边界，不开发AEOS业务。

**契约必须写清**：配置schema/version/revision、生效/回退语义、依赖缺失或关闭时的可预测结果、扩展兼容性。装配依赖图与业务调用关系分开。

**提供方/调用方及归属**：D验证配置动作，L提供实例档案与模块选择；其他模块声明配置需求，F读取生效版本，未协定加载依赖标OPEN。

原功能台账主责映射（这里只设计本工程范围；下表P2/P3或DEFERRED项不提前实现）：

| 原功能号 | 原功能名称 | 原台账阶段范围 |
|---|---|---|
| 47 | 配置中心 | P1 配置机制；P2 能力/版本配置；P3 管理 |
| 48 | 模块启停 | P1 注册与开关；P2 依赖组合；P3 管理 |
| 62 | AEOS升级接口 | P1公开扩展边界预留；P2/P3兼容维护；不实现AEOS业务 |

本模块至少对 `TC06, TC09, TC19, TC21, TC22, TC33` 写适用性、事先固定的预期及后续验证阶段。引用原门禁中的真实TC含义；本轮M0运行行为均标NOT_RUN，不能凭设计稿写PASS。可补充本任务用例，但不能冒称新增官方TC编号。


## 5. 每模块必须交付三份产品文件

对当前模块M分别创建：

1. `contracts/M/contract.md`：范围/非目标、原需求号映射、公开操作的输入/输出/错误/企业-对象-动作权限、幂等/revision/审批绑定、提供方/调用方、数据归属、能力/未知/失败语义、开放问题。
2. `contracts/M/contract.json`：按`contracts/CONTRACT_FORMAT.md`包含module_id、contract_version、status、phase、task_id、owner_epoch、requirements、scope、non_goals、operations、data_ownership、dependencies、consumers、capabilities、acceptance_cases、open_questions。操作含name/input/output/errors/permissions/idempotency/revision/approval_binding；不适用项解释原因。版本`0.1.0-proposed`，status=`DRAFT`，phase=`P1`，task_id为本单真实ID，owner_epoch=1。M0能力写CONTRACT_ONLY/UNAVAILABLE，不能写业务已IMPLEMENTED_REAL。
3. `docs/modules/M/M0.md`：T01摘要、范围与需求映射、数据/接口归属、依赖和调用方确认状态、预先固定用例、适用Q01—Q03/Q07/Q11—Q16说明、实际检查/NOT_RUN、风险、回退及下一M1计划。

装配/初始化依赖必须无非法循环；业务流程往返调用另写operations/consumers。尚未与提供方确认的语义标OPEN，不伪造对方批准，不以空依赖数组冒充冻结图。依赖模块尚未实现可明确声明能力，不抢做其代码。

所有模块都应声明：空数据/未接入、无权/跨企业、关闭/缺配置、重复/冲突（适用时）、未知/取消/恢复（适用时）的预期。样例标SYNTHETIC或示例，真实公共参考标PUBLIC_REFERENCE；专业未知转人工，不能改标签掩盖来源。

## 6. 自检、提交和逐模块停止点

当前只做 `D-M0`。完成一个模块就交付、停止本席位产品写入，等统领候选合并/审查/T04；不要先把其余模块一口气做完。统领处理后按新的基线开放下一模块M0，**不得自行进入M1**。

先检查三份文件语义一致、真实需求号、第57项REMOVED、跨模块OPEN及未实现能力；再运行本工作区公共检查入口，保存完整原始日志。运行行为未实现继续NOT_RUN；JSON/静态检查PASS不证明业务行为PASS。

只将当前模块三份文件及必要本模块文档按精确路径加入Git，提交后记录真实source_commit、base_commit及`git diff --name-only BASE..HEAD`。bundle用实际BASE_SHA..HEAD范围建立，不能把字面示例或旧源SHA当证据。

交付目录至少有：`P1-M-M0-01.T03.md`、`P1-M-M0-01.T03.json`、原始检查日志、`P1-M-M0-01.bundle`。T03字段为seat/module/task_id/owner_epoch/base_commit/source_commit/changed_paths/bundle、需求与交付对照、预期/实际/结果、能力清单、OPEN/NOT_RUN/风险、回退。

本席位seat=`codex`。CLI `/output`实际映射到统领`/home/bbj/文档/ChatGPT/FERX工程/.control/seats/codex/output`，bundle字段可据此写实际宿主映射路径；Antigravity报告原始DELIVERY路径，统领核对并搬入私有交付位置后转换其合并记录。不要直接调用主工程ferx_merge.py、push/sync主线或给自己写APPROVED。

自检检查入口和bundle操作见下节。完成后正常退出受控CLI任务会话并停止自己的后台写入，释放写入锁；桌面Agent停止当前任务编辑。不能只说“完成”却保留写入进程。其他AI合并后base可能变旧，保留产物等统领协调，不能强推/reset/丢WIP。

## 7. 本席位操作说明

在受控运行时工作目录/workspace执行：

```bash
python scripts/ferx-dev check > /output/P1-D-M0-01-check.log 2>&1
```

其他模块替换为其真实任务ID。先保存真实BASE_SHA和源提交，然后执行`git bundle create /output/P1-D-M0-01.bundle BASE_SHA..HEAD`，其中任务ID与BASE_SHA都替换真实值。所有写入命令都经任务入口；当前WAITING_USER_START时入口拒绝写入是正确行为，不能绕过。

## 8. 完成判定

你最多报告“本模块M0候选交付完成，等待T04”。最终流程是：唯一写入者停止/冻结 → Codex核对范围与语义/调用方 → 未参与者独立审查（Codex实现的D/G不能唯一自审）→ 独立候选合并与Linux适用检查 → 串行合入main → 实际main复验 → T04明确APPROVED。公共脚手架复核DEFERRED不会阻挡本次M0开写，但不取消这个每模块合并检验流程。
