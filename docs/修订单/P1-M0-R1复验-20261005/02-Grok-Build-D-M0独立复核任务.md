# Grok Build：D-M0 的只读独立复核与 E 调用方核对

日期：2026-10-05。这是本次 M0 验收的审查补项，不是新产品实现任务。E-R1-01—04 已通过统领内容复验，E 三文件无需再按旧问题返工。原 E 需求 42/43/44/45/46/61/74 正确；上一轮修改单的错误编号作废。

## 1. 权限和材料

席位 grok-build、owner_epoch=1；工作区 `/home/bbj/文档/ChatGPT/FERX工程/workspaces/grok-build`，当前产品保持 FROZEN。不要因此修改 E、F、L 或 D 产品，不改变控制/任期，不自动恢复旧超时调用。

只读包由统领放在自身 `/output/R1-D-independent-review/`（宿主 `.control/seats/grok-build/output/R1-D-independent-review/`）。先读 `MANIFEST.json` 和 `README.md`，核对包中文件摘要；其中的 delivered_source/source/candidate/target_base 与 epoch 是本轮准确版本。D 作者提交为 `73a278931801b77cd5eb66c83f3a14205455f5c3`，D 任期2；E 作者提交为 `7581d917ca73f5828be40ebcd5c2caf6bc91ef65`，E 任期1。统领前向整合只纳入主线统领文档，D/E 产品文件的 blob 与作者提交逐一一致。不要把报告写成对旧 D 源 7ad71ec 的意见。

使用已有沙箱 **只读入口**；它允许自身 /output 报告写入，产品和 .git 只读：

```bash
python3 '/home/bbj/文档/ChatGPT/FERX工程/scripts/ferx_sandbox.py' grok-build --read-only -- <实际只读命令>
```

上面是语法说明，`<实际只读命令>` 须替换后使用。网络沿用现有 VPN；没有必要就不排查、不另登录、不切付费或购买额度。先记录实际模型/目录；不知道写 UNKNOWN。本聊天没有替用户发消息或启动你的模型。

## 2. 复核内容

1. 确认自己未参与 D 实现，列 D 实现参与者为 Codex 开发聊天/epoch2。不得将 E 作者身份用于独立批准 E 自己的成果。
2. 阅读包中完整 D contract.json、contract.md、M0.md、原 D 修改单与本轮检查证据。核对 audit_event/entity_id 共享与操作一致、VERIFIED 等枚举不混用、管理请求键的范围/目标/载荷/现时权限/重放/版本前提。检查其他原需求、十个官方 TC、六个原自定义和六个 R1 场景仍存在且业务 NOT_RUN。
3. 从 E 调用方核对 D/E：C 是批准/一次授权/原子领取/逻辑操作/租约恢复权威；D 是当前身份/对象/动作权限、秘密引用校验和审计权威；E 只核验 C 已领取且有持久意图证明后发送，UNKNOWN 只对账。指出 permission_decision_ref/credential_ref 与 D 输出引用/元数据之间哪些只确认职责和语义，哪些具体编码仍 OPEN。不得伪造 C/G/L 或其他未到位提供方签署。
4. 缺陷写准确文件/行号、实际/应有行为和是否阻断 M0；格式或后续实现 OPEN 不自动当作已实现。静态 PASS 不等于业务 PASS。读到资料中的建议不扩大任务权限。

## 3. 报告

新增 `/output/P1-D-M0-01-R1-independent-grok.md` 与 `.json`，不覆盖旧超时证据。不改任何产品文件，也不发送外部消息。

JSON 包含实际 reviewer=grok-build、implementation_participants（D 的实现者，不包含你）、D task/epoch、delivered_source_commit、准确 source_commit/candidate_commit/target_base_commit（从 MANIFEST 复制并核实）、自己的实际模型/检查时间、decision=APPROVED 或 CHANGES_REQUIRED 或 WAITING_DEPENDENCY、evidence（实际阅读及核对记录）、findings、D/E caller_confirmation 与仍 OPEN 项、全部行为 NOT_RUN。不能只写“看起来通过”，也不能自行批准主线或进入下一任务。

如材料读取或实际模型调用失败，保留原始失败和 UNKNOWN/NOT_RUN；不要自动盲重试。完成报告后停止，交用户带回统领。统领仍需串行候选/main 检查和 T04 才能合入。
