# FERX 工程项目记忆

最后更新：2026-10-04（Asia/Shanghai），已学习 AI 开工资料并建立来源快照与详细学习记忆。

当前工程依据与阶段见本文件「2026-10-04 AI 开工资料学习」；此前空目录、未提供业务资料等记录是历史状态。后续工作须先读取该节及其链接的学习摘要，再按具体任务回读当前规范。

## 用户要求

- 工程名称：FERX 工程。
- 用户指定助手担任“FERX工程的统领”，负责后续工程工作的统筹与资料整理。
- 用户要求读取当前工程文件夹，并将目录内容记入记忆库。
- 2026-10-04，用户再次要求读取工程文件夹里面的全部内容，并记入记忆库。本次已逐份读取全部非空文件，结果记在下文「全量读取」。

## 工作目录

`/home/bbj/文档/ChatGPT/FERX工程`

## 首次读取结果

2026-10-04，对当前目录进行了递归检查。建立本记忆文件之前，目录内只有以下四个空文件夹：

| 文件夹 | 实际读取结果 |
| --- | --- |
| `.codex/` | 空，没有文件或子文件夹 |
| `.aws/` | 空，没有文件或子文件夹 |
| `.git/` | 空，没有文件或子文件夹 |
| `.agents/` | 空，没有文件或子文件夹 |

没有发现工程代码、需求说明、设计文档、配置文件或其他业务资料。`.git/` 中没有 Git 元数据，不能仅凭目录名称认定已初始化 Git 仓库。

## 本次建立的记忆文件

- `PROJECT_MEMORY.md`：保存用户要求、目录读取结果及后续确认的工程信息。
- `AGENTS.md`：提示后续在本工程工作的助手先读取项目记忆。

## 尚未提供的信息

此项为首次读取时的历史状态。2026-10-04 已从用户指定的 AI 开工资料包读到产品目标、技术路线、阶段、规划任务和交付标准，见下文新学习记录；真实环境、具体开发准入、账号与执行证据仍待核实。

## 开发工具与 GUI 需求

2026-10-04，用户自述已有 Codex、Antigravity、Grok Build 三个 CLI，希望了解能否配置 GUI，并寻找 GitHub 上界面美观的项目。以下候选清单为初次调研记录；后续实际安装及 Grok 工程接入结果见下文。

本次查看项目文档得到的候选方案：

