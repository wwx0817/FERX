# FERX 工程工作入口

当前执行快照（2026-10-05，本批新交付复验）：M0_PREREQUISITES_REPAIR_G_REVIEW_F_APPROVED_M1_WAIT_GATES。A/D/E/F-M0 APPROVED，F实际产品main=cbfe6bb67d28f538f1df989294afce6a695c5125，进度4/48=8.33%。Codex公共epoch2 CHANGES_REQUIRED已READY，用户明确只增tests/test_registry.py，其余原公共范围；G原source f9c385d只读等真实Grok独立，不能Codex唯一自批。Antigravity H-M0 epoch1返修READY、I/J/K原M0 READY但未交付；Grok L-M0 epoch1返修READY、F完成只读。三席位TASK/BASELINE/政策已同步、真实正反权限检验完成；原作者base25999/任期/历史WIP不改，已在锁下切Codex COMMON、Grok L分支。先读docs/reviews/P1-前置交付-20261005-检验与合并T04.md与docs/修订单/P1-前置检验-20261005/。当前公共门禁新实现未安装，真实保护仍席位级；G0不批准、M1未READY，Claude等待，替补PAUSED。用户亲自转发修订/独立复核文档，统领不代写任何代码、不启动作者/模型或发消息，不自动旧CLI重试。已宣布本批继续有效，真实门禁到位后无需再次宣布；同任务确认返修同次恢复权限。

开始在本工程工作时，先读取根目录的 `PROJECT_MEMORY.md`，了解用户要求、已确认的工程信息及尚未提供的信息。

用户要求助手担任 FERX 工程的统领，并将工程文件夹内容保存为项目记忆。完成影响工程结构、目标或进度的工作后，将已确认的信息和日期更新到 `PROJECT_MEMORY.md`。

项目记忆中的目录清单是历史快照；判断当前文件状态时重新检查实际目录。

## 2026-10-04 正式开工执行规则

当前阶段 P1。先读 `docs/开工总控.md`、`docs/P1里程碑计划.md`、`TASK.md`（工作区内）及任务引用的 AI 开工规范。r3 与 2026-10-04 隔离补充有效，其余沿用 r2 和功能追踪 r1。

开发席位只按当前 T01 和 owner_epoch 执行。长期分工不扩大本任务权限；未列入白名单的文件只读。根目录、公共配置、锁文件、迁移、任务控制、他人模块、主线及项目记忆只由统领在获准公共任务中修改。工作区中的 PROJECT_MEMORY 是只读基线，进展写 `/output`，统领核实后更新主线记忆。

CLI产品写入必须经`scripts/ferx-seat`或`scripts/ferx_sandbox.py`的任务白名单入口；Antigravity按最新修订使用专用桌面入口。不要复制宿主登录、秘密或用户级配置。两条实现线按主力团队/替补团队区分，不按AI人数计数；一任务一写入者，Claude当前预留。子代理不得自行启动或扩大权限。

### 用户最新修订：代码保护与Antigravity桌面版

2026-10-04，用户明确隔离目的是防止AI乱动代码，要求Antigravity使用桌面版并移除其CLI工程接入，Codex独立CLI登录暂无法完成。此用户修订覆盖本文件及开工资料中与之冲突的严格网络隔离/全席位CLI准入要求，其余模块范围、P1限制、两条实现线、交付与独立审查不变。

Codex当前聊天继续担任统领，独立CLI席位暂不启用，不阻断已准入席位。Grok CLI保留任务文件挂载白名单，网络使用现有宿主VPN/DNS，不再逐域名申请。Antigravity使用正常桌面账号和独立clone，受控入口给基线设置只读权限、准入后只开放本任务目录、禁常规Git推送；这属于普通编辑保护，Linux文件所有者可以主动改权限，不是恶意程序安全沙箱。最终白名单、准确版本、候选合并、独立复核与主线检验仍由统领强制执行。

Antigravity桌面交付目录为工作区`DELIVERY/`，已忽略入Git；统领将经过核对的T03/bundle搬入私有交付目录再执行合并门禁。桌面里不调用agy，不选择主工程作为工作目录，不修改控制、其他模块、公共文件或主线。实际准入以TASK/BASELINE及最新统领记录为准。

### 历史调度：团队两条线，等待用户宣布（2026-10-04；由下方10月5日放行覆盖）

用户允许M0文档/契约不再等待Grok公共独立复核；该复核DEFERRED，不得伪造PASS或公共G0 APPROVED。用户随后明确：先完成检查，等本人再次宣布；当前Codex/Antigravity/Grok模块任务WAITING_USER_START，不写模块契约或业务代码。

