# Grok Build：L-M0同任务返修与F批准说明

2026-10-05；P1-L-M0-01；owner_epoch=1；CHANGES_REQUIRED。Grok Build开发席位，不是Grok Bot资料采集。

工作区：/home/bbj/文档/ChatGPT/FERX工程/workspaces/grok-build

TASK：/home/bbj/文档/ChatGPT/FERX工程/workspaces/grok-build/TASK.md

原base=25999b40ed577e3c28ea8dd833314f3c3447dddc；原L source=1f32ac81b74e75eaf9853148cd361ed8bd42a218；分支codex/kickoff-20261005/grok-build/l-m0。旧source/bundle/报告已保全；已在干净树下切回该L分支，原contracts/L、docs/modules/L范围READY。同作者同任期，不reset，不等再次宣布。产品/Git通过已安装ferx_sandbox.py grok-build。

## L必须关闭的问题

### L-01：企业值与配置机制的所有权冲突

scope写“G持有提交和修订存储，L持有档案语义”；publish.revision.authority写“修订存储归G”；data_ownership写“以后的字节只经G保存”。这把企业档案正文与修订权威移给G，和原任务“G提供配置机制、L持久企业实例值”及G候选公开契约冲突。

恢复L企业档案/实例值/不可变版本与归属的单一权威，G保留schema/通用配置机制/模块开关及L版本引用；L不复制G的通用配置中心。原G候选可只读参考，不改G，也不能把同席位未来F/L修改当G会签。通用存储技术复用不改变模块数据权威。具体持久公开端口、G/L版本绑定可诚实OPEN且相关写默认拒绝；M0不建表/迁移。两虚拟企业、十二模块选择、责任路由和未确认术语保留。

### L-02：必填/省略、输入/服务端版本语义矛盾

get/preview/publish的tenant_claim required=true，却写“可省略”；get.profile_id同样矛盾。明确缺失、null、空串分别如何处理，JSON字段与人读一致。

profile_schema.revision描述“创建成功1/更新成功expected+1”，但publish输入又是完整profile_schema，未明确请求中的revision须当前值、成功新值还是禁止传。分清调用者输入与服务端生成字段，profile_id/创建/更新/expected_revision规则可唯一实现，不要求客户自己生成服务端新版本。保留旧revision拒绝，不降级为覆盖写。

### L-03：重放、未知结果、批准消费与审计协议要默认拒绝

同键同载荷要求返回原结果，但新旧revision检查顺序与已撤销权限、UNKNOWN/PENDING、原记录暂不可见无明确处理。规定现时D权限后查原键、重放不产生第二修订/不再次消费批准，只有新请求才按当前CAS/审批写；载荷摘要覆盖所有实际写入字段和前提。不能把NO_RECORD_YET当未发生写或换新键重做。

C当前approval_ref不等于一次性授权原子领取/消费证明。补相应公共事务/恢复/审计OPEN与默认拒绝条件，不自建C批准/消费账，不让D ALLOW或一个ID成为发布许可。L实例提交、C适用领取、D关键审计的一致提交/未知结果证据未确认时不得返回已发布成功。M0仅文档，不实现协议、不伪签他方。

## F结果与停止点

F原source b2ca8602349555422b160047145684aaecd90dae的三文件已独立审查、准确候选受控合并、实际Linux主线复验PASS。产品main=cbfe6bb67d28f538f1df989294afce6a695c5125；批准仅F-M0文档，业务NOT_RUN/运行UNAVAILABLE。F产品权限已收回，不因L返修重写F。其H消费者/backend与A清单完整引用的组合提醒留T04，运行启用前Q07再核，不启动无关返修。

L原包/摘要和13 NOT_RUN用例保留；自检静态通过不代表上述矛盾关闭。新source/T03/UTC起止/文件日志摘要/旧轮次定位/new bundle写/output，完成停写申请REVIEW_CURRENT_MILESTONE。

原分工中的G只读独立复核可在用户转发准确复核包后进行；报告写/output，不编辑G/common或扩大产品权限。本轮不自动调用CLI模型、不替用户发送消息。公共COMMON需要作者先修复后再安排准确独立核对。M1仍未准入，E已批准M0不重开。
