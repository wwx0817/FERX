# Antigravity：H-M0同任务返修与I/J/K交付说明

2026-10-05；P1-H-M0-01；owner_epoch=1；CHANGES_REQUIRED。只桌面版，用户亲自转发，不调用agy。

工作区：/home/bbj/文档/ChatGPT/FERX工程/workspaces/antigravity

TASK：/home/bbj/文档/ChatGPT/FERX工程/workspaces/antigravity/TASK.md

base=25999b40ed577e3c28ea8dd833314f3c3447dddc；原H source=7fe9eeff9802468a9b21127ea6521c4f79569679；分支codex/kickoff-20261005/antigravity/h-m0。原T03/bundle/摘要已保全，不覆盖。原H范围READY已恢复，不再等宣布。普通编辑保护不是OS沙箱。

## H必须关闭的问题

### H-01：未接入不能成为已测量的0/空记录

contract.json:170—171要求J/C未接入时pending_tasks_count/pending_approvals_count返回0；providers又允许缺端口返回空，而outcome_matrix说依赖缺失是DEPENDENCY_UNAVAILABLE。这些不是同一事实。

逐聚合字段规定真实结果、已查无记录、未接入、未运行、超时的类型/状态/可空值。可用且实际查得零才能写0；缺J/C/F/K不能冒充NO_RECORD或0。若允许部分聚合，明确每字段来源与availability，缺项不显示已统计；超时不能改成空。保留通知独立路径，不因无关软依赖堵住发送。不要做业务实现或虚报用例PASS。

### H-02：请求去重、创建与不确定结果不一致

摘要未包含可写metadata，关联键表述task_id与输入related_task_id不同；target_uniqueness按tenant/recipient/payload，又可能把不同request_id的合法重复消息当重复请求。明确全部影响持久结果/副作用的载荷字段及规范化规则；不同元数据/关联目标是否冲突必须可判定。请求去重与内容/业务唯一规则分开，正常新消息不意外受内容唯一键限制。

“确认不存在才首次执行”不足以证明外部副作用未发生。内部通知/请求记录/审计的预留、提交、重放与UNKNOWN恢复规则写清；未决或记录暂不可见保留原键，不盲目再次发送。D审计与消息提交的一致性协议可列OPEN，但未确认就不启用对应写。外部未接入只作诚实状态，不声明DELIVERED。同键复验当前权限的正确规则保留。

### H-03：归属与提供方清单不完整

related_task_id可关联C任务或K问题，但没有规定可信提供方解析归属/可见性；role/department不归H。通过D/J/C/K公开端口获取可信资源归属后D判权，不自报、复制他方表或靠H自建人员/岗位权威。未知协议OPEN且该关联路径默认拒绝。

工作台/看板实际引用F/K，但providers、dependency错误枚举和OPEN没有完整对应。补齐运行调用方与缺失规则；软注入图与运行调用图区分，不宣称未会签图无环。get_channel_status的h.channel.status也纳入D动作登记OPEN。

### H-04：响应与边界必须只有一套可实施解释

outcome_matrix给get_channel_status声明FOUND/CHANNEL_NOT_CONNECTED顶层status，实际输出只有channels[].availability=CONFIGURED/NOT_CONNECTED/UNAVAILABLE。明确每操作载体/枚举，不要求无该字段的响应返回它。query_notifications limit超限“截断或报错”选定一套确定规则，并写负数/空值/非法枚举处理。JSON/人读文档/M0用例一致，不复制所有操作一套不适用状态。

## 保留成果与未交付部分

五操作、原56/58/60/66范围、可信企业/D判权、原键复验权限、13用例NOT_RUN、无GUI/微信真实运行等正确成果保留。原包/源/日志摘要已核一致；统领源Linux静态/19框架测试通过不代表这些语义问题关闭。环境勘误：区分宿主Python3.14.4与检查实际FERX_RUNTIME_VENV的Python3.13.15，不把框架测试当H行为。

I/J/K **尚未交付**：分支仍在base，无T03/bundle。原I/J/K-M0任务保持READY，不是新增任务；按各自原分支独立完成三文件，分别交付。不能把H完成称为整个Antigravity前置完成。已批准A不返工，M1仍不开放。

新H source/T03/bundle/真实起止/前后摘要与问题关闭表写DELIVERY，保留旧包，不reset。完成每模块停该分支等待T04；统领短暂检验后及时恢复获准范围。本次仅修M0，不做H/I/J/K业务源码、公共配置、迁移或真实外部渠道。
