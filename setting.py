import os

DISCORD_BOT_TOKEN = os.getenv('DISCORD_BOT_TOKEN', '')
JENKINS_HOST = os.getenv('JENKINS_HOST', '')
JENKINS_USER = os.getenv('JENKINS_USER', '')
JENKINS_TOKEN = os.getenv('JENKINS_TOKEN', '')
GAME_SERVER_CODE = os.getenv('GAME_SERVER_CODE', '')
GAME_SERVER_LOGIN_HINT = os.getenv('GAME_SERVER_LOGIN_HINT', '')
# 城堡訂閱用的 redis（EC2 宿主機上的，容器內經 docker0 連過去）
REDIS_HOST = os.getenv('REDIS_HOST', '172.17.0.1')
REDIS_AUTH = os.getenv('REDIS_AUTH', '')
# /castle changed 的地圖頁面。CASTLE_WEB_BASE_URL 是從外面連進來的網址(例: http://1.2.3.4:21290)，
# 沒設定就不開網頁服務，/castle changed 會回純文字清單
CASTLE_WEB_BASE_URL = os.getenv('CASTLE_WEB_BASE_URL', '')
CASTLE_WEB_PORT = int(os.getenv('CASTLE_WEB_PORT', '21290'))
