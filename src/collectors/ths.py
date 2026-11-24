"""同花顺官方金融数据 API 采集器。

数据来源：同花顺 Financial-API（https://fuyao.aicubes.cn），官方 A 股数据服务。
身份核验：TLS 证书签给 *.10jqka.com.cn、npm 发布者邮箱挂 myhexin.com（同花顺主域名/企业域名）。

接口 abnormal-monitor-list 返回「严重异动与重点监控」记录，含监控起止日期
（start_date_ms / end_date_ms，结束日期可为空；monitor_type 1/2=严重异动，其它=重点监控）。

需要 API Key（免费申请），配置在项目根 config.local.json 的 ths.api_key 字段（不入库）。
依赖仅 Python 标准库。
"""

import gzip
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import request
from urllib.parse import urlencode

_SHANGHAI_TZ = timezone(timedelta(hours=8))

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_CONFIG_PATH = _PROJECT_ROOT / "config.local.json"

_BASE_URL = "https://fuyao.aicubes.cn"
_MONITOR_PATH = "/api/a-share/special-data/abnormal-monitor-list"
_LIMIT_UP_POOL_PATH = "/api/a-share/special-data/limit-up-pool"
_LIMIT_DOWN_POOL_PATH = "/api/a-share/special-data/limit-down-pool"
_LIMIT_BREAK_POOL_PATH = "/api/a-share/special-data/limit-break-pool"
_HOT_STOCK_LIST_PATH = "/api/a-share/special-data/hot-stock-list"


def _date_to_ms(date_str: str) -> int:
    """YYYY-MM-DD 转上海时区零点毫秒时间戳。"""
    return int(
        datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=_SHANGHAI_TZ).timestamp() * 1000
    )


def load_ths_api_key() -> str:
    """读取同花顺 API Key；文件不存在或无 key 时返回空字符串。"""
    if not _CONFIG_PATH.exists():
        return ""
    try:
        user = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return ""
    ths = user.get("ths") or {}
    key = ths.get("api_key") or ""
    return key.strip() if isinstance(key, str) else ""


def _ms_to_date(ms) -> str | None:
    """毫秒时间戳转 YYYY-MM-DD（Asia/Shanghai）；None/0/非法值返回 None。"""
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=_SHANGHAI_TZ).strftime("%Y-%m-%d")
    except (ValueError, OSError, OverflowError):
        return None


class ThsCollector:
    """同花顺官方金融数据采集器（目前仅用异常监控接口）。"""

    name = "ths"

    def __init__(self, api_key: str = "", timeout: float = 30.0):
        self._api_key = api_key
        self._timeout = timeout

    def _get(self, path: str, params: dict) -> dict:
        url = _BASE_URL + path + "?" + urlencode(params)
        req = request.Request(url, headers={"X-api-key": self._api_key})
        with request.urlopen(req, timeout=self._timeout) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))

    def fetch_abnormal_monitor(self, state: str = "current") -> dict:
        """拉取严重异动/重点监控记录（分页拉全量）。

        返回结构：
            {
                "state": state,
                "items": [
                    {"code","name","thscode","start_date","end_date",
                     "monitor_type","monitor_label"},
                    ...
                ],
            }
        """
        items = []
        page = 1
        while True:
            payload = self._get(_MONITOR_PATH, {"state": state, "page": page, "size": 30})
            if payload.get("code") != 0:
                raise RuntimeError(
                    f"abnormal-monitor-list 返回错误: code={payload.get('code')} message={payload.get('message')}"
                )
            data = payload.get("data") or {}
            batch = data.get("item") or []
            for it in batch:
                thscode = it.get("thscode")
                code = None
                if isinstance(thscode, str) and "." in thscode:
                    code = thscode.split(".")[0]
                items.append({
                    "code": code,
                    "name": it.get("name"),
                    "thscode": thscode,
                    "start_date": _ms_to_date(it.get("start_date_ms")),
                    "end_date": _ms_to_date(it.get("end_date_ms")),
                    "monitor_type": it.get("monitor_type"),
                    "monitor_label": it.get("monitor_label"),
                })
            pagination = data.get("pagination") or {}
            if not pagination.get("has_next"):
                break
            page += 1
        return {"state": state, "items": items}

    def fetch_hot_stock_list(self, limit: int = 30) -> list[dict]:
        """拉取同花顺热股榜单（近期强势/热门个股）。

        返回按热度排名升序的个股列表，每项：
            {"code","name","rank","heat","rank_change"}
        heat 为热度值原始字符串，rank_change 为排名变化（正=上升）。
        """
        payload = self._get(_HOT_STOCK_LIST_PATH, {"period": "day", "limit": limit})
        if payload.get("code") != 0:
            raise RuntimeError(
                f"hot-stock-list 返回错误: code={payload.get('code')} message={payload.get('message')}"
            )
        items = (payload.get("data") or {}).get("item") or []
        result = []
        for it in items:
            thscode = it.get("thscode") or ""
            code = thscode.split(".")[0] if "." in thscode else it.get("ticker")
            result.append({
                "code": code,
                "name": it.get("name"),
                "rank": it.get("rank"),
                "heat": it.get("heat"),
                "rank_change": it.get("rank_change"),
            })
        return result

    def fetch_limit_stats(self, date_str: str) -> dict:
        """拉取指定交易日的涨停/跌停/炸板统计与封板率。

        date_str 格式 YYYY-MM-DD。涨停/跌停/炸板分别取 limit-up-pool /
        limit-down-pool / limit-break-pool 的 pagination.total；封板率 =
        涨停数 / (涨停数 + 炸板数)。炸板数缺失或分母为 0 时 seal_rate 为 None。
        """
        date_ms = _date_to_ms(date_str)

        def _total(path: str):
            payload = self._get(path, {"date_ms": date_ms, "page": 1, "size": 1})
            if payload.get("code") != 0:
                raise RuntimeError(
                    f"{path} 返回错误: code={payload.get('code')} message={payload.get('message')}"
                )
            pag = (payload.get("data") or {}).get("pagination") or {}
            return pag.get("total")

        limit_up = _total(_LIMIT_UP_POOL_PATH)
        limit_down = _total(_LIMIT_DOWN_POOL_PATH)
        break_count = _total(_LIMIT_BREAK_POOL_PATH)

        seal_rate = None
        try:
            denominator = int(limit_up) + int(break_count)
            if denominator > 0:
                seal_rate = round(int(limit_up) / denominator, 4)
        except (TypeError, ValueError):
            seal_rate = None

        return {
            "limit_up": limit_up,
            "limit_down": limit_down,
            "break_count": break_count,
            "seal_rate": seal_rate,
        }
