import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{os.path.join(BASE_DIR, 'data.db')}")

# 爬取间隔（小时）
CRAWL_INTERVAL_HOURS = 3

# 批量爬取时每个商品之间的间隔（秒）
# 直连 API 后又快又轻，不需要像浏览器版本那样等 30 秒
CRAWL_SLEEP_SECONDS = int(os.getenv("CRAWL_SLEEP_SECONDS", "3"))

# WxPusher 推送 SPT（从环境变量读取，形如 SPT_xxxxxxxx）
WXPUSHER_SPT = os.getenv("WXPUSHER_SPT", "")
