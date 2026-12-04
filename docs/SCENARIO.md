# 公益工坊预约漏斗操作演示

在新数据库中运行 `python3 -m service --db state/demo.sqlite3 demo`。输出包含逐步的动作名和结构化结果。下表按顺序列出动作与每步预期响应。

| 步骤 | 动作 | 预期响应字段 |
| --- | --- | --- |
| 1 | `publish-workshop` | available |
| 2 | `publish-workshop` | available |
| 3 | `rank-workshops` | mode, eligible |
| 4 | `import-history` | processed, inserted_or_changed |
| 5 | `train-cvr` | version, created |
| 6 | `release-model` | version, created |
| 7 | `rank-and-log` | mode, model_version |
| 8 | `confirm-registration` | booked, impression, seats_after_booking |
| 9 | `attribution-evidence` | elapsed_seconds |
| 10 | `cancel-registration` | state, changed |
| 11 | `workshop` | available |
| 12 | `release-model` | revision, version |
| 13 | `rank-workshops` | mode, model_version |
