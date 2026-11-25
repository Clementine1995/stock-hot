"""大盘分析指标：两市成交额变动 + 上证指数状态判断 + 压力位/支撑位。

数据源：开盘啦匿名接口（GetZsReal 历史域回查 + RefreshStockList 当日域），
快照落盘为 index-YYYY-MM-DD.json（每交易日四大指数点位/涨跌幅/成交额）。

本模块只做纯计算，不碰网络与磁盘，输入为 load_all_indexes() 的产物。
"""


def _ma(values: list[float], window: int) -> float | None:
    """简单移动平均；样本不足窗口返回 None。"""
    if len(values) < window or window <= 0:
        return None
    window_values = values[-window:]
    return sum(window_values) / len(window_values)


def _find_index(snapshot: dict, code: str) -> dict | None:
    """从某日指数快照里按代码找单个指数。"""
    for idx in snapshot.get("indexes") or []:
        if idx.get("code") == code:
            return idx
    return None


def _sh_series(index_snapshots: list[dict]) -> list[dict]:
    """提取上证指数（SH000001）收盘点位序列，升序。"""
    series = []
    for snap in index_snapshots:
        sh = _find_index(snap, "SH000001")
        if sh and sh.get("last") is not None:
            series.append({
                "date": snap["date"],
                "close": sh["last"],
                "change_pct": sh.get("change_pct"),
            })
    return series


def _turnover_series(index_snapshots: list[dict]) -> list[dict]:
    """提取两市成交额（上证 + 深证）序列，升序。"""
    series = []
    for snap in index_snapshots:
        sh = _find_index(snap, "SH000001")
        sz = _find_index(snap, "SZ399001")
        sh_to = sh.get("turnover") if sh else None
        sz_to = sz.get("turnover") if sz else None
        if sh_to is None and sz_to is None:
            continue
        total = (sh_to or 0) + (sz_to or 0)
        series.append({"date": snap["date"], "total": total})
    return series


def _judge_status(sh_series: list[dict]) -> tuple[str, str]:
    """判断上证指数当前状态（上升/下降/震荡），返回 (状态, 判断依据)。

    规则（需至少 6 个交易日样本）：
    - 上升：收盘价在 MA20 上方 且 MA5 > MA20 且 近5日累计上涨
    - 下降：收盘价在 MA20 下方 且 MA5 < MA20 且 近5日累计下跌
    - 震荡：其余情况（均线缠绕或方向不一致）
    """
    closes = [p["close"] for p in sh_series]
    if len(closes) < 6:
        return "数据不足", "交易日样本少于 6 个，暂无法判断"

    close = closes[-1]
    ma5 = _ma(closes, 5)
    ma20 = _ma(closes, 20)
    # 近5日累计涨跌
    base = closes[-6] if len(closes) >= 6 else closes[0]
    chg5 = (close - base) / base * 100 if base else 0

    # 样本不足 20 日时，用「近5日方向 + 收盘 vs MA5」做简化判断
    if ma20 is None:
        if chg5 > 1.0 and close > ma5:
            return "上升", f"近5日 {chg5:+.2f}%，收盘站上 MA5（样本不足20日，未用MA20）"
        if chg5 < -1.0 and close < ma5:
            return "下降", f"近5日 {chg5:+.2f}%，收盘跌破 MA5（样本不足20日，未用MA20）"
        return "震荡", f"近5日 {chg5:+.2f}%，MA5 附近震荡（样本不足20日）"

    above_ma20 = close > ma20
    ma_bull = ma5 > ma20
    if above_ma20 and ma_bull and chg5 > 0:
        return "上升", f"收盘站上 MA20，MA5>MA20，近5日 {chg5:+.2f}%"
    if (not above_ma20) and (not ma_bull) and chg5 < 0:
        return "下降", f"收盘跌破 MA20，MA5<MA20，近5日 {chg5:+.2f}%"
    return "震荡", f"收盘 {'站上' if above_ma20 else '跌破'} MA20 但 MA5 {'在' if ma_bull else '低于'} MA20，近5日 {chg5:+.2f}%，方向不明"


def build_market_data(index_snapshots: list[dict], window: int = 20) -> dict:
    """由指数快照序列计算大盘分析所需的全部指标。

    返回：
        {
            "date": str,              # 最新交易日
            "indexes": [dict],        # 最新一日四大指数
            "total_turnover": int,    # 最新两市成交额（上证+深证，元）
            "total_turnover_prev": int,  # 上一交易日两市成交额
            "turnover_series": [{"date","total"}, ...],  # 近 window 日两市成交额
            "sh_series": [{"date","close","change_pct"}, ...],  # 上证收盘序列
            "status": str,            # 上升 / 下降 / 震荡 / 数据不足
            "status_reason": str,     # 判断依据
            "pressure": float|None,   # 压力位（近 window 日最高收盘）
            "support": float|None,    # 支撑位（近 window 日最低收盘）
            "pressure_pct": float|None,  # 距压力位幅度 %
            "support_pct": float|None,   # 距支撑位幅度 %
            "ma5": float|None,
            "ma20": float|None,
        }
    """
    if not index_snapshots:
        return {}

    recent = index_snapshots[-window:] if len(index_snapshots) > window else index_snapshots
    latest_snap = recent[-1]

    sh_series = _sh_series(recent)
    turnover_series = _turnover_series(recent)

    total_turnover = turnover_series[-1]["total"] if turnover_series else None
    total_turnover_prev = turnover_series[-2]["total"] if len(turnover_series) >= 2 else None

    status, reason = _judge_status(sh_series)

    closes = [p["close"] for p in sh_series]
    ma5 = _ma(closes, 5)
    ma20 = _ma(closes, 20)

    pressure = max(closes) if closes else None
    support = min(closes) if closes else None
    close = closes[-1] if closes else None

    def _pct_from(level):
        if level is None or not close:
            return None
        return (close - level) / level * 100

    return {
        "date": latest_snap["date"],
        "indexes": latest_snap.get("indexes") or [],
        "total_turnover": total_turnover,
        "total_turnover_prev": total_turnover_prev,
        "turnover_series": turnover_series,
        "sh_series": sh_series,
        "status": status,
        "status_reason": reason,
        "pressure": pressure,
        "support": support,
        "pressure_pct": _pct_from(pressure),
        "support_pct": _pct_from(support),
        "ma5": ma5,
        "ma20": ma20,
    }
