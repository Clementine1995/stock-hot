"""大盘分析指标（两市成交额 / 上证状态 / 压力支撑位）的纯函数测试。"""

import unittest

from src.indicators.market import (
    _consecutive_days,
    _judge_signals,
    _judge_status,
    _ma,
    _rebound_signal,
    _sh_series,
    _support_touches,
    _turnover_series,
    _turnover_style,
    build_market_data,
    build_us_analysis,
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


def _sh(series):
    """构造上证序列 {date, close, change_pct}。"""
    return [{"date": f"2026-11-{i:02d}", "close": c, "change_pct": None}
            for i, c in enumerate(series, 1)]


class ConsecutiveDaysTest(unittest.TestCase):
    def test_three_up(self):
        self.assertEqual(_consecutive_days(_sh([3000, 3010, 3020, 3030])), 3)

    def test_one_down(self):
        self.assertEqual(_consecutive_days(_sh([2990, 3010, 3020, 3015])), -1)

    def test_five_down_then_up(self):
        # 连跌后转涨：最新一天涨，之前连跌
        self.assertEqual(_consecutive_days(_sh([3100, 3050, 3000, 2950, 2900, 2920])), 1)


class SupportTouchesTest(unittest.TestCase):
    def test_counts_touches(self):
        s = _sh([3000, 3010, 2995, 3005, 2998])
        # support=3000，阈值1.5%：2995/2998/3000/3005 都在 2955~3045 内 → 全部5次
        self.assertEqual(_support_touches(s, 3000), 5)

    def test_none_support(self):
        self.assertEqual(_support_touches(_sh([3000, 3010]), None), 0)


class ReboundSignalTest(unittest.TestCase):
    def test_rebound_after_two_falls(self):
        s = _sh([3100, 3050, 3000, 3020])  # 跌2天后转涨
        ok, days = _rebound_signal(s)
        self.assertTrue(ok)
        self.assertEqual(days, 2)

    def test_no_rebound_when_still_falling(self):
        s = _sh([3100, 3050, 3000, 2950])
        self.assertFalse(_rebound_signal(s)[0])


class JudgeSignalsTest(unittest.TestCase):
    def test_downtrend_first_support_touch(self):
        # 一路下跌（最后一天仍跌，无止跌信号），接近支撑位首次触及
        s = _sh([3200, 3150, 3100, 3050, 3000, 2950, 2900, 2890])
        sig = _judge_signals(s, "下降", None, 0.2, -3, 1)
        self.assertTrue(any("首次回踩支撑" in x for x in sig))

    def test_downtrend_second_support_touch(self):
        s = _sh([3200, 3150, 3100, 3050, 3000, 2950, 2900, 2890])
        sig = _judge_signals(s, "下降", None, 0.2, -3, 2)
        self.assertTrue(any("二次回踩支撑" in x for x in sig))

    def test_downtrend_rebound(self):
        s = _sh([3200, 3150, 3100, 3050, 3060])  # 连跌3天后转涨
        sig = _judge_signals(s, "下降", None, None, -3, 1)
        self.assertTrue(any("止跌" in x for x in sig))

    def test_downtrend_no_signal(self):
        s = _sh([3200, 3150, 3100, 3050, 3000, 2950])
        sig = _judge_signals(s, "下降", -10.0, 5.0, -3, 1)
        self.assertTrue(any("下降中继" in x for x in sig))

    def test_uptrend_near_pressure(self):
        s = _sh([3000, 3010, 3020, 3030, 3040, 3050])
        sig = _judge_signals(s, "上升", 0.5, None, 3, 0)
        self.assertTrue(any("压力位" in x for x in sig))


class TurnoverStyleTest(unittest.TestCase):
    def test_trend_above_2trillion(self):
        style, level = _turnover_style(21000 * 1e8)
        self.assertEqual(level, "trend")
        self.assertIn("趋势票", style)

    def test_neutral_between(self):
        _, level = _turnover_style(16000 * 1e8)
        self.assertEqual(level, "neutral")

    def test_speculative_below_1_5trillion(self):
        style, level = _turnover_style(13000 * 1e8)
        self.assertEqual(level, "speculative")
        self.assertIn("投机", style)

    def test_none(self):
        style, level = _turnover_style(None)
        self.assertEqual(level, "unknown")


class UsAnalysisTest(unittest.TestCase):
    def test_three_up_hint(self):
        us = {
            "indexes": [{"code": ".DJI", "name": "道琼斯", "change_pct": 0.5}],
            "series": {"usDJI": [
                {"date": "2026-11-20", "close": 100},
                {"date": "2026-11-21", "close": 101},
                {"date": "2026-11-22", "close": 102},
                {"date": "2026-11-23", "close": 103},
            ]},
        }
        a = build_us_analysis(us)
        self.assertEqual(a["consecutive"], 3)
        self.assertIn("连涨3天", a["hint"])

    def test_big_drop_hint(self):
        us = {
            "indexes": [{"code": ".DJI", "name": "道琼斯", "change_pct": -1.5}],
            "series": {"usDJI": [{"date": "2026-11-23", "close": 100}]},
        }
        a = build_us_analysis(us)
        self.assertIn("大跌", a["hint"])

    def test_empty(self):
        self.assertIsNone(build_us_analysis(None))
        self.assertIsNone(build_us_analysis({"indexes": []}))


if __name__ == "__main__":
    unittest.main()
