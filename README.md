# FERX

第一工程公共M0候选基线，2026-10-04正式开工；十二模块骨架和开发协作入口已建立，业务功能仍未实现，公共G0尚未批准。

先读[工程记忆](PROJECT_MEMORY.md)、[开工总控](docs/开工总控.md)、[P1里程碑](docs/P1里程碑计划.md)、[环境与隔离验收](docs/环境与隔离验收.md)。四家具体任务见`docs/tasks`和各工作区TASK.md。命令从主工程启动`./scripts/ferx-seat <席位>`，默认只读；通过准入才可`--write`。统一检查`./scripts/ferx-dev check`。不要用宿主GUI直接对工作区写入。

开发席位通过自己的/output交付，不推主线；统领逐里程碑候选合并、独立复核和Linux复验，明确T04批准才推进。Claude任务包已预留，订阅尚未接入。
