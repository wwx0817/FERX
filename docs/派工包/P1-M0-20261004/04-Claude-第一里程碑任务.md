# FERX — Claude（待订阅占位） 第一里程碑任务

日期：2026-10-04（Asia/Shanghai）。派工包版本：`FERX-20261004-P1-M0-v1`。角色：主力开发。指挥：当前Codex统领。owner_epoch：1。

## 1. 开始前先执行这段指令

你收到的是完整派工文档，严格按本单及工程开工规范执行，不自行扩任务。当前 `WAITING_DEPENDENCY（订阅/工具未到位）`，只读核对并报告准备情况，不开始模块写入。用户本人宣布开工，且统领任务/BASELINE更新为READY之后，才开始本单第一个模块 **B-M0**。核对失败就报告具体失败，不修改权限、控制或原始证据。

实际工作文件夹：`/home/bbj/文档/ChatGPT/FERX工程/workspaces/claude`。CLI内部视图为`/workspace`；桌面版使用上述真实路径。执行方式：订阅/工具就绪后由统领准备受控入口。

此文档是完整预留任务，不是当前准入。订阅/实际工具未确认前仅阅读/待命，不自动安装、购买或接管别人模块。到位后核对最新BASELINE/任期，由统领启用本任务，再开始B-M0；无需重新设计模块。

本单首里程碑仅是 **M0：范围、接口契约、数据归属、依赖与验收用例**，不是M1业务实现。Codex/Antigravity/Grok同期开工是同一主力团队；另一条实现线为通常暂停的替补团队，不按AI人数限制主力。Claude到位后加入主力。

## 2. 规范、身份与实际基线

先全文读取自己工作区的AGENTS.md、PROJECT_MEMORY.md、TASK.md、BASELINE.json、RUNTIME_POLICY.json、`docs/tasks/claude-P1-M0-T01.md`、`docs/开工总控.md`及`docs/P1里程碑计划.md`。再按`docs/standards/AI开工文件/00-先读我.md`、`01-开发执行入口.md`阅读r3/隔离补充、主规范、追踪表、质量门禁和T01—T05模板。用户最新修订优先；规范资料快照不自行改。

首次回复及交付目录中的“首次核对”至少包含：真实模型标识（无法取得写UNKNOWN）、实际pwd、Git HEAD、当前分支、task_id/owner_epoch、BASELINE的base_commit、任务状态和允许写入目录。不得输出密码、令牌或个人登录文件。

已检查的公共程序基线为`9f22f93944028886788dd4b417992c833e4bed46`，主机/真实Linux容器19项pytest及ruff/mypy通过。这是环境/公共代码机械检查证据，不是模块M0通过。**本次实际开发base取最新版BASELINE.json；派工文档入库后SHA会更新，不使用旧检查SHA伪造当前HEAD。** 剩余账号额度未知可标UNKNOWN，不代表无限，不购买或切付费。

| 里程碑 | 精确任务 | 模块 |
|---|---|---|
| P1-B-M0 | P1-B-M0-01 | B AI运行 |
| P1-C-M0 | P1-C-M0-01 | C 人机流程 |

只按上述任务逐模块执行，任期不一致或基线/分支不一致时停止并交统领协调。

## 3. 允许和禁止修改的范围

本批分配的候选目录（按模块逐一开放）：`contracts/B/**`、`docs/modules/B/**`, `contracts/C/**`、`docs/modules/C/**`。本地`.git`仅用于自己的任务提交；报告、检查日志、bundle写`/output`。数据库范围：**NONE**。

本次开工只开放`contracts/B/**`和`docs/modules/B/**`；其余已分配模块是队列，须当前模块交付/合并检验后由统领更新范围才可写。实际允许目录取RUNTIME_POLICY/TASK，不自行改权限。

根目录、共享配置、pyproject/uv.lock、公共scripts/tests、src业务代码、Alembic迁移、公共契约格式、其他模块、统领.control、主线和PROJECT_MEMORY不属于本单写入范围。工作区记忆是只读基线，进度写自己的交付目录。未列白名单的文件只读；不要`git add .`。

不接真实模型进FERX、不接厂商API/云电脑产品Bot/tool calling、不做正式GUI/微信接入、不训练、不建设正式行业翻译标准，不把公开参考资料当真实工厂数据。开发工具自身调用模型与FERX产品接入模型必须分清。不能顺手升级依赖、添加平台或替别人修公共代码。

出现确实需要越界/改公共接口语义的情况，保留WIP，在交付目录写T02（原因、精确路径/接口、影响、检查/恢复），仅暂停该任务交统领和用户，不自行扩权。已授权范围内的设计和自检直接做，不重复申请。未经本单授权不启动子代理或后台爬虫。

## 4. 各模块要完成的内容

