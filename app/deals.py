"""全站折扣扫描：把优衣库在售商品翻一遍，挑出 5 折以下的商品，并按男装/女装/童装分类。

数据来源是站内搜索接口（`_search`）——它一次能返回 100 个商品，且自带
`originPrice`（原价）和 `minPrice`（当前实际最低售价），两者相除就是折扣，
不需要逐个商品请求详情。全站约 2200 个商品 / 22 页，跑完约 30-40 秒。

结果按 6 位货号去重（同一货号的多个配色只留最便宜的那条），落库缓存，
接口直接读缓存，前端按分类筛选，不用等扫描。
"""

import json
import logging
import time
from datetime import datetime

from app.crawler import _search, IMAGE_BASE

logger = logging.getLogger(__name__)

# 折扣阈值：现价 / 原价 <= 0.5 即 5 折以下
DISCOUNT_THRESHOLD = 0.5

# 童装判定：搜索结果的 sex4zhCN / sex 字段值形如
# 「女装」「男装/男女同款」「童装男童女童」「婴幼儿宝宝」「男装/男女同款亲子」…
KID_WORDS = ("童装", "婴幼儿", "宝宝", "婴儿", "幼儿", "儿童", "KIDS", "BABY", "KID")

PAGE_SIZE = 100
PAGE_SLEEP = 0.8      # 翻页间隔，避免连续请求被限流
MAX_PAGES = 60        # 兜底：正常 22 页就到底了


def _category(item: dict) -> str:
    """把商品归到 men / women / kids / other。

    注意「女装/男女同款」里也有个"男"字，不能简单地按包含关系判断，
    先看字段开头的主词，再退化成包含判断。
    """
    s = f"{item.get('sex4zhCN') or ''}{item.get('sex') or ''}"
    if any(w in s for w in KID_WORDS):
        return "kids"
    if s.startswith("女装") or s.startswith("女款"):
        return "women"
    if s.startswith("男装") or s.startswith("男款"):
        return "men"
    if "女" in s and "男" not in s:
        return "women"
    if "男" in s:
        return "men"
    return "other"


def _image_url(item: dict) -> str:
    pic = (item.get("mainPic") or "").strip()
    if not pic:
        return ""
    return IMAGE_BASE + pic if pic.startswith("/") else pic


def _to_deal(item: dict) -> dict:
    code = str(item.get("code") or "").strip()
    pc = str(item.get("productCode") or "").strip()
    origin = float(item.get("originPrice") or 0)
    price = float(item.get("minPrice") or 0)
    return {
        "product_code": code,
        "internal_code": pc,
        "name": item.get("name") or item.get("name4zhCN") or "",
        "sex": item.get("sex4zhCN") or "",
        "category": _category(item),
        "origin_price": origin,
        "price": price,
        "discount": round(price / origin, 3) if origin else 0,
        "image_url": _image_url(item),
        "url": f"https://www.uniqlo.cn/product-detail.html?productCode={pc}",
        "time_limited": "time_doptimal" in (item.get("identity") or []),
        "evaluation_count": int(item.get("evaluationCount") or 0),
    }


def scan_deals() -> dict:
    """翻全站商品目录，返回 5 折以下的商品（含童装，按折扣从低到高）。"""
    best = {}       # 6 位货号 -> 折扣最低的那条
    scanned = 0
    pages = 0

    for page in range(1, MAX_PAGES + 1):
        products = _search("", page=page, page_size=PAGE_SIZE)
        if not products:
            break
        pages = page
        scanned += len(products)

        for item in products:
            try:
                origin = float(item.get("originPrice") or 0)
                price = float(item.get("minPrice") or 0)
                if origin <= 0 or price <= 0 or price / origin > DISCOUNT_THRESHOLD:
                    continue
                deal = _to_deal(item)
                if not deal["product_code"]:
                    continue
                # 同一货号多配色：留最便宜的一条
                old = best.get(deal["product_code"])
                if old is None or deal["price"] < old["price"]:
                    best[deal["product_code"]] = deal
            except Exception as e:      # 单条数据异常不影响整体
                logger.warning("skip deal item: %s", e)

        logger.info("deals scan page %d/%s (累计 %d 条商品)", page, "?", scanned)

        if len(products) < PAGE_SIZE:
            break
        time.sleep(PAGE_SLEEP)

    items = sorted(best.values(), key=lambda d: (d["discount"], d["price"]))
    logger.info("deals scan done: %d pages, %d products, %d deals", pages, scanned, len(items))
    return {
        "updated_at": datetime.utcnow().isoformat(),
        "total_scanned": scanned,
        "pages": pages,
        "count": len(items),
        "items": items,
    }


def save_snapshot(db, data: dict) -> None:
    """把扫描结果写进单行缓存表（id=1）。"""
    from app.models import DealSnapshot

    snap = db.query(DealSnapshot).filter(DealSnapshot.id == 1).first()
    if not snap:
        snap = DealSnapshot(id=1)
        db.add(snap)
    snap.updated_at = datetime.utcnow()
    snap.total_scanned = int(data.get("total_scanned") or 0)
    snap.count = int(data.get("count") or 0)
    snap.payload = json.dumps(data, ensure_ascii=False)
    db.commit()


def load_snapshot(db) -> dict:
    """读缓存；没有就返回空结构。"""
    from app.models import DealSnapshot

    snap = db.query(DealSnapshot).filter(DealSnapshot.id == 1).first()
    if not snap or not snap.payload:
        return {"updated_at": None, "total_scanned": 0, "pages": 0, "count": 0, "items": []}
    try:
        data = json.loads(snap.payload)
    except Exception:
        data = {"updated_at": None, "total_scanned": 0, "pages": 0, "count": 0, "items": []}
    return data
