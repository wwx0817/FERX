# Antigravity：A-M0 R3 集中修改任务

日期：2026-10-05。任务版本：FERX-P1-A-M0-R3。R2 检验结论：CHANGES_REQUIRED。

你继续修复原 A-M0 三份文档。本轮集中解决下面六组问题，保留已经正确的内容；完成后交付，停止写入等待 T04。不要从头删减契约，不写运行实现。

## 当前任务、目录与权限

- 桌面版 Antigravity 工作目录：`/home/bbj/文档/ChatGPT/FERX工程/workspaces/antigravity`。不要选择主工程，不调用 agy。
- task_id：`P1-A-M0-01`；owner_epoch：`1`；分支：`p1/antigravity/m0-contracts`。
- 原 base：`5e5075c7c1de8702cbc48b12f88ebbb55d3a1a71`，不因主线推进改写历史 base。
- R3 实际起点：`c60b5d6e4c0f50ecb6436288ad9ed7e31c19811f`。R1 `4d1fbd5af62b88c7d2084272d7c00a79ee184f08` 和 R2 必须保留为祖先；不 reset/rebase/pull/切换到统领的整合提交。
- 产品只改 `contracts/A/contract.json`、`contracts/A/contract.md`、`docs/modules/A/M0.md`；报告与 bundle 只写自身 `DELIVERY/`，不加入 Git。
- 统领已按用户原返修授权恢复 **READY(R3)**。先核对最新 TASK.md、BASELINE.json、实际目录/HEAD/任期。一致后直接修复，无需再次宣布。不自行改权限或控制文件。
- D/E 已批准的 M0 文档参考副本放在 `DELIVERY/R3-D-E-reference/`，MANIFEST 绑定主线 `91e55f3aed20683fb0adf27e980f1369ca5e3ba0`。只读参考，不修改 D/E，不把其 M0 批准理解成服务已实现。C/G/L/F 未会签部分仍 OPEN。
- 原需求仍为 **1、2、5、27、55、76**。H/I/J/K、M1、数据库、迁移、公共配置/脚本、项目记忆和主线均未放行。Bot/Muse 公开参考库不自动进入产品库；仿真业务数据生成仍待用户后续决定。

先读自身工作区 AGENTS/PROJECT_MEMORY、原派工与原规范。当前状态以本单及最新 TASK/BASELINE 为准，旧文档中的等待宣布或旧返修状态是历史。

## 已确认正确，继续保留

JSON 依赖数组格式、CONTRACT_ONLY/UNAVAILABLE、行为 NOT_RUN、新增出处/算法/父资产字段、TC04/19/23 编号含义的纠正、P1 权限及系统表/配置备份不整体延期到 P2、A 清单/F 编排分工、前向提交保全均有进展。本轮不重复要求改这些方向。

R2 的源、bundle 摘要和仅三份文件范围核实一致。统领将相同 A 文档放入已批准 D/E 的新候选，Linux 静态检查 PASS；A 的内容检查未通过，**A 尚未合入 main**。公共19项测试不证明 A 业务行为。

## 六组必修内容

### A-R3-01：恢复原范围，补齐元数据的真实约束

**实际问题：** R2 `contract.json:23—96` 只剩四个操作；R1 的 `search_knowledge` 被删除，但需求55和标题仍保留知识库。`import_asset.asset_metadata`（R2 第48—55行）删除了 R1 已有的 `original_version`、`processed_version`。知识引用/备份元数据归属，以及 B/I/K 只读调用方说明也被删掉。R2 来源分类有枚举，但资产如何继承、缺失/冲突如何拒绝未落实。

**修改与验收：**

