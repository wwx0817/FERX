# FERX — Grok Build（开发工具） 第一里程碑任务

日期：2026-10-04（Asia/Shanghai）。派工包版本：`FERX-20261004-P1-M0-v1`。角色：主力开发。指挥：当前Codex统领。owner_epoch：1。

## 1. 开始前先执行这段指令

你收到的是完整派工文档，严格按本单及工程开工规范执行，不自行扩任务。当前 `WAITING_USER_START`，只读核对并报告准备情况，不开始模块写入。用户本人宣布开工，且统领任务/BASELINE更新为READY之后，才开始本单第一个模块 **E-M0**。核对失败就报告具体失败，不修改权限、控制或原始证据。

实际工作文件夹：`/home/bbj/文档/ChatGPT/FERX工程/workspaces/grok-build`。CLI内部视图为`/workspace`；桌面版使用上述真实路径。执行方式：主工程执行 scripts/ferx-seat grok-build --write 后的受控CLI。

你是Grok Build开发席位，不是Grok Bot。无需重新完成已通过的独立登录。不要用普通Grox/宿主Grok会话绕过工程入口；公共脚手架超时复核已DEFERRED，不重新尝试，也不让它阻断本次M0。

本单首里程碑仅是 **M0：范围、接口契约、数据归属、依赖与验收用例**，不是M1业务实现。Codex/Antigravity/Grok同期开工是同一主力团队；另一条实现线为通常暂停的替补团队，不按AI人数限制主力。Claude到位后加入主力。

## 2. 规范、身份与实际基线

先全文读取自己工作区的AGENTS.md、PROJECT_MEMORY.md、TASK.md、BASELINE.json、RUNTIME_POLICY.json、`docs/tasks/grok-build-P1-M0-T01.md`、`docs/开工总控.md`及`docs/P1里程碑计划.md`。再按`docs/standards/AI开工文件/00-先读我.md`、`01-开发执行入口.md`阅读r3/隔离补充、主规范、追踪表、质量门禁和T01—T05模板。用户最新修订优先；规范资料快照不自行改。

首次回复及交付目录中的“首次核对”至少包含：真实模型标识（无法取得写UNKNOWN）、实际pwd、Git HEAD、当前分支、task_id/owner_epoch、BASELINE的base_commit、任务状态和允许写入目录。不得输出密码、令牌或个人登录文件。

已检查的公共程序基线为`9f22f93944028886788dd4b417992c833e4bed46`，主机/真实Linux容器19项pytest及ruff/mypy通过。这是环境/公共代码机械检查证据，不是模块M0通过。**本次实际开发base取最新版BASELINE.json；派工文档入库后SHA会更新，不使用旧检查SHA伪造当前HEAD。** 剩余账号额度未知可标UNKNOWN，不代表无限，不购买或切付费。

| 里程碑 | 精确任务 | 模块 |
|---|---|---|
| P1-E-M0 | P1-E-M0-01 | E 系统兼容 |
| P1-F-M0 | P1-F-M0-01 | F 运维监测 |
| P1-L-M0 | P1-L-M0-01 | L 客户实例 |

只按上述任务逐模块执行，任期不一致或基线/分支不一致时停止并交统领协调。

## 3. 允许和禁止修改的范围

本批分配的候选目录（按模块逐一开放）：`contracts/E/**`、`docs/modules/E/**`, `contracts/F/**`、`docs/modules/F/**`, `contracts/L/**`、`docs/modules/L/**`。本地`.git`仅用于自己的任务提交；报告、检查日志、bundle写`/output`。数据库范围：**NONE**。

本次开工只开放`contracts/E/**`和`docs/modules/E/**`；其余已分配模块是队列，须当前模块交付/合并检验后由统领更新范围才可写。实际允许目录取RUNTIME_POLICY/TASK，不自行改权限。

根目录、共享配置、pyproject/uv.lock、公共scripts/tests、src业务代码、Alembic迁移、公共契约格式、其他模块、统领.control、主线和PROJECT_MEMORY不属于本单写入范围。工作区记忆是只读基线，进度写自己的交付目录。未列白名单的文件只读；不要`git add .`。

不接真实模型进FERX、不接厂商API/云电脑产品Bot/tool calling、不做正式GUI/微信接入、不训练、不建设正式行业翻译标准，不把公开参考资料当真实工厂数据。开发工具自身调用模型与FERX产品接入模型必须分清。不能顺手升级依赖、添加平台或替别人修公共代码。

出现确实需要越界/改公共接口语义的情况，保留WIP，在交付目录写T02（原因、精确路径/接口、影响、检查/恢复），仅暂停该任务交统领和用户，不自行扩权。已授权范围内的设计和自检直接做，不重复申请。未经本单授权不启动子代理或后台爬虫。

## 4. 各模块要完成的内容

### E — 系统兼容：P1-E-M0-01

**本轮目标**：连接器协议、能力声明、模拟连接器、连接状态、字段映射边界和故障/未知结果契约。不登录ERP/MES/WMS，不连工厂或客户系统。

