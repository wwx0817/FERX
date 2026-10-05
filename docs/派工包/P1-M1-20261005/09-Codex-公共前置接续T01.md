# T01 原公共前置接续（Codex开发席位）

2026-10-05；task_id=P1-COMMON-M0-01；owner_epoch=2；状态READY，仅本文件精确范围。原公共任务、原M0/G0收尾，不新增模块或业务任务。用户本次宣布开工并限定统领不承担代码任务，故原统领公共实现者已停写，开发由用户另开的Codex席位接续。原任期1证据/超时/DEFERRED不覆盖，T05见10。

- 工作区：`/home/bbj/文档/ChatGPT/FERX工程/workspaces/codex`；受控环境/workspace。
- 精确base：`25999b40ed577e3c28ea8dd833314f3c3447dddc`。
- 公共分支：`codex/kickoff-20261005/codex/common-m0`。G-M0另分支，不混提交。
- 产品写入/任务Git：从主工程调用 `python3 scripts/ferx_sandbox.py codex -- <命令>`；无需Codex独立CLI登录，不启动第二作者。
- 共同规范：原r3/r2、隔离用户修订、本包05、原公共M0-T01及最新08；冲突由本T01的最新任期/精确范围覆盖，未赋予统领控制权。
- 允许路径：`scripts/ferx_merge.py`, `scripts/check_contracts.py`, `scripts/ferx-dev`, `scripts/ferx_sandbox.py`, `scripts/ferx-seat`, `scripts/ferx-antigravity-desktop`, `tests/test_merge_gate.py`, `tests/test_seat_capacity.py`, `tests/common`, `docs/public`, `deploy`。这些为原公共脚手架/质量/隔离/环境准备职责；G-M0路径虽同席位READY，COMMON分支交付不得包含它们。
- 禁止：主工程/.control/其他工作区、AGENTS/记忆/任务控制、pyproject/锁、src/shared/bootstrap、apps装配、任何模块业务代码/契约（COMMON交付）、正式业务表/迁移、个人凭证、宿主管理套接字、购买/真实模型/生产。
- DB=NONE。不访问M0探针库或宿主Docker；如需环境验证，提交无秘密操作说明/T08由统领执行已授权准入检查。
- 独立复核Grok Build，Antigravity备用；实现参与者包括原公共Codex与本Codex开发者，不得自批。

## 目标与预先固定验收

1. 以现有ferx_merge.py为起点支持原M1：明确task/module/milestone/owner_epoch/control revision，精确白名单覆盖源码/独立测试/manifest/契约和变更阶段；M0三文件门禁继续有效。不能将M1改名M0蒙混，也不能为单模块开放全部src/tests/contracts。
2. 支持已登记同批任务的唯一写入者、阶段前置与准确分支/基线核对；交付冻结和其他已获准任务继续的能力要实测。有实际单任务权限入口才声明IMPLEMENTED_REAL；没有则明确席位冻结限制，不写假可用命令。
3. 保持serial prepare/apply、bundle来源与scope、旧任期拒绝、已变化main拒绝旧T04、真实独立非实现者、Linux候选和实际main复验、失败保全。公共COMMON接续应有明确范围/引导入库方案，不能用开发者修改的未审脚本自己apply主线。
4. 适用迁移/DB任务必须验证批准范围、唯一head、版本、受限角色/独立DEV PG检查和空库/升级证据；未准备的持久化拒绝准入。只完善公共检查与无秘密准备说明/模板，不实现业务schema，不自动创建客户/生产库，不复用探针权限。deploy改动仅为原开发环境准备，保留固定镜像/digest及现有M0探针边界。
5. 自检至少真实覆盖：合法M0保留；合法M1范围；M1假M0/错阶段、跨模块/共享文件、错误任期/版本/分支、并发写锁、缺前置、非独立/缺报告、main变化、候选失败、不适用迁移，以及冻结/恢复不会假放他人范围。为当前改动设计有效反例，不能只镜像实现。
6. 原四统一入口行为不回退；旧M0静态业务NOT_RUN语义不冒充M1行为PASS。运行 `python scripts/ferx-dev check`，附全部原始输出和真实退出码。旧19测试与新增门禁测试分别计数。没有运行的Docker/PG/跨机检查NOT_RUN，不伪补。

## 交付与停止点

source仅上述公共白名单，T03.md/json、逐文件摘要、实际UTC起止/环境/参与者/用例、原始日志、Git bundle到/output，名称P1-COMMON-M0-01。按最新BASELINE真实base创建bundle；请求REVIEW_CURRENT_MILESTONE，不称G0 APPROVED。收到新候选后Grok绑定真实source/candidate/target/epoch独立复核；统领核真实适用环境/入库和main复验后才决定G0。

公共门禁交付后停止该COMMON分支写入；可以在另一个已READY G-M0分支完成G契约。不得在G0未批准时开始D/G-M1，不修改自己权限，不越界补业务代码。遇到必要scope以T02指出具体路径/原因，统领按现授权处理；不把“统领不写代码”解释为拿主工程管理员权限。
