"""区间涨幅排行榜指标层（纯函数，不碰真实接口）。

数据源为腾讯「全市场排行榜」（getBoardRankList，含 5/10/20/60 日区间涨跌幅字段），
其中 30 日涨跌幅由历史日 K 补算（腾讯排行榜无 30 日字段）。

口径：腾讯的 zdf_d5/d10/d20 为「近 N 个交易日」涨跌幅（用 N 个交易日前收盘价算），
30 日沿用同一口径（用 30 个交易日前收盘价算）。
"""

# 展示区间：天数 → 标签
_DAYS = [
    (5, "近5日"),
    (10, "近10日"),
    (20, "近20日"),
    (30, "近30日"),
]

# 腾讯排行榜字段 → 区间天数映射（30 日无字段，由历史 K 线补算）
_FIELD_BY_DAYS = {5: "chg5", 10: "chg10", 20: "chg20", 60: "chg60"}

# 次新判断阈值：上市不足该交易日数视为「新股/次新股」，剔除。
# 口径依据：深交所「深证次新股指数」= 上市 45 交易日~1 年；市场通用「次新股」= 上市不满 1 年。
# 1 年 ≈ 250 个交易日，故取 250。
MIN_LIST_DAYS = 250


def is_eligible_rank_stock(item: dict) -> bool:
    """过滤 ST/*ST 风险警示股、北交所、以及 N/C 前缀的上市初期新股。

    N=上市首日、C=上市第 2~5 日（交易所对上市初期股票的名称标记）。
    用名称前缀过滤可在历史 K 线获取失败时仍兜住极新股。
    北交所 code 为 bj9 前缀（非 sh/sz），按 code 前缀过滤排除；
    科创板 code 为 sh688 前缀（符合 sh），正常保留。
    """
    name = item.get("name") or ""
    code = item.get("code") or ""
    if "ST" in name.upper():
        return False
    if name.startswith("N") or name.startswith("C"):
        return False
    if not code.startswith(("sh", "sz")):
        return False
    return True


def filter_rank(rank: list[dict]) -> list[dict]:
    """过滤 ST/北交所，返回可用股票列表（保持原序）。"""
    return [r for r in rank if is_eligible_rank_stock(r)]


def pick_candidates(rank: list[dict], top_n: int = 30, factor: int = 3) -> list[str]:
    """确定候选池：5/10/20/60 日各前 top_n*factor 名的 code 并集。

    候选池用于查历史 K 线补算 30 日涨幅与判断次新，覆盖可能进入 30 日榜的股票。
    """
    codes: set[str] = set()
    for field in _FIELD_BY_DAYS.values():
        ranked = sorted(
            (r for r in rank if r.get(field) is not None),
            key=lambda r: r[field],
            reverse=True,
        )
        for r in ranked[: top_n * factor]:
            codes.add(r["code"])
    return list(codes)


def build_periods(rank: list[dict], chg30_map: dict, top_n: int = 30) -> list[dict]:
    """构建 5/10/20/30 日四个区间的前 top_n。

    rank 为已过滤 ST/北交所/次新的股票列表；chg30_map 为 {code: 30日涨幅}。
    返回 [{days, label, stocks:[{code,name,range_pct,chg}]}]。
    """
    periods = []
    for days, label in _DAYS:
        field = _FIELD_BY_DAYS.get(days)
        stocks = []
        for r in rank:
            if days == 30:
                range_pct = chg30_map.get(r["code"])
            else:
                range_pct = r.get(field)
            if range_pct is None:
                continue
            stocks.append({
                "code": r["code"],
                "name": r["name"],
                "range_pct": range_pct,
                "chg": r.get("chg"),
            })
        stocks.sort(key=lambda s: s["range_pct"], reverse=True)
        periods.append({"days": days, "label": label, "stocks": stocks[:top_n]})
    return periods


def chg30_from_kline(closes: list[dict], days: int = 30):
    """从收盘序列算「近 days 个交易日」涨跌幅；序列不足 days+1 条返回 None。

    closes 为 [{date, close}] 升序。
    """
    if len(closes) < days + 1:
        return None
    prev = closes[-days - 1]["close"]
    cur = closes[-1]["close"]
    if not prev or not cur:
        return None
    return round((cur - prev) / prev * 100, 2)


def classify_kline(kline_map: dict[str, list | None], min_days: int = 60) -> set[str]:
    """按 K 线结果区分「确认次新」与「获取失败」。

    kline_map: {code: closes}，closes 为 None 表示获取失败（网络异常/被限流），
    为 list 表示成功（次新/停牌会短于 min_days）。
    返回确认次新的 code 集合（有数据但不足 min_days 条，应从榜单剔除）；
    获取失败（None）的股票不在集合内 —— 应保留在 5/10/20 榜单，仅放弃 30 日补算。
    """
    return {
        code
        for code, closes in kline_map.items()
        if closes is not None and len(closes) < min_days
    }
