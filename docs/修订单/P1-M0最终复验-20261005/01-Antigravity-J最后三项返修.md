# Antigravity：J-M0最后三项集中返修（R2）

本轮H-R2、I-R1、K-R1已分别M0 APPROVED、合入主线并Linux复验PASS，产品只读，不再重做。本单仅J，原epoch1/base25999b40ed577e3c28ea8dd833314f3c3447dddc不变，起点source29494fce9e88b3018501d3389258c01112cee644。本次用户明确验完等本人开始M1指令：本单不是M1。

工作区/home/bbj/文档/ChatGPT/FERX工程/workspaces/antigravity，分支codex/kickoff-20261005/antigravity/j-m0。已同次只开放contracts/J与docs/modules/J，其他全部只读；仅改contract.json、contract.md及M0.md。原R1提交/T03/日志/bundle保全，原任期/base不改、不reset、不开另一作者。

1. **J-R2-01：会话状态枚举跨文件不同。** contract.json get_agent_profile.output.agent_profile.session_binding.status（约第237行）为MEASURED/UNAVAILABLE/NOT_CONNECTED；contract.md第86行和M0.md第32行却为BOUND/UNBOUND/UNAVAILABLE。选定一套唯一枚举，逐个给出“B已确认绑定”“B已确认无绑定”“B未到位/不可用”的session_id/binding_scope合法值；B未到位仍UNAVAILABLE+null，不自建会话库。无需实现或代签B。
2. **J-R2-02：旧岗位不存在空值说明仍残留。** JSON第96行role_info.rule仍说“岗位不存在或不匹配时为null”，contract.md第61行仍说“无此岗位时为null”，但共享隐蔽/矩阵/NEG05已规定未解析或外企业显式role_id必须RESOURCE_NOT_VISIBLE。统一字段规则和文档：未解析/外企业使用错误封装且不带业务role_info；可信本企业有效岗位不匹配指定部门或没有适用记录才按已定义NO_RECORD+null。保留已修好的共享隐蔽规则，不再把不存在与合法无记录混写。
3. **J-R2-03：L配置缺失到底拒绝还是默认回落。** shared_semantics.evaluation_order第4步明确L缺J配置CONFIG_MISSING、L不可用DEPENDENCY_UNAVAILABLE，但config_source.source_module规则又说“L未配置时使用受控默认模板”。明确唯一条件：L端口/企业必需配置缺失时严格拒绝；只有L已可信确认存在所需配置且明确允许/引用某模板时，才可按获准模板产生只读画像（若不需要模板则移除回落分支）。不能绕过L或在J建立第二配置中心。模式来源及版本字段同步，不新增API/业务范围。

保留已修好的缺C统计null、B会话权威与L模式来源、六操作/原需求/现有十四用例。新增或明确本单反例，所有业务NOT_RUN、能力CONTRACT_ONLY、运行UNAVAILABLE；未到位方OPEN不代签。T03原总数13与真实十四条不一致是报告勘误，R2准确核对即可，不单独开轮次。JSON/人类文档/M0/用例逐操作对齐后统一自检，交R2 T03.md/json、原始检查日志/摘要/bundle；原R1先归档保全，交付停止写J。M1等待用户本人指令。
