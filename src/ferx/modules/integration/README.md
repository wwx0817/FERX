# E integration

P1：模块默认关闭，能力状态仍是 `CONTRACT_ONLY`。
`protocol.py` 是可替换读取端口，`s1.py` 是离线读取和写入拒绝，`write_sim.py` 是不落库的模拟回读。
这些都不是已批准的 M1，也不连接真实外部系统。
依赖为空只表示依赖图尚未冻结。
契约见 `contracts/E/`。行为说明见 `docs/modules/E/M1.md`。
