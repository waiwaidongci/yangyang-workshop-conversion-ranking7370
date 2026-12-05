# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。业务读取始终重新读取状态或权限。
审计接口只返回动作、时间和输入摘要。

## 发卡批次、到屏回执与续看

| 动作 | 入参 | 响应 |
| --- | --- | --- |
| `issue-cards`（别名 `open-card-batch`） | 排名上下文（`visitor`、`district`、`topic`、`as_of` 等）与 `list_id`、可选 `limit` | `cards`、`positions`、`version`、`created` |
| `receive-cards`（别名 `card-receipt`、`acknowledge-cards`） | `list_id`、`cards`（`position`、`card` 或 `workshop`，或字符串卡号）、可选 `received_at` | `recorded`、`already`、`received_cards` |
| `resume-cards`（别名 `next-card-batch`） | `list_id`、新的 `as_of` | `retained`、`retained_positions`、`dropped`、`refilled`、`version` |
| `card-batch`（别名 `read-card-batch`） | `list_id`、可选 `version` 与 `as_of` | `cards`、`slate`、`positions`、`versions` |

发卡只渲染卡位，不写曝光；同一 `list_id` 与同一上下文重复发卡直接回读原批次。带更晚的 `as_of` 重复发卡等价于 `resume-cards`。

到屏回执在写事务内记录曝光：曝光时间取 `received_at`（省略时取发卡时点），访客上下文与五个特征沿用发卡时的冻结值，模型版本随卡保存。同一卡重复回执返回 `already`，不重复计入。

续看时已回执的卡保留原位次；未回执且满位、暂停或关单的卡在原位置按当前精排补上，`dropped` 列出被替下的卡与原因，`refilled` 列出补上的卡。补位生成新 `version`；旧版本仍可用 `card-batch` 按 `version` 回读。

回执与补位并发时按 SQLite 写事务入账先后生效：回执先入账则留住原卡；补位先入账则旧卡晚到的回执仍记曝光，但不回到批次位次，也不改变已完成的报名归因。只有在收到回执后写入的曝光才会被 `confirm-registration` 用于 48 小时末次有效曝光归因。
