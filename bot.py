from setting import *
import discord
from discord import option
from discord.ext import tasks
import asyncio
import time
import traceback
from datetime import datetime
from utils import jenkinsContent
from utils import castleContent
from utils import castleWeb

intents = discord.Intents.default()
intents.members = True

bot = discord.Bot(intents=intents)
guild_id = 557482649279528990
channel_id = 643265881996132362


@bot.slash_command(name='game-server', guild_ids=[guild_id])
@option('switch', description="啟動(up) / 停止(down)", choices=['up', 'down'])
async def game_server_switch(ctx: discord.ApplicationContext, switch: str):
    """用於 啟動/停止 當前正在遊玩的伺服器"""
    if switch == 'up':
        await ctx.respond(f"啟動伺服器中，請稍後....\n{GAME_SERVER_LOGIN_HINT}".replace("\\n", "\n"))
        jenkinsContent.post_job_start()
    elif switch == 'down':
        await ctx.respond("即將停止伺服器....")
        jenkinsContent.post_job_stop()


@bot.slash_command(name='ping', guild_ids=[guild_id])
async def ping(ctx: discord.ApplicationContext):
    """test123の乒乒碰碰 e04"""
    await ctx.respond("pong !!")


#############################################################################
#
#    PoE2 城堡易主訂閱（/castle ...）
#    指令只能在 channel_id 這個頻道使用，易主通知也發在這裡
#
#############################################################################
castle_group = bot.create_group('castle', 'PoE2 城堡易主訂閱', guild_ids=[guild_id])


# 把 API 的時間字串(2026-12-27T10:32:11Z)轉成 discord 的時間標記，會依每個人的時區顯示
def castle_time(iso_text, style='R'):
    try:
        timestamp = int(datetime.fromisoformat(iso_text.replace('Z', '+00:00')).timestamp())
    except Exception:
        return str(iso_text)
    return f"<t:{timestamp}:{style}>"

def castle_owner(faction, account):
    if not account:
        return f"{faction or '?'}（無城主）"
    return f"{faction} `{account}`"

def castle_brief(castle):
    text = f"**#{castle['index']}** {castle_owner(castle['faction'], castle['account'])}"
    if castle['destroyed']:
        text += " 💥已摧毀"
    elif castle['under_attack']:
        text += " ⚔被攻擊中"
    text += f"，佔領於 {castle_time(castle['captured'])}"
    return text

# 相鄰城堡與它們的城主。遊戲內看不到城堡編號，但地圖上看得到相連的城堡是誰的，可以拿來對照
def castle_neighbours(castles, castle):
    names = []
    for index in castle['adjacent']:
        neighbour = castles.get(index)
        names.append(f"#{index} {castle_owner(neighbour['faction'], neighbour['account'])}" if neighbour else f"#{index}")
    return '、'.join(names) if names else '無'

# target 符合多座城堡時列給使用者挑的清單。同一個城主的城堡光看城主分不出來，
# 所以每座都帶出指揮官、座標、相鄰城堡的城主。一座城堡一個元素，castle_join 截斷時才不會切在中間
def castle_candidates(castles, matches):
    lines = []
    for index in matches:
        castle = castles[index]
        lines.append(f"{castle_brief(castle)}\n"
                     f"　指揮官 {castle['commanders']}｜座標 ({castle['block_x']}, {castle['block_y']})｜相鄰：{castle_neighbours(castles, castle)}")
    return lines

def castle_event_brief(event):
    old, new = event['from'], event['to']
    return (f"{castle_time(event['captured'])} **#{event['index']}** "
            f"{castle_owner(old['faction'], old['account'])} → {castle_owner(new['faction'], new['account'])}")

# 易主通知的內文
def castle_event_text(event):
    old, new = event['from'], event['to']
    faction_changed = old['faction'] != new['faction']
    if new.get('destroyed') or not new['account']:
        what = "被摧毀"
    elif old['account'] != new['account']:
        what = "易主（陣營變更）" if faction_changed else "易主（同陣營換人）"
    elif faction_changed:
        what = "城主叛變，陣營變更"
    else:
        what = "被同一位城主重新佔領（期間可能短暫易主）"
    return (f"🏰 **城堡 #{event['index']} {what}**\n"
            f"{castle_owner(old['faction'], old['account'])} → {castle_owner(new['faction'], new['account'])}\n"
            f"佔領時間：{castle_time(event['captured'], 'f')}（{castle_time(event['captured'])}）")

