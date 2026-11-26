"""本地快照读写。

数据目录 data/（项目内），按交易日存 JSON 快照，作为后续指标计算与渲染的唯一数据来源。
两类快照：
- snapshot-YYYY-MM-DD.json：板块强度排名 + 市场情绪（历史情绪不可回查，只能每天累积）
- stocks-YYYY-MM-DD.json：板块成分股（走强板块，支持历史回查）
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 北京时间（Asia/Shanghai 无夏令时，恒为 UTC+8）
_SHANGHAI_TZ = timezone(timedelta(hours=8))

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"

# 各类快照在磁盘上最多保留的交易日数（超出自动清理；data/ 为可再生派生数据）
_MAX_SNAPSHOT_DAYS = 15

# 按交易日命名的快照文件前缀，统一参与裁剪（保留 _MAX_SNAPSHOT_DAYS 个交易日）
_SNAPSHOT_PREFIXES = (
    "snapshot-",   # 板块强度排名 + 市场情绪
    "stocks-",     # 板块成分股
    "ladder-",     # 连板梯队
    "abnormal-",   # 严重异动（偏离值预警）
    "monitor-",    # 严重异动监控期（同花顺）
    "son-",        # 强题材细分
    "limit-performance-",  # 涨停表现（涨停/跌停/封板率）
)

# 大盘指数快照单独保留更长窗口：MA20 与「近20日高低点」需要 ≥20 个交易日
_INDEX_PREFIX = "index-"
_INDEX_MAX_DAYS = 30


def prune_snapshots(keep: int = _MAX_SNAPSHOT_DAYS) -> int:
    """删除 data/ 下超过最近 keep 个交易日的旧快照，返回删除的文件总数。

    覆盖按交易日命名的快照（见 _SNAPSHOT_PREFIXES，保留 keep 个）；大盘指数快照
    （index-*）单独保留 _INDEX_MAX_DAYS 个。文件名按日期字典序升序，保留最近的、
    删除更早的。data/ 为可再生派生数据（backfill / 刷新可重拉），删除低风险。
    """
    removed = 0
    for prefix in _SNAPSHOT_PREFIXES:
        files = sorted(DATA_DIR.glob(f"{prefix}*.json"))
        if len(files) > keep:
            for path in files[:-keep]:
                path.unlink()
                removed += 1
    index_files = sorted(DATA_DIR.glob(f"{_INDEX_PREFIX}*.json"))
    if len(index_files) > _INDEX_MAX_DAYS:
        for path in index_files[:-_INDEX_MAX_DAYS]:
            path.unlink()
            removed += 1
    return removed


def snapshot_path(date: str) -> Path:
    """返回某交易日快照文件路径。"""
    return DATA_DIR / f"snapshot-{date}.json"


def save_snapshot(date: str, plates: list[dict], mood: dict) -> Path:
    """把某交易日的板块排名与市场情绪落成一份 JSON 快照，返回文件路径。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = {
        "date": date,
        "collected_at": datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds"),
        "plates": plates,
        "mood": mood,
    }
    path = snapshot_path(date)
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_snapshot(date: str) -> dict:
    """读取某交易日快照；不存在时抛出 FileNotFoundError。"""
    path = snapshot_path(date)
    return json.loads(path.read_text(encoding="utf-8"))


def load_all_snapshots() -> list[dict]:
    """读取 data/ 下全部快照，按日期升序返回。"""
    snapshots = []
    for path in sorted(DATA_DIR.glob("snapshot-*.json")):
        snapshots.append(json.loads(path.read_text(encoding="utf-8")))
    snapshots.sort(key=lambda s: s["date"])
    return snapshots


def stocks_path(date: str) -> Path:
    """返回某交易日成分股快照文件路径。"""
    return DATA_DIR / f"stocks-{date}.json"


def save_stocks(date: str, stocks: list[dict]) -> Path:
    """把某交易日的成分股列表落成 JSON 快照，返回文件路径。

    stocks 为已按股票代码去重、且每项含 plates（所属板块名列表）的列表，
    去重与聚合逻辑在指标层（indicators/stocks.py）完成，本函数只负责落盘。
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = {
        "date": date,
        "collected_at": datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds"),
        "stocks": stocks,
    }
    path = stocks_path(date)
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_stocks(date: str) -> dict:
    """读取某交易日成分股快照；不存在时抛出 FileNotFoundError。"""
    path = stocks_path(date)
    return json.loads(path.read_text(encoding="utf-8"))


def load_all_stocks() -> list[dict]:
    """读取 data/ 下全部成分股快照，按日期升序返回。"""
    snapshots = []
    for path in sorted(DATA_DIR.glob("stocks-*.json")):
        snapshots.append(json.loads(path.read_text(encoding="utf-8")))
    snapshots.sort(key=lambda s: s["date"])
    return snapshots


def ladder_path(date: str) -> Path:
    """返回某交易日连板梯队快照文件路径。"""
    return DATA_DIR / f"ladder-{date}.json"


def save_ladder(date: str, ladder_data: dict) -> Path:
    """把某交易日的连板梯队落成 JSON 快照，返回文件路径。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = dict(ladder_data)
    snapshot["date"] = date
    snapshot["collected_at"] = datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds")
    path = ladder_path(date)
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_all_ladders() -> list[dict]:
    """读取 data/ 下全部连板梯队快照，按日期升序返回。"""
    ladders = []
    for path in sorted(DATA_DIR.glob("ladder-*.json")):
        ladders.append(json.loads(path.read_text(encoding="utf-8")))
    ladders.sort(key=lambda s: s["date"])
    return ladders


def abnormal_path(date: str) -> Path:
    """返回某交易日严重异动快照文件路径。"""
    return DATA_DIR / f"abnormal-{date}.json"


