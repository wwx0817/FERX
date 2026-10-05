# T01 — S4 Antigravity / Gemini 首批任务

日期2026-10-04；工程P1；里程碑P1-A-M0, P1-H-M0, P1-I-M0, P1-J-M0, P1-K-M0；任务P1-A-M0-01, P1-H-M0-01, P1-I-M0-01, P1-J-M0-01, P1-K-M0-01；每个模块分别交付和审查，不作为新增里程碑。owner_epoch=1。

## 用户授权与精确范围

用户本次正式开工消息授权统领建立工作区、隔离、P1计划与四家首批分配。具体本任务：A/H/I/J/K范围契约。

A来源/数据引用及空结果；H消息与渠道占位，无GUI；I示例映射和未知转人工，无正式语义；J岗位/部门/会话和只读进度；K带示例标签固定分析，禁止无证据结论。

有效规范r3+隔离补充v1.0，其余r2、功能台账r1。先读根AGENTS/PROJECT_MEMORY、docs/开工总控.md、P1里程碑计划、任务启动提示词及AI开工文件阅读入口、基线第6—7节、主规范、隔离补充、门禁与T01—T05模板。

## 实际准入记录

- 实现者：S4 Antigravity / Gemini；指挥Codex；独立复核Codex只读审查，受影响调用方核对；不得自批。
- 主责不是通用改写权限。本单只授权模块AHIJK的M0文档/契约；暂不授权业务源码、迁移、全局锁、共享认证/装配或其他模块写入。
- 工作区：`/home/bbj/文档/ChatGPT/FERX工程/workspaces/antigravity`；运行时内部`/workspace`；分支`p1/antigravity/m0-contracts`；独立克隆。
- 基线：工作区`BASELINE.json`的真实SHA；契约0.1.0-proposed，合并批准前为DRAFT。
- read_scope：该冻结基线公开规范/骨架与所有公开契约（无秘密）；其他席位目录和宿主个人资料不挂载。只读核对不授予修改。
- write_scope：`contracts/A/**`, `docs/modules/A/**`, `contracts/H/**`, `docs/modules/H/**`, `contracts/I/**`, `docs/modules/I/**`, `contracts/J/**`, `docs/modules/J/**`, `contracts/K/**`, `docs/modules/K/**`；本地`.git`用于本任务提交；报告与bundle仅`/output`。其他文件均只读。
- database_scope：NONE；无数据库令牌、生产/客户资料或外部业务写入。
- 网络（用户2026-10-04最新修订）：编码客户端使用现有宿主VPN/DNS，不再逐域名申请；禁止任务外爬取、购买或外部业务写入。CLI仍使用专用HOME，Antigravity按用户要求改为正常桌面账号，去掉agy工程接入。此修订覆盖原严格网络隔离要求，模块写入范围和合并门禁保留。
- 资源：RAM8GiB/CPU400%/PID256，临时512MiB，持久预算2GiB（无硬配额），无GPU或宿主管理权限。进程只见本任务。
- user_cross_scope_approval：本次用户消息上述精确分配；未来越界无。
- 适用：AIW-001—004、007—012，ARC/DAT/API/SEC/TST适用条款，Q01—03/Q07及文档交付门禁；不要对不适用项假造PASS。
- 前置：起始M0无上一模块里程碑；用户已允许M0先行，公共G0独立复核延后，不作为本次文档/契约开写前置。实际执行目录/SHA/任期须核对，不伪造模型或额度结果。
- entry_result：READY（2026-10-05用户正式宣布）；仅当前首模块M0，以最新版TASK/BASELINE和任期为准，不是里程碑APPROVED。

## 目标、依赖、交付与验收

按docs/P1里程碑计划的首M0六项验收逐模块交付 `contracts/<模块>/contract.md`、`contract.json` 和 `docs/modules/<模块>/M0.md`。机器可读契约格式先参照`contracts/CONTRACT_FORMAT.md`，不改公共格式。每模块映射原台账中的真实需求号，不编造编号。

所有跨模块操作写公开接口的提供方/调用方与依赖状态；D提供企业/对象/动作权限和审计、G配置/启停、L实例、C批准/任务；不得直接导入他人内部或改他人表。待协定接口列OPEN，不能伪造提供方已批准。数据归属写本模块候选表/文件/缓存/事件，不建正式表或迁移。