**契约必须写清**：read/write/dry_run/reconcile能力、超时/失败/HTTP成功但业务不一致、operation_id/幂等键、未知结果不盲重试、凭证只引用D。SDK/API仅候选接口。

**提供方/调用方及归属**：A消费数据引用，C请求执行/对账，D授权审计，F健康诊断，G/L实例配置；I专业映射未冻结时列OPEN。

原功能台账主责映射（这里只设计本工程范围；下表P2/P3或DEFERRED项不提前实现）：

| 原功能号 | 原功能名称 | 原台账阶段范围 |
|---|---|---|
| 42 | Connector Framework | P1 协议与模拟；P2 选定真实连接器 |
| 43 | ERP Connector | P2 选定测试系统；实际客户厂商按需求逐渐接入 |
| 44 | MES/WMS等通用连接 | P2 选定一种真实协议路径；其余按需求增加 |
| 45 | Connector字段映射 | P1 示例交接；P2 配置映射；行业标准延期 |
| 46 | Connector健康检查 | P1 模拟状态；P2 实际连接状态；P3 查看 |
| 61 | Open API / SDK | P1公开契约；P2公开API文档、最小扩展SDK与一个示例；不另建多语言套件 |
| 74 | 第三方故障隔离 / Circuit Breaker | P1 模拟依赖故障；P2 已接外部依赖；P3 渠道状态 |

本模块至少对 `TC01, TC02, TC06, TC07, TC13, TC14, TC18, TC19, TC33` 写适用性、事先固定的预期及后续验证阶段。引用原门禁中的真实TC含义；本轮M0运行行为均标NOT_RUN，不能凭设计稿写PASS。可补充本任务用例，但不能冒称新增官方TC编号。

### F — 运维监测：P1-F-M0-01

**本轮目标**：健康/基本指标/日志/诊断包、备份资产清单和恢复、升级回退与工程基线的契约。远程维护只留接口，不建运维平台或运维GUI。

**契约必须写清**：liveness与business_readiness分开、依赖故障、诊断脱敏、备份/恢复前后版本和核对项、可确认的基线。已有公共活性接口不是F业务实现证明。

**提供方/调用方及归属**：A声明数据资产范围，B提供模型用量来源，D提供审计/权限，G/L提供配置；不自造另一份权威审计或成本账。

原功能台账主责映射（这里只设计本工程范围；下表P2/P3或DEFERRED项不提前实现）：

| 原功能号 | 原功能名称 | 原台账阶段范围 |
|---|---|---|
| 23 | 运行指标监测 | P1 基础指标；P2 Agent/Bot 指标；P3 展示 |
| 25 | 网络监测 | P1 已有依赖检查；P2 选定网络路径；客户网络后续验证 |
| 26 | 系统健康监测 | P1 后台健康；P2 模型/云电脑健康；P3 状态 |
| 28 | 灾难恢复 | P1 后台重建；P2 新能力恢复；客户RPO/RTO上线前确定 |
| 37 | 远程状态监测 | P1 接口占位；P2 获准测试实例；P3 运维页面 |
| 38 | 远程诊断 | P1 本地诊断；P2 授权测试远程路径；P3 查看 |
| 39 | 远程维护 | P1 留接口；P2 获准测试环境；P3 维护操作 |
| 40 | 远程权限分层 | P1 权限机制；远程启用时实测；P3 展示 |
| 41 | 远程诊断包 | P1 诊断包；P2 新能力资料；P3 下载 |
| 49 | Sandbox测试环境 | P1 独立测试库；P2 模型/连接器/云电脑沙箱 |
| 50 | 升级与回滚 | 各阶段发布验证兼容组合；不承诺任意模块热替换 |
| 77 | 上线基线与验收 | 本期工程基线与记录机制；实际客户部署前后同指标比较DEFERRED，待工厂接入 |

本模块至少对 `TC06, TC17, TC18, TC19, TC20, TC21, TC22, TC33` 写适用性、事先固定的预期及后续验证阶段。引用原门禁中的真实TC含义；本轮M0运行行为均标NOT_RUN，不能凭设计稿写PASS。可补充本任务用例，但不能冒称新增官方TC编号。

### L — 客户实例：P1-L-M0-01

**本轮目标**：两家虚拟企业的配置结构、责任人映射、模式/模块选择和企业词典占位契约。不虚构客户实际工艺、人员或生产参数。

**契约必须写清**：企业实例/配置版本、岗位与责任人、模块开关、未知客户字段、引用错误与隔离。示例明确SYNTHETIC，公开资料不是工厂真实数据。

**提供方/调用方及归属**：D企业权限、G配置版本/装配、J岗位、B模式、C/K责任人交接、I词典确认；不直接写他人表。

原功能台账主责映射（这里只设计本工程范围；下表P2/P3或DEFERRED项不提前实现）：

| 原功能号 | 原功能名称 | 原台账阶段范围 |
|---|---|---|
| 52 | 企业语言词典 | P1 示例客户术语；P2 人工确认机制；P3 编辑 |
| 67 | Responsibility Routing | P1 责任映射；P2 真实运行；P3 编辑 |
| 68 | Enterprise Profile | P1 两家虚拟企业；P2 能力配置；P3 档案管理 |