1. 恢复五个候选操作：register_source、import_asset、fetch_data、search_knowledge、prepare_backup_manifest。知识检索只声明预留的只读边界，当前运行 UNAVAILABLE，不能伪装真实 RAG/检索结果。
2. 恢复原始版本与处理版本；同出处、采集时间、source_id、校验和/算法、父资产/处理血缘一起定义类型、必填/可空、来源与异常处理。没有处理版本时明确是否可空及原因，不能靠直接删字段处理。
3. 来源、资产、血缘、知识引用和备份元数据分别说明 A 所有权、企业/平台范围和生命周期。可采用明确资产说明，不强迫备份只读接口新建持久表。分类由可信登记来源继承/校验，不允许调用者通过标签改变企业归属。ENTERPRISE_PRIVATE 枚举的声明不授权本期接入真实客户资料。
4. 恢复 B/I/K 的候选只读消费边界及 F 清单消费责任，尚未确认标 OPEN，不伪造会签。三份文档范围和能力声明一致。

**复验：** 对比 R1/R2/R3 的操作、字段、归属和调用方清单，原范围没有再次消失；缺出处、缺版本、缺校验、分类冲突或跨企业父资产均有可判定的候选结果。

### A-R3-02：来源登记的请求键与目标唯一性分开

**实际问题：** R2 第39行仍用 `source_name + enterprise_id` 充当所有逻辑请求键；第40行同时说“初始产生v1”和“并发写入不适用（无副作用回显）”。登记创建逻辑记录不能同时宣称没有写入副作用。

**修改与验收：**

- 明确 register_source 是创建登记的候选操作；本任务不要求增加更新来源的新端点。
- 目标唯一性与逻辑请求幂等键分别定义。独立请求须有明确的请求键输入/受控元数据入口，绑定可信企业、操作、规范载荷与目标；名字不是天然的全部请求身份。
- 明确首次创建、同键同载荷重放、同键异载荷冲突、新键但目标重复的结果。重放仍校验当前权限；结果未知查询原请求，不换键盲重做。
- 创建成功返回来源及其修订号；创建前 expected_revision 是否不适用、已有对象重复如何处理写清楚。不得一面创建一面宣称纯只读。

**复验：** 四种请求不会被描述成同一种“返回已有source_id”；请求键在实际输入或受控元数据中找得到，三份文档没有互相矛盾。

### A-R3-03：资料导入区分请求去重、内容去重与版本前提

**实际问题：** R2 第54行 expected_revision 为可选，第65行却要求缺失一律 RevisionExpired；首次创建资产如何成功未定义。第64行继续用 `checksum + source_id` 充当请求键，同内容不同合法出处/处理版本/血缘可能被错误合并。

**修改与验收：**

- 逻辑请求去重与内容去重分别定义，不能只靠 checksum 代表所有业务请求。请求键有可传入的位置、可信企业范围、载荷/来源/目标绑定；内容相同但出处或处理版本不同的独立合法请求不会无条件合成一个逻辑操作。
- 在现有 import_asset 操作内写清创建或已有资产变更的适用范围，不为修文档增加业务端点。若只支持创建，明确对已有对象变更不支持；若原范围保留变更，明确资产标识和 expected_revision 前提。
- 首次创建、同请求重放、独立第二次操作、同键异载荷、缺失/旧修订号和 UNKNOWN 的预期分别固定。重放既有结果不能仅因对象后续修订推进就变成一次新写入。
- source_id、父资产/血缘和目标资产归属必须由 A 的可信记录解析后交 D 判权，不能仅比较客户端 enterprise_id。字段编码暂 OPEN 时写负责方和启用前提。
- 敏感导入审批未定时维持默认不启用；C 是批准权威，D 是权限/绑定校验与审计方，A 不能签发或免除批准。无需审批的操作写理由。

**复验：** 同内容不同合法来源版本、旧修订号重放、真正第二次请求和跨企业父资产可分别判断；不能仅增加“幂等/版本”字样。

### A-R3-04：逐操作输出、默认拒绝与备份清单必须可判定

**实际问题：** fetch_data 第71行 data 类型为 object，但 TC01 第115行预期 data:null；NoRecord/NotConnected 没有逐操作枚举及空值规则。缺配置/依赖不可用与关闭仍混用 ModuleDisabled。对象归属多为“归属enterprise_id”的描述，没有说明服务端解析。备份第88行“管理员或通过D许可”允许误读为管理员绕过D；第85行 asset_list 只有 array。

**修改与验收：**