预先固定用例：空/未接入返回明确能力；禁用/缺配置明确拒绝；跨企业/无权动作拒绝；样例标注SYNTHETIC/模拟，专业未知转人工；适用幂等/超时/未知结果/取消/恢复用例引用TC，不适用说明原因。M0验证JSON/字段完整/需求与接口一致，运行行为留给M1/M2，不用文档声称行为已执行。

非目标：真实模型/行业数据治理/正式翻译标准/专业效果、tool calling/云电脑/正式GUI、提前M1代码、任何购买或付费切换。

按模块分别提交；T03必须有task_id/owner_epoch/source_commit/base_commit/changed_paths/能力清单/原预期与实际/原始证据/NOT_RUN及风险/回退。输出到/output，执行 `git bundle create /output/<task_id>.bundle BASE_SHA..HEAD`（BASE_SHA替换真实值，不能用字面示例）。完成后停止写入，等待该模块T04；不得自行APPROVED/自进M1。

Claude待订阅仅影响执行准入，不影响本任务内容；到位后只需核对最新版base、账号/模型和空闲实现线，不重建模块。

## 用户最新执行方式修订（2026-10-04）

用户明确只为防止AI乱动代码，采用代码保护与白名单合并；不再要求各席位完整系统/网络隔离。Codex当前聊天继续统领，独立CLI登录暂缓；Grok CLI已真实登录/模型/只读工具通过，Antigravity使用桌面版，Claude仍等待。长期分工、M0范围与独立复核要求不变。

本席位桌面工作目录为`/home/bbj/文档/ChatGPT/FERX工程/workspaces/antigravity`，报告和bundle写同目录`DELIVERY/`，替代CLI内部`/output`路径；统领核对后搬入私有交付位置执行门禁。普通桌面编辑保护并非OS安全沙箱。未READY时所有产品文件只读；READY后只开放上述AHIJK的contracts/docs白名单。桌面只使用本工程专用入口，不调用agy，不推送origin/主线。账号/模型是否可用由桌面实际只读探针确认，CLI的历史失败不作为桌面准入结论。

桌面资源为计划预算，未施加旧CLI的8GiB/400%/PID cgroup硬限制；普通桌面有宿主可见性，read_scope是任务权限，不是OS不可见保证。旧资源/不可见记录为历史，不覆盖本修订。

## 当前调度与团队两线（2026-10-04）

用户允许M0文档/契约不等待Grok公共复核；该复核DEFERRED，不假记PASS。用户最新要求先完成检查，等本人再次宣布：当前只准备/只读核对，不写模块契约，不开发M1。

两条实现线是主力团队和通常暂停的替补团队，不是AI人数限制。正式宣布后主力Codex D/G、Antigravity A/H/I/J/K、Grok E/F/L同时做各自M0；Claude B/C到位后加入主力。替补尚未派工、PAUSED。任务精确范围、唯一写入者、逐模块交付/合并检验和禁止自批不变。不得自己将任务改READY。

## 用户亲自转发的完整派工附件（2026-10-04）

`docs/派工包/P1-M0-20261004/02-Antigravity-第一里程碑任务.md`，版本FERX-20261004-P1-M0-v1。附件包含本席位各模块首M0精确目标、真实需求编号、交付与停止点；不扩大上述写入白名单。用户先发文档/核对，再在当前Codex聊天宣布正式开工；本单状态是编写时快照，执行以统领最新版TASK/BASELINE和准入记录为准。

## 最新生效放行（2026-10-05）

用户已正式宣布，等待条件解除。先读docs/派工包/P1-M0-20261005/00-正式开工放行说明.md；准确任务、base SHA、owner_epoch和白名单以最新版TASK/BASELINE/RUNTIME_POLICY及统领记录为准。当前只开放本席位首模块M0，其余本席位模块仍排队，完成后停止/交付/检验再逐一开放，不提前M1。上方10月4日等待描述为历史快照。


## 最新覆盖：本批启动（2026-10-05）

用户本人已宣布本批开工。旧等待/单首模块/统领公共代码实现职责为历史快照；当前实际任务、精确base/独立分支/阶段/任期/路径见工作区TASK/BASELINE/RUNTIME_POLICY与docs/派工包/P1-M1-20261005/08-正式开工与权限说明.md。原公共代码任务移交Codex开发epoch2，完整09-T01/10-T05；当前七个缺失模块M0已READY，Claude实际准入未到，M1仍等待G0与真实阶段门禁。不得凭本批宣布绕过M0或G0，不需用户再次宣布已启动范围。原A/D/E已APPROVED不返工，返修确认原范围立即恢复。