### B — AI运行：P1-B-M0-01

**本轮目标**：会话、模拟模型适配器、模型能力/版本和运行策略契约；Agent/Bot模式及云执行环境只保留引用。P1不安装/接入真实模型、不调用厂商API、不接产品云电脑。

**契约必须写清**：会话归属、请求/响应及模拟标签、能力不可用、未知成本、输出复核/歧义与人工反馈入口。不能用开发工具本身的AI调用证明FERX产品已接模型。

**提供方/调用方及归属**：J提供岗位上下文，C控制任务/授权，D验证权限，G/L提供配置，F读取明确来源的运行指标。

原功能台账主责映射（这里只设计本工程范围；下表P2/P3或DEFERRED项不提前实现）：

| 原功能号 | 原功能名称 | 原台账阶段范围 |
|---|---|---|
| 16 | Model Gateway | P1 模拟适配；P2 本地和厂商 API |
| 17 | 模型模块化替换 | P2 已验证模型替换；P1 留适配口 |
| 18 | 模型路由 | P2 最小配置/规则路由；细节于P2-M0冻结细节 |
| 19 | 模型/Prompt/Agent版本管理 | P1 版本字段；P2 实际版本；P3 查看 |
| 20 | 模型评测 | P2 工程任务评测；真实电子制造评测延期 |
| 21 | 监督模型 / 监督Agent | P2 对选定输出/过程建立最小运行复核 |
| 22 | 复盘系统 | P2 保存错误/拒绝/修改结果并形成可查看复盘；P3 展示 |
| 24 | AI成本监测 | P1 字段占位；P2 实际用量与成本；P3 查看 |
| 51 | Controlled Learning | P2 反馈生成候选改进；正式标准研究延期 |
| 53 | Ambiguity Gate | P2 对话/动作歧义确认；P1 未知映射待处理 |
| 54 | 人工反馈 | P2 反馈保存及关联；P3 提交/查看 |
| 72 | Agent上下文＋会话管理 | P1 独立会话；P2 总结/归档/受控引用；P3 操作 |
| 73 | AI输入/Prompt Injection防护 | P1 区分不可信输入；P2 Agent/Bot对抗验证 |

本模块至少对 `TC01, TC02, TC04, TC06, TC19, TC33` 写适用性、事先固定的预期及后续验证阶段。引用原门禁中的真实TC含义；本轮M0运行行为均标NOT_RUN，不能凭设计稿写PASS。可补充本任务用例，但不能冒称新增官方TC编号。

### C — 人机流程：P1-C-M0-01

**本轮目标**：持久任务/固定规则、预览、测试DryRun、审批、一次性授权消费、模拟执行状态及暂停/恢复/对账契约。授权消费和流程状态归C，不在D另造第二套权威状态。

**契约必须写清**：任务状态转换、不变量、幂等键与载荷绑定、revision、审批目标/参数/版本绑定、过期/拒绝/撤销、结果未知先对账。DryRun不能写业务状态。

**提供方/调用方及归属**：D提供身份/权限/审计接口，E提供模拟执行和能力，B/J提供建议与岗位上下文，H提供消息，G/L提供策略。

原功能台账主责映射（这里只设计本工程范围；下表P2/P3或DEFERRED项不提前实现）：

| 原功能号 | 原功能名称 | 原台账阶段范围 |
|---|---|---|
| 14 | 程序化流程 | P1 固定程序流程；P2 接入真实运行策略 |
| 15 | SOP / Rule Engine | P1最小固定程序规则；P2与Agent/Bot联动；客户专业SOP验证DEFERRED |
| 29 | 人工接管 | P1 停止/暂停入口；P2 执行接管；P3 操作页面 |
| 30 | 降级运行 | P1 机制验证；P2 模型/云电脑故障；客户原流程后续验证 |
| 31 | 任务断点恢复 | P1 持久任务；P2 Agent/Bot 恢复 |
| 32 | 重试/幂等/补偿 | P1 模拟一致性；P2 选定真实执行路径 |
| 35 | 人工审批体系 | P1 后台审批；P2 真实请求；P3 Web/微信操作 |
| 63 | Human Authorization Gate | P1 一次性机制；P2 真实执行；P3 操作 |
| 64 | Action Preview / Diff | P1 服务端预览；P2 外部目标；P3 明确展示 |
| 65 | Dry Run / Simulation | P1测试Dry Run；P2选定重要操作模拟；不支持则明确声明，不把文字预览算模拟 |

本模块至少对 `TC01, TC02, TC03, TC06, TC07, TC08, TC09, TC10, TC11, TC12, TC13, TC14, TC15, TC16, TC17, TC22, TC33` 写适用性、事先固定的预期及后续验证阶段。引用原门禁中的真实TC含义；本轮M0运行行为均标NOT_RUN，不能凭设计稿写PASS。可补充本任务用例，但不能冒称新增官方TC编号。


