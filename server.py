"""本地常驻 Web 服务。

用法：
    python server.py [--port 8000]
启动后浏览器打开 http://127.0.0.1:8000

零第三方依赖（标准库 http.server），默认绑定 127.0.0.1；部署到云沙盒时读 PORT 环境变量并绑 0.0.0.0。
路由：
    GET  /            返回站点单页（web/index.html）
    GET  /api/data    返回全部快照 + 轮动/温度/报表所需的结构化数据
    POST /api/refresh 采集最近一个交易日（或指定 date）并落快照
"""

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from src.collectors.kaipanla import KaipanlaCollector
from src.collectors.tencent import fetch_a_stock_kline, fetch_a_stock_rank, fetch_us_market
from src.collectors.ths import ThsCollector, load_ths_api_key
from src.indicators.frequency import count_strong_rank_days
from src.indicators.market import build_market_data, build_us_analysis
from src.indicators.mood import mood_temperature
from src.indicators.range_rank import (
    MIN_LIST_DAYS,
    build_periods,
    chg30_from_kline,
    classify_kline,
    filter_rank,
    pick_candidates,
)
from src.indicators.stocks import collect_son_plates, collect_strong_stocks, pick_generals, pick_leaders
from src.llm.review import generate_review, load_review
from src.render.mood import build_mood_series
from src.render.wheel import build_panel_data
from src.storage.store import (
    load_all_abnormals,
    load_all_indexes,
    load_all_ladders,
    load_all_limit_performances,
    load_all_monitors,
    load_all_snapshots,
    load_all_son_plates,
    load_all_stocks,
    load_range_rank,
    load_us_market,
    prune_snapshots,
    save_abnormal,
    save_index,
    save_ladder,
    save_limit_performance,
    save_monitor,
    save_range_rank,
    save_snapshot,
    save_son_plates,
    save_stocks,
    save_us_market,
)

_SHANGHAI_TZ = timezone(timedelta(hours=8))
_WEB_DIR = Path(__file__).resolve().parent / "web"
_INDEX_PATH = _WEB_DIR / "index.html"

# 每日题材轮动明细最多展示的交易日数（避免日历墙无限累加）
_WHEEL_MAX_DAYS = 15


def _load_index() -> str:
    return _INDEX_PATH.read_text(encoding="utf-8")


def build_web_data() -> dict:
    """组装前端单页所需的结构化数据。"""
    snapshots = load_all_snapshots()
    # 每日题材轮动明细只保留最近 _WHEEL_MAX_DAYS 个交易日（情绪温度曲线仍用全量历史）
    wheel_snapshots = (
        snapshots[-_WHEEL_MAX_DAYS:] if len(snapshots) > _WHEEL_MAX_DAYS else snapshots
    )
    days, series, records = build_panel_data(wheel_snapshots)
    mood_series = build_mood_series(snapshots)
    # 题材名 -> {date: change_pct}，用于高频板块近 N 日涨跌幅走势图
    change_series: dict[str, dict[str, float]] = {}
    for snap in wheel_snapshots:
        for plate in snap["plates"]:
            change_series.setdefault(plate["name"], {})[snap["date"]] = plate.get("change_pct")

    latest = None
    if snapshots:
        snap = max(snapshots, key=lambda s: s["date"])
        mood = snap.get("mood") or {}
        try:
            temp = mood_temperature(
                mood.get("up_count"), mood.get("down_count"),
                mood.get("limit_up"), mood.get("limit_down"),
            )
        except (TypeError, ValueError):
            temp = None
        plates = snap["plates"]
        strong = sorted(
            (p for p in plates if p["strength"] > 0),
            key=lambda p: p["strength"], reverse=True,
        )[:10]
        weak = sorted(
            (p for p in plates if p["strength"] < 0),
            key=lambda p: p["strength"],
        )[:10]
        latest = {
            "date": snap["date"],
            "temperature": temp,
            "mood": mood,
            "strong_top10": strong,
            "weak_top10": weak,
        }

    ladders = load_all_ladders()
    latest_ladder = ladders[-1] if ladders else None

    abnormals = load_all_abnormals()
    latest_abnormal = abnormals[-1] if abnormals else None

    monitors = load_all_monitors()
    latest_monitor = monitors[-1] if monitors else None

    sons = load_all_son_plates()
    latest_son = sons[-1] if sons else None

    performances = load_all_limit_performances()
    latest_performance = performances[-1] if performances else None

    market = build_market_data(load_all_indexes())
    market["us"] = build_us_analysis(load_us_market())

    return {
        "days": days,
        "series": series,
        "change_series": change_series,
        "mood_series": mood_series,
        "stats": {"n_days": len(days), "n_records": records, "n_plates": len(series)},
        "latest": latest,
        "ladder": latest_ladder,
        "abnormal": latest_abnormal,
        "monitor": latest_monitor,
        "son": latest_son,
        "performance": latest_performance,
        "market": market,
        "stock_pool": build_stock_pool(),
        "range_rank": load_range_rank(),
        "plate_frequency": count_strong_rank_days(snapshots, window=10, top_n=15),
    }


