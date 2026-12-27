# discord_bot_gm

Test for slash command

## PoE2 城堡易主訂閱（`/castle`）

每 10 分鐘輪巡官方城堡 API（交易聯盟），訂閱的城堡易主時在指定頻道 tag 訂閱者。
指令只能在 `bot.py` 的 `channel_id` 那個頻道使用，訂閱依使用者區分。

| 指令 | 用途 |
|---|---|
| `/castle watch target [note]` | 訂閱。`target` 填城堡編號(0-99)或目前城主的帳號 |
| `/castle unwatch index` | 取消訂閱 |
| `/castle list` | 自己訂閱的城堡與目前城主 |
| `/castle info target` | 單一城堡目前狀態 |
| `/castle history [index]` | bot 紀錄到的易主（開始輪巡之後才有） |

訂閱與易主紀錄存在 redis，啟動容器時要多帶 `REDIS_AUTH`（`REDIS_HOST` 預設 `172.17.0.1`，即 EC2 宿主機）。
