# C workflow

P1-C-M1-01 离线实现：固定流程任务、预览、确定性干跑、人工批准、一次领取和未知恢复。作者是 Cursor，author_id=cursor。技术 seat=claude 只为门禁兼容。

没有连接器、真实发送或数据库。进程内仓储重启后不保留数据。获准 PostgreSQL 的单迁移提案在 `docs/modules/C/M1-pg-migration-proposal.md`，当前未执行。
