# P1 DEV 数据库与迁移准入准备（T08）

2026-10-05；公共前置 P1-COMMON-M0-01；作者 DB=NONE。本轮未运行 Docker/PG、未创建数据库或业务表、未修改迁移/镜像/digest/权限。以下由统领及已授权公共操作者核验，不能把 fixture、Mock 或 ferx_m0_probe 检查写成真业务 PASS。

## 准入记录

M1 requires_database=false 可描述当前获准离线编码，不是最终持久化不适用。D/G/L完整验收强制真实requires_database=true与任务专用证据；其他实际持久化任务同理。适用运行但尚无准入时拒绝。冻结/恢复或换 base 后重新核对版本。本模块没有 migrations 文件写权；公共迁移须另获准确路径授权和单写入者，不能通过模块目录绕开。

统领控制的 task 记录 database_admission={path,sha256}，引用 evidence 中真实准入 JSON，至少包括 task_id/owner_epoch/base_commit、environment=DEV、engine=PostgreSQL17、专用 database、runtime_role、owner_role，以及 superuser=false、bypassrls=false、owns_business_tables=false、can_set_owner=false、createdb=false、createrole=false。禁止客户/生产库、管理员/表 owner 运行角色和 M0 探针库复用。密码、连接秘密、账户令牌不进记录。

准入记录四个引用 tenant_switch_rls、foreign_database_denial、ddl_denial、owner_role_denial 均为 {path,sha256}。每份实际证据须同 task/epoch/base/database/runtime_role，environment=DEV、engine=PostgreSQL17、platform=Linux、exit_code=0、result=PASS 和 raw_logs=[{path,sha256}]。控制区日志应非空且摘要匹配。报告作者说明实际命令、UTC、服务器版本、DEV 库、角色属性、事务/连接池切换条件和期望/实际，不仅给出 PASS。

真实验收至少：确认受限运行角色无 superuser/BYPASSRLS、不是业务表 owner；专用 DEV 库和连接权限隔离；同一连接池先租户甲后乙不会残留甲上下文；RLS 拒绝跨企业读/写且事务结束上下文清理；无租户上下文拒绝；外库连接拒绝；建表/改表/DDL 拒绝。具体租户会话接口与表名须来自批准 D/L/本模块契约及迁移，不在本准备文档虚构 SQL。

## 迁移证据

task.required_migrations 是批准的精确 revision 列表（无变化时 []），approved_migration_head 为批准唯一 head。T03.migrations 必须与清单完全相等，不能漏报后用 NOT_APPLICABLE 绕过。无迁移变化才返回 NOT_APPLICABLE，不代表数据库不需要准入。

适用时 migration_evidence={path,sha256} 引用控制 JSON：decision=APPROVED、task_id/owner_epoch/base_commit/source_commit、相同 migrations、alembic_heads=[approved_migration_head]，以及 empty_database 与 previous_approved_upgrade 两个 {path,sha256} 引用。每份升级证据 result=PASS、business_constraints=PASS、engine=PostgreSQL17、environment=DEV、platform=Linux、准确 source_commit/alembic_head 和非空可核 raw_logs。门禁拒绝缺失、双 head、错 head、错任期/base/source、空库或旧版本升级失败以及日志变化。

批准者必须核真实 Alembic 唯一 head、迁移脚本/范围/上一个批准 revision 与数据状态。空库建库升级及上一批准数据升级分开执行和记录；核业务约束、RLS、数据保全/回退提案及应用角色。没有真实上一批准环境时保留 NOT_RUN/阻断，不能把空库再次运行当旧数据升级。作者提交 T02/T08 的具体环境和文件需求，统领核范围后执行。

## 停止与保全

当前所有真 PG/空库/旧数据升级/重启/跨机检查 NOT_RUN。测试/common 中 DB 数据都是合成元数据，用于检查拒绝和摘要绑定，不是操作证明。门禁只验证被控制方核验收录的证据及版本，真实操作和独立内容审查仍不可省。

失败保存原始日志与退出码、source/bundle/旧数据状态；不自动 reset/drop 客户或业务库，不偷用探针权限。DB 准入不等于 G0/M0/M1 APPROVED，更不开放 M2/P2。

2026-10-06自检补充：owner_role_denial还须绑定相同owner_role、can_set_owner=false并保留实际SET ROLE owner拒绝原日志；exit_code为严格整数0，不能用布尔值。候选门禁未安装；旧准入不能直接沿用为新格式许可。