“两条实现线”指一条主力团队、一条通常暂停的替补团队，不按AI人数计数。用户下一次宣布后，主力Codex D/G、Antigravity A/H/I/J/K、Grok Build E/F/L同时开展各自M0；Claude B/C占位，到位后加入主力。替补团队未派任务、PAUSED，不自行接管。每任务唯一写入者，交接保全WIP/任期；不得自行改控制状态。

Antigravity首次在自身工作区如实报告实际模型、目录、Git SHA、任务与任期；核对不一致则停止。无需额外CLI登录。正式宣布与任务READY一致后才开始A-M0。Codex当前聊天按受控命令执行D/G，无需独立CLI登录。

首里程碑是 P1-各模块-M0。只交范围、契约、数据归属、用例及风险，不抢做 M1；P1 不接真实模型、云电脑 Bot、tool calling、正式 GUI 或行业正式标准。能力分别标识 IMPLEMENTED_REAL / IMPLEMENTED_SIMULATED / CONTRACT_ONLY / UNAVAILABLE，结果沿用 PASS / FAIL / NOT_RUN / NOT_APPLICABLE / DEFERRED。

完成后提交 T03、原始证据和 Git bundle，停止写入等待 T04。开发者不得自行批准自己；候选合并、Linux 检查、独立复核、主线复验与统领明确 APPROVED 全部满足后才进入下一个里程碑。跨任务边界暂停并记录 T02，由用户本人批准后调整，已有任务内授权不重复申请。接力先冻结旧写入者、保全 WIP、递增 owner_epoch 并复验。

### 最新生效：正式开工与Codex新聊天开发（2026-10-05）

用户本人已宣布文档发出、正式开工，并要求打开权限，具体Codex开发由用户新开的聊天执行。先读docs/派工包/P1-M0-20261005/00-正式开工放行说明.md。本主工程聊天只统领/检验/合并，不再编写D/G；新的Codex开发聊天为D/G唯一写入者，旧任期1已冻结保全，新owner_epoch=2，首任务D-M0。其完整任务为docs/派工包/P1-M0-20261005/01-Codex-新聊天开工任务.md。无需独立CLI登录，产品写入/本任务Git通过根scripts/ferx_sandbox.py codex的受控命令，不能宿主直接写或调用Codex CLI再开第二写入者。

Codex D、桌面Antigravity A、Grok Build E三家准确首M0任务READY，其余本席位模块排队。收到旧派工文档里的WAITING_USER_START不要重复等宣布，先核对最新TASK/BASELINE/任期；不一致则报告，不自行改控制。Claude仍WAITING_DEPENDENCY，替补PAUSED，M1未放行。Grok Bot/Muse公开资料首批READY，由用户在各自云窗口启动；实际环境未知不假说已建库，仿真生成仍DEFERRED。独立复核及每模块合并检验等原约束继续。

### 最新覆盖：首批交付检验、仅准备返修文档（2026-10-05）

用户报告三家完成后要求检验，并明确有问题先由原作者修改、修改指令由用户本人发送，统领提供对应文档。本次已冻结D/A/E原任务；当前不是READY。先读docs/reviews/P1-M0-20261005-首批T04.md及docs/修订单/P1-M0-20261005/。A/E为CHANGES_REQUIRED，D为WAITING_DEPENDENCY（候选静态通过，Grok的D只读独立复核超时，无完整意见），无产品候选合入main。

本次只准备修订单，不代改产品、不启动原作者、不自动恢复READY。用户发送后由统领恢复A/E原M0白名单；同一写入者保留原任期/WIP，R1是重交轮次，不是新里程碑。Codex G、Antigravity H/I/J/K、Grok F/L、M1和替补未放行。第二里程碑设计暂缓，先处理交付问题；用户期望后续每家约4—5小时连续有效工作包已记录，不能以凑时长或跳过门禁代替设计。之后设计完成仍等用户指令才能编写各AI下一批任务。旧公共复核DEFERRED，不自动重试；原失败及D新超时保留。

### 最新覆盖：R1复验、A集中R2与D/E只读核对（2026-10-05）

最新用户“修改完成，你检验；第二里程碑等我指令”有效。A按R2原范围READY，不等第二次宣布；D/E没有原问题返工要求，仅以--read-only入口写独立/提供调用报告，产品FROZEN。当前无产品APPROVED/合并；精确包MANIFEST/实际TASK为准。历史首次缺失不伪补，原报告/失败保全；D独立意见不能由Codex唯一自批，公共复核仍DEFERRED且旧超时不自动重试。第二里程碑设计本身、下一批派工与M1均等待用户指令。

