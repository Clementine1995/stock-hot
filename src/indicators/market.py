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


def _consecutive_days(sh_series: list[dict]) -> int:
    """从最新交易日往前数连续涨/跌天数，正数=连涨、负数=连跌、0=平盘或样本不足。"""
    closes = [p["close"] for p in sh_series]
    if len(closes) < 2:
        return 0
    direction = 1 if closes[-1] > closes[-2] else (-1 if closes[-1] < closes[-2] else 0)
    if direction == 0:
        return 0
    count = 1
    for i in range(len(closes) - 2, 0, -1):
        d = 1 if closes[i] > closes[i - 1] else (-1 if closes[i] < closes[i - 1] else 0)
        if d == direction:
            count += 1
        else:
            break
    return count * direction


def _support_touches(sh_series: list[dict], support: float, threshold_pct: float = 1.5) -> int:
    """统计近 window 日收盘价进入支撑位附近（±threshold_pct%）的天数。"""
    if support is None:
        return 0
    count = 0
    for p in sh_series:
        if abs(p["close"] - support) / support * 100 <= threshold_pct:
            count += 1
    return count


def _rebound_signal(sh_series: list[dict]) -> tuple[bool, int]:
    """判断是否出现「连跌后转涨」的止跌信号。

    返回 (是否止跌, 转涨前连跌天数)。要求连跌 ≥2 天后最新一日收涨。
    """
    closes = [p["close"] for p in sh_series]
    if len(closes) < 4 or closes[-1] <= closes[-2]:
        return False, 0
    fall = 0
    for i in range(len(closes) - 2, 0, -1):
        if closes[i] < closes[i - 1]:
            fall += 1
        else:
            break
    return fall >= 2, fall


def _judge_signals(
    sh_series: list[dict], status: str,
    pressure_pct: float | None, support_pct: float | None,
    consecutive: int, support_touches: int,
) -> list[str]:
    """在主状态基础上生成精细化信号标签（下降中继/止跌/接近压力位/二次回踩等）。"""
    NEAR = 1.5  # 接近压力/支撑位的阈值（%）
    near_pressure = pressure_pct is not None and abs(pressure_pct) <= NEAR
    near_support = support_pct is not None and abs(support_pct) <= NEAR
    rebound, rebound_days = _rebound_signal(sh_series)

    signals: list[str] = []
    if status == "下降":
        if rebound:
            signals.append(f"连跌{rebound_days}天后转涨，现止跌信号")
        if near_support:
            if support_touches >= 2:
                signals.append("二次回踩支撑，防跌破")
            else:
                signals.append("首次回踩支撑，或有反抽")
        if near_pressure:
            signals.append("反抽接近压力位")
        if not signals:
            signals.append(f"下降中继，未见止跌（连跌{-consecutive}天）" if consecutive < 0 else "下降中继，未见止跌")
    elif status == "上升":
        if near_pressure:
            signals.append("接近压力位，关注突破/受阻")
        if near_support:
            signals.append("回踩支撑，上升途中正常回踩")
        if consecutive >= 3:
            signals.append(f"连涨{consecutive}天，趋势延续")
        if not signals:
            signals.append("上升中继")
    else:  # 震荡 / 数据不足
        if near_pressure:
            signals.append("震荡偏强，接近压力位")
        elif near_support:
            signals.append("震荡偏弱，接近支撑位")
        if not signals and status == "震荡":
            signals.append("区间震荡")
    return signals


def _turnover_style(total_turnover: int | None) -> tuple[str, str]:
    """按两市成交额分档市场风格，返回 (中文标签, 英文档位)。

    口径（用户给定）：≥2 万亿偏趋势票/大成交中军；<1.5 万亿偏投机（连板/抱团）；
    1.5~2 万亿为过渡中性。
    """
    if total_turnover is None:
        return "—", "unknown"
    yi = total_turnover / 1e8  # 亿
    if yi >= 20000:
        return "趋势票风格（大成交中军）", "trend"
    if yi >= 15000:
        return "中性（趋势/投机并存）", "neutral"
    return "投机风格（连板/抱团）", "speculative"


def build_us_analysis(us_market: dict | None) -> dict | None:
    """由美股快照计算美股走势与对 A 股的启示。

    输入 us_market = {"indexes":[...], "series":{code:[{date,close},...]}}。
    返回：
        {
            "indexes": [dict],        # 三大指数最新快照
            "latest_date": str,       # 美股最新交易日
            "consecutive": int,       # 道指连续涨跌天数（正涨负跌）
            "avg_chg": float|None,    # 三大指数平均涨跌幅 %
            "hint": str,              # 对 A 股的启示
        }
    """
    if not us_market:
        return None
    indexes = us_market.get("indexes") or []
    if not indexes:
        return None
    series = us_market.get("series") or {}

    # 用道琼斯序列判断连续涨跌（最代表性）
    dji = series.get("usDJI") or []
    consecutive = 0
    latest_date = None
    if len(dji) >= 2:
        closes = [p["close"] for p in dji]
        latest_date = dji[-1]["date"]
        direction = 1 if closes[-1] > closes[-2] else (-1 if closes[-1] < closes[-2] else 0)
        if direction != 0:
            count = 1
            for i in range(len(closes) - 2, 0, -1):
                d = 1 if closes[i] > closes[i - 1] else (-1 if closes[i] < closes[i - 1] else 0)
                if d == direction:
                    count += 1
                else:
                    break
            consecutive = direction * count
    elif dji:
        latest_date = dji[-1]["date"]

    chgs = [i.get("change_pct") for i in indexes if i.get("change_pct") is not None]
    avg_chg = sum(chgs) / len(chgs) if chgs else None

    hint = "美股平稳，外盘影响有限"
    if avg_chg is not None and avg_chg >= 1.0:
        hint = "美股大涨，或带动A股高开"
    elif avg_chg is not None and avg_chg <= -1.0:
        hint = "美股大跌，防A股跟跌"
    if consecutive <= -3:
        hint = f"美股连跌{-consecutive}天，防A股跟跌"
    elif consecutive >= 3:
        hint = f"美股连涨{consecutive}天，情绪偏暖"

    return {
        "indexes": indexes,
        "latest_date": latest_date,
        "consecutive": consecutive,
        "avg_chg": round(avg_chg, 2) if avg_chg is not None else None,
        "hint": hint,
    }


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

    pressure_pct = _pct_from(pressure)
    support_pct = _pct_from(support)
    consecutive = _consecutive_days(sh_series)
    support_touches = _support_touches(sh_series, support)
    signals = _judge_signals(
        sh_series, status, pressure_pct, support_pct, consecutive, support_touches,
    )
    turnover_style, turnover_level = _turnover_style(total_turnover)

    return {
        "date": latest_snap["date"],
        "indexes": latest_snap.get("indexes") or [],
        "total_turnover": total_turnover,
        "total_turnover_prev": total_turnover_prev,
        "turnover_series": turnover_series,
        "sh_series": sh_series,
        "status": status,
        "status_reason": reason,
        "signals": signals,            # 精细化信号标签（下降中继/止跌/接近压力位/二次回踩等）
        "consecutive": consecutive,    # 连涨正数 / 连跌负数
        "pressure": pressure,
        "support": support,
        "pressure_pct": pressure_pct,
        "support_pct": support_pct,
        "support_touches": support_touches,  # 支撑位回踩次数
        "turnover_style": turnover_style,    # 成交额风格标签
        "turnover_level": turnover_level,    # trend/neutral/speculative
        "ma5": ma5,
        "ma20": ma20,
    }
