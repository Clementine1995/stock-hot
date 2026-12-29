"""腾讯财经免费行情采集器（美股指数）。

数据来源：腾讯财经公开行情接口（qt.gtimg.cn 实时 / web.ifzq.gtimg.cn 美股日K /
proxy.finance.qq.com A股日K代理），
匿名、无需 token、可实时刷新。用于「大盘分析」页签的美股走势参考——
美股隔夜涨跌常影响 A 股次日高开/低开。

依赖仅 Python 标准库。
"""

import json
from urllib import request

# 美股三大指数（腾讯代码体系）
_US_INDEXES = [
    {"code": "usDJI", "symbol": ".DJI", "name": "道琼斯"},
    {"code": "usIXIC", "symbol": ".IXIC", "name": "纳斯达克"},
    {"code": "usINX", "symbol": ".INX", "name": "标普500"},
]

_QUOTE_URL = "https://qt.gtimg.cn/q="
_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get"
# A 股日 K 多主机容错：每个元素为 (url 前缀, 是否在 param 末尾追加 qfq 前复权标记)。
# fqkline/get 为前复权，但会被腾讯 WAF 间歇拦截（返回 501）；
# kline/kline 为不复权兜底（未被拦截），参数格式与 fqkline 相同、仅无 qfq 后缀。
_A_KLINE_ENDPOINTS = [
    ("https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get", True),
    ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get", True),
    ("https://ifzq.gtimg.cn/appstock/app/fqkline/get", True),
    ("https://web.ifzq.gtimg.cn/appstock/app/kline/kline", False),
]
_A_RANK_URL = "https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList"


def _http_get(url: str, timeout: float) -> bytes:
    req = request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
    )
    with request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _to_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _code_symbol(code):
    """把股票代码规范为腾讯 sh/sz 前缀格式（北交所 bj 原样返回）。"""
    c = str(code or "")
    if c.startswith(("sh", "sz", "bj")):
        return c
    if c.startswith(("6", "9")):
        return "sh" + c
    return "sz" + c


def fetch_us_index_latest(timeout: float = 15.0) -> list[dict]:
    """拉取美股三大指数最新快照（腾讯实时，GBK 编码）。

    返回 [{"code","name","last","change_pct","change_amount"}, ...]。
    腾讯字段（~ 分隔）：[1]名称 [2]代码 [3]现价 [31]涨跌额 [32]涨跌幅。
    """
    url = _QUOTE_URL + ",".join(i["code"] for i in _US_INDEXES)
    raw = _http_get(url, timeout).decode("gbk", errors="replace")
    result = []
    for line in raw.strip().split("\n"):
        if "=" not in line:
            continue
        body = line.split("=", 1)[1].strip().strip(";").strip('"')
        parts = body.split("~")
        if len(parts) < 33:
            continue
        code = parts[2]
        result.append({
            "code": code,
            "name": parts[1],
            "last": _to_float(parts[3]),
            "change_pct": _to_float(parts[32]),
            "change_amount": _to_float(parts[31]),
        })
    return result


def fetch_us_index_kline(code: str, days: int = 12, timeout: float = 15.0) -> list[dict]:
    """拉取美股指数日 K（腾讯历史，UTF-8 JSON），返回最近 days 个交易日收盘序列。

    每项 {"date","close"}，按日期升序。用于判断美股连续涨跌天数与近期累计涨跌。
    """
    url = _KLINE_URL + "?param=" + code + ",day,,," + str(days + 5) + ",qfq"
    payload = json.loads(_http_get(url, timeout).decode("utf-8"))
    data = (payload.get("data") or {}).get(code) or {}
    klines = data.get("day") or []
    result = []
    for row in klines:
        if len(row) < 3:
            continue
        close = _to_float(row[2])
        if close is None:
            continue
        result.append({"date": row[0], "close": close})
    return result


def fetch_a_stock_change_pct(code: str, date: str, timeout: float = 10.0):
    """回查 A 股在指定交易日的收盘涨跌幅（腾讯历史日 K，前复权）。

    code 为 6 位数字股票代码；date 为 YYYY-MM-DD。
    返回涨跌幅百分比数值（如 9.99 表示 +9.99%），查不到返回 None。
    用于补开盘啦「严重异动」接口 flag=1 记录缺失的当日涨幅。
    多主机依次尝试，任一主机可用即返回。
    """
    from datetime import datetime, timedelta

    if not code or len(str(code)) != 6:
        return None
    symbol = _code_symbol(code)
    beg = (datetime.strptime(date, "%Y-%m-%d") - timedelta(days=20)).strftime("%Y-%m-%d")
    param = symbol + ",day," + beg + "," + date + ",30"
    for base, with_qfq in _A_KLINE_ENDPOINTS:
        url = base + "?param=" + param + (",qfq" if with_qfq else "")
        try:
            payload = json.loads(_http_get(url, timeout).decode("utf-8"))
        except Exception:  # noqa: BLE001 —— 单主机失败换下一个
            continue
        data = (payload.get("data") or {}).get(symbol) or {}
        klines = data.get("day") or data.get("qfqday") or []
        # 腾讯日 K 每行 [日期, 开, 收, 高, 低, 量]，取「日期 → 收盘价」升序序列
        closes = [(row[0], _to_float(row[2])) for row in klines if len(row) >= 3]
        target_idx = None
        for i, (d, _c) in enumerate(closes):
            if d == date:
                target_idx = i
                break
        if target_idx is None or target_idx == 0:
            continue  # 该主机无目标日数据，试下一个
        prev_close = closes[target_idx - 1][1]
        cur_close = closes[target_idx][1]
        if prev_close is None or cur_close is None or prev_close == 0:
            continue
        return round((cur_close - prev_close) / prev_close * 100, 2)
    return None