### 最新覆盖：D/E批准合并，A-R3开放（2026-10-05）

用户已报告三家完成并要求检验。D真实Grok独立意见与D/E双向职责核对已核，D/E各自M0文档APPROVED并经ferx_merge.py串行合入main、实际Linux复验PASS。D/E作者产品FROZEN表示已完成后停写，不需重复修复/重复独立报告；排队G/F/L和M1不自动开放。A-R2有原范围回退及未关闭语义/证据问题，CHANGES_REQUIRED，原三文件白名单已READY(R3)，同任期1，不再次等待用户宣布。修改单由用户亲自发，不由统领启动AI或发消息。最新文档见顶端快照，历史等待独立意见/无产品合并状态被本条覆盖。批准只限M0候选契约，业务NOT_RUN/运行UNAVAILABLE，D/E字段编码、C证明/事务、错误/装配图OPEN为运行启用前条件。第二里程碑具体设计及下一派工等待用户指令，约4—5小时完整有效工作包偏好保留。

### 最新覆盖：A-R3检验结束，等待用户（2026-10-05）

用户明确“检验Antigravity，他说完成了。验完后，等待我的指令”。A-R3作者d3c505351050638d10fd23e4c33a41c691b7d22c/epoch1，三文件/bundle/前后摘要一致，原R2保全；新候选6295b9963049b01a1056919ec9a9a8c927d26bc2在Linux静态PASS，但查询输出/状态、请求作用域/重放、元数据/备份版本、加载/TC/Q07和时间/报告保全仍需修复，CHANGES_REQUIRED，A未合入main。五操作/版本/消费者恢复及不可变追加等成果保留。原A编辑范围READY仅保留权限，执行状态WAITING_USER_INSTRUCTION；不因定时器或新文档自动启动R4。统领仅准备剩余修改文档供用户决定转发，不发外部消息/启动作者/派新任务。D/E批准停写不变，下一模块/M1/第二里程碑设计及派工均等用户指令。

## 最新覆盖：A-R4验收通过，首批交付完成后等待用户（2026-10-05）

当前执行快照（2026-10-05，A-R4验收完成）：首批D/A/E三个模块M0文档全部APPROVED并合入main，Linux实际主线复验PASS，产品main=43efb57cb19228dbe68e444c940c9533f79e3ab7。三作者产品FROZEN表示完成后停写，无原阻断返修；当前M0_FIRST_BATCH_APPROVED_WAIT_USER。先读docs/reviews/P1-M0-R4-20261005-首批交付验收T04.md及实际TASK/BASELINE/T04。能力CONTRACT_ONLY、运行UNAVAILABLE、业务NOT_RUN；A的Q07完整会签和10OPEN、D/E运行OPEN仍保留，不伪造PASS。其他九模块M0/P1未完成；下一模块、M1、第二里程碑具体设计及新派工等待用户指令，本聊天不代写产品/启动作者/发外部消息。

用户要求先检验Antigravity，能交付则等待本人指令再设计第二里程碑。本次准确作者A source=6129b472cfc0e51c8e7792f3d32ef51206b53f2d/epoch1、整合source=8260e8d2bcd0936d776771d597ffae99e377a944、候选与实际产品main=43efb57cb19228dbe68e444c940c9533f79e3ab7，target=a149ec5749569da749deb1d50fce401f5a1f937c；三个产品文件原字节未改，D/E已审字节未改。实际独立A内容阅读/已批准D/E公开契约组合比较、门禁apply与Linux主线复验已完成。Q07 NOT_RUN/OPEN保留的是运行前完整双向接口确认，不把统领比較冒充他方会签；原R3要求的诚实OPEN/default-denial达到本轮M0文档标准。无新增模块权限、无下一轮返修，报告低影响勘误留T04。

D/E既有批准/真实独立与双方职责意见不重开。A/D/E均FROZEN停写，其他排队模块与M1没有放行；Claude等待、替补PAUSED，Bot/Muse无新验收不假说建库，仿真业务数据DEFERRED。下次设计/派工先读统领内部复盘，约4—5小时完整有效工作包偏好保留；当前不开始设计，不发送作者消息。

## 最新覆盖：P1第二里程碑设计分配完成（2026-10-05）

