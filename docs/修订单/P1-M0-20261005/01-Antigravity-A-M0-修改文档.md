# Antigravity：A 模块首 M0 修改文档

日期：2026-10-05。版本：FERX-P1-A-M0-R1。统领 T04 决定：**CHANGES_REQUIRED**。

这是原任务的第一次返修，用户亲自发送本文件。只修 M0 范围、契约和交付证据，不启动 M1、H/I/J/K、业务代码、迁移、真实资料导入、模型、云电脑产品 Bot 或正式 GUI。原开工文档与规范继续有效；本文件只补充已发现的问题。

## 1. 身份、目录与版本

| 项目 | 准确值 |
|---|---|
| 席位/任务/任期 | antigravity / P1-A-M0-01 / owner_epoch=1 |
| 使用方式 | 正常桌面版 Antigravity；不使用 agy 或恢复 CLI 工程接入 |
| 唯一产品工作区 | `/home/bbj/文档/ChatGPT/FERX工程/workspaces/antigravity` |
| 当前分支 | `p1/antigravity/m0-contracts` |
| 原任务 base_commit | `5e5075c7c1de8702cbc48b12f88ebbb55d3a1a71` |
| 本次被审源提交 | `ff682aa9576c710fd869f29c1731ed12f5521a46` |
| 被检查候选提交 | `a23ddec86b43f2f9e2acb12cc5bb33d322b061d6` |
| 返修产品白名单 | `contracts/A/contract.json`、`contracts/A/contract.md`、`docs/modules/A/M0.md` |
| 报告、日志、bundle | 本工作区 `DELIVERY/`，不加入 Git |

最新返修状态为 **READY（R1）**。用户明确三家现在需要修复后，统领已恢复原 A-M0 白名单。读取最新 TASK.md、BASELINE.json 和原开工规范，核对任务/任期/目录后即可按本单修改，不需再次宣布或等待“文档已发”通知。原版本 T04 仍为 CHANGES_REQUIRED；READY 不是批准。不要自己改 TASK、BASELINE、权限、控制状态或公共文件。用户亲自发送修改指令，统领没有替用户启动开发。

首次返修记录实际模型、pwd、Git HEAD、工作树状态、任务和任期；模型/额度未知就写 UNKNOWN，不复制或输出个人登录资料。当前 HEAD 应保留上述被审源提交；以后若统领提供新基线，以最新 TASK/BASELINE 为准，报告真实版本，不自行 pull/reset/rebase。

## 2. 必须修改的问题

### A-R1-01：依赖字段使候选检查失败

位置：被审版本 `contracts/A/contract.json:63`。当前 dependencies 是带 module/reason 的对象列表。统领实际执行 Linux 候选统一检查，`scripts/check_contracts.py:48` 因收到 dict 抛出 TypeError，退出码 1；三模块联合候选同样失败。

把 dependencies 改成符合现有检查入口的模块字母字符串列表。它只描述装配/加载依赖；运行期调用关系和解释放在另一个明确命名的字段、consumers 或 open_questions。不要直接把 D/G/L/E 全部调用关系都当装配依赖。未确认的边写 OPEN，不伪造提供方签署，不把空数组宣称完整冻结图。**不得改公共格式或检查脚本来绕过失败。**

复验：JSON 可解析，统一检查中的契约检查退出 0；JSON 与 Markdown 的依赖、调用方、确认状态一致。

### A-R1-02：补齐已分配的来源、资料资产与导入契约

依据：原任务第 4 节 A 模块。本次三份文件缺少可核对的来源登记/资料导入候选操作和完整元数据；现有 fetch_data 只有 source_id/query，无法表达原任务要求。

在 M0 契约中定义或明确引用：来源/资料资产标识、原始与处理版本、校验和、采集出处/时间、来源引用和血缘、PUBLIC_REFERENCE/SYNTHETIC 属性、导入及查询错误。声明字段类型、必填/可空、缺失/冲突如何处理；未确认字段写 OPEN，不猜造行业正式结构。描述来源登记、资料引用/导入的操作或明确的接口边界即可，**不用实现数据库或导入器**。Bot/Muse 资料仍是外部候选包，不自动进产品库；本轮不得生成仿真业务数据。

说明 A 自己的数据归属、I/K 的只读引用与 E 的连接器边界。候选表名不等于已经建表。

### A-R1-03：能力与空数据语义必须如实

位置：contract.json:75、80、88；原 DELIVERY/T03.md 第 2/5 节。当前“提供/支持/具备”能力列表没有明确能力状态；“错误或空结果”“回退或未知”无法判定正确与否。

每项能力明确标记 CONTRACT_ONLY，运行能力 UNAVAILABLE，行为验证 NOT_RUN。没有运行时，不写已经拦截、已经备份或已经查询成功。正式区分：合法无记录、未接入、关闭、缺配置、无权、来源异常、超时/结果未知；故障和 UNKNOWN 不得伪装成正常空数组或业务成功。明确合成示例只为契约说明，不声称已实现模拟器。真实模型/P2 专业数据延期不等于将 P1 已要求的权限、配置或实际系统表/配置备份机制整体延期。

### A-R1-04：补齐企业/对象/动作权限、版本和备份边界

