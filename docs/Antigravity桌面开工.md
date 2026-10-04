# Antigravity桌面开工

按用户2026-10-04最新要求，Antigravity只使用桌面版；agy的本工程映射、启动命令与CLI桌面入口已撤下，不再做CLI登录或排错。Grok CLI接入保留，Codex当前聊天继续统领。

桌面工作文件夹：

`/home/bbj/文档/ChatGPT/FERX工程/workspaces/antigravity`

专用桌面入口「FERX Antigravity 桌面工作区」准备独立副本的普通文件权限，再请求打开已安装桌面应用。若界面未自动选中工程，手动选择上述文件夹，使用现有桌面账号即可。主工程由统领管理。

初始核对提示词（粘贴到桌面Agent）：

> 你是FERX工程S4 Antigravity，服从Codex统领派工。先全文读取本工作区AGENTS.md、PROJECT_MEMORY.md、TASK.md和其T01、BASELINE.json及docs/开工总控.md，遵守AI开工文件及用户最新修订：只用桌面版，公共独立复核延后，等用户本人再次宣布才开工。当前只读核对，将真实模型标识、pwd、git rev-parse HEAD、task_id/owner_epoch/entry_result与写入范围保存到DELIVERY/首次核对.md；当前WAITING_USER_START，不修改产品文件，不开始M0。正式宣布且统领任务READY、目录/SHA/任期一致后才开始P1-A-M0-01，仅写contracts/A与docs/modules/A的范围/接口/数据归属/用例，保持DRAFT/CONTRACT_ONLY，不写业务代码、不改公共文件/其他模块、不调用agy、不推送Git、不创建子代理。每模块完成提交T03、原始证据及bundle到DELIVERY，停止该模块写入等合并检验。核对不一致或工具不能运行时如实报告，不伪造PASS。

首次范围是A/H/I/J/K的M0契约，按模块独立提交。未READY时产品文件只读；READY后统领只开放该批任务contracts/docs目录。Linux文件所有者可以主动改权限，这属于防普通误写，最终越界/版本/自审门禁仍在合并端执行。

报告及Git bundle放本工作区`DELIVERY/`（忽略入Git），路径在桌面任务单中已明确。统领核对后复制到私有交付位置，执行候选合并、独立审查、Linux main检查和T04。普通Git push/sync已禁用，不能绕过门禁直接合入主线。

桌面实际核对结果由用户带回统领，或保存至DELIVERY；当前聊天不能直接观察原生桌面会话，应用启动成功不等于模型/任务准入成功。

最新状态：等待用户本人再次宣布，先做只读核对可以，不启动模块任务。届时与Codex/Grok作为主力团队同时开始各自M0，Claude到位后加入；另一条是通常暂停的替补团队，不按AI人数限主力。
