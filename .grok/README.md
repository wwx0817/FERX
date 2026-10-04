# FERX Grok工作入口（2026-10-04正式开工）

Grok Build首批E/F/L的P1-M0，精确任务在docs/tasks/grok-build-P1-M0-T01.md及独立工作区TASK.md。启动 `scripts/ferx-seat grok-build`，受限CLI内/workspace映射workspaces/grok-build；默认只读，独立登录/准入后才--write。

原宿主Grox已安装并登录的历史记录不等于开发席位隔离。不要直接在Grox选择主工程或克隆后执行开发。专用HOME没有复制宿主账号，独立inspect已识别AGENTS、规则与仅适用Claude的分工提示；当前模型/账号准入仍未实测。开发进展写/output，主线记忆仅统领核实更新。
