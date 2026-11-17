# G 完整M1内部候选端口

P1-G-M1-01；codex epoch2；仅离线WIP，原批准M0字节不改。ConfigurationApplication提供原十操作的内部候选链路，默认不注入身份/权限/目录/L值/UOW/D审计/C参与者，全部UNAVAILABLE。for_dev_tests仅显式DEV/UNIT_TESTS，模拟成功统一SYNTHETIC/runtime_authorization=false。当前公开manifest仍OFF/CONTRACT_ONLY，无业务启用/AEOS/外部调用。

身份材料只送IdentityPort；请求不接受自报tenant/principal/ALLOW/批准证明/持久原值。现时PermissionPort绑定主体/企业/动作/规范目标/载荷摘要/id/policy版本/明确字段；目标scope由可信上下文限定，PLATFORM独立协议未会签保持UNAVAILABLE。资源/词汇版本现时校验由D实际端口及公开G归属解析器共同会签，当前没有真实D实现装配。

schema来自受控CatalogPort，不设任意上传/插件/动态导入。g.schema.subset.v1-proposed采用JSON Schema2020-12的对象/数组/字符串/严格整数/数值/布尔/null、必填/枚举/界限子集，所有对象additionalProperties=false；字符串最长4096、数组最多1024、深度16、请求总计1MiB。拒绝所有$ref（包括本地，待消费者会签扩展）、regex/default/外部引用及未知关键字；不猜测支持完整标准。完整非秘密字段清单必填，秘密别名/secret_ref尚未准入即拒绝。校验只处理瞬时值，不存原文/日志；STRUCTURE_ONLY不准stage。

BOUND_L_SNAPSHOT校验回执绑定企业/module/key/schema/contract/validator及L不可变ref/revision/digest；stage需准确回执并再次读取L现时引用验证归属/current/内容摘要/结构。G只持引用，不改L原值。

配置CREATE不接受caller内部ID或旧revision，按企业/module/key自然唯一；G生成config/version UUID。CREATE_VERSION需现时CAS；版本同config/schema/L引用自然唯一，新键不能造同一候选。候选只追加不生效；有效指针为空就是CONFIG_MISSING。生效需兼容schema/当前L/明确依赖图与能力、适用C和D同事务审计。回退仅接受曾生效且现时合法的版本，追加新的version_no/parent/rollback_from和revision，不改旧字节、不降低revision。

账本键企业/操作/UUIDkey，绑定canonical target/摘要；当前身份与D许可在读取旧账前。回放返回原receipt另附当前revision/pointer/state，APPLIED_NOT_CURRENT不复开/复生效，不再次领取C。新键缺revision428/旧revision412，异载荷或目标409。PENDING/UNKNOWN目标阻断所有新操作，REJECTED保留原拒绝码，不重新执行；read_configuration可查询配置或模块原请求。NO_RECORD_YET不证明未提交；保留原键，不盲重发。

C要求UNKNOWN或NOT_REQUIRED无明确原因即拒绝。REQUIRED由注入ApprovalParticipant在同一transaction/session内claim，只接受企业/执行人/动作/目标/摘要/transaction_id绑定的明确bool证据；G不造C批准表。D AuditParticipant必须相同Session和同绑定，审计含id/policy当前版本、批准模式/原因或消费引用、前后revision和摘要；失败回滚，提交确认异常RESULT_UNKNOWN，无成功ACK。

模块初始DISABLED/revision1必须公共获准bootstrap带审计；无行仅读DISABLED/UNREGISTERED/revision=null，不以假revision0写入。ENABLED核实际schema/有效配置、当前L引用、精确manifest、已确认依赖图和实现能力；CONTRACT_ONLY/UNAVAILABLE不能启，模拟PROD不能启。管理读可看关闭机制历史，运行消费严格MODULE_DISABLED。依赖环拒绝，无授权递归。

resolve_runtime_snapshot仅返回实际G/L/manifest/schema/registry版本和引用；不返回L正文。dispatch_for_dev_tests将检查置于实际测试回调边界：每次复验身份/权限/开关/当前依赖及L引用，可传完整expected_versions快照作严格fence，不匹配412；OFF/缺依赖/撤引用底层回调零调用。实际A/E执行入口公共装配仍待会签，不把测试spy说成实际全系统关闭。

错误统一脱敏code/status/reason/trace/dependency/field/retryable；无data或配置值。TIMEOUT504、提交结果未知503、backend缺失503，与确定无行/模块关闭409区分。原两项完整M1用例仍NOT_RUN，实际PG/C/D/L/消费者装配缺失保持关闭。

2026-10-06自检SR-G-01/02/03：所有配置查找验证完整tenant/config_id/module/key，账本按tenant/operation/key核准，模块回执拒配置ID混入。REJECTED SQL约束显式error_status非空且400..599。schema枚举递归比较JSON结构，任意深度bool不等同数字，数值等价、对象键序无关、数组顺序有意义；不扩大schema子集/引用支持。离线SQL真值测试不证明实际PG，原M0保全，真实PG/RLS/装配仍NOT_RUN。

## 当前覆盖：2026-10-10 G公开D许可适配

原PermissionPort可显式注入DPermissionAdapter；真实受限DEV决定、准确当前任务/企业/主体/动作/目标/字段/identity和policy版本缺一即拒绝。G发布十动作有界词表及租户归属端口，现存配置用真实UUID/revision，创建/模块/registry命名空间使用真实租户UUID和精确模块object_type，不制造对象ID。创建命名空间grant是该模块已登记键的明确范围，不能冒称现存对象的精确授权。四写操作默认REQUIRED，D许可不等于C批准；缺适用同事务参与者仍无新写。接口和证据限制见docs/modules/G/M1-D许可接线-20261010.md。原M0及历史候选记录保全。