# 把多行文字接起來，超過 discord 單則訊息長度(2000)前就截斷
def castle_join(lines, limit=1900):
    output = []
    size = 0
    for count, line in enumerate(lines):
        if size + len(line) + 1 > limit:
            output.append(f"…還有 {len(lines) - count} 筆未顯示")
            break
        output.append(line)
        size += len(line) + 1
    return "\n".join(output)

# 把多行文字切成數則訊息，每則都在 discord 單則訊息長度內。用在「內容不能被截掉」的回覆
def castle_chunks(lines, limit=1900):
    chunks = []
    current = []
    size = 0
    for line in lines:
        if current and size + len(line) + 1 > limit:
            chunks.append("\n".join(current))
            current = []
            size = 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks

# 每個 /castle 指令開頭都先過這裡：檢查頻道，並先 defer（之後要打 API / redis，會超過 3 秒的回應期限）
# 指令的回覆都是公開的，頻道裡的人都看得到（只有「用錯頻道」的提示是私人的，免得吵到別的頻道）
async def castle_prepare(ctx: discord.ApplicationContext):
    if ctx.channel_id != channel_id:
        await ctx.respond(f"城堡指令只能在 <#{channel_id}> 使用", ephemeral=True)
        return False
    await ctx.defer()
    return True

# /castle 指令的回覆都走這裡。回覆裡會帶出使用者自己打的 target / 備註，
# 既然是公開訊息，就不允許 tag 任何人，避免有人在裡面放 @everyone
async def castle_reply(ctx: discord.ApplicationContext, text):
    await ctx.respond(text, allowed_mentions=discord.AllowedMentions.none())

async def castle_fetch(ctx: discord.ApplicationContext):
    try:
        fetched = await castleContent.fetch_castles()
    except Exception as error:
        print(f"城堡 API 抓取失敗: {error!r}")
        await castle_reply(ctx, "城堡 API 暫時抓不到資料，請稍後再試")
        return None
    return fetched['castles']


@castle_group.command(name='watch')
@option('target', description="城堡編號(0-99)，或目前城主的帳號(例: Name#1234，只打一部分也可以)")
@option('note', description="備註，例如旁邊藏身處的獎勵", required=False, default='', max_length=100)
async def castle_watch(ctx: discord.ApplicationContext, target: str, note: str):
    """訂閱一座城堡，易主時會在這個頻道通知你"""
    if not await castle_prepare(ctx):
        return
    castles = await castle_fetch(ctx)
    if castles is None:
        return

    matches = castleContent.resolve_target(castles, target)
    if len(matches) == 0:
        await castle_reply(ctx, f"找不到符合「{target}」的城堡，請輸入編號(0-99)或目前城主的帳號")
        return
    if len(matches) > 1:
        lines = [f"「{target}」符合 {len(matches)} 座城堡，請改用編號訂閱（遊戲內看不到編號，可以對照相鄰城堡的城主）："]
        lines += castle_candidates(castles, matches)
        await castle_reply(ctx, castle_join(lines))
        return

    index = matches[0]
    note = (note or '').strip()[:100]
    await castleContent.add_watch(ctx.author.id, index, note)
    await castle_reply(ctx, f"已訂閱 {castle_brief(castles[index])}" + (f"\n備註：{note}" if note else ""))


@castle_group.command(name='unwatch')
@option('index', description="城堡編號(0-99)，可用 /castle list 查看", min_value=0, max_value=99)
async def castle_unwatch(ctx: discord.ApplicationContext, index: int):
    """取消訂閱一座城堡"""
    if not await castle_prepare(ctx):
        return
    removed = await castleContent.remove_watch(ctx.author.id, index)
    if removed:
        await castle_reply(ctx, f"已取消訂閱城堡 #{index}")
    else:
        await castle_reply(ctx, f"你沒有訂閱城堡 #{index}")