1. 五个操作的输入/输出写明类型、必填/可空、合法状态与错误条件；查询返回中 data/results、来源引用、版本/血缘字段与用例一致。合法无记录、未接入、关闭、缺配置、依赖不可用、能力不可用、来源异常、超时/写入未知可以使用不同枚举或有区分字段的错误封装，但必须能判别，不能都映成正常空数组或 ModuleDisabled。
2. 身份/企业取自可信服务端上下文；A 解析自己拥有的对象及来源/父资产归属，D 决定当前对象/动作权限，L 提供配置。缺可信上下文、对象/权限不可确定或 D 不可用默认拒绝。跨企业不返回正文或存在信息；与 D 已批准的隐藏对象原则对应，尚未冻结的线格式标 OPEN。
3. 管理员同样经过 D 当前判权，不是“管理员或D”二选一。平台配置/系统表清单的作用域由可信上下文与显式平台许可决定，调用者不能填一个企业ID就升级到平台范围。
4. 备份继续纯只读清单，明确快照时点/标识/版本来源和一致性限制；asset_list 至少有资产引用、种类、企业/平台作用域、版本/校验、获准定位信息及范围限制。A 提供自身资产/元数据，F 编排保存/恢复，其他模块的配置/系统表由各归属方提供；不把整个产品数据库所有权移给 A。
5. 未有实际实现的运行结果仍 UNAVAILABLE，以上是拟实现语义，不能写“框架已经拦截”。

**复验：** 有权无记录、D不可用、L缺配置、模块关闭分别有明确结果；管理员跨企业仍拒绝；清单条目可确定归属，且不执行保存/擦除/重置。

### A-R3-05：依赖、用例和 Q 项落实到真实证据

**实际问题：** 第102—107、123行仍将提供方 D/E/L 放在 consumers，加载和运行期调用混在一起；每条加载边没有理由/确认状态。TC编号已纠正，但六条仍没有前置/操作/适用性/验证阶段/独立 result 字段；TC04未逐项处理会话/审计/导出等适用边界，TC23未固定过量请求/超限载荷的拒绝与诊断。M0 第26行自称 Linux“候选/main”PASS，作者只执行了工作区自检，A 未合入主线。

**修改与验收：**

- JSON dependencies 继续合法模块字符串数组；另逐边描述加载/装配理由、运行期调用方向、提供方、当前 OPEN 与启用前提。consumers 表示实际消费 A 的模块；D/E/L 等提供方单独描述。不能把启动图标 OPEN 就宣称已确认无循环。
- TC01/02/04/06/19/23 保留真实含义，每条写前置、动作、可判定预期、适用性理由、后续获准 P1 阶段和 `result=NOT_RUN`。TC04 对未启用的能力说明当前不适用原因及启用后要求；TC23 覆盖危险文件/路径、过量请求或超限载荷的限额与安全诊断契约，具体配置未定可 OPEN，启用默认拒绝。
- 增加本任务内的请求/版本负例或正确引用 TC07/09 等适用原编号；不冒用 TC19 表示幂等。M0 只写预期，不运行虚构业务测试。
- Q 项区分文档自检、运行行为、候选、main 和最终放行。Q02 路径保全与 Q13 能力声明可有真实文档证据 PASS；Q14 作者工作区检查不能冒充 A 候选/main，原 R2 的错误通过说法要明确勘误。候选及主线由统领记录，未发生 A main 合并写 NOT_RUN；Q16 等待独立审查/统领。

**复验：** 读者能按每条用例确定预期，不靠“均在P1验证”的统一口号；每个 PASS 有明确对象/版本/证据，没有 A main 通过的虚假声明。

### A-R3-06：交付对照要证明完成，失败证据全部保留

**实际问题：** R2 的首次核对有模型/目录/HEAD，属于有效进展，但缺时间。T03.md/json 和 semantic.md 大段声称“完整/已补齐”，未指向实际字段，也未记录详细检查环境/时段/三文件与日志摘要/实现参与者。T03.md 说失败“直接丢弃bundle”，M0 说“放弃未受控提交”，均应改为保全。实际 Git 历史未被 reset，本次没有发现真实删除旧提交。

**修改与验收：**

