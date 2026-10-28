# FERX current cloud handover — 2026-10-28

This coordination branch publishes the new handover instructions only. GitHub main is historical 62ba287 (2026-10-06); it is NOT the current M3 author source. No M3 product is approved or installed by this branch.

Download the exact source bundles and role cards from https://drive.google.com/drive/folders/1H2Synu4l9xLKAC49FxbJ3ZYbkJe4L4PT . Muse takes H+F, Manus takes J, dp1017 remains COMMON02. Start at docs/cloud-handover-20261028/00-接力总入口与当前状态.md . Do not write main or revive old roles/epochs.

Muse packet source baseline f718dc38b2285ef22b6355cfb5c01916f067538a/tree d88c8ff1424877ef813c7885289052d631c6705c is a byte-exact composition of original H e66 and F d358 scopes; it is not a product acceptance. Manus packet source is exact J879/tree9616343a260d9d01eab7267398d9709bddcb7dc8, with original uncommitted WIP stored separately.

Cloud agents must clone source.bundle using their CARD branch, not this coordination branch. Their own connector may then push that candidate branch with its actual Git history; report the resulting source/tree. First new-role delivery is a full bundle/manifest, subsequent deliveries may use exact validated light deltas.