@castle_group.command(name='list')
async def castle_list(ctx: discord.ApplicationContext):
    """列出你訂閱的城堡與目前的城主"""
    if not await castle_prepare(ctx):
        return
    watches = await castleContent.list_watches(ctx.author.id)
    if len(watches) == 0:
        await castle_reply(ctx, "你還沒有訂閱任何城堡，用 /castle watch 訂閱")
        return
    castles = await castle_fetch(ctx)
    if castles is None:
        return

    lines = [f"你訂閱了 {len(watches)} 座城堡："]
    for watch in watches:
        castle = castles.get(watch['index'])
        line = castle_brief(castle) if castle else f"**#{watch['index']}**（目前 API 沒有這座城堡的資料）"
        if watch['note']:
            line += f"｜{watch['note']}"
        lines.append(line)
    await castle_reply(ctx, castle_join(lines))


@castle_group.command(name='info')
@option('target', description="城堡編號(0-99)，或目前城主的帳號(例: Name#1234，只打一部分也可以)")
async def castle_info(ctx: discord.ApplicationContext, target: str):
    """查詢城堡目前的狀態"""
    if not await castle_prepare(ctx):
        return
    castles = await castle_fetch(ctx)
    if castles is None:
        return

    matches = castleContent.resolve_target(castles, target)
    if len(matches) == 0:
        await castle_reply(ctx, f"找不到符合「{target}」的城堡")
        return
    if len(matches) > 1:
        lines = [f"「{target}」符合 {len(matches)} 座城堡（遊戲內看不到編號，可以對照相鄰城堡的城主）："]
        lines += castle_candidates(castles, matches)
        await castle_reply(ctx, castle_join(lines))
        return

    castle = castles[matches[0]]
    lines = [
        castle_brief(castle),
        f"強度 {castle['relative_strength'] * 100:.0f}%｜指揮官 {castle['commanders']}｜輿圖座標 ({castle['block_x']}, {castle['block_y']})",
        f"相鄰城堡：{castle_neighbours(castles, castle)}",
    ]
    await castle_reply(ctx, castle_join(lines))


@castle_group.command(name='history')
@option('index', description="城堡編號(0-99)，不填就列出所有城堡最近的易主", required=False, default=None, min_value=0, max_value=99)
async def castle_history(ctx: discord.ApplicationContext, index: int = None):
    """最近的易主紀錄（從 bot 開始輪巡之後才有）"""
    if not await castle_prepare(ctx):
        return
    events = await castleContent.get_events(index=index, limit=15)
    if len(events) == 0:
        await castle_reply(ctx, "還沒有紀錄到易主" if index is None else f"還沒有紀錄到城堡 #{index} 的易主")
        return
    lines = ["最近的易主紀錄：" if index is None else f"城堡 #{index} 最近的易主紀錄："]
    lines += [castle_event_brief(event) for event in events]
    await castle_reply(ctx, castle_join(lines))


# 替 /castle changed 產生地圖頁面，回傳網址。做不出來（官方 API 抓不到、redis 寫不進去）就回傳 None，
# 讓呼叫端退回純文字清單，不要因為地圖出問題就讓使用者這次什麼都看不到
async def castle_changed_map(ctx: discord.ApplicationContext, changed, since, first_time, now):
    try:
        castles = (await castleContent.fetch_castles())['castles']
        payload = castleWeb.build_payload(castles, changed, since, first_time, ctx.author.display_name, now)
        return await castleWeb.create_page(payload)
    except Exception:
        print("城堡地圖頁面產生失敗，改回純文字清單")
        traceback.print_exc()
        return None


