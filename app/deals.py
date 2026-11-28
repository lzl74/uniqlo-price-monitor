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
from datetime import datetime, timedelta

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


# ============================================================
# 状态跟踪：判断「最近一天内降到 5 折以下」
# ============================================================

TRACK_KEEP_DAYS = 30       # 已涨回原价的记录保留多久（超过就删，控制表体积）
MAX_NEW_ROWS = 24          # 「最近新降」一栏最多显示多少条，多了往下翻看全量列表


def update_tracks(db, items: list) -> dict:
    """把本轮 5 折商品同步进 deal_track，返回本轮新进入 / 再降的数量。

    和上一轮的价格做对比，这是唯一能判断「新降」的可靠依据——搜索接口
    只给当前价和原价，没有历史，所以第一轮只能是基线。
    """
    from app.models import DealTrack, DealMeta
    from sqlalchemy import or_

    now = datetime.utcnow()
    tracked = {t.product_code: t for t in db.query(DealTrack).all()}
    baseline = not tracked          # 空表 → 这一轮只建基线
    entered = 0
    dropped = 0
    current = set()

    for d in items:
        code = d["product_code"]
        if not code:
            continue
        current.add(code)

        t = tracked.get(code)
        is_new_row = t is None
        if is_new_row:
            t = DealTrack(product_code=code)
            db.add(t)

        if is_new_row or t.left_at:
            # 新进入 5 折区（含涨回去之后又跌回来）
            if not baseline:
                t.first_deal_at = now
                t.last_drop_at = now
                entered += 1
            t.left_at = None
        elif t.price and d["price"] < float(t.price) - 1e-9:
            # 本来就在 5 折里，这轮又便宜了
            t.prev_price = float(t.price)
            t.last_drop_at = now
            dropped += 1

        t.name = d["name"]
        t.sex = d["sex"]
        t.category = d["category"]
        t.origin_price = d["origin_price"]
        t.discount = d["discount"]
        t.image_url = d["image_url"]
        t.url = d["url"]
        t.time_limited = bool(d["time_limited"])
        t.price = d["price"]
        t.last_seen_at = now

    # 本轮不在 5 折里的，标记离开（涨回原价了）
    for code, t in tracked.items():
        if code not in current and not t.left_at:
            t.left_at = now

    if baseline:
        if not db.query(DealMeta).filter(DealMeta.key == "track_since").first():
            db.add(DealMeta(key="track_since", value=now.isoformat()))

    # 清理很久以前就涨回去的记录
    db.query(DealTrack).filter(
        DealTrack.left_at.isnot(None),
        DealTrack.left_at < now - timedelta(days=TRACK_KEEP_DAYS),
    ).delete(synchronize_session=False)

    db.commit()
    logger.info("deal track: baseline=%s entered=%d dropped=%d tracked=%d",
                baseline, entered, dropped, len(current))
    return {"baseline": baseline, "entered": entered, "dropped": dropped}


def track_since(db):
    """返回基线建立时间（ISO 字符串），用于前端空态提示。"""
    from app.models import DealMeta

    m = db.query(DealMeta).filter(DealMeta.key == "track_since").first()
    return m.value if m else None


def load_new_deals(db, min_rows: int = 6, max_batches: int = 4) -> dict:
    """最近一批「降价」的商品，一直保留到下一批变化出现才替换。

    不做时间窗口过滤——一天的窗口会让栏目在没变化的几天里变空。
    这里按「批次」取：同一轮扫描检测到的变化时间戳相同，算一批；
    从那批最新的开始往回拿，拿够 min_rows 条（或 max_batches 批）就停，
    免得某轮只降了 1 件时栏目看着空。
    """
    from app.models import DealTrack

    rows = db.query(DealTrack).filter(DealTrack.left_at.is_(None)).all()

    # 按变化时间戳分组：ts -> {货号: (记录, 'new'|'lower')}
    # 先按 first_deal_at 归为 new，再用 setdefault 补 lower，
    # 这样「刚跌破 5 折」那批不会被同一条记录的 last_drop_at 覆盖成 lower
    batches = {}
    for t in rows:
        if t.first_deal_at:
            batches.setdefault(t.first_deal_at, {}).setdefault(t.product_code, (t, "new"))
        if t.last_drop_at:
            batches.setdefault(t.last_drop_at, {}).setdefault(t.product_code, (t, "lower"))

    if not batches:
        return {"items": [], "batch_at": None, "batches": 0}

    ordered = sorted(batches.keys(), reverse=True)
    picked = {}         # 货号 -> (记录, reason, 变化时间)
    used = 0
    for ts in ordered[:max_batches]:
        for code, (t, reason) in batches[ts].items():
            if code in picked:      # 同一商品以更新的那批为准，不重复
                continue
            picked[code] = (t, reason, ts)
        used += 1
        if len(picked) >= min_rows:
            break

    out = []
    for code, (t, reason, ts) in picked.items():
        prev = float(t.prev_price) if t.prev_price else None
        price = float(t.price or 0)
        out.append({
            "product_code": t.product_code,
            "name": t.name,
            "sex": t.sex,
            "category": t.category,
            "origin_price": float(t.origin_price or 0),
            "price": price,
            # 只有「再降」才有降价前的价格；「跌破 5 折」用原价划线
            "prev_price": prev if prev and prev > price and reason == "lower" else None,
            "discount": float(t.discount or 0),
            "image_url": t.image_url,
            "url": t.url,
            "time_limited": bool(t.time_limited),
            "first_deal_at": t.first_deal_at.isoformat() if t.first_deal_at else None,
            "last_drop_at": t.last_drop_at.isoformat() if t.last_drop_at else None,
            "changed_at": ts.isoformat(),
            "reason": reason,
        })

    # 同一批内：折扣最狠的在前
    out.sort(key=lambda x: (x["discount"], -x["price"]))
    total = len(out)
    return {
        "items": out[:MAX_NEW_ROWS],
        "total": total,
        "batch_at": ordered[0].isoformat(),
        "batches": used,
    }
