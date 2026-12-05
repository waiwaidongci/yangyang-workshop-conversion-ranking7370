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
| 7 | `issue-cards` | mode, model_version, created |
| 8 | `receive-cards` | recorded, list_id |
| 9 | `resume-cards` | list_id, retained, version |
| 10 | `confirm-registration` | booked, impression, seats_after_booking |
| 11 | `attribution-evidence` | elapsed_seconds |
| 12 | `cancel-registration` | state, changed |
| 13 | `workshop` | available |
| 14 | `release-model` | revision, version |
| 15 | `rank-workshops` | mode, model_version |

## 发卡、到屏回执与续看

`issue-cards` 只按当前精排渲染卡位，不写曝光；`receive-cards` 以实际显示的卡（`cards` 数组里可给 `position`、`card` 或 `workshop`）记录到屏回执和曝光；`resume-cards` 带上 `list_id` 与新的 `as_of` 继续看：

- 已有回执的卡保留原 `position`，并在响应中标记 `retained`。
- 未回执且已满位、暂停或关单的卡，会在同一位置用当前精排补上，响应里的 `dropped` 与 `refilled` 给出替下的卡与补上的卡。
- 回执与续看并发时以写事务入账先后为准：回执先入账则留住原卡；旧卡回执晚到也照记曝光，但不会回到补位后的批次里。
- 回执重试（同一 `list_id` 与同一卡）返回 `already` 计数，不重复计入曝光。
- `card-batch`（`read-card-batch`）按 `version` 回读每次补位后的到屏卡与位次；旧版本仍保留下发时的卡位与回执状态。
