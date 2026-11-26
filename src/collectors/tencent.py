"""腾讯财经免费行情采集器（美股指数）。

数据来源：腾讯财经公开行情接口（qt.gtimg.cn 实时 / web.ifzq.gtimg.cn 历史日K），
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