def build_stock_pool() -> dict:
    """从最新成分股快照构建票池：每个板块的领涨票 top5 + 中军 top5。"""
    snapshots = load_all_stocks()
    if not snapshots:
        return None
    latest = max(snapshots, key=lambda s: s["date"])
    stocks = latest["stocks"]

    by_plate: dict[str, list] = {}
    for stock in stocks:
        for plate in stock.get("plates") or []:
            by_plate.setdefault(plate, []).append(stock)

    pool = []
    for plate_name, plate_stocks in by_plate.items():
        pool.append({
            "name": plate_name,
            "leaders": pick_leaders(plate_stocks),
            "generals": pick_generals(plate_stocks),
        })

    def plate_turnover(item):
        return sum((g.get("turnover") or 0) for g in item["generals"])

    pool.sort(key=plate_turnover, reverse=True)
    return {"date": latest["date"], "plates": pool}


def collect_range_rank(timeout: float = 30.0) -> dict:
    """采集全市场区间涨幅排行榜（5/10/20/30 日各前 30）。

    数据源：腾讯 getBoardRankList（含 5/10/20/60 日字段，30 日无字段）
    + 历史日 K 补算 30 日涨幅。过滤 ST/北交所/次新（历史 K 线不足 MIN_LIST_DAYS 条）。
    返回 {"date", "periods":[{days,label,stocks:[{code,name,range_pct,chg}]}]}。
    """
    rank = filter_rank(fetch_a_stock_rank(timeout=timeout))
    if not rank:
        return {"date": None, "periods": []}

    candidates = pick_candidates(rank)
    chg30_map: dict[str, float] = {}
    kline_cache: dict[str, list] = {}
    latest_date = None

    def _fetch(code):
        # 限速 + 失败重试：腾讯 A 股 K 线接口会被 WAF 间歇拦截（501），
        # 并发过快会触发；降并发、加间隔、失败重试可显著降低「30 日补算缺失」。
        time.sleep(0.2)
        for attempt in range(2):
            try:
                closes = fetch_a_stock_kline(code, days=MIN_LIST_DAYS, timeout=10.0)
                if closes is not None:
                    return code, closes
            except Exception:  # noqa: BLE001 —— 单只股票 K 线失败不阻断整体
                pass
            if attempt == 0:
                time.sleep(0.5)
        return code, None  # None 表示获取失败，区别于「次新」的短列表

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(_fetch, candidates))
    for code, closes in results:
        if closes is None:
            continue  # 获取失败：不判次新、不补 30 日，保留在 5/10/20 榜单
        kline_cache[code] = closes
        if closes and latest_date is None:
            latest_date = closes[-1]["date"]
        if len(closes) >= MIN_LIST_DAYS:
            chg30 = chg30_from_kline(closes, days=30)
            if chg30 is not None:
                chg30_map[code] = chg30

    # 仅剔除「确认次新」（有数据但不足 MIN_LIST_DAYS 条）；获取失败的股票保留
    new_codes = classify_kline(kline_cache, MIN_LIST_DAYS)
    kept = [r for r in rank if r["code"] not in new_codes]
    periods = build_periods(kept, chg30_map)
    # 30 日补算失败时的降级兜底：K 线大面积不可用导致 30 日榜缺失，用 60 日涨幅近似
    thirty = next((p for p in periods if p["days"] == 30), None)
    if thirty and len(thirty["stocks"]) < 30:
        fallback = [
            {"code": r["code"], "name": r["name"], "range_pct": r["chg60"], "chg": r.get("chg")}
            for r in kept if r.get("chg60") is not None
        ]
        fallback.sort(key=lambda s: s["range_pct"], reverse=True)
        thirty["stocks"] = fallback[:30]
        thirty["fallback"] = True
    return {"date": latest_date, "periods": periods}


def _prev_trading_day(date_str: str) -> str | None:
    """从已有快照里找指定交易日之前最近的一个交易日（用于「昨日」对比）。"""
    prev = None
    for snap in load_all_snapshots():
        if snap["date"] < date_str:
            prev = snap["date"]
        else:
            break
    return prev


