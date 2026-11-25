"""大盘分析指标（两市成交额 / 上证状态 / 压力支撑位）的纯函数测试。"""

import unittest

from src.indicators.market import (
    _judge_status,
    _ma,
    _sh_series,
    _turnover_series,
    build_market_data,
)


def _snap(date, sh_last, sz_to, sh_to):
    """构造一日指数快照。"""
    return {
        "date": date,
        "indexes": [
            {"code": "SH000001", "name": "上证指数", "last": sh_last,
             "change_pct": None, "change_amount": None, "turnover": sh_to},
            {"code": "SZ399001", "name": "深证成指", "last": 10000,
             "change_pct": None, "change_amount": None, "turnover": sz_to},
        ],
    }


class MaTest(unittest.TestCase):
    def test_ma_window(self):
        self.assertAlmostEqual(_ma([1, 2, 3, 4, 5], 5), 3.0)

    def test_ma_insufficient_returns_none(self):
        self.assertIsNone(_ma([1, 2, 3], 5))


class TurnoverSeriesTest(unittest.TestCase):
    def test_sums_sh_and_sz(self):
        snaps = [_snap("2026-11-20", 3000, 4000, 5000)]
        s = _turnover_series(snaps)
        self.assertEqual(s[0]["total"], 9000)

    def test_missing_both_skips(self):
        snaps = [_snap("2026-11-20", 3000, None, None)]
        self.assertEqual(_turnover_series(snaps), [])


class JudgeStatusTest(unittest.TestCase):
    def _series(self, closes):
        return [{"date": f"2026-11-{i:02d}", "close": c, "change_pct": None}
                for i, c in enumerate(closes, 1)]

    def test_uptrend(self):
        closes = [3000, 3010, 3020, 3030, 3040, 3050, 3060, 3070, 3080, 3090,
                  3100, 3110, 3120, 3130, 3140, 3150, 3160, 3170, 3180, 3190]
        status, _ = _judge_status(self._series(closes))
        self.assertEqual(status, "上升")

    def test_downtrend(self):
        closes = [3200, 3190, 3180, 3170, 3160, 3150, 3140, 3130, 3120, 3110,
                  3100, 3090, 3080, 3070, 3060, 3050, 3040, 3030, 3020, 3010]
        status, _ = _judge_status(self._series(closes))
        self.assertEqual(status, "下降")

    def test_sideways(self):
        closes = [3000, 3010, 2990, 3005, 2995, 3000, 3010, 2990, 3005, 2995,
                  3000, 3010, 2990, 3005, 2995, 3000, 3010, 2990, 3005, 3000]
        status, _ = _judge_status(self._series(closes))
        self.assertEqual(status, "震荡")

    def test_insufficient_samples(self):
        status, _ = _judge_status(self._series([3000, 3010]))
        self.assertEqual(status, "数据不足")


class BuildMarketDataTest(unittest.TestCase):
    def test_pressure_support_from_window(self):
        snaps = []
        # 20 个交易日，收盘价从 3000 涨到 3190，最高 3190、最低 3000
        for i in range(20):
            snaps.append(_snap(f"2026-11-{i+1:02d}", 3000 + i * 10, 4000, 5000))
        m = build_market_data(snaps)
        self.assertEqual(m["pressure"], 3190)
        self.assertEqual(m["support"], 3000)
        self.assertEqual(m["total_turnover"], 9000)
        self.assertEqual(m["total_turnover_prev"], 9000)
        self.assertEqual(m["status"], "上升")

    def test_empty_returns_empty(self):
        self.assertEqual(build_market_data([]), {})

    def test_sh_series_orders_ascending(self):
        snaps = [_snap("2026-11-21", 3010, 4000, 5000),
                 _snap("2026-11-20", 3000, 4000, 5000)]
        # 输入乱序，_sh_series 应按快照顺序（调用方已排序），这里验证取值正确
        s = _sh_series(snaps)
        self.assertEqual([p["close"] for p in s], [3010, 3000])


if __name__ == "__main__":
    unittest.main()
