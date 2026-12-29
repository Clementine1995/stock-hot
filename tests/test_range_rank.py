"""区间涨幅排行榜指标层单测（纯函数，不碰真实接口）。"""

import unittest

from src.indicators.range_rank import (
    build_periods,
    chg30_from_kline,
    classify_kline,
    filter_rank,
    is_eligible_rank_stock,
    pick_candidates,
)


def _stock(code, name, chg5=None, chg10=None, chg20=None, chg60=None, chg=None):
    return {
        "code": code, "name": name,
        "chg": chg, "chg5": chg5, "chg10": chg10, "chg20": chg20, "chg60": chg60,
    }


class IsEligibleTest(unittest.TestCase):
    def test_normal_kept(self):
        self.assertTrue(is_eligible_rank_stock(_stock("sh600519", "贵州茅台")))

    def test_st_removed(self):
        self.assertFalse(is_eligible_rank_stock(_stock("sh600000", "ST某某")))
        self.assertFalse(is_eligible_rank_stock(_stock("sz000001", "*ST某某")))

    def test_bse_removed(self):
        self.assertFalse(is_eligible_rank_stock(_stock("bj430000", "某某")))
        self.assertFalse(is_eligible_rank_stock(_stock("bj920045", "某某")))
        self.assertFalse(is_eligible_rank_stock(_stock("832000", "某某")))

    def test_kcb_kept(self):
        # 科创板 sh688 是正常 A 股，必须保留（此前漏加 _appver 导致整体缺失）
        self.assertTrue(is_eligible_rank_stock(_stock("sh688489", "三未信安")))
        self.assertTrue(is_eligible_rank_stock(_stock("sh688256", "寒武纪")))

    def test_nc_prefix_new_stock_removed(self):
        # N=上市首日、C=上市第2~5日，即使 K 线获取失败也应剔除
        self.assertFalse(is_eligible_rank_stock(_stock("sz301500", "N某新")))
        self.assertFalse(is_eligible_rank_stock(_stock("sz301500", "C猎奇智能")))


class FilterRankTest(unittest.TestCase):
    def test_filters_st_and_bse(self):
        rank = [
            _stock("sh600519", "贵州茅台"),
            _stock("sh600000", "ST某某"),
            _stock("bj430000", "北交所"),
        ]
        self.assertEqual([r["name"] for r in filter_rank(rank)], ["贵州茅台"])


class PickCandidatesTest(unittest.TestCase):
    def test_union_of_top_across_periods(self):
        rank = [
            _stock("a", "A", chg5=50, chg10=1, chg20=1, chg60=1),
            _stock("b", "B", chg5=1, chg10=60, chg20=1, chg60=1),
            _stock("c", "C", chg5=1, chg10=1, chg20=70, chg60=1),
            _stock("d", "D", chg5=1, chg10=1, chg20=1, chg60=80),
            _stock("e", "E", chg5=1, chg10=1, chg20=1, chg60=1),
        ]
        cands = pick_candidates(rank, top_n=1, factor=1)
        self.assertEqual(set(cands), {"a", "b", "c", "d"})


class BuildPeriodsTest(unittest.TestCase):
    def test_builds_four_periods_sorted_desc(self):
        rank = [
            _stock("a", "A", chg5=30, chg10=20, chg20=10, chg=1),
            _stock("b", "B", chg5=10, chg10=40, chg20=20, chg=2),
            _stock("c", "C", chg5=20, chg10=10, chg20=50, chg=3),
        ]
        chg30 = {"a": 15.0, "b": 25.0, "c": 5.0}
        periods = build_periods(rank, chg30, top_n=2)
        self.assertEqual([p["days"] for p in periods], [5, 10, 20, 30])
        by_days = {p["days"]: p["stocks"] for p in periods}
        # 5日榜：a(30) > c(20)
        self.assertEqual([s["code"] for s in by_days[5]], ["a", "c"])
        # 30日榜：b(25) > a(15)
        self.assertEqual([s["code"] for s in by_days[30]], ["b", "a"])

    def test_missing_range_pct_skipped(self):
        rank = [
            _stock("a", "A", chg5=30),
            _stock("b", "B", chg5=None),
        ]
        periods = build_periods(rank, {}, top_n=5)
        self.assertEqual([s["code"] for s in periods[0]["stocks"]], ["a"])


class Chg30FromKlineTest(unittest.TestCase):
    def test_computes_range_pct(self):
        closes = [{"date": f"d{i}", "close": float(i)} for i in range(1, 32)]
        # 最新 31.0，30 个交易日前 1.0 → +3000%
        self.assertAlmostEqual(chg30_from_kline(closes, days=30), 3000.0, places=1)

    def test_insufficient_returns_none(self):
        closes = [{"date": f"d{i}", "close": float(i)} for i in range(1, 30)]
        self.assertIsNone(chg30_from_kline(closes, days=30))


class ClassifyKlineTest(unittest.TestCase):
    def _closes(self, n):
        return [{"date": f"d{i}", "close": float(i)} for i in range(n)]

    def test_failed_fetch_is_not_new(self):
        # None（获取失败）不应被当作次新剔除，避免误删前 90 名导致榜单错位
        kline_map = {"a": None, "b": self._closes(60)}
        self.assertEqual(classify_kline(kline_map, min_days=60), set())

    def test_short_list_is_new(self):
        # 有数据但不足 60 条 = 确认次新，应剔除
        kline_map = {"a": self._closes(10), "b": self._closes(60)}
        self.assertEqual(classify_kline(kline_map, min_days=60), {"a"})

    def test_mixed(self):
        kline_map = {
            "new": self._closes(5),      # 次新 → 剔除
            "ok": self._closes(61),      # 正常 → 保留
            "failed": None,              # 获取失败 → 保留
        }
        self.assertEqual(classify_kline(kline_map, min_days=60), {"new"})


if __name__ == "__main__":
    unittest.main()
