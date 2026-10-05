# Grok Build：L集中返修及公共独立复核说明

L检验结论CHANGES_REQUIRED，原epoch1、base25999b40ed577e3c28ea8dd833314f3c3447dddc及三文件白名单不变，已同次恢复READY。工作区/home/bbj/文档/ChatGPT/FERX工程/workspaces/grok-build，原L分支继续，不reset。F、E已完成只读。

被检验L source=e7ef252aa21fe6c37d57f9373ddbc24f6e05f3c3；原中间ceaab0b及1f32版本、旧报告和bundle保留。企业值/修订归属L、G仅机制、缺键/null、当前判权及原键去重的已修成果保留，不从零重写。

1. **L-R3-01：提交结果未知不能承诺revision不变。** contract.json第573行later_shape写“失败时revision不变”；C15第1025行写“OUTCOME_UNKNOWN，revision不前进”，但其前置正是L提交/C领取/D审计任一结果未知。L可能已提交而响应丢失，不能据未知结果断言未提交。区分明确未提交的拒绝（保证不改）与提交未知（revision/提交状态UNKNOWN，不能宣称成功或未发生）；保留原request_id查证、当前权限复核、不换新键、不二次领取。原键成功重放不产生第二修订。同步人类文档、M0与C15，补“提交已发生但确认丢失”的反例预期。事务协议仍OPEN/default-denial，不要求现在实现事务或替C签署。
2. **L-R3-02：preview误引用只在publish才有的expected_revision。** 共享profile_schema.revision说“更新时必须等于expected_revision”，preview_instance_profile却没有该输入，且声明不要求旧revision。明确共享结构形状与publish CAS约束的适用操作；preview不得依赖不存在的输入，也不分配新revision。同步创建/更新/preview的逐操作字段规则与C14适用范围。

结果库暂时没记录不能证明没有正在提交的请求。保留既有OPEN的权威预留/提交核对条件，在条件未确认前默认禁写，不据空查询盲目启动第二次发布。只补上述文档，不增加业务/数据库任务。

分别同步contracts/L/contract.json、contract.md、docs/modules/L/M0.md；保留三操作/两个企业示例/原需求及现有十五用例，业务NOT_RUN、运行UNAVAILABLE。交新版T03/摘要/原日志/bundle（R3），旧交付先归档，不覆盖唯一旧证据。

你提交的G真实独立复核已核对，通过受控合并和实际main复验，G-M0 APPROVED，实际产品main79502e6d40653d93f48627bce0ba3549b320c0b1；不用重审G或修改F。

公共COMMON不是你实现的代码，可在收到用户转发的准确新版复核包后做只读独立审查，不必等L T04；独立报告与L产品交付分开。COMMON source=0b749ceaeff18d0bdadb5d3a1da23d18a708bddd；不能复用旧6a97/a508意见，不能自动调用旧CLI或冒称G0/M1已批准。准确candidate/target/源码快照/质量证据以本轮TASK-REVIEW和MANIFEST为准。

独立复核入口文档：/home/bbj/文档/ChatGPT/FERX工程/docs/修订单/P1-连续批次复验-20261005/03-Grok-Build-COMMON只读独立复核.md
准确包：/home/bbj/文档/ChatGPT/FERX工程/.control/seats/grok-build/output/P1-COMMON-M0-01-independent-final-20261005/
