"""优衣库商品爬取模块 — 直连官方 JSON API（无需 Chromium）

接口来源：2026-11-28 通过 Playwright 抓包 www.uniqlo.cn 实际页面得到。
所有接口均在 d.uniqlo.cn 域名下，只需 User-Agent / Referer / Accept 三个请求头，
不需要 cookie、不需要签名、不需要浏览器。

资源对比（1 核 1.9G 的小机器上尤为关键）：
- 老版本：每商品启动一个 Chromium，峰值内存 200-400MB，单商品 10-20 秒
- 本版本：纯 HTTP 请求，常驻内存 < 50MB，单商品 0.3-1 秒

对外接口与老版本保持一致（fetch_product / extract_product_code /
is_taobao_or_jd / fetch_code_from_mall / close_browser），main.py 无需改动。
"""

import logging
import re
from typing import Optional
from urllib.parse import unquote

import requests
from requests.adapters import HTTPAdapter

logger = logging.getLogger(__name__)

BASE = "https://d.uniqlo.cn"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Referer": "https://www.uniqlo.cn/",
    "Accept": "application/json",
}
HTML_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
TIMEOUT = 15

# 复用连接池，避免每次请求重新握手
_session = requests.Session()
_adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8, max_retries=2)
_session.mount("https://", _adapter)
_session.headers.update(HEADERS)


def close_browser():
    """兼容老接口：直连版无需关闭浏览器，保留空函数避免改动调用方。"""
    pass


def _candidates(product_code: str):
    """生成候选货号。

    优衣库内部货号形如 u0000000075241（u + 13 位，尾部 6 位即商品货号）。
    用户可能输入 75241 / 075241 / u0000000075241 等，逐个试。
    """
    code = (product_code or "").strip()
    if not code:
        return
    seen = []
    if code.startswith("u"):
        seen.append(code)
    elif re.fullmatch(r"\d+", code):
        if len(code) <= 8:
            seen.append("u" + code.zfill(13))
        seen.append(code)
    else:
        seen.append(code)
    for c in seen:
        yield c


def _get_detail(code: str) -> Optional[dict]:
    """请求商品详情接口，返回成功且有 summary 的响应，否则 None。"""
    url = f"{BASE}/p/product/i/product/spu/pc/query/{code}/zh_CN"
    try:
        data = _session.get(url, timeout=TIMEOUT).json()
    except Exception as e:
        logger.warning("detail request failed (%s): %s", code, e)
        return None
    resp = data.get("resp") or []
    if isinstance(resp, list) and resp and (resp[0] or {}).get("summary"):
        return data
    return None


def _search_full_code(keyword: str) -> Optional[str]:
    """用关键词（或模糊货号）搜索，返回匹配商品的完整 productCode。"""
    url = f"{BASE}/p/hmall-sc-service/search/searchWithDescriptionAndConditions/zh_CN"
    payload = {
        "url": f"/search.html?description={keyword}&searchType=1",
        "pageInfo": {"page": 1, "pageSize": 20, "withSideBar": "Y"},
        "belongTo": "pc",
        "rank": "overall",
        "priceRange": {"low": 0, "high": 0},
        "color": [],
        "size": [],
        "season": [],
        "material": [],
        "sex": [],
        "categoryFilter": {},
        "identity": [],
        "insiteDescription": "",
        "exist": [],
        "searchFlag": True,
        "description": keyword,
    }
    try:
        resp = _session.post(
            url,
            json=payload,
            headers={**HEADERS, "Content-Type": "application/json"},
            timeout=TIMEOUT,
        ).json()
        # 商品列表在 resp[1]，resp[0] 是筛选项、resp[2] 是分页信息、resp[3] 可能为空
        resp_list = resp.get("resp") or []
        products = resp_list[1] if len(resp_list) > 1 and isinstance(resp_list[1], list) else []
        if not products:
            return None
        # 优先选货号尾部能对上的那条，避免搜到不相关商品
        digits = re.sub(r"\D", "", str(keyword))
        for item in products:
            full = str(item.get("productCode", ""))
            if digits and full.endswith(digits[-6:]):
                return full
        return products[0].get("productCode")
    except Exception as e:
        logger.error("search code error: %s", e)
    return None