def find_latest_trading_day(collector: KaipanlaCollector, start):
    """找最近一个「有数据」的交易日，返回 (date, plates)。

    优先用当日域拿最新交易日（当天数据在历史域未归档）；
    当日域不可用时回退到历史域逐日回退。
    """
    day_str, plates = collector.fetch_latest_plate_ranking()
    if day_str and plates:
        return datetime.strptime(day_str, "%Y-%m-%d").date(), plates
    day = start
    for _ in range(15):  # 最多回退 15 个自然日，覆盖节假日
        plates = collector.fetch_plate_ranking(day.strftime("%Y-%m-%d"))
        if plates:
            return day, plates
        day -= timedelta(days=1)
    return None, None


def collect_stocks_archived(collector, start_date_str, plates):
    """采集核心票成分股，当天历史域未归档时回退到最近归档日。

    成分股接口 ZhiShuStockList_W8 只在历史域归档 T-1 及更早数据，
    当天返回 errcode=1020（fetch_plate_stocks 已转成空列表）。
    返回 (实际归档日, 成分股列表)；全部失败返回 (start_date_str, [])。
    """
    day = datetime.strptime(start_date_str, "%Y-%m-%d").date()
    for _ in range(10):  # 最多回退 10 个自然日，覆盖长假
        date_str = day.strftime("%Y-%m-%d")
        stocks = collect_strong_stocks(collector, date_str, plates)
        if stocks:
            return date_str, stocks
        day -= timedelta(days=1)
    return start_date_str, []


# 大盘指数快照至少需要的交易日数（MA20 + 近20日高低点）
_INDEX_MIN_DAYS = 20


def collect_market_indexes(collector: KaipanlaCollector, latest_date: str) -> tuple[int, int]:
    """采集最新交易日四大指数，并回补缺失历史，凑够 _INDEX_MIN_DAYS 个交易日。

    返回 (n_index, n_backfilled)：n_index 为本次新采集的最新指数数（1 表示成功），
    n_backfilled 为本次回补的历史交易日数。失败抛异常，由调用方兜底（不阻断刷新）。
    """
    n_index = 0
    indexes = collector.fetch_index_latest()
    if indexes:
        save_index(latest_date, indexes)
        n_index = len(indexes)

    existing = {s["date"] for s in load_all_indexes()}
    n_backfilled = 0
    if len(existing) < _INDEX_MIN_DAYS:
        day = datetime.strptime(latest_date, "%Y-%m-%d").date()
        for _ in range(60):  # 最多回退 60 个自然日，覆盖长假
            ds = day.strftime("%Y-%m-%d")
            if ds not in existing:
                try:
                    idx = collector.fetch_index_for(ds)
                    if idx:
                        save_index(ds, idx)
                        existing.add(ds)
                        n_backfilled += 1
                        if len(existing) >= _INDEX_MIN_DAYS:
                            break
                except Exception:  # noqa: BLE001 —— 单日回查失败跳过，继续往前
                    pass
            day -= timedelta(days=1)
    return n_index, n_backfilled


