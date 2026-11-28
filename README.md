# 优衣库价格监控

自动监控优衣库商品价格变动，降价时通过 WxPusher 推送微信通知。

## 功能

- 输入货号查询优衣库商品价格
- 自动定时检查价格（默认每 3 小时）
- 价格变动时通过 WxPusher 推送微信通知
- 网页管理界面：监控列表、价格历史、操作日志
- 支持京东链接自动识别货号
- Docker 一键部署

## 快速开始

### 1. 获取 WxPusher SPT

1. 访问 https://wxpusher.zjiecode.com/
2. 微信扫码登录，创建应用并关注
3. 在应用详情页复制 **SPT**（形如 `SPT_xxxxxxxx`）

### 2. 部署

```bash
# 克隆项目
git clone https://github.com/lzl74/uniqlo-price-monitor.git
cd uniqlo-price-monitor

# 创建环境变量文件
cp .env.example .env
```

编辑 `.env`，填入你的 WxPusher SPT：

```
DATABASE_URL=sqlite:////data/data.db
WXPUSHER_SPT=SPT你的SPT
```

### 3. Docker 部署（推荐）

```bash
docker-compose up -d --build
```

访问 http://你的IP:17523 即可使用。

### 4. 本地开发

```bash
pip install -r requirements.txt

# 启动
uvicorn app.main:app --host 0.0.0.0 --port 17523
```

## 配置说明

| 环境变量 | 说明 | 默认值 |
|---------|------|--------|
| DATABASE_URL | 数据库连接 | sqlite:///data.db |
| WXPUSHER_SPT | WxPusher 推送 SPT | 空（不推送） |
| CRAWL_SLEEP_SECONDS | 批量爬取时每个商品的间隔秒数 | 3 |

## 技术栈

- **后端**: FastAPI + SQLAlchemy + SQLite
- **爬虫**: 直连优衣库官方 JSON API（requests，无浏览器）
- **通知**: WxPusher (wxpusher.zjiecode.com)
- **部署**: Docker

## 爬取实现

爬虫直接调用 `d.uniqlo.cn` 的 JSON 接口，不使用浏览器：

| 接口 | 用途 |
|---|---|
| `GET /p/product/i/product/spu/pc/query/{货号}/zh_CN` | 商品详情、价格、SKU、限时特优 |
| `GET /p/hmall-promotion-service/h/sale/calculation/optionByProductCode` | 促销活动 |
| `POST /p/hmall-sc-service/search/searchWithDescriptionAndConditions/zh_CN` | 6 位货号补全、关键词搜索 |

只依赖 `User-Agent` / `Referer` / `Accept` 三个请求头，无需 cookie 或签名。
相比早期基于 Playwright 的实现，常驻内存从 200-400MB 降到 50MB 以内，
单商品耗时从 10-20 秒降到 1 秒内。

> 这些是优衣库未公开的内部接口，若对方调整路径或增加校验，需要重新抓包适配。

## 项目结构

```
├── app/
│   ├── config.py          # 配置
│   ├── crawler.py         # 优衣库爬取模块
│   ├── database.py        # 数据库连接
│   ├── main.py            # FastAPI 主程序
│   ├── models.py          # 数据模型
│   ├── notify.py          # WxPusher 推送
│   ├── schemas.py         # API 数据模型
│   └── static/index.html  # 网页前端
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
└── README.md
```

## License

MIT
