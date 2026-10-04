# FERX 工程的 Grok 接入

此目录保存实际的 Grok 项目指令，不是空的占位目录。

- `rules/ferx.md`：Grok Build 支持的项目规则文件，要求任务开始时读取根目录 `AGENTS.md` 和 `PROJECT_MEMORY.md`。
- 根目录 `AGENTS.md`：共用工程入口。
- 根目录 `PROJECT_MEMORY.md`：工程的持久记忆。

在终端进入工程后使用 CLI：

```bash
cd '/home/bbj/文档/ChatGPT/FERX工程'
grok
```

在 Grox 中选择同一个工程文件夹，再新建项目会话。已经运行的会话不保证自动重新读取新增规则。

检查 Grok 是否识别规则：

```bash
grok --cwd '/home/bbj/文档/ChatGPT/FERX工程' inspect
```

2026-10-04，已通过 Grok 官方 CLI 登记此工程目录的信任状态。普通 `grok inspect` 已自动识别根目录 `AGENTS.md` 和 `rules/ferx.md`。此登记只针对 FERX 工程，不配置自动批准工具操作。

如果以后更换工程路径或电脑，检查显示项目尚未信任时，按 Grok 自己的项目信任提示确认后再检查。

规则发现机制见 [Grok 官方项目规则说明](https://docs.x.ai/build/features/project-rules)。
