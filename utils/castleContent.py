from setting import *
import aiohttp
import redis.asyncio as aioredis
import json
import time

# PoE2 官方城堡 API（只盯交易聯盟）
# - 不用登入，約每 5 分鐘更新一版（meta.last_update）
# - 只給「目前狀態」，沒有歷史；易主要靠自己存快照比對
CASTLE_API_URL = 'https://web.poecdn.com/api/endgame-castles/Conquerors%20of%20Wraeclast'

# Redis key，這台 redis 還有別的服務在用，所以都帶專案前綴
KEY_SNAPSHOT = 'discord_bot_gm:castle:snapshot'  # string: 上一次輪巡看到的城主狀態
KEY_WATCHES = 'discord_bot_gm:castle:watches'    # hash: "{user_id}:{index}" -> {"note", "created"}
KEY_EVENTS = 'discord_bot_gm:castle:events'      # list: 所有城堡的易主紀錄，新的在前
KEY_PENDING = 'discord_bot_gm:castle:pending'    # list: 還沒送出的通知
KEY_LAST_CHECKED = 'discord_bot_gm:castle:last_checked'  # hash: user_id -> 上次用 /castle changed 的時間(unix 秒)
KEY_PAGE_PREFIX = 'discord_bot_gm:castle:page:'          # string(有過期時間): 一次 /castle changed 的地圖頁面資料
EVENTS_MAX = 5000

# 判斷「易主」只看這三個欄位。commanders / relative_strength 幾乎每一版都在變，不能拿來比
# captured 也要比：同一個帳號丟掉又搶回來時，account 不變但 captured 會更新
OWNER_FIELDS = ('account', 'faction', 'captured')

Redis_client = aioredis.Redis(
    host=REDIS_HOST,
    port=6379,
    password=REDIS_AUTH or None,
    decode_responses=True,
    socket_connect_timeout=5,
    socket_timeout=5,
)


#############################################################################
#
#    官方 API
#
#############################################################################
# 回傳 {'last_update': str, 'castles': {index(int): {...}}}，抓不到或內容不對就直接噴錯
async def fetch_castles():
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(CASTLE_API_URL) as response:
            if response.status != 200:
                raise RuntimeError(f"城堡 API 回應 status = {response.status}")
            payload = await response.json(content_type=None)

    rows = payload.get('data')
    if not isinstance(rows, list) or len(rows) == 0:
        # 空資料如果照常比對，會變成「全部城堡都消失」，所以在這裡擋掉
        raise RuntimeError("城堡 API 回傳內容沒有城堡資料")

    castles = {}
    for row in rows:
        flags = row.get('flags') or {}
        index = int(row['index'])
        castles[index] = {
            'index': index,
            'account': row.get('account'),  # 城堡被摧毀時是 None
            'faction': row.get('faction'),
            'captured': row.get('captured'),
            'destroyed': bool(flags.get('Destroyed')),
            'under_attack': bool(flags.get('UnderAttack')),
            'block_x': row.get('block_x'),
            'block_y': row.get('block_y'),
            'relative_strength': row.get('relative_strength') or 0,
            'commanders': row.get('commanders') or 0,
            'adjacent': row.get('adjacent_castle_indices') or [],
        }

    return {
        'last_update': (payload.get('meta') or {}).get('last_update'),
        'castles': castles,
    }


# 把使用者輸入的 target 對應到城堡編號，回傳符合的編號 list
# target 可以是：城堡編號(0-99)、完整帳號(Name#1234)、帳號名稱、或帳號的一部分(例如 #後面那四碼)
def resolve_target(castles, target):
    text = (target or '').strip()
    if text.startswith('#'):
        text = text[1:]
    if text == '':
        return []

    if text.isdigit() and int(text) in castles:
        return [int(text)]

    key = text.lower()
    accounts = {index: (castle['account'] or '').lower() for index, castle in castles.items()}

    exact = [index for index, account in accounts.items() if account == key]
    if exact:
        return sorted(exact)

    name_only = [index for index, account in accounts.items() if account.split('#')[0] == key]
    if name_only:
        return sorted(name_only)

    return sorted(index for index, account in accounts.items() if key in account)


#############################################################################
#
#    易主偵測
#
#############################################################################
# 比對「上次存的狀態」與「這次抓到的狀態」，回傳易主事件 list
# old_castles 的 key 是字串(從 redis 的 json 讀回來)，new_castles 的 key 是 int
def diff_owner_changes(old_castles, new_castles, detected_ts):
    events = []
    for index in sorted(new_castles):
        old = old_castles.get(str(index))
        new = new_castles[index]
        if old is None:
            # 以前沒看過的城堡，沒有「前任」可以比
            continue
        if all(old.get(field) == new.get(field) for field in OWNER_FIELDS):
            continue
        events.append({
            'index': index,
            'detected': detected_ts,
            'captured': new.get('captured'),
            'from': {'account': old.get('account'), 'faction': old.get('faction')},
            'to': {
                'account': new.get('account'),
                'faction': new.get('faction'),
                'destroyed': bool(new.get('destroyed')),
            },
        })
    # 依佔領時間由舊到新，之後 lpush 進 redis 時最新的才會排在最前面
    events.sort(key=lambda event: event['captured'] or '')
    return events


