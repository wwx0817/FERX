# P1-M0 候选契约格式

`contract.json` 使用 JSON 对象，包含 module_id（A—L）、contract_version、status（DRAFT）、phase（P1）、task_id、owner_epoch、requirements（原需求号列表）、scope、non_goals、operations、data_ownership、dependencies、consumers、capabilities、acceptance_cases、open_questions。operations逐项写name/input/output/errors/permissions/idempotency/revision/approval_binding；不适用字段明确说明原因。字段语义未知列open_questions，不能填造正式行业定义。

公开契约是候选设计，统领T04批准后才冻结。不能在M0中填写业务功能已实现。该格式由公共M0统一协调，各任务不能自行改本文件。

dependencies只描述装配/加载依赖，必须无非法循环；业务流程的往返调用与事件订阅另写operations/consumers，不将所有调用关系混成初始化依赖图。M0未协定的依赖列open_questions，不把空数组宣称冻结图。