@castle_group.command(name='changed')
async def castle_changed(ctx: discord.ApplicationContext):
    """列出你上次查看之後易主過的城堡，每座只列一次（第一次使用會列出近 24 小時）"""
    if not await castle_prepare(ctx):
        return
    # 「這次查看的時間」在讀紀錄之前就先定下來，讀取期間才寫進來的易主，下次查看還看得到
    now = int(time.time())
    last_checked = await castleContent.get_last_checked(ctx.author.id)
    since = last_checked if last_checked is not None else now - 24 * 60 * 60
    changed = await castleContent.get_changed_since(since)

    head = f"你上次查看是 <t:{last_checked}:R>" if last_checked is not None else "這是你第一次查看，列出近 24 小時"
    total = sum(item['count'] for item in changed)
    map_url = None
    if len(changed) > 0 and castleWeb.enabled():
        map_url = await castle_changed_map(ctx, changed, since, last_checked is None, now)

    if len(changed) == 0:
        await castle_reply(ctx, f"{head}，沒有城堡易主")
    elif map_url:
        # 網址用 <> 包起來，discord 就不會另外去抓預覽
        await castle_reply(ctx, f"{head}，有 {len(changed)} 座城堡易主（共 {total} 次）\n"
                                f"地圖：<{map_url}>\n（連結 24 小時內有效）")
    else:
        lines = [f"{head}，有 {len(changed)} 座城堡易主（共 {total} 次）："]
        for item in changed:
            event = item['event']
            line = (f"**#{event['index']}** {castle_owner(event['to']['faction'], event['to']['account'])}"
                    f"，最後易主 {castle_time(event['captured'])}")
            if item['count'] > 1:
                line += f"（期間 {item['count']} 次）"
            lines.append(line)
        # 這份清單看完就會被記成「已查看」，所以不能截斷，太長就分成多則送
        for text in castle_chunks(lines):
            await castle_reply(ctx, text)

    await castleContent.set_last_checked(ctx.author.id, now)


# 把 redis 裡還沒送出的易主通知發到頻道，送出一則才移除一則，中途失敗的下次輪巡會再送
async def send_castle_notifications():
    channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
    while True:
        item = await castleContent.peek_pending()
        if item is None:
            break
        lines = [castle_event_text(item['event'])]
        for watcher in item['watchers']:
            lines.append(f"<@{watcher['user_id']}>" + (f"：{watcher['note']}" if watcher['note'] else ""))
        # 備註是使用者自己打的，只允許 tag 到人，避免有人在備註裡放 @everyone
        await channel.send(castle_join(lines), allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True))
        await castleContent.pop_pending()

# 背景任務，每 10 分鐘輪巡一次城堡狀態
# tasks.loop 裡只要噴出例外，整個 loop 就會永久停止，所以兩段都各自接住
@tasks.loop(seconds= 10 * 60)
async def watch_castle_owner_change():
    try:
        events = await castleContent.poll_once()
        if events:
            print(f"城堡輪巡: 偵測到 {len(events)} 筆易主 {[event['index'] for event in events]}")
    except Exception:
        print("城堡輪巡失敗")
        traceback.print_exc()
    try:
        await send_castle_notifications()
    except Exception:
        print("城堡通知發送失敗")
        traceback.print_exc()


# 存儲正在運行的背景任務
task_mapping = {}
# 背景任務，預設每 10 分鐘執行一次
@tasks.loop(seconds= 10 * 60)
async def stop_server_when_player_inactive():
    # check_player_inactive 是同步函式，裡面會 time.sleep 等 jenkins job（最久約 50 秒）
    # 直接呼叫會卡住整個 bot，這段時間 slash command 都無法回應，所以丟到執行緒去跑
    is_inactive = await bot.loop.run_in_executor(None, jenkinsContent.check_player_inactive)
    if is_inactive == True:
        jenkinsContent.post_job_stop()
        channel = bot.get_channel(channel_id)
        await channel.send("長時間無人在線，將自動暫停伺服器....")


@bot.event
async def on_ready():
    print('Ready!')

    # 設定遊玩中的狀態
    await bot.change_presence(activity=discord.Game(name=GAME_SERVER_CODE))

    # /castle changed 的地圖頁面要靠 bot 自己開的 http 服務送出去。開不起來不影響其他功能
    if castleWeb.enabled():
        try:
            if await castleWeb.start():
                print(f"Start castle map web server on port {CASTLE_WEB_PORT}")
        except Exception:
            print("城堡地圖網頁服務啟動失敗")
            traceback.print_exc()

    # on_ready 在斷線重連後會再觸發一次，已經在跑就不要重複啟動
    if not watch_castle_owner_change.is_running():
        task_mapping['watch_castle_owner_change'] = watch_castle_owner_change.start()
        print("Start background task: watch_castle_owner_change")

    await asyncio.sleep(10)
    task = stop_server_when_player_inactive.start()
    task_mapping['stop_server_when_player_inactive'] = task
    print("Start background task: stop_server_when_player_inactive")


if __name__ == '__main__':
    bot.run(DISCORD_BOT_TOKEN)
