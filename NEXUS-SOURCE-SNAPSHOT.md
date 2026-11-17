# FERX 2026-11-17 源码快照

Git bundle 保留 FERX 当前主工程源码、P2/P3 各作者源码、I 整合及展会候选、P1 独立候选参考，另含 NEXUS V1.3 开工令。合计 4,199 个文件逐字节与云盘源码包清单一致，另包含为归档保留字节的 Git 属性和快照索引。

- Bundle 文件 `FERX-demo-source-sync-20261117.bundle`
- 归档提交 `ac0b16f93005d27a1fd268d9283249a0dde336f1`
- 基础提交 `62ba287dfa07504c1028a9e4649a91d96abb21ba`
- SHA256 `0d58875a537c88fe3af9236b3c75fc557eee9c26c9e1bc6b2a174e779e0c3a08`

GitHub 分支根目录直接保留当前主工程源码。完整版本包分为 31 个二进制文件，存于 `source-bundle/`。克隆本仓库并切到当前分支后，从仓库根目录运行以下命令。

```bash
cat source-bundle/part-*.bin > /tmp/FERX-demo-source-sync-20261117.bundle
shasum -a 256 /tmp/FERX-demo-source-sync-20261117.bundle
git bundle verify /tmp/FERX-demo-source-sync-20261117.bundle
git fetch /tmp/FERX-demo-source-sync-20261117.bundle refs/heads/codex/demo-source-sync-20261117
git switch -c codex/demo-source-local FETCH_HEAD
```

项目根目录是当前 P1 产品源码。P2/P3 作者代码和 I 整合代码位于 `source-snapshots/`，以 `SOURCE-INDEX.json` 确认版本。可直接使用各工作包的 ZIP 和开工令。 [云盘全部 FERX 代码](https://drive.google.com/drive/folders/1kSTzVluhTPOzUWvzQT65cg-VeAM5kS1G) · [统领审查与开工令](https://drive.google.com/file/d/1mVDHFuxUSbaPKJy-5h17LTSVFT73X8Hr/view?usp=drivesdk)

