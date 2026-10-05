# Antigravity：H/I/J/K集中返修单（同一批M0）

检验结论：H、I、J、K均CHANGES_REQUIRED。owner_epoch=1，原base=25999b40ed577e3c28ea8dd833314f3c3447dddc不改。本单修原契约，不进入M1。四模块原白名单同次恢复READY，可按H→I→J→K连续修复并分别交付，不等前一个模块T04再修下一个。

工作区：/home/bbj/文档/ChatGPT/FERX工程/workspaces/antigravity

每模块仅三文件：contracts/<模块>/contract.json、contract.md及docs/modules/<模块>/M0.md。沿用BASELINE各自独立分支，原作者提交/日志/bundle保全，不reset、改写旧提交或覆盖旧报告。A已批准只读；其他模块、公共配置、控制和业务源码只读。仅桌面版，不用agy。本单在DELIVERY也有副本。

## H：保留R1已经修好的请求键、去重、归属和渠道设计

被检验source=87779aa3120d9fc9795c4bec1a3d8fb784a57ab4。

1. **H-R2-01：不可用的统计值仍无法表示。** get_workbench_summary.output.summary.properties.unread_notifications允许status=UNAVAILABLE，但count不可为null，与共享逐字段缺依赖置null规则矛盾。明确MEASURED→合法非负整数（实测零允许），UNAVAILABLE→null及原因；如H自身存储整体不可用，则定义唯一整体拒绝分支，并同步字段/状态矩阵/用例，不以0冒充测量。
2. **H-R2-02：岗位不存在的状态矛盾。** shared_semantics隐蔽规则要求显式对象未解析/外企业统一RESOURCE_NOT_VISIBLE，workbench业务矩阵却把“岗位不存在或无记录”统一NO_RECORD。区分“可信解析到本企业有效岗位但没有工作台记录”与“显式岗位未解析/外企业”，统一共享语义、operation、文档及用例；不得由返回差异暴露外企业。
3. **H-R2-03：关联对象拒绝和丢弃两种执行方式冲突。** OPEN-H-09写“默认拒绝或置空”，send_notification却要求提供了related_task_id时核验C/K可信归属。调用者明确提供关联而无法验证时必须按唯一拒绝规则处理，不得偷偷清空关联后创建另一条通知。省略/显式null时按已定义无关联规则处理。请求摘要必须反映最终获准的原请求语义。

OPEN-H-08写入事务协议可以继续OPEN且默认禁写；不能用这次文档返修冒充实际事务/渠道测试。保留五操作、原需求及全部现有用例，只补上述必要反例，行为仍NOT_RUN。

## I：示例合规报告不能表现成正式标准验收

被检验source=b028cc4ee66c0010b7dd58fff48e560658a5fcc5。

1. **I-R1-01：报告缺少自己的示例标记和适用范围。** validate_semantic_compliance.output.report只有target_standard/is_compliant/total_checked/issues，没有共享规则要求的示例/草案标记。补明确的示例/草案属性、实际采用的示例规则版本及范围说明；is_compliant只能表示这组示例规则的匹配，不能表示行业认证。JSON、contract.md和M0结论一致。
2. **I-R1-02：未知标准没有唯一结果。** 输入target_standard是任意字符串，而该操作输出仅COMPLETED+布尔结论。定义未收录/未支持标准与可运行示例规则的不同结果，未收录时不得编造合规或不合规结论。公共术语无命中可以NO_RECORD；不能与企业私有对象隐蔽规则混为一谈。
3. **I-R1-03：空输入约束只在测试里。** I-NEG-04要求空fields_payload拒绝，但输入仅定义上限100。将最小长度/空数组/缺键/null/元素必填项规则写入输入和求值，并保持此用例预期一致。不要求现在执行业务测试。

保留四操作、需求3/4、示例字典及现有十用例；不加入正式标准文本、真实模型或训练任务。

## J：原派工的会话关联需要在契约中有位置

被检验source=c7f9ab372d47fc84a8f13587756d1c1da16a8a93。

