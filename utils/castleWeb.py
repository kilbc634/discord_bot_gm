from setting import *
from aiohttp import web
import json
import os
import secrets
import time
from utils import castleContent

# /castle changed 的地圖頁面
# - 每次查詢產生一頁，內容(當下的城堡狀態 + 易主清單)存在 redis，過期就自動消失
# - bot 自己在 CASTLE_WEB_PORT 開一個小小的 http 服務把頁面送出去
# - CASTLE_WEB_BASE_URL 是使用者從外面連進來的網址(例: http://1.2.3.4:21290)，沒設定就不啟用，
#   /castle changed 會退回純文字清單
PAGE_TTL = 24 * 60 * 60
TEMPLATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'castle_map.html')
PLACEHOLDER = '__CASTLE_DATA__'

SECURITY_HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    # 頁面完全自給自足（沒有外部資源），所以除了頁面內的 style / script 之外全部擋掉
    'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'",
}

EXPIRED_HTML = """<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>連結已失效</title>
<style>body{background:#191919;color:#efefef;font:15px/1.6 system-ui,sans-serif;padding:40px 20px;text-align:center}
p{color:#9c9c9c}</style></head><body><h1>這個地圖連結已經失效</h1>
<p>地圖頁面只保留 24 小時。請回到 Discord 重新執行 <b>/castle changed</b>。</p></body></html>"""

Web_runner = None


def enabled():
    return bool(CASTLE_WEB_BASE_URL)


# 把一次查詢的結果整理成頁面要用的資料
# castles: fetch_castles() 的 castles；changed: get_changed_since() 的結果
def build_payload(castles, changed, since_ts, first_time, user_name, now_ts):
    return {
        'created': now_ts,
        'since': since_ts,
        'first_time': first_time,
        'user': user_name,
        'castles': [{
            'i': castle['index'],
            'x': castle['block_x'],
            'y': castle['block_y'],
            'f': castle['faction'],
            'a': castle['account'],
            'cap': castle['captured'],
            'adj': castle['adjacent'],
            'd': castle['destroyed'],
            'ua': castle['under_attack'],
            'c': castle['commanders'],
            's': castle['relative_strength'],
        } for castle in castles.values()],
        'changed': [{
            'i': item['event']['index'],
            'count': item['count'],
            'captured': item['event']['captured'],
            'from': {'a': item['event']['from']['account'], 'f': item['event']['from']['faction']},
            'to': {
                'a': item['event']['to']['account'],
                'f': item['event']['to']['faction'],
                'destroyed': bool(item['event']['to'].get('destroyed')),
            },
        } for item in changed],
    }


# 把資料塞進 html 樣板。城主名稱、使用者名稱都是外部來的文字，
# 所以 < > & 一律轉成 \uXXXX，確保它們不可能把 <script> 區塊提早結束掉
def render_page(payload):
    with open(TEMPLATE_PATH, encoding='utf-8') as file:
        template = file.read()
    data = json.dumps(payload, ensure_ascii=False)
    data = data.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    return template.replace(PLACEHOLDER, data)


# 存一頁，回傳給使用者的網址
async def create_page(payload):
    token = secrets.token_urlsafe(9)
    payload = dict(payload, token=token)
    await castleContent.save_page(token, payload, PAGE_TTL)
    return f"{CASTLE_WEB_BASE_URL.rstrip('/')}/castle/changed/{token}"


async def handle_page(request):
    token = request.match_info['token']
    payload = await castleContent.load_page(token)
    if payload is None:
        return web.Response(text=EXPIRED_HTML, status=404, content_type='text/html', charset='utf-8', headers=SECURITY_HEADERS)
    return web.Response(text=render_page(payload), content_type='text/html', charset='utf-8', headers=SECURITY_HEADERS)


# 啟動 http 服務，回傳這次是否真的有啟動。重複呼叫不會重複啟動（on_ready 在斷線重連後會再觸發）
async def start():
    global Web_runner
    if Web_runner is not None:
        return False
    app = web.Application()
    app.router.add_get('/castle/changed/{token:[A-Za-z0-9_-]{6,40}}', handle_page)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, '0.0.0.0', CASTLE_WEB_PORT).start()
    Web_runner = runner
    return True
