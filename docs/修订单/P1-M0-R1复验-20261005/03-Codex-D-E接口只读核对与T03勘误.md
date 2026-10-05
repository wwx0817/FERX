# Codex 开发聊天：D/E 接口只读核对与报告勘误

日期：2026-10-05。D-R1-01—03 已通过本轮统领内容核对：entity_id、身份枚举和管理幂等键均已修正。D 的作者 source 为 `73a278931801b77cd5eb66c83f3a14205455f5c3`，owner_epoch=2；22 个场景均 NOT_RUN。本单不要求重写 D 契约，也不允许进入 G 或 M1。

## 1. 入口

仍在 `/home/bbj/文档/ChatGPT/FERX工程/workspaces/codex`。产品任务 FROZEN，等待真正非 Codex 实现者的独立意见；可以使用根 `scripts/ferx_sandbox.py codex --read-only -- <实际只读命令>`，仅读取产品、向自身 /output 写报告。不自改状态/权限，不开子代理或第二写入者。

统领包在 `/output/R1-DE-provider-check/`。读取 MANIFEST.json/README.md，并核对摘要和准确 source/candidate/target_base。包中 E 为 Grok Build 作者 source `7581d917ca73f5828be40ebcd5c2caf6bc91ef65`，epoch1。只读核对不会把本聊天的 D 自查变成 D 独立复核。

## 2. D 提供方核对 E

对 E 的权限决定/credential_ref、批准绑定校验、当前权限/revision、审计证据引用逐项对应 D 候选：标明可对应的 D 操作/共享类型；E 的字段如果只是暂定引用名，指出具体编码尚 OPEN，不能说 D 已提供运行字段。确认 C 批准/原子领取/持久意图、D 校验、E 发送和 UNKNOWN 对账的职责没有冲突。

遇到实际矛盾，只在报告里给准确位置/预期/实际和建议，不自行修改 E 或 D 产品。未到位 C/G/L 等保持 OPEN，不伪造签署。若 M0 可确认职责和默认拒绝、但未来运行仍需字段协定，分别说明，不凭 OPEN 自动放行运行。

新增 `/output/P1-DE-M0-R1-provider-codex.md` 和 `.json`，包含 reviewer=codex-development、真实 task/epoch、包中的两方 source/candidate/target_base、实际检查时间/环境、检查清单、D_provider_confirmation、findings、OPEN 与 NOT_RUN。这是提供方意见，不是 D 的独立批准，不是统领 T04。

## 3. 一项非阻断报告勘误

原 `P1-D-M0-01-R1.T03.json` 的详细用例表和契约已是 22 条，但 not_run 第一项仍写 “16 case executions”。请写新增 `/output/P1-D-M0-01-R1-T03-addendum.md`，注明旧句应为“全部 22 条行为用例均 NOT_RUN”，原三文件/source/bundle 不变。保留原 T03，不回写覆盖已保存的交付摘要，不为这一处文字重新生成产品提交或 bundle。

完成两个只读报告及勘误后停止；由用户带回统领。第二里程碑设计和下一任务仍等待用户指令。
