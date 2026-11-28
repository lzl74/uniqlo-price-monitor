"""
微信推送模块
通过 WxPusher (wxpusher.zjiecode.com) 的极简 GET 接口发送通知

接口形式：GET https://wxpusher.zjiecode.com/api/send/message/{SPT}/{内容}
内容需 URL 编码，返回 JSON 中 code=1000 表示创建发送任务成功。
"""

import logging
import urllib.parse

import requests

logger = logging.getLogger(__name__)

# WxPusher 的 SPT（从环境变量或配置读取）
WXPUSHER_SPT = ""

API_BASE = "https://wxpusher.zjiecode.com/api/send/message"
# 极简接口把内容放在 URL 路径里，过长可能被服务端或代理截断，这里留足余量
MAX_CONTENT_LEN = 1200


def set_key(key: str):
    global WXPUSHER_SPT
    WXPUSHER_SPT = (key or "").strip()


def send_notification(title: str, content: str = "") -> bool:
    """发送通知到微信。极简接口没有独立标题字段，标题拼在正文首行。"""
    if not WXPUSHER_SPT:
        logger.warning("WxPusher SPT 未配置，跳过通知")
        return False

    text = f"{title}\n{content}".strip() if content else title
    if len(text) > MAX_CONTENT_LEN:
        text = text[:MAX_CONTENT_LEN] + "…"

    url = f"{API_BASE}/{WXPUSHER_SPT}/{urllib.parse.quote(text, safe='')}"

    try:
        resp = requests.get(url, timeout=10)
        result = resp.json()
        if result.get("code") == 1000:
            logger.info("通知发送成功: %s", title)
            return True
        logger.warning("通知发送失败: %s", result)
        return False
    except Exception as e:
        logger.error("通知发送异常: %s", e)
        return False


def send_price_drop(product_name: str, product_code: str,
                     old_price: float, new_price: float) -> bool:
    """发送降价通知（纯文本，适配微信消息展示）"""
    discount = old_price - new_price
    discount_pct = round(discount / old_price * 100) if old_price else 0

    title = f"降价提醒：{product_name}"
    content = (
        f"原价 ¥{old_price} → 现价 ¥{new_price}\n"
        f"降幅 ¥{discount}（{discount_pct}%）\n"
        f"货号：{product_code}"
    )
    return send_notification(title, content)