1. **J-R1-01：C缺失时的统计字段不允许null。** providers.C/OPEN-J-04要求进度和链路审批统计置null/UNAVAILABLE，但get_department_progress的total_tasks等及get_pipeline_monitor_snapshot.active_tasks_count均是不可空integer，无可用性载体。为缺C、真实零、合法对象无记录分别定义可序列化且唯一的结构和状态，不伪造0或一律健康。
2. **J-R1-02：显式岗位未解析与隐蔽规则冲突。** shared_semantics与resolve_role_department/现有用例对同一不存在role_id分别约定RESOURCE_NOT_VISIBLE和NO_RECORD。统一外部结果并与H/K消费方边界一致；合法且获准岗位没有Agent配置/统计记录，才使用独立的无记录规则，不泄露外企业身份。
3. **J-R1-03：会话关联被漏掉，模式来源未定。** 原派工02第24/59行明确“部门/岗位配置、会话关联、模式选择”及“岗位/会话/只读共享”。目前get_agent_profile只有agent_name/mode/capabilities，providers没有B、没有会话引用或归属规则。补原范围的岗位配置/会话引用关系、B是会话权威、L配置与模式来源、D身份/授权边界；B未到位明确UNAVAILABLE/OPEN，不创建自己的会话库，不声称已联通。可以保留现有只读查询端口并补字段/提供方/未启用条件，无需为返修增加写入API或实现B/C。说明配置由哪个获准来源形成，避免只有查询却没有配置归属。

保留六操作、原六需求及现有十用例；不做GUI/真实Agent/跨部门动作。

## K：原因未知和责任未知需要可表达

被检验source=2882b3c0f7975a5581dd06daebae775cba379f8a。

1. **K-R1-01：原因未知同时规定null和非null。** outcome_matrix及contract.md规定原因未决NO_RECORD+analysis=null，C01/K-NEG-03又要求analysis里的hypothesis/confidence为UNKNOWN。区分可信可见异常的未知原因与没有该分析记录，选定唯一结构、同步状态/字段/文档/用例；不能在null对象里要求字段。
2. **K-R1-02：显式异常ID未解析的隐蔽结果不一致。** get_incident_owner等NO_RECORD与共享不存在/外企业RESOURCE_NOT_VISIBLE冲突。区分可见异常尚未指定责任人与无法确认异常归属，两种情况不可通过反例泄露外企业。
3. **K-R1-03：未接J/责任人未知时仍强制生成有效ID。** dispatch_incident的target_department_id输入说“可空由模型建议”，与P1固定示例/无真实模型矛盾；输出suggested_assignee_role和target_department_id均不可空，而J缺失规则只允许抽象建议。明确固定规则来源、抽象示例标签与可信实际ID的区别。J未接入/没有责任人时返回可表示的待处理/UNAVAILABLE与null（或明确整体拒绝），不能编造可用岗位/部门；仍requires_manual_confirmation=true，仅只读建议，不发送H通知、不发起C任务。

保留五操作、需求11/12/13、现有十用例和合成标记。

## 统一完成标准

逐项给出旧预期、真实现状、修改后的唯一规则和对应反例。同步三文件，做“所有状态都能被字段类型表示”的逐操作核对；共享规则/操作/OPEN/用例相互一致。M0不写业务、建库、迁移或增加模块。各模块现有用例不删、业务NOT_RUN/运行UNAVAILABLE/能力CONTRACT_ONLY，不把19框架测试当业务PASS。

旧M0.md的Linux 6.8与真实报告Linux 7.0环境不同、Q05“PASS:待实测”是低影响报告勘误；在此次修改顺手准确区分宿主/检查运行时并保全原报告即可，不单独开一轮返修。Q07未到位方保持OPEN，不代签。

分别生成新版T03.md/json、检查原日志、文件摘要和bundle，报告轮次H-R2、I/J/K-R1，原轮次文件先归档保留。每模块交付后停该分支，继续下一个已READY模块；四项都交齐后等统领T04，不能自动M1。遇到真实越界需求报告T02，原范围内不要重复申请。