## 5. 每模块必须交付三份产品文件

对当前模块M分别创建：

1. `contracts/M/contract.md`：范围/非目标、原需求号映射、公开操作的输入/输出/错误/企业-对象-动作权限、幂等/revision/审批绑定、提供方/调用方、数据归属、能力/未知/失败语义、开放问题。
2. `contracts/M/contract.json`：按`contracts/CONTRACT_FORMAT.md`包含module_id、contract_version、status、phase、task_id、owner_epoch、requirements、scope、non_goals、operations、data_ownership、dependencies、consumers、capabilities、acceptance_cases、open_questions。操作含name/input/output/errors/permissions/idempotency/revision/approval_binding；不适用项解释原因。版本`0.1.0-proposed`，status=`DRAFT`，phase=`P1`，task_id为本单真实ID，owner_epoch=1。M0能力写CONTRACT_ONLY/UNAVAILABLE，不能写业务已IMPLEMENTED_REAL。
3. `docs/modules/M/M0.md`：T01摘要、范围与需求映射、数据/接口归属、依赖和调用方确认状态、预先固定用例、适用Q01—Q03/Q07/Q11—Q16说明、实际检查/NOT_RUN、风险、回退及下一M1计划。

装配/初始化依赖必须无非法循环；业务流程往返调用另写operations/consumers。尚未与提供方确认的语义标OPEN，不伪造对方批准，不以空依赖数组冒充冻结图。依赖模块尚未实现可明确声明能力，不抢做其代码。

所有模块都应声明：空数据/未接入、无权/跨企业、关闭/缺配置、重复/冲突（适用时）、未知/取消/恢复（适用时）的预期。样例标SYNTHETIC或示例，真实公共参考标PUBLIC_REFERENCE；专业未知转人工，不能改标签掩盖来源。

## 6. 自检、提交和逐模块停止点

当前只做 `B-M0`。完成一个模块就交付、停止本席位产品写入，等统领候选合并/审查/T04；不要先把其余模块一口气做完。统领处理后按新的基线开放下一模块M0，**不得自行进入M1**。

先检查三份文件语义一致、真实需求号、第57项REMOVED、跨模块OPEN及未实现能力；再运行本工作区公共检查入口，保存完整原始日志。运行行为未实现继续NOT_RUN；JSON/静态检查PASS不证明业务行为PASS。

只将当前模块三份文件及必要本模块文档按精确路径加入Git，提交后记录真实source_commit、base_commit及`git diff --name-only BASE..HEAD`。bundle用实际BASE_SHA..HEAD范围建立，不能把字面示例或旧源SHA当证据。

交付目录至少有：`P1-M-M0-01.T03.md`、`P1-M-M0-01.T03.json`、原始检查日志、`P1-M-M0-01.bundle`。T03字段为seat/module/task_id/owner_epoch/base_commit/source_commit/changed_paths/bundle、需求与交付对照、预期/实际/结果、能力清单、OPEN/NOT_RUN/风险、回退。

本席位seat=`claude`。CLI `/output`实际映射到统领`/home/bbj/文档/ChatGPT/FERX工程/.control/seats/claude/output`，bundle字段可据此写实际宿主映射路径；Antigravity报告原始DELIVERY路径，统领核对并搬入私有交付位置后转换其合并记录。不要直接调用主工程ferx_merge.py、push/sync主线或给自己写APPROVED。

自检检查入口和bundle操作见下节。完成后正常退出受控CLI任务会话并停止自己的后台写入，释放写入锁；桌面Agent停止当前任务编辑。不能只说“完成”却保留写入进程。其他AI合并后base可能变旧，保留产物等统领协调，不能强推/reset/丢WIP。

## 7. 本席位操作说明

在受控运行时工作目录/workspace执行：

```bash
python scripts/ferx-dev check > /output/P1-B-M0-01-check.log 2>&1
```

其他模块替换为其真实任务ID。先保存真实BASE_SHA和源提交，然后执行`git bundle create /output/P1-B-M0-01.bundle BASE_SHA..HEAD`，其中任务ID与BASE_SHA都替换真实值。所有写入命令都经任务入口；当前WAITING_USER_START时入口拒绝写入是正确行为，不能绕过。

## 8. 完成判定

你最多报告“本模块M0候选交付完成，等待T04”。最终流程是：唯一写入者停止/冻结 → Codex核对范围与语义/调用方 → 未参与者独立审查（Codex实现的D/G不能唯一自审）→ 独立候选合并与Linux适用检查 → 串行合入main → 实际main复验 → T04明确APPROVED。公共脚手架复核DEFERRED不会阻挡本次M0开写，但不取消这个每模块合并检验流程。
