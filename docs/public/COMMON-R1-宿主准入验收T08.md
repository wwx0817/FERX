# COMMON-R1 宿主准入验收 T08

2026-10-05；P1-COMMON-M0-01；epoch 2。此文件是待统领执行的验收说明，非作者宿主准入授权、非 PASS。

## 当前证据与待执行范围

已安装受控入口的实际 COMMON 挂载可写、G/公共 bootstrap/TASK 写句柄被拒，输出保全 actual-admission-and-write-protection.json；新 parser 对无秘密实际 per_task_records 快照接受 COMMON、拒绝 FROZEN G。候选桌面保护已在临时文件系统执行 prepare/freeze，两种格式均检查 selected 可写、公共只读、冻结后 selected 只读、DELIVERY 可写；不启动 GUI。

新候选完整 bubblewrap 宿主验收 NOT_RUN。作者只能经已安装入口运行；外层 --disable-userns 实际拒绝嵌套 namespace（ENOSPC），人工脚本返回 78。不得为了测试从宿主直接运行未审入口，也不能将生成命令数组、旧入口范围或 pytest PASS 伪称新候选挂载 PASS。

## 审核后在可用宿主执行

统领先保全旧脚本/失败，核 R1 T03 的精确 source、bundle/文件摘要和独立意见；在私有候选中核 tests/common/verify_bwrap_entry.py 及其复制的同 source ferx_sandbox.py。此脚本不安装候选、不访问产品 main 或真实作者控制文件，所有任务/政策/分支及 chmod/write 探针只创建在一次性临时目录；仅读取已有可信运行时和 passwd/group/hosts，不复制登录/秘密。

从已审私有候选执行（以下两个路径由统领替换为实际准确路径）：

```sh
/absolute/trusted-project/.venv/bin/python /absolute/reviewed-candidate/tests/common/verify_bwrap_entry.py --trusted-runtime-root /absolute/trusted-project
```

候选脚本使用完整真实 build/run/switch_task，保留真实选定白名单挂载，只增加运行时绝对软链接所需的只读别名挂载。临时 policy 故意含两任务联合范围，依次核 COMMON READY/G FROZEN、COMMON FROZEN/G READY、同任期 COMMON 返修恢复：COMMON十二条准确范围逐条原字节写回、G三份产品文件逐个原字节写回，所有兄弟范围以及公共bootstrap/TASK/BASELINE写句柄均拒绝。每轮显式选择FROZEN兄弟任务，在build前拒绝且没有新mount命令；随后仍可执行READY任务。检查是文件保护 fixture，非业务行为/DB 证明。任一步失败退出非零；只有明确创建namespace被禁或耗尽才输出 NOT_RUN/78；参数、挂载、动态链接/执行错误输出 FAIL/非零；实际全部执行成功才输出 PASS/0。

统领记录实际 UTC、宿主 Python/Linux/namespace、执行候选 source 与脚本摘要、原始 stdout/stderr/退出码，不只抄本文件结论。随后使用可信安装流程和实际 TASK/BASELINE 检查入口；没有此宿主证据，不把 COMMON-03 全运行验收关闭，也不据此开放 G0/M1。实际 Antigravity GUI、真 PG/RLS/迁移另行验收，不由此工具证明。

## 本轮补充与适用界限

本轮额外复查已收紧探针分类并扩大完整scope/freeze检查；test_bwrap_host_probe.py 的8个反例仅校验分类，不是实际宿主启动。开发者在原受控入口仍得到真实namespace ENOSPC/78，不能绕过 --disable-userns 在宿主直接运行未审候选。此项完整宿主执行仍NOT_RUN，按原09-T01提交本无秘密说明，待统领审核准确新source后执行；不会据已有fixture或旧入口关闭G0/开放M1。最新统一交付在/output/P1-COMMON-M0-01-R1-完整复验-20261005，前轮/output/P1-COMMON-M0-01-R1-20261005全部保全。