def fetch_a_stock_rank(timeout: float = 20.0) -> list[dict]:
    """翻页拉取全市场沪深 A 股排行榜（腾讯 getBoardRankList，board_code=aStock）。

    返回 [{code,name,chg,chg5,chg10,chg20,chg60,last}, ...]，code 带 sh/sz 前缀。
    其中 chg5/chg10/chg20/chg60 为腾讯口径的「近 N 个交易日」区间涨跌幅。

    注意：必须带 _appver=11.17.0 版本参数。缺该参数时接口返回旧版数据，
    仅含沪深主板+创业板（4606 只，无科创板）；带上后返回全量 5585 只，
    含科创板 GP-A-KCB（sh688，约 619 只）与北交所 GP（bj9，360 只）。
    北交所由调用方按 code 前缀过滤，科创板（sh688）正常保留。
    """
    result = []
    offset = 0
    while True:
        url = (_A_RANK_URL + "?_appver=11.17.0&board_code=aStock&sort_type=price&direct=down&offset="
               + str(offset) + "&count=200")
        payload = json.loads(_http_get(url, timeout).decode("utf-8", errors="replace"))
        data = payload.get("data") or {}
        rows = data.get("rank_list") or []
        if not rows:
            break
        for r in rows:
            result.append({
                "code": r.get("code"),
                "name": r.get("name"),
                "chg": _to_float(r.get("zdf")),
                "chg5": _to_float(r.get("zdf_d5")),
                "chg10": _to_float(r.get("zdf_d10")),
                "chg20": _to_float(r.get("zdf_d20")),
                "chg60": _to_float(r.get("zdf_d60")),
                "last": _to_float(r.get("zxj")),
            })
        offset += len(rows)
        total = data.get("total") or 0
        if total and offset >= total:
            break
    return result


def fetch_a_stock_kline(code: str, days: int = 60, timeout: float = 10.0) -> list[dict] | None:
    """返回 A 股近 days 个交易日的收盘序列 [{date, close}]（升序，前复权）。

    返回 None 表示获取失败（所有主机均不可用 / 被限流 / 代码无效），调用方应保留该股、
    仅放弃其区间涨幅补算；返回列表表示成功，不足 days 条（次新 / 停牌）返回实际条数，
    调用方据此判断次新并剔除。
    多主机依次尝试，任一主机可用即返回。
    """
    from datetime import datetime, timedelta

    symbol = _code_symbol(code)
    end = datetime.now().strftime("%Y-%m-%d")
    beg = (datetime.now() - timedelta(days=days * 2 + 10)).strftime("%Y-%m-%d")
    param = symbol + ",day," + beg + "," + end + "," + str(days + 10)
    for base, with_qfq in _A_KLINE_ENDPOINTS:
        url = base + "?param=" + param + (",qfq" if with_qfq else "")
        try:
            payload = json.loads(_http_get(url, timeout).decode("utf-8"))
        except Exception:  # noqa: BLE001 —— 单主机网络/HTTP 失败换下一个
            continue
        data = (payload.get("data") or {}).get(symbol)
        if not data:
            continue  # 该主机返回空数据（被限流），换下一个
        klines = data.get("day") or data.get("qfqday") or []
        result = []
        for row in klines:
            if len(row) < 3:
                continue
            close = _to_float(row[2])
            if close is None:
                continue
            result.append({"date": row[0], "close": close})
        if result:
            # 有数据即返回；不足 days 条（次新）返回短列表，调用方据此剔除。
            return result[-days:]
        # result 为空（停牌/无效/数据缺失），换下一个主机
    # 所有主机都拿不到数据 → None（保留该股，放弃 30 日补算）
    return None


def fetch_us_market(timeout: float = 15.0) -> dict:
    """一次性拉取美股分析所需的全部数据。

    返回：
        {
            "indexes": [{code,name,last,change_pct,change_amount}, ...],  # 三大指数最新快照
            "series": {"usDJI": [{"date","close"}, ...], ...},  # 各指数近 N 日收盘序列
        }
    """
    indexes = fetch_us_index_latest(timeout)
    series = {}
    for idx in _US_INDEXES:
        series[idx["code"]] = fetch_us_index_kline(idx["code"], days=12, timeout=timeout)
    return {"indexes": indexes, "series": series}