def fetch_product(product_code: str) -> Optional[dict]:
    """查询单个商品信息（直连 API，无浏览器）。"""
    raw = (product_code or "").strip()
    if not raw:
        return None

    detail = None
    resolved = None
    for cand in _candidates(raw):
        detail = _get_detail(cand)
        if detail:
            resolved = cand
            break

    # 数字货号直接拼全失败、或用户输入的是关键词 → 退回搜索接口
    if not detail:
        full = _search_full_code(raw)
        if full:
            digits = re.sub(r"\D", "", raw)
            if not digits:
                # 关键词搜索：接受搜索接口给的第一条
                matched = True
            else:
                # 数字货号：要求尾部 6 位对得上，避免模糊搜索返回不相关商品
                matched = full.endswith(digits[-6:].zfill(6))
            if matched:
                detail = _get_detail(full)
                resolved = full if detail else None

    if not detail or not resolved:
        logger.warning("Cannot resolve product code: %s", raw)
        return None

    code = resolved
    promo_url = f"{BASE}/p/hmall-promotion-service/h/sale/calculation/optionByProductCode/zh_CN"
    api_data = {"detail": detail}
    try:
        api_data["promotion"] = _session.get(
            promo_url,
            params={"productCode": code, "saleChannel": "PC"},
            timeout=TIMEOUT,
        ).json()
    except Exception as e:
        # 促销接口失败不影响价格更新
        logger.warning("fetch promotion error (%s): %s", code, e)

    link_info = {
        "productCode": code,
        "href": f"https://www.uniqlo.cn/product-detail.html?productCode={code}",
    }
    return _parse(api_data, link_info)


def _parse(api_data: dict, link_info: dict) -> Optional[dict]:
    """解析逻辑与老版本完全一致，保证上层数据结构不变。"""
    detail = api_data.get("detail", {})
    if not detail:
        return None

    resp = detail.get("resp", [])
    if not resp or not isinstance(resp, list):
        return None

    first = resp[0]
    summary = first.get("summary", {})
    if not summary:
        return None

    time_limited = None
    if summary.get("timeLimitedBegin"):
        time_limited = {
            "begin": summary["timeLimitedBegin"],
            "end": summary.get("timeLimitedEnd"),
        }

    promotions = []
    promo = api_data.get("promotion", {})
    if promo:
        for item in promo.get("resp", []):
            if isinstance(item, str):
                promotions.append(item)
            elif isinstance(item, dict):
                for act in item.get("activitys", []):
                    if isinstance(act, dict) and act.get("pageShow"):
                        promotions.append(act["pageShow"])

    return {
        "internal_code": summary.get("productCode", ""),
        "product_code": link_info["productCode"],
        "name": summary.get("name", ""),
        "original_price": summary.get("originPrice", 0),
        "current_price": summary.get("minPrice", 0),
        "min_size": summary.get("minSize", ""),
        "max_size": summary.get("maxSize", ""),
        "sku_count": len(first.get("rows", [])),
        "evaluation_count": int(summary.get("evaluationCount", 0) or 0),
        "is_active": summary.get("inactive", "Y") == "N",
        "time_limited": time_limited,
        "promotions": promotions,
        "url": link_info.get("href", ""),
    }


def extract_product_code(input_str: str) -> str:
    """从用户输入中提取货号。

    支持三种输入：完整货号 u0000000075241、6 位货号 75241、优衣库商品链接。
    """
    s = (input_str or "").strip()
    # 先认完整货号（u + 纯数字），否则 "u0000000075241" 会被下面的 6 位规则截成 000000
    m = re.search(r"(u\d{8,})", s, re.I)
    if m:
        return m.group(1).lower()
    m = re.search(r"productCode=(u?\d+)", s, re.I)
    if m:
        return m.group(1)
    m = re.search(r"(\d{6})", s)
    if m:
        return m.group(1)
    return s


def is_taobao_or_jd(url: str) -> bool:
    """判断是否为淘宝/京东链接（与老版本一致）。"""
    return any(domain in url for domain in [
        "taobao.com", "tmall.com", "tb.cn",
        "jd.com", "jingdong.com", "3.cn",
    ])


def _fetch_jd_title(url: str) -> str:
    """抓京东商品页标题。requests 跟随后得到 PC 页再取 <title>。"""
    try:
        resp = _session.get(url, headers=HTML_HEADERS, timeout=TIMEOUT, allow_redirects=True)
        final_url = unquote(resp.url)
        logger.info("Resolved JD url: %s", final_url[:120])
        html = resp.text or ""
        m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
        return m.group(1).strip() if m else ""
    except Exception as e:
        logger.error("fetch jd title error: %s", e)
        return ""


def fetch_code_from_mall(url: str, title_hint: str = "") -> Optional[str]:
    """从淘宝/京东商品链接提取优衣库货号。

    老版本用 Playwright 打开页面读标题；这里改用 requests 直接拿 HTML，
    去掉浏览器依赖。淘宝/天猫依旧不支持（与老版本行为一致）。
    """
    is_taobao = any(d in url for d in ["taobao.com", "tmall.com", "tb.cn", "e.tb.cn"])
    if is_taobao:
        return None

    # 京东短链先跟随后取标题；已经是 item.jd.com 的直接抓
    title = _fetch_jd_title(url)

    if not title and title_hint:
        title = title_hint

    codes = re.findall(r"(\d{6})", title or "")
    if codes:
        logger.info("Extracted product code from mall title: %s", codes[0])
        return codes[0]

    logger.warning("Could not extract product code from: %s", url[:100])
    return None