# 輪巡一次：抓最新狀態 -> 跟 redis 裡的快照比對 -> 寫回快照、易主紀錄、待送通知
# 回傳這次偵測到的易主事件 list（第一次執行只存快照，不會有事件）
async def poll_once():
    fetched = await fetch_castles()

    raw = await Redis_client.get(KEY_SNAPSHOT)
    old = json.loads(raw) if raw else None

    if old and old.get('last_update') and fetched['last_update']:
        # 官方資料沒有更新（或 CDN 給了比較舊的版本），這次就不比對
        if fetched['last_update'] <= old['last_update']:
            return []

    old_castles = old['castles'] if old else {}
    events = diff_owner_changes(old_castles, fetched['castles'], int(time.time())) if old else []

    # 這次沒出現在 API 裡的城堡，沿用舊狀態，等它回來時才比得出變化
    new_castles = dict(old_castles)
    for index, castle in fetched['castles'].items():
        new_castles[str(index)] = {
            'account': castle['account'],
            'faction': castle['faction'],
            'captured': castle['captured'],
            'destroyed': castle['destroyed'],
        }

    pending = []
    if events:
        watchers = await get_watchers()
        for event in events:
            if watchers.get(event['index']):
                pending.append({'event': event, 'watchers': watchers[event['index']]})

    # 快照、紀錄、待送通知要一起寫入，否則中途失敗會漏通知或重複通知
    pipe = Redis_client.pipeline(transaction=True)
    pipe.set(KEY_SNAPSHOT, json.dumps({
        'last_update': fetched['last_update'],
        'castles': new_castles,
    }, ensure_ascii=False))
    if events:
        pipe.lpush(KEY_EVENTS, *[json.dumps(event, ensure_ascii=False) for event in events])
        pipe.ltrim(KEY_EVENTS, 0, EVENTS_MAX - 1)
    if pending:
        pipe.rpush(KEY_PENDING, *[json.dumps(item, ensure_ascii=False) for item in pending])
    await pipe.execute()

    return events


# 待送通知：先看最前面那一筆，確定送出去之後才移除
async def peek_pending():
    raw = await Redis_client.lindex(KEY_PENDING, 0)
    return json.loads(raw) if raw else None

async def pop_pending():
    await Redis_client.lpop(KEY_PENDING)


# 易主紀錄，新的在前。有給 index 就只回那一座城堡的
async def get_events(index=None, limit=10):
    if index is None:
        rows = await Redis_client.lrange(KEY_EVENTS, 0, limit - 1)
        return [json.loads(row) for row in rows]

    rows = await Redis_client.lrange(KEY_EVENTS, 0, EVENTS_MAX - 1)
    events = []
    for row in rows:
        event = json.loads(row)
        if event['index'] == index:
            events.append(event)
            if len(events) >= limit:
                break
    return events


# since_ts 之後有易主過的城堡，每座只回一筆（最後一次易主），最近易主的排前面
# 回傳 [{'event': 最後一次易主的事件, 'count': 這段期間易主幾次}]
# 用 detected（bot 偵測到的時間）來篩，不用 captured：輪巡有延遲，
# 用 captured 的話「上次查看之前就發生、之後才偵測到」的易主會漏掉
async def get_changed_since(since_ts):
    rows = await Redis_client.lrange(KEY_EVENTS, 0, EVENTS_MAX - 1)
    changed = {}
    for row in rows:
        event = json.loads(row)
        if event['detected'] <= since_ts:
            # list 是新的在前，遇到第一筆太舊的，後面就都不用看了
            break
        if event['index'] in changed:
            changed[event['index']]['count'] += 1
        else:
            changed[event['index']] = {'event': event, 'count': 1}
    return sorted(changed.values(), key=lambda item: item['event']['captured'] or '', reverse=True)

# 每個使用者上次用 /castle changed 的時間，沒用過回傳 None
async def get_last_checked(user_id):
    raw = await Redis_client.hget(KEY_LAST_CHECKED, str(user_id))
    return int(raw) if raw else None

async def set_last_checked(user_id, timestamp):
    await Redis_client.hset(KEY_LAST_CHECKED, str(user_id), int(timestamp))

# 地圖頁面的資料，存 ttl_sec 秒後由 redis 自動刪掉
async def save_page(token, payload, ttl_sec):
    await Redis_client.set(KEY_PAGE_PREFIX + token, json.dumps(payload, ensure_ascii=False), ex=ttl_sec)

# 不存在或已過期回傳 None
async def load_page(token):
    raw = await Redis_client.get(KEY_PAGE_PREFIX + token)
    return json.loads(raw) if raw else None


#############################################################################
#
#    訂閱
#
#############################################################################
async def add_watch(user_id, index, note=''):
    await Redis_client.hset(KEY_WATCHES, f"{user_id}:{index}", json.dumps({
        'note': note or '',
        'created': int(time.time()),
    }, ensure_ascii=False))

# 回傳是否真的有刪到
async def remove_watch(user_id, index):
    removed = await Redis_client.hdel(KEY_WATCHES, f"{user_id}:{index}")
    return removed > 0

# 某個使用者訂閱的城堡，依編號排序：[{'index', 'note', 'created'}]
async def list_watches(user_id):
    rows = await Redis_client.hgetall(KEY_WATCHES)
    watches = []
    for field, value in rows.items():
        owner_id, index = field.split(':')
        if owner_id != str(user_id):
            continue
        data = json.loads(value)
        watches.append({'index': int(index), 'note': data.get('note', ''), 'created': data.get('created')})
    watches.sort(key=lambda watch: watch['index'])
    return watches

# 所有訂閱，依城堡分組：{index(int): [{'user_id', 'note'}]}
async def get_watchers():
    rows = await Redis_client.hgetall(KEY_WATCHES)
    watchers = {}
    for field, value in rows.items():
        user_id, index = field.split(':')
        data = json.loads(value)
        watchers.setdefault(int(index), []).append({'user_id': user_id, 'note': data.get('note', '')})
    return watchers