# 每日点评（DeepSeek 付费调用）默认关闭：发布后 /api/review 会暴露到公网，开启会消耗 token。
# 需本地使用时改为 True。
_REVIEW_ENABLED = False


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, ctype: str, body: bytes):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, status: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, "application/json; charset=utf-8", body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send(200, "text/html; charset=utf-8", _load_index().encode("utf-8"))
        elif parsed.path == "/api/data":
            self._send_json(build_web_data())
        elif parsed.path == "/api/plate_stocks":
            self._handle_plate_stocks(parsed)
        elif parsed.path == "/api/review":
            self._handle_review_get()
        else:
            self._send_json({"error": "not found"}, 404)

    def _handle_review_get(self):
        """读取最新交易日的点评缓存（不产生付费调用）。"""
        snapshots = load_all_snapshots()
        if not snapshots:
            self._send_json({"ok": False, "review": None})
            return
        date = max(snapshots, key=lambda s: s["date"])["date"]
        cached = load_review(date)
        if cached:
            self._send_json({"ok": True, "date": date, "review": cached.get("review"), "cached": True})
        else:
            self._send_json({"ok": False, "date": date, "review": None})

    def _handle_plate_stocks(self, parsed):
        """按需拉取指定板块的核心票（领涨 top5 + 中军 top5）。"""
        qs = parse_qs(parsed.query)
        code = qs.get("code", [None])[0]
        date = qs.get("date", [None])[0]
        if not code:
            self._send_json({"ok": False, "error": "缺少 code 参数"}, 400)
            return
        # 未指定日期时，优先用最近已归档的成分股快照日期；无则退回最新板块快照日期
        if not date:
            stocks_snaps = load_all_stocks()
            if stocks_snaps:
                date = max(stocks_snaps, key=lambda s: s["date"])["date"]
            else:
                snapshots = load_all_snapshots()
                if not snapshots:
                    self._send_json({"ok": False, "error": "暂无快照数据"}, 200)
                    return
                date = max(snapshots, key=lambda s: s["date"])["date"]
        collector = KaipanlaCollector()
        try:
            stocks = collector.fetch_plate_stocks(code, date)
            # 当天成分股未归档（errcode=1020 → 空列表），往前回退到最近归档日
            day = datetime.strptime(date, "%Y-%m-%d").date()
            for _ in range(10):
                if stocks:
                    break
                day -= timedelta(days=1)
                date = day.strftime("%Y-%m-%d")
                stocks = collector.fetch_plate_stocks(code, date)
            leaders = pick_leaders(stocks)
            generals = pick_generals(stocks)
            self._send_json({
                "ok": True,
                "date": date,
                "n_stocks": len(stocks),
                "leaders": leaders,
                "generals": generals,
            })
        except Exception as exc:  # noqa: BLE001
            self._send_json({"ok": False, "error": str(exc)}, 500)

    def _handle_review_post(self, parsed):
        """生成当日点评（手动触发，付费调用）。

        默认关闭：发布后 /api/review 会暴露到公网，开启会消耗 DeepSeek token。
        需本地使用时把 _REVIEW_ENABLED 改为 True。
        """
        if not _REVIEW_ENABLED:
            self._send_json({"ok": False, "skipped": True, "reason": "点评功能已关闭"})
            return
        qs = parse_qs(parsed.query)
        force = qs.get("force", ["0"])[0] in ("1", "true", "True")
        snapshots = load_all_snapshots()
        result = generate_review(snapshots, force=force)
        self._send_json(result)

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/review":
            self._handle_review_post(parsed)
            return
        if parsed.path != "/api/refresh":
            self._send_json({"error": "not found"}, 404)
            return
        qs = parse_qs(parsed.query)
        date_arg = qs.get("date", [None])[0]
        collector = KaipanlaCollector()
        try:
            if date_arg:
                day = datetime.strptime(date_arg, "%Y-%m-%d").date()
                plates = collector.fetch_plate_ranking(date_arg)
            else:
                today = datetime.now(_SHANGHAI_TZ).date()
                day, plates = find_latest_trading_day(collector, today)
            if not plates:
                self._send_json({"ok": False, "error": "未找到可采集的交易日"}, 200)
                return
            ds = day.strftime("%Y-%m-%d")
            mood = collector.fetch_mood_for(ds)
            save_snapshot(ds, plates, mood)
            # 成分股：历史域当天未归档（errcode=1020），回退到最近归档日
            stock_date, stocks = collect_stocks_archived(collector, ds, plates)
            if stocks:
                save_stocks(stock_date, stocks)
            # 连板梯队：仅当日，失败不阻塞核心刷新
            n_ladder = 0
            try:
                ladder = collector.fetch_limit_up_ladder(ds, latest=not date_arg)
                save_ladder(ds, ladder)
                n_ladder = len(ladder.get("ladder") or [])
            except Exception as exc:  # noqa: BLE001 —— 连板接口异常不阻断板块/情绪刷新
                print(f"[ladder] 采集失败（不影响刷新）: {exc}")
            # 严重异动（偏离值预警）：仅当日，失败不阻塞核心刷新
            n_abnormal = 0
            try:
                abnormal = collector.fetch_serious_abnormal(ds)
                save_abnormal(ds, abnormal)
                n_abnormal = len(abnormal.get("abnormal") or [])
            except Exception as exc:  # noqa: BLE001 —— 异动接口异常不阻断板块/情绪刷新
                print(f"[abnormal] 采集失败（不影响刷新）: {exc}")
            # 严重异动监控期（同花顺，需 API Key）：无 key 跳过，失败不阻塞
            n_monitor = 0
            try:
                ths_key = load_ths_api_key()
                if ths_key:
                    monitor = ThsCollector(ths_key).fetch_abnormal_monitor("current")
                    save_monitor(ds, monitor)
                    n_monitor = len(monitor.get("items") or [])
                else:
                    print("[monitor] 未配置同花顺 API key（config.local.json ths.api_key），跳过")
            except Exception as exc:  # noqa: BLE001 —— 同花顺接口异常不阻断板块/情绪刷新
                print(f"[monitor] 采集失败（不影响刷新）: {exc}")
            # 强题材细分（SonPlate_Info）：最新交易日走当日域，失败不阻塞核心刷新
            n_son = 0
            try:
                son_plates = collect_son_plates(
                    collector, ds, plates, top_n=8, son_top_n=5, latest=not date_arg,
                )
                if son_plates:
                    save_son_plates(ds, {"plates": son_plates})
                    n_son = len(son_plates)
            except Exception as exc:  # noqa: BLE001 —— 细分接口异常不阻断板块/情绪刷新
                print(f"[son] 采集失败（不影响刷新）: {exc}")
            # 涨停表现（涨停/跌停开盘啦 + 封板率同花顺）：失败不阻塞
            n_limit = 0
            try:
                today_limit = collector.fetch_market_limit_stats()
                prev_date = _prev_trading_day(ds)
                yesterday_limit = collector.fetch_mood_history(prev_date) if prev_date else {}
                today_seal = None
                yesterday_seal = None
                ths_key = load_ths_api_key()
                if ths_key:
                    ths_collector = ThsCollector(ths_key)
                    try:
                        today_seal = ths_collector.fetch_limit_stats(ds).get("seal_rate")
                    except Exception as exc:  # noqa: BLE001
                        print(f"[limit] 今日封板率采集失败（不影响）: {exc}")
                    if prev_date:
                        try:
                            yesterday_seal = ths_collector.fetch_limit_stats(prev_date).get("seal_rate")
                        except Exception as exc:  # noqa: BLE001
                            print(f"[limit] 昨日封板率采集失败（不影响）: {exc}")
                save_limit_performance(ds, {
                    "today": {
                        "limit_up": today_limit.get("limit_up"),
                        "limit_down": today_limit.get("limit_down"),
                        "seal_rate": today_seal,
                    },
                    "yesterday": {
                        "limit_up": yesterday_limit.get("limit_up"),
                        "limit_down": yesterday_limit.get("limit_down"),
                        "seal_rate": yesterday_seal,
                    },
                })
                n_limit = 1
            except Exception as exc:  # noqa: BLE001 —— 涨停表现异常不阻断板块/情绪刷新
                print(f"[limit] 涨停表现采集失败（不影响刷新）: {exc}")
            # 大盘指数（四大指数 + 两市成交额）：采集最新 + 回补缺失历史，失败不阻塞
            n_index = 0
            n_index_backfill = 0
            try:
                n_index, n_index_backfill = collect_market_indexes(collector, ds)
            except Exception as exc:  # noqa: BLE001 —— 指数接口异常不阻断板块/情绪刷新
                print(f"[index] 大盘指数采集失败（不影响刷新）: {exc}")
            # 美股（腾讯免费接口）：隔夜数据，失败不阻塞（本地代理可能屏蔽，线上直连可用）
            n_us = 0
            try:
                us_market = fetch_us_market()
                if us_market.get("indexes"):
                    save_us_market(us_market)
                    n_us = len(us_market["indexes"])
            except Exception as exc:  # noqa: BLE001 —— 美股接口异常不阻断板块/情绪刷新
                print(f"[us] 美股采集失败（不影响刷新）: {exc}")
            # 区间涨幅排行榜（腾讯）：翻页全量 + 候选池并发补算30日，失败不阻塞
            n_range = 0
            try:
                range_rank = collect_range_rank()
                if range_rank.get("periods"):
                    save_range_rank(range_rank)
                    n_range = len(range_rank["periods"])
            except Exception as exc:  # noqa: BLE001 —— 区间涨幅采集异常不阻断核心刷新
                print(f"[range] 区间涨幅排行采集失败（不影响刷新）: {exc}")
            # 磁盘快照裁剪：只保留最近 15 个交易日，避免无限累加
            n_pruned = prune_snapshots()
            self._send_json({
                "ok": True, "date": ds,
                "n_plates": len(plates), "n_stocks": len(stocks),
                "n_ladder": n_ladder, "n_abnormal": n_abnormal, "n_monitor": n_monitor,
                "n_son": n_son, "n_index": n_index, "n_index_backfill": n_index_backfill,
                "n_us": n_us, "n_range": n_range, "n_pruned": n_pruned,
            })
        except Exception as exc:  # noqa: BLE001 —— 采集异常需如实返回前端
            self._send_json({"ok": False, "error": str(exc)}, 500)

    def log_message(self, fmt, *args):  # 精简访问日志
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main():
    port = int(os.environ.get("PORT", "8000"))
    if len(sys.argv) == 3 and sys.argv[1] == "--port":
        port = int(sys.argv[2])
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"stock-hot 站点已启动: http://127.0.0.1:{port}")
    print("浏览器打开上面的地址即可；按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
