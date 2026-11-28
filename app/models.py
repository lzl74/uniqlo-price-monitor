from datetime import datetime

from sqlalchemy import (
    Column, Integer, String, Float, Boolean, DateTime, Text,
    ForeignKey, UniqueConstraint, Index,
)
from sqlalchemy.orm import relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    open_id = Column(String(64), unique=True, nullable=False, index=True)
    nickname = Column(String(64), default="")
    notify_enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    watch_items = relationship("WatchList", back_populates="user")


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, autoincrement=True)
    internal_code = Column(String(32), unique=True, nullable=False, index=True)
    product_code = Column(String(16), nullable=False, index=True)
    name = Column(String(128), default="")
    original_price = Column(Float, default=0)
    current_price = Column(Float, default=0)
    min_size = Column(String(8), default="")
    max_size = Column(String(8), default="")
    sku_count = Column(Integer, default=0)
    evaluation_count = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    image_url = Column(String(512), default="")
    url = Column(String(512), default="")
    last_checked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    price_records = relationship("PriceHistory", back_populates="product")
    watch_items = relationship("WatchList", back_populates="product")


class PriceHistory(Base):
    __tablename__ = "price_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    price = Column(Float, nullable=False)
    price_type = Column(String(16), default="normal")  # normal / limited / selected
    recorded_at = Column(DateTime, default=datetime.utcnow)

    product = relationship("Product", back_populates="price_records")

    __table_args__ = (
        Index("ix_price_history_product_time", "product_id", "recorded_at"),
    )


class WatchList(Base):
    __tablename__ = "watch_list"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    target_price = Column(Float, nullable=True)
    notify_on_drop = Column(Boolean, default=True)
    notify_on_restock = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="watch_items")
    product = relationship("Product", back_populates="watch_items")

    __table_args__ = (
        UniqueConstraint("user_id", "product_id", name="uq_user_product"),
    )


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    type = Column(String(16), nullable=False)  # price_drop / back_in_stock / target_reached
    old_price = Column(Float, nullable=True)
    new_price = Column(Float, nullable=True)
    sent_at = Column(DateTime, nullable=True)
    is_sent = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        Index("ix_notification_user_time", "user_id", "created_at"),
    )


class Log(Base):
    __tablename__ = "logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    action = Column(String(32), nullable=False)  # add_product / add_watch / remove_watch / refresh_price / price_drop / delete
    detail = Column(String(256), default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class DealSnapshot(Base):
    """全站 5 折商品的扫描结果缓存（单行，id 固定 1）。"""

    __tablename__ = "deal_snapshot"

    id = Column(Integer, primary_key=True)
    updated_at = Column(DateTime, nullable=True)
    total_scanned = Column(Integer, default=0)
    count = Column(Integer, default=0)
    payload = Column(Text, default="")  # 整个扫描结果（JSON）


class DealTrack(Base):
    """逐个商品跟踪 5 折状态，用来算「最近一天内降到 5 折以下」。

    每轮全站扫描后更新一次：
    - 第一次看到它处于 5 折以下（或离开后又回来）→ 记 first_deal_at
    - 仍在 5 折以下但价格更低 → 记 last_drop_at，prev_price 存降价前的价格
    - 本轮不在 5 折以下但之前记过 → 记 left_at

    表为空时的第一次扫描只建立基线（first_deal_at 留空），否则满屏商品
    都会被算成「刚刚降价」，一上来就是 240 条假数据。
    """

    __tablename__ = "deal_track"

    product_code = Column(String(16), primary_key=True)
    name = Column(String(128), default="")
    sex = Column(String(32), default="")
    category = Column(String(8), default="")
    origin_price = Column(Float, default=0)
    price = Column(Float, default=0)
    prev_price = Column(Float, nullable=True)      # 上一轮的价格（降价前的价格）
    discount = Column(Float, default=0)
    image_url = Column(String(512), default="")
    url = Column(String(512), default="")
    time_limited = Column(Boolean, default=False)
    first_deal_at = Column(DateTime, nullable=True)  # 首次跌破 5 折的时间
    last_drop_at = Column(DateTime, nullable=True)   # 最近一次在 5 折内继续降价的时间
    last_seen_at = Column(DateTime, nullable=True)
    left_at = Column(DateTime, nullable=True)        # 涨回 5 折以上的时间

    __table_args__ = (
        Index("ix_deal_track_first", "first_deal_at"),
        Index("ix_deal_track_left", "left_at"),
    )


class DealMeta(Base):
    """键值小表：存折扣跟踪的基线时间等零碎状态。"""

    __tablename__ = "deal_meta"

    key = Column(String(32), primary_key=True)
    value = Column(String(128), default="")