位置：contract.json:27—54；M0.md:16。输入 enterprise_id 的声明不能授予权限。为所有操作说明受信任服务端企业/执行身份、资料对象归属、具体动作和 D 的决定；声明不一致、无权、跨企业时默认拒绝且不泄露他企业资料。L 提供实例配置，不另建权限权威。fetch_data 和 trigger_backup 也适用，不能只约束 search_knowledge。

revision="v1" 是接口版本的模糊写法，不能代替对象/配置修订号。对只读操作说明回显的版本和不适用的并发写入项；对拟变更的来源/导入/备份请求说明适用修订、幂等键、相同键相同载荷、相同键不同载荷冲突、审批是否适用及理由。不能仅凭生成一个 backup_id 就宣称防重复成功。

A 定义资料资产清单、版本/校验与生命周期边界；F 编排整体备份/恢复。不得让 A 绕过 F 重置系统，也不得让“生产备份不做”掩盖原需求 27 的 P1 系统表/配置备份责任。审批若适用遵循 C 审批/一次性授权、D 权限校验与审计边界；A 不自行签发审批。未知格式写 OPEN，并固定未满足前默认拒绝的行为。

### A-R1-05：补足原指定用例与 M0 文档

原任务最低引用：**TC01、TC02、TC04、TC06、TC19、TC23**。当前只有 TC-A-M0-01—05，没有原 TC 对照、验证阶段或明确 NOT_RUN。

逐项查阅原质量门禁，写前置/操作/可判对错的预期、适用性及理由、后续验证阶段、当前 NOT_RUN。覆盖空数据与未接入、跨企业对象拒绝、文件/缓存/血缘/导出不串企业、关闭/缺配置拒绝、日志/报告不含秘密、路径穿越/危险文件/超限入口限制。尚无启用入口可以说明本 M0 只定契约、行为留后续获准里程碑，不能省略预期。自定义用例可保留，不冒充新增官方 TC。

补齐 docs/modules/A/M0.md 的原需求 1/2/5/27/55/76 对照、T01 摘要、依赖/调用方 OPEN、Q01—Q03/Q07/Q11—Q16 适用性、实际自检、风险和恢复说明。下一 M1 仅列计划，不编写业务实现。

### A-R1-06：补齐交付证据并修正危险回退指令

原 DELIVERY 只有 T03.md 和 bundle，缺 T03.json、完整原始检查日志以及首次实际模型/目录/版本核对记录。原 T03 第 6 节建议重置 HEAD 至 base，违反保全现有成果的约束。

保留原文件和原提交，新增修正提交，不 reset/force push/重写历史。修改失败时保留 WIP，保存检查点或前向修正文档，等待统领决定。本次原失败继续记 FAIL，不能换掉原证据或声称首次检查通过。

## 3. 自检和 R1 交付

只在 TASK/BASELINE 已恢复本任务 READY 后执行。先核三份文件的语义一致和上述 A-R1-01—06，再在该工作区终端运行：

```bash
env FERX_RUNTIME_VENV='/home/bbj/文档/ChatGPT/FERX工程/.venv' \
  MYPY_CACHE_DIR="$PWD/DELIVERY/.cache/mypy" \
  RUFF_CACHE_DIR="$PWD/DELIVERY/.cache/ruff" \
  PYTEST_ADDOPTS="-o cache_dir=$PWD/DELIVERY/.cache/pytest" \
  PYTHONDONTWRITEBYTECODE=1 \
  '/home/bbj/文档/ChatGPT/FERX工程/.venv/bin/python' scripts/ferx-dev check \
  > DELIVERY/P1-A-M0-01-R1-check.log 2>&1
FERX_A_CHECK_EXIT=$?
printf '%s\n' "$FERX_A_CHECK_EXIT" > DELIVERY/P1-A-M0-01-R1-check.exit
```

检查失败保留日志，先分析和修文档；不修改公共检查、依赖或主工程运行时。成功的公共 19 项程序测试也不证明 A 业务行为已实现。无须为本 M0 编写业务测试代码。

按精确三份路径提交；以最新 BASELINE 的真实 base_commit 生成 base..HEAD bundle，先核查范围和 git bundle verify，保留原始输出。提供以下**新文件**，不覆盖原 T03/bundle：

- `DELIVERY/P1-A-M0-01-R1.T03.md`
- `DELIVERY/P1-A-M0-01-R1.T03.json`
- `DELIVERY/P1-A-M0-01-R1-check.log`、`-check.exit`
- 实际首次核对、逐条 A-R1-01—06 的修复对照、JSON/语义核对和 bundle 验证原始记录
- `DELIVERY/P1-A-M0-01-R1.bundle`

T03 的 task_id 仍为 P1-A-M0-01，owner_epoch 仍按当前 BASELINE；交付轮次 R1 不增加产品里程碑。至少包含 seat/module/task_id/owner_epoch/base_commit/source_commit/changed_paths/bundle（实际路径字符串）、产物 SHA256、契约版本、需求/修复项的预期与实际、检查命令/环境/时间/退出码、能力状态、OPEN/NOT_RUN/风险/回退、实现参与者和 requested_decision=REVIEW_CURRENT_MILESTONE。

交付完成后停止本席位写入和后台编辑，报告“R1 候选完成，等待 T04”。不 push/sync，不自己批准，不进入其他模块或 M1。统领重核范围和版本、独立候选与组合检查、受控合并及主线复验后才决定放行。