当前执行快照（2026-10-05，第二里程碑设计完成）：按用户新指令完成原P1四家M1任务设计分配，文档在docs/派工包/P1-M1-20261005。M1_DESIGN_COMPLETE_WAIT_START_AND_GATES，不是实际开工；A/D/E M0 APPROVED，模块批准节点3/48=6.25%（非工时/代码百分比），其余九模块M0未完成。作者产品仍FROZEN/Claude WAITING_DEPENDENCY，未改新任务READY、未写业务。开工前公共G0/真实M1门禁/准确base与路径/适用DB准入必须就绪，缺M0模块先M0后M1。每窗240—300分钟有效估算，原分工不变，C复杂目标可多窗；确认同任务返修时同次保全旧交付并立即恢复原白名单，不等用户再宣布，跨界仍按原约束。用户亲自转发，本聊天不启动作者/发消息/自动跨M2或P2。先读本包00说明/共同规则、docs/P1进度.md及实际TASK/BASELINE/T04。

Codex D/G、桌面Antigravity A/H/I/J/K、Grok Build E/F/L、Claude B/C主责保持，76有效需求及57REMOVED、13个原M1规划ID已核。Claude先B/C-M0后M1；其他独立部分可先行，缺C证明E写默认拒绝、完整审批闭环待B/C。

公共G0独立仍DEFERRED不假批准，不自动旧CLI重试；ferx_merge.py当前M0限定，M1阶段/代码/测试/迁移检查需在原公共M0范围准备。G0未批准只做实际READY的M0，不能借纯逻辑写M1。G0/自身M0通过且M1 TASK READY后，个别提供方/DB缺失才可做无关纯逻辑；真PG/RLS/单迁移证据不能用Mock或M0探针替代。设计不等于当前代码准入。

同任务确认CHANGES_REQUIRED时，保全旧提交/报告/bundle并形成具体修订单，同次恢复原白名单READY、同步TASK/BASELINE/控制并核可写与越界拒写，不等文档已发或用户重复宣布；不接力/增epoch/reset/代写产品。低影响报告勘误留T04，真实权限/数据/未知写/关键审计矛盾仍阻断。

## 最新覆盖：本批正式开工、统领仅权限与检验（2026-10-05）

当前执行快照（2026-10-05，本人已宣布本批开工）：USER_STARTED_M0_PREREQUISITES_READY_M1_WAIT_GATES。Codex开发席位epoch2接续原P1-COMMON-M0-01并补G-M0；桌面Antigravity epoch1 H/I/J/K-M0 READY；Grok Build epoch1 L/F-M0 READY；Claude B/C已备分支，实际准入未到WAITING_DEPENDENCY。A/D/E-M0 APPROVED字节和原交付保留，进度仍3/48=6.25%。本聊天仅权限、交付检验和受控合并，不写任何产品/公共/迁移代码、不启动作者或消息。公共旧实现者已停写，接续代码唯一写入者为用户Codex开发聊天，公共任务任期1→2，独立Grok。M1仍未READY：G0独立DEFERRED、M1门禁/适用DB前置未完成；按本次启动授权真实核准后放权限，不重复要求宣布。先读docs/派工包/P1-M1-20261005/08-正式开工与权限说明.md、09公共接续T01/10交接T05及各自最新TASK/BASELINE/RUNTIME_POLICY。当前base25999b40ed577e3c28ea8dd833314f3c3447dddc；每任务独立分支已建、旧分支/bundle已保全，不reset。确认同任务返修同次立即恢复原白名单。当前真实冻结仅席位级，不假称模块级能力；替补PAUSED、M2/P2未放行。

当前用户明确“我宣布开工，你放权限，你这个聊天仅负责放收权限和交付结果检查，不承担代码书写任务”。此要求覆盖历史本聊天公共代码实现职责。原公共任务的公共脚本/质量/隔离/环境前置代码按09移交到Codex开发席位独立分支和精确白名单；不把宿主/.control/控制/锁/全部业务目录交给开发者。该接续是原任务收尾，不新增模块/业务。

本批缺失M0可在同席位逐个独立分支执行和分别交付；M1不是当前代码准入。只有真实G0/本模块M0/阶段门禁/准确TASK和适用DB前置通过后，统领按已获本批授权开放相应M1，无需再次宣布。Claude实际到位准入同理，不自行改READY。每个模块交付停该分支，旧入口检验仍需席位锁空闲；收权用于准确检验，其他已获准范围和同任务返修结束检验后及时恢复，不长时间挡作者。