本模块至少对 `TC01, TC02, TC03, TC04, TC06, TC09, TC21, TC22` 写适用性、事先固定的预期及后续验证阶段。引用原门禁中的真实TC含义；本轮M0运行行为均标NOT_RUN，不能凭设计稿写PASS。可补充本任务用例，但不能冒称新增官方TC编号。


## 5. 每模块必须交付三份产品文件

对当前模块M分别创建：

1. `contracts/M/contract.md`：范围/非目标、原需求号映射、公开操作的输入/输出/错误/企业-对象-动作权限、幂等/revision/审批绑定、提供方/调用方、数据归属、能力/未知/失败语义、开放问题。
2. `contracts/M/contract.json`：按`contracts/CONTRACT_FORMAT.md`包含module_id、contract_version、status、phase、task_id、owner_epoch、requirements、scope、non_goals、operations、data_ownership、dependencies、consumers、capabilities、acceptance_cases、open_questions。操作含name/input/output/errors/permissions/idempotency/revision/approval_binding；不适用项解释原因。版本`0.1.0-proposed`，status=`DRAFT`，phase=`P1`，task_id为本单真实ID，owner_epoch=1。M0能力写CONTRACT_ONLY/UNAVAILABLE，不能写业务已IMPLEMENTED_REAL。
3. `docs/modules/M/M0.md`：T01摘要、范围与需求映射、数据/接口归属、依赖和调用方确认状态、预先固定用例、适用Q01—Q03/Q07/Q11—Q16说明、实际检查/NOT_RUN、风险、回退及下一M1计划。

装配/初始化依赖必须无非法循环；业务流程往返调用另写operations/consumers。尚未与提供方确认的语义标OPEN，不伪造对方批准，不以空依赖数组冒充冻结图。依赖模块尚未实现可明确声明能力，不抢做其代码。

所有模块都应声明：空数据/未接入、无权/跨企业、关闭/缺配置、重复/冲突（适用时）、未知/取消/恢复（适用时）的预期。样例标SYNTHETIC或示例，真实公共参考标PUBLIC_REFERENCE；专业未知转人工，不能改标签掩盖来源。

## 6. 自检、提交和逐模块停止点

当前只做 `E-M0`。完成一个模块就交付、停止本席位产品写入，等统领候选合并/审查/T04；不要先把其余模块一口气做完。统领处理后按新的基线开放下一模块M0，**不得自行进入M1**。

先检查三份文件语义一致、真实需求号、第57项REMOVED、跨模块OPEN及未实现能力；再运行本工作区公共检查入口，保存完整原始日志。运行行为未实现继续NOT_RUN；JSON/静态检查PASS不证明业务行为PASS。

只将当前模块三份文件及必要本模块文档按精确路径加入Git，提交后记录真实source_commit、base_commit及`git diff --name-only BASE..HEAD`。bundle用实际BASE_SHA..HEAD范围建立，不能把字面示例或旧源SHA当证据。

交付目录至少有：`P1-M-M0-01.T03.md`、`P1-M-M0-01.T03.json`、原始检查日志、`P1-M-M0-01.bundle`。T03字段为seat/module/task_id/owner_epoch/base_commit/source_commit/changed_paths/bundle、需求与交付对照、预期/实际/结果、能力清单、OPEN/NOT_RUN/风险、回退。

本席位seat=`grok-build`。CLI `/output`实际映射到统领`/home/bbj/文档/ChatGPT/FERX工程/.control/seats/grok-build/output`，bundle字段可据此写实际宿主映射路径；Antigravity报告原始DELIVERY路径，统领核对并搬入私有交付位置后转换其合并记录。不要直接调用主工程ferx_merge.py、push/sync主线或给自己写APPROVED。

自检检查入口和bundle操作见下节。完成后正常退出受控CLI任务会话并停止自己的后台写入，释放写入锁；桌面Agent停止当前任务编辑。不能只说“完成”却保留写入进程。其他AI合并后base可能变旧，保留产物等统领协调，不能强推/reset/丢WIP。

## 7. 本席位操作说明

在受控运行时工作目录/workspace执行：

```bash
python scripts/ferx-dev check > /output/P1-E-M0-01-check.log 2>&1
```

其他模块替换为其真实任务ID。先保存真实BASE_SHA和源提交，然后执行`git bundle create /output/P1-E-M0-01.bundle BASE_SHA..HEAD`，其中任务ID与BASE_SHA都替换真实值。所有写入命令都经任务入口；当前WAITING_USER_START时入口拒绝写入是正确行为，不能绕过。

## 8. 完成判定

你最多报告“本模块M0候选交付完成，等待T04”。最终流程是：唯一写入者停止/冻结 → Codex核对范围与语义/调用方 → 未参与者独立审查（Codex实现的D/G不能唯一自审）→ 独立候选合并与Linux适用检查 → 串行合入main → 实际main复验 → T04明确APPROVED。公共脚手架复核DEFERRED不会阻挡本次M0开写，但不取消这个每模块合并检验流程。
