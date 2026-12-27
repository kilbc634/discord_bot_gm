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
