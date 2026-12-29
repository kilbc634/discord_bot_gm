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
| `/castle changed` | 自己上次查看之後易主過的城堡，每座只列一次；第一次使用列出近 24 小時 |

官方 API 沒有城堡名稱，遊戲內也看不到城堡編號。`target` 符合多座城堡（例如同一個城主有好幾座）時，
bot 會列出每座的指揮官數、座標與相鄰城堡的城主，對照遊戲地圖上相連的城堡來找出編號。

`/castle changed` 有設定 `CASTLE_WEB_BASE_URL` 時會回一個地圖頁面的網址（易主的城堡標在世界地圖上，保留 24 小時），
沒設定就回純文字清單。頁面由 bot 自己開的 http 服務送出：

| 環境變數 | 說明 |
|---|---|
| `CASTLE_WEB_BASE_URL` | 使用者從外面連進來的網址，例 `http://<主機 IP>:21290`。空的就不啟用 |
| `CASTLE_WEB_PORT` | 容器內監聽的 port，預設 `21290`。啟動容器要 `-p` 對應出去，主機防火牆也要開 |

訂閱與易主紀錄存在 redis，啟動容器時要多帶 `REDIS_AUTH`（`REDIS_HOST` 預設 `172.17.0.1`，即 EC2 宿主機）。