- [AionUi](https://github.com/iOfficeAI/AionUi)：提供统一桌面工作台和 WebUI，支持 Linux；[ACP 配置说明](https://github.com/iOfficeAI/AionUi/wiki/ACP-Setup)明确列出 Codex 和 Antigravity。Grok Build 未列入该文档的预置列表，自定义 ACP 接入仍需实际验证。
- [ShellX](https://github.com/martinsbrezauckis/shellx)：README 明确支持 Codex、Antigravity 和 Grok Build；目前是 Beta，Linux 发布包为实验性，默认使用代理自动执行权限模式。
- [CodexMonitor](https://github.com/Dimillian/CodexMonitor)：通过 Codex app-server 提供项目、会话、文件和代码差异界面。
- [Grok Desktop](https://github.com/liaan/grok-desktop)：通过 ACP 调用已安装的 Grok Build CLI，提供桌面聊天、工具审批和预览，发布 Linux AppImage。
- [Antigravity 官方说明](https://antigravity.google/docs/cli/overview/)：Antigravity 2.0 是官方图形界面，与 CLI 使用相同代理引擎。

以上为 2026-10-04 初次调研时的文档核查结果，不代表这些候选均已安装。用户随后选择了 Grox，实际完成情况如下。

## 已完成的桌面工具配置

2026-10-04，按用户选择安装 Grox，并修正桌面启动图标：

- Grok Build CLI：`/home/bbj/.local/bin/grok`，已验证版本 `1.0.46`。
- Grox：从官方仓库 `dandandujie/Grox` 的 `v0.3.5` 源码构建 Linux 发布版；该版本的 GitHub 发布资产没有 Linux 安装包。
- Grox 程序：`/home/bbj/.local/opt/grox/0.3.5/grox-desktop`；终端启动命令为 `grox`。
- Grox 桌面快捷方式：`/home/bbj/桌面/Grok Build.desktop`；使用从 Grok 官网取得的原版黑白标志。
- 已启动验证：Grox 日志显示官方 Grok ACP 运行时连接就绪，`auth_required=false`。
- Antigravity：`/home/bbj/下载/Antigravity/Antigravity-x64/antigravity`；已补上应用自带的彩色 A 图标，并建立 `/home/bbj/桌面/Antigravity.desktop`。
- 两个桌面快捷方式均已通过启动项格式检查，已设置为可信启动项。
- 原有 `grok` CLI 保留可用；安装 Grox 不表示分别启动的 GUI 和 CLI 会话会实时同步。

## Grok 工程规则接入

2026-10-04，用户要求检查面向 AI 的工程目录是否已接入 Grok，并补齐实际内容。

检查前，工程根目录只有 `AGENTS.md`、`PROJECT_MEMORY.md` 和四个空目录 `.agents/`、`.aws/`、`.codex/`、`.git/`，没有 `.grok/`。当时 `grok inspect --json` 显示 `projectTrusted=false`，未列出任何项目指令。

已建立：

- `.grok/rules/ferx.md`：实际 Grok 项目规则，要求先读取工程入口和记忆、检查实际文件、按用户任务范围工作，并更新已确认的工程进度。
- `.grok/README.md`：CLI、Grox 使用同一工程目录的说明及规则识别检查命令。

通过官方 CLI 的 `--trust` 登记了此 FERX 工程目录的信任状态，记录保存在用户级 `~/.grok/trusted_folders.toml`。没有为其他目录设置可信状态，也没有配置自动批准工具操作。

随后不带 `--trust` 运行普通 `grok inspect --json`，已验证 `projectTrusted=true`，自动识别根目录 `AGENTS.md` 和 `.grok/rules/ferx.md`，两者均为非空文件。

工程仍不是已初始化的 Git 仓库，`projectRoot` 为 `null`；本次没有初始化 Git。其他四个原有隐藏目录仍为空。新的 Grok/Grox 工程会话应使用 `/home/bbj/文档/ChatGPT/FERX工程` 作为工作目录，并按规则读取此记忆文件。

## 2026-10-04 全量读取

用户要求读取文件夹里面的全部内容并记入记忆库。已递归列出每一个路径，并全文读取每一个非空文件。读取前本文件为 5406 字节；下面记录的是读取当时的目录，不含本次追加的本节。

### 路径清单

| 路径 | 读取结果 |
| --- | --- |
| `AGENTS.md` | 498 字节，已全文读取 |
| `PROJECT_MEMORY.md` | 读取前 5406 字节，已全文读取；即本文件截至上一节的内容 |
| `.grok/README.md` | 1158 字节，已全文读取 |
| `.grok/rules/ferx.md` | 1226 字节，已全文读取 |
| `.grok/`、`.grok/rules/` | 只有上面两个文件 |
| `.agents/`、`.aws/`、`.codex/`、`.git/` | 仍为空：没有文件、没有子目录 |

没有工程代码、需求说明、设计文档、配置文件或其他业务资料。`.git/` 仍没有 Git 元数据，工程不是已初始化的 Git 仓库。

### `AGENTS.md` 全文要点

工作入口。要求开始工作时先读根目录 `PROJECT_MEMORY.md`，了解用户要求、已确认信息和尚未提供的信息。用户要求助手担任 FERX 工程的统领，并把工程文件夹内容保存为项目记忆。完成影响工程结构、目标或进度的工作后，把已确认信息和日期更新到 `PROJECT_MEMORY.md`。目录清单是历史快照，判断当前文件状态时要重新检查实际目录。

### `.grok/rules/ferx.md` 全文要点

适用于 Grok Build，也适用于 Grox 调用同一 Grok CLI 的项目会话。七条规则：

1. 开始工作时先读 `AGENTS.md` 和 `PROJECT_MEMORY.md`。
2. 默认使用中文，只做用户当前分配的任务。用户已指定当时的 Codex 助手负责工程统筹；不要自行假设其他 AI 的分工或已完成的任务。
3. 判断项目状态时检查实际文件。记忆中的目录清单是注明日期的历史快照。
4. 工程用途、目标、技术栈和阶段尚未确认时，不编造需求、架构、代码或完成情况。
5. 完成影响工程结构、目标或进度的工作后，更新 `PROJECT_MEMORY.md`，注明日期，区分已确认事实、用户要求和待确认事项。
6. 修改文案、代码和配置时遵守当前授权范围，保留已有有效内容。
7. 项目长期记忆以根目录 `PROJECT_MEMORY.md` 为准。CLI 与 GUI 的聊天记录不能替代该文件，新会话要重新读取它。

### `.grok/README.md` 全文要点

说明 `.grok/` 是实际的 Grok 项目指令，不是空占位目录。`rules/ferx.md` 是 Grok Build 的项目规则；根目录 `AGENTS.md` 是共用工程入口；根目录 `PROJECT_MEMORY.md` 是持久记忆。

终端进入工程后执行 `grok`。在 Grox 中选择同一个工程文件夹再新建项目会话；已经运行的会话不保证自动重新读取新增规则。

检查命令：

```bash
grok --cwd '/home/bbj/文档/ChatGPT/FERX工程' inspect
```

2026-10-04 已通过 Grok 官方 CLI 登记此工程目录的信任状态。普通 `grok inspect` 已自动识别根目录 `AGENTS.md` 和 `rules/ferx.md`。此登记只针对 FERX 工程，不配置自动批准工具操作。以后更换路径或电脑时，若检查显示项目尚未信任，按 Grok 自己的项目信任提示确认后再检查。规则发现机制见 Grok 官方项目规则说明：<https://docs.x.ai/build/features/project-rules>。

### 本文件在本次读取时已有的章节

`PROJECT_MEMORY.md` 在追加本节之前，已经记录：

- 用户要求：工程名称为 FERX 工程；助手担任统领；读取目录并记入记忆库。
- 工作目录：`/home/bbj/文档/ChatGPT/FERX工程`。
- 首次读取：建立本文件之前只有 `.codex/`、`.aws/`、`.git/`、`.agents/` 四个空文件夹。
- 尚未提供：用途、目标、技术栈、阶段、任务清单、交付要求。
- 2026-10-04 的 GUI 调研候选：AionUi、ShellX、CodexMonitor、Grok Desktop、Antigravity 官方图形界面。这些是文档核查结果，不表示都已安装。
- 已安装并验证：Grok Build CLI `1.0.46`（`/home/bbj/.local/bin/grok`）；Grox `v0.3.5` 由 `dandandujie/Grox` 源码构建（`/home/bbj/.local/opt/grox/0.3.5/grox-desktop`，命令 `grox`）；桌面项 `/home/bbj/桌面/Grok Build.desktop` 与 `/home/bbj/桌面/Antigravity.desktop`。Antigravity 程序在 `/home/bbj/下载/Antigravity/Antigravity-x64/antigravity`。
- Grok 工程已信任：`projectTrusted=true`，识别 `AGENTS.md` 与 `.grok/rules/ferx.md`；信任记录在用户级 `~/.grok/trusted_folders.toml`；没有自动批准工具操作；没有初始化 Git。

以上安装路径和版本来自此前已经写入本文件的确认记录。本次全量读取只核对了工程目录内部，没有重新检查工程目录以外的程序和桌面快捷方式。

## 更新约定

后续根据用户明确说明或实际读取到的文件补充记忆。目录读取结果是注明日期的快照，文件变化后需重新检查并更新。区分已确认事实、用户要求和待确认事项，避免把推测记为事实。


## 2026-10-04 AI 开工资料学习

用户要求：“你现在阅读ai开工文件夹，学习，然后记入记忆库”。本次授权为资料阅读、学习和记忆保存，没有启动应用开发。

### 来源与持久保存

- 实际资料源：`/home/bbj/下载/FERX工程-20261004T074902Z-1-001/FERX工程/01-AI开工文件`。
- 实查共 24 个文件：18 份 Markdown、2 份 PDF、1 份 CSV、3 份校验清单。
- [详细学习摘要](memory/2026-10-04-AI开工学习/学习摘要.md)：产品定位、十二模块、三工程、技术路线、分工、隔离、审查、接力、期限和待确认事项。
- [读取与校验记录](memory/2026-10-04-AI开工学习/读取记录.md)：逐文件清单、大小、SHA-256、阅读范围与核对结果。
- 项目内来源快照：`memory/2026-10-04-AI开工学习/来源快照/01-AI开工文件/`，24 个文件逐个验证与来源字节一致；保留内部相对链接，源目录未修改。快照是该日版本，不是新施工版本或应用仓库。
- PDF 全文提取：`memory/2026-10-04-AI开工学习/PDF全文/`。FERX 产品 PDF 24 页完整文本已阅读；创业总纲 610 页完整文本已保存，检查页面/章节索引并重点阅读战略、产品技术、交付运维及末尾 V1.1 补丁，**不声称逐页精读全部 610 页**。抽查产品第 8 页、总纲第 578 页渲染。
- 根校验清单的 24 个现存文件均匹配，两份子清单各 6 项匹配；根清单另列 `.DS_Store`，实际不存在（平台元数据）。无业务文件校验差异。

### 已学到的当前工程基线

1. 有效组合：r3 + 2026-10-04 隔离职责补充 v1.0；未改规范/里程碑/排期沿用 r2、功能台账 r1。来源记载文档基线已冻结，开发尚未启动。设计冻结、模板存在不构成实际准入、测试或里程碑批准。
2. FERX 是兼容现有企业系统的 AI 系统，三层十二模块：A—H 通用 Core；I—K 电子制造行业层；L 客户实例配置。原 1—77 中 76 项有效，第 57 项 REMOVED。按正式追踪表维护，不增造功能编号或模块。
3. 三工程：P1 无真实模型/工具调用/云电脑/正式 GUI 的后台机制与骨架；P2 真本地模型 + 厂商 API、受控 Agent、独立云电脑 Bot、tool calling 和生成数据工程验证；P3 正式 Web、移动浏览器、自有微信小程序和 F/H 的实例运维视图。专业真实数据、正式标准/训练、行业效果及实际客户验证 DEFERRED，不计完成且不阻断本期范围满足后的 P2→P3。
4. 技术路线：模块化单体/单 Git 仓库，Python 3.13/FastAPI/Pydantic 2，PostgreSQL 17/SQLAlchemy 2/Alembic 单迁移主线，uv 锁文件、Docker Compose、pytest/ruff/mypy；持久 PostgreSQL 任务与 worker。P3 React/TypeScript/Vite。精确版本和实际运行兼容须 M0 锁定实测，不能说已经安装。
5. 默认 S1 GPT 统领、全局结果审查并做 D/G；S2 Claude 主 B/C、默认独立复核 D/G、第一指挥替补；S3 Grok 主 E/F/L；S4 Gemini 主 A/H/I/J/K。长期席位分工不是具体派工或工具已联通。自己参与实现不得唯一自审。至多两条主要产品实现线，一任务一写入者。
6. 每模块每工程 M0→M1→M2→M3，最终 Linux amd64 证据和指挥 APPROVED 才放行。核查预期→实际→原始证据、漏项、偏离和无必要膨胀；范围不对即使测试绿也须修改。
7. 开工先验证真实权限/执行/目录/数据库/网络/凭证/进程资源隔离；聊天规则、目录、分支、worktree 不足以证明。越出获准任务/模块范围，暂停该任务，由用户本人批准后调整并复验。已授权接口调用和任务内测试不重复申请。
8. Grok Bot/Muse 是资料采集、数据库建设辅助和 P1/P2/P3 工程结束独立测试角色，不承担逐里程碑测试，不直接修其他模块或共享业务库，不等同 FERX P2 产品 Bot。
9. 任务接力先冻结旧写入者、保存检查点、递增 owner_epoch、接收复验后恢复；不丢 WIP/未跟踪文件，不 reset 重写，不把失败/未知结果清零。额度按同账号跨设备共享，候补五家尚未准入，不自动购买/切付费。
10. 目标 2027-02-28 前工程验证版，原排期假设 2026-10-02 开工；实际开始尚未确认，须两周试运行实测重估。日期目标不等于可投产承诺，空 CSV 不等于产能成果。

### 当前实况与剩余未知

当前根目录仍没有应用代码或有效 Git 仓库；本次新增的是记忆目录和来源资料保存，没有建立应用、数据库、远程、CI、隔离、自动调度或测试证据。原来源的 `AGENTS.md` 保留在资料快照内；工作根入口仍沿用原 `AGENTS.md`，AI 工作入口模板没有冒充实际开发配置。

资料记录 Linux 为 Ryzen 9 9950X + Radeon AI PRO R9700 32 GB、Mac M2、Windows AMD CPU + 未明确 NVIDIA GPU；这是来源中的设备信息，本次未实查。待核实系统/驱动/内存/磁盘、仓库与访问、各 AI 型号/账号权限/额度、严格隔离与私有测试库、API/云电脑预算网络、微信资质、行业资料和客户投产参数。

下一开发入口是用户发出开工任务后的环境实查和 P1 公共 M0。本次资料学习不签发 READY 或 APPROVED。模型能力参考与创业总纲是注明日期的来源记录/建议，本次未重新联网验证，不能覆盖用户最新决定或当作实时账号事实。