def save_abnormal(date: str, abnormal_data: dict) -> Path:
    """把某交易日的严重异动（偏离值预警）落成 JSON 快照，返回文件路径。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = dict(abnormal_data)
    snapshot["date"] = date
    snapshot["collected_at"] = datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds")
    path = abnormal_path(date)
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_all_abnormals() -> list[dict]:
    """读取 data/ 下全部严重异动快照，按日期升序返回。"""
    abnormals = []
    for path in sorted(DATA_DIR.glob("abnormal-*.json")):
        abnormals.append(json.loads(path.read_text(encoding="utf-8")))
    abnormals.sort(key=lambda s: s["date"])
    return abnormals


def monitor_path(date: str) -> Path:
    """返回某刷新日严重异动监控快照文件路径。"""
    return DATA_DIR / f"monitor-{date}.json"


def save_monitor(date: str, monitor_data: dict) -> Path:
    """把严重异动监控（同花顺，含监控起止日期）落成 JSON 快照，返回文件路径。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = dict(monitor_data)
    snapshot["date"] = date
    snapshot["collected_at"] = datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds")
    path = monitor_path(date)
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_all_monitors() -> list[dict]:
    """读取 data/ 下全部严重异动监控快照，按日期升序返回。"""
    monitors = []
    for path in sorted(DATA_DIR.glob("monitor-*.json")):
        monitors.append(json.loads(path.read_text(encoding="utf-8")))
    monitors.sort(key=lambda s: s["date"])
    return monitors


def son_path(date: str) -> Path:
    """返回某交易日强题材细分快照文件路径。"""
    return DATA_DIR / f"son-{date}.json"


def save_son_plates(date: str, son_data: dict) -> Path:
    """把某交易日的强题材细分落成 JSON 快照，返回文件路径。

    son_data 为 {"plates": [{code,name,strength,sons:[{code,name,strength},...]}, ...]}。
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = dict(son_data)
    snapshot["date"] = date
    snapshot["collected_at"] = datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds")
    path = son_path(date)
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_all_son_plates() -> list[dict]:
    """读取 data/ 下全部强题材细分快照，按日期升序返回。"""
    sons = []
    for path in sorted(DATA_DIR.glob("son-*.json")):
        sons.append(json.loads(path.read_text(encoding="utf-8")))
    sons.sort(key=lambda s: s["date"])
    return sons


def limit_performance_path(date: str) -> Path:
    """返回某交易日涨停表现快照文件路径。"""
    return DATA_DIR / f"limit-performance-{date}.json"


def save_limit_performance(date: str, performance: dict) -> Path:
    """把某交易日的涨停表现落成 JSON 快照，返回文件路径。

    performance 为 {"today": {...}, "yesterday": {...}}，各含 limit_up/limit_down/seal_rate。
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = dict(performance)
    snapshot["date"] = date
    snapshot["collected_at"] = datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds")
    path = limit_performance_path(date)
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_all_limit_performances() -> list[dict]:
    """读取 data/ 下全部涨停表现快照，按日期升序返回。"""
    performances = []
    for path in sorted(DATA_DIR.glob("limit-performance-*.json")):
        performances.append(json.loads(path.read_text(encoding="utf-8")))
    performances.sort(key=lambda s: s["date"])
    return performances


def index_path(date: str) -> Path:
    """返回某交易日大盘指数快照文件路径。"""
    return DATA_DIR / f"index-{date}.json"


def save_index(date: str, indexes: list[dict]) -> Path:
    """把某交易日四大指数行情落成 JSON 快照，返回文件路径。

    indexes 为 [{"code","name","last","change_pct","change_amount","turnover"}, ...]。
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = {
        "date": date,
        "collected_at": datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds"),
        "indexes": indexes,
    }
    path = index_path(date)
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_all_indexes() -> list[dict]:
    """读取 data/ 下全部大盘指数快照，按日期升序返回。"""
    snapshots = []
    for path in sorted(DATA_DIR.glob("index-*.json")):
        snapshots.append(json.loads(path.read_text(encoding="utf-8")))
    snapshots.sort(key=lambda s: s["date"])
    return snapshots


def us_market_path() -> Path:
    """返回美股快照文件路径（单文件，覆盖式）。"""
    return DATA_DIR / "us-market.json"


def save_us_market(data: dict) -> Path:
    """把美股三大指数快照 + 历史序列落成单文件 JSON（覆盖式），返回文件路径。

    data 为 {"indexes":[...], "series":{code:[{date,close},...]}}。美股历史序列
    每次刷新直接从腾讯接口拉全量，无需按交易日累积，故用单文件覆盖。
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = dict(data)
    snapshot["collected_at"] = datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds")
    path = us_market_path()
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_us_market() -> dict | None:
    """读取美股快照；文件不存在时返回 None。"""
    path = us_market_path()
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def range_rank_path() -> Path:
    """返回区间涨幅排行快照文件路径（单文件，覆盖式）。"""
    return DATA_DIR / "range-rank.json"


def save_range_rank(data: dict) -> Path:
    """把区间涨幅排行（5/10/20/30 日各前 30）落成单文件 JSON（覆盖式），返回文件路径。

    data 为 {"date", "periods":[{days,label,stocks:[{code,name,range_pct,chg}]}]}。
    排行是「当前」快照，每次刷新直接重建，无需按交易日累积，故用单文件覆盖。
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    snapshot = dict(data)
    snapshot["collected_at"] = datetime.now(_SHANGHAI_TZ).isoformat(timespec="seconds")
    path = range_rank_path()
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_range_rank() -> dict | None:
    """读取区间涨幅排行快照；文件不存在时返回 None。"""
    path = range_rank_path()
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