- 明确更正新的保全策略：保留 R0/R1/R2 的所有现有报告、提交、原始失败/检查输出和 bundle；新问题追加 R3 修正，不删除旧证据、不覆盖旧报告。R1 历史首次记录没有保存则写“历史首次记录缺失，无法追补”，不能用现在的记录伪装过去。
- R3 开始时真实记录 UTC 时间、实际模型（未知写 UNKNOWN）、pwd/HEAD/分支/工作树、task/epoch/READY 和允许路径，不读取个人账号凭证。
- semantic.md 按 A-R3-01—06 写“预期、实际JSON指针/文档位置、跨文件检查、剩余OPEN、实际结果”，并有 R1/R2/R3 操作/字段清单差异。仍存在的矛盾不能写 PASS。
- T03.md/json 同步 task/epoch/base/source/三文件路径及 SHA256、bundle路径字符串及 SHA256、真实模型/全部实现参与者（未参与者不能写实现者）、检查开始/结束/环境/命令/退出码/日志摘要、修复对照、能力、用例计数、OPEN/风险、保全与 REVIEW_CURRENT_MILESTONE。模型自报与实测信息分开，不能猜 usage。

## 检查与交付清单

下面使用现有检查入口，不改公共脚本。检查前后三文件摘要必须相同；失败输出也保留。T03 另记录 Python 版本/操作系统、实际模型及参与者。

```bash
mkdir -p DELIVERY/.cache
sha256sum contracts/A/contract.json contracts/A/contract.md docs/modules/A/M0.md > DELIVERY/P1-A-M0-01-R3-files-before.sha256
date -u +%Y-%m-%dT%H:%M:%SZ > DELIVERY/P1-A-M0-01-R3-check-start.txt
env FERX_RUNTIME_VENV='/home/bbj/文档/ChatGPT/FERX工程/.venv' MYPY_CACHE_DIR="$PWD/DELIVERY/.cache/mypy" RUFF_CACHE_DIR="$PWD/DELIVERY/.cache/ruff" PYTEST_ADDOPTS="-o cache_dir=$PWD/DELIVERY/.cache/pytest" PYTHONDONTWRITEBYTECODE=1 '/home/bbj/文档/ChatGPT/FERX工程/.venv/bin/python' scripts/ferx-dev check > DELIVERY/P1-A-M0-01-R3-check.log 2>&1
A_R3_CHECK_EXIT=$?
printf '%s\n' "$A_R3_CHECK_EXIT" > DELIVERY/P1-A-M0-01-R3-check.exit
date -u +%Y-%m-%dT%H:%M:%SZ > DELIVERY/P1-A-M0-01-R3-check-end.txt
sha256sum contracts/A/contract.json contracts/A/contract.md docs/modules/A/M0.md > DELIVERY/P1-A-M0-01-R3-files-after.sha256
```

若同轮重跑，使用新的 attempts 子目录保留原失败，T03 指明采用哪次。三份文档一致且自检完成后，只提交原三份文件，取真实 HEAD 作为 source_commit，再生成：

```bash
git bundle create DELIVERY/P1-A-M0-01-R3.bundle 5e5075c7c1de8702cbc48b12f88ebbb55d3a1a71..HEAD
git bundle verify DELIVERY/P1-A-M0-01-R3.bundle > DELIVERY/P1-A-M0-01-R3-bundle-verify.log 2>&1
sha256sum DELIVERY/P1-A-M0-01-R3.bundle > DELIVERY/P1-A-M0-01-R3.bundle.sha256
```

提交 `P1-A-M0-01-R3.T03.md/.json`、`-first-check.json`、`-semantic.md`、上述检查时间/前后摘要/日志/退出码、bundle及验证/摘要。契约继续 `DRAFT / 0.1.0-proposed`，运行 UNAVAILABLE，业务用例 NOT_RUN。

交付后停止产品写入。不要 push/sync、自签 APPROVED、开始 H/I/J/K 或 M1、设计下一里程碑、修改 TASK/BASELINE 或统领文件。遇到原任务不能解决的跨模块字段，记录 OPEN/默认拒绝/负责方，不越界代改。
