"""板块成分股聚合与核心票筛选的行为测试。"""

import unittest

from src.indicators.stocks import (
    _parse_board,
    collect_son_plates,
    filter_strong_plates,
    merge_stocks,
    pick_generals,
    pick_leaders,
)


class ParseBoardTest(unittest.TestCase):
    def test_first_board_is_one(self):
        self.assertEqual(_parse_board("首板"), 1)

    def test_n_lianban(self):
        self.assertEqual(_parse_board("3连板"), 3)
        self.assertEqual(_parse_board("8连板"), 8)

    def test_n_tian_m_ban(self):
        self.assertEqual(_parse_board("3天2板"), 2)

    def test_empty_is_zero(self):
        self.assertEqual(_parse_board(""), 0)
        self.assertEqual(_parse_board(None), 0)


class FilterStrongPlatesTest(unittest.TestCase):
    def test_keeps_strong_excludes_negative_and_bank(self):
        plates = [
            {"code": "1", "name": "芯片", "strength": 100},
            {"code": "2", "name": "银行", "strength": 90},
            {"code": "3", "name": "机器人", "strength": 50},
            {"code": "4", "name": "农业", "strength": -10},
        ]
        result = filter_strong_plates(plates, top_n=10)
        names = [p["name"] for p in result]
        self.assertEqual(names, ["芯片", "机器人"])

    def test_top_n_limit(self):
        plates = [
            {"code": str(i), "name": f"板块{i}", "strength": 100 - i}
            for i in range(10)
        ]
        result = filter_strong_plates(plates, top_n=3)
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]["name"], "板块0")


class MergeStocksTest(unittest.TestCase):
    def test_dedup_and_accumulate_plates(self):
        plate_stocks = {
            "芯片": [
                {"code": "000001", "name": "A"},
                {"code": "000002", "name": "B"},
            ],
            "机器人": [
                {"code": "000002", "name": "B"},
                {"code": "000003", "name": "C"},
            ],
        }
        result = merge_stocks(plate_stocks)
        by_code = {s["code"]: s for s in result}
        self.assertEqual(len(result), 3)
        self.assertEqual(by_code["000001"]["plates"], ["芯片"])
        self.assertEqual(sorted(by_code["000002"]["plates"]), ["机器人", "芯片"])
        self.assertEqual(by_code["000003"]["plates"], ["机器人"])


class PickLeadersTest(unittest.TestCase):
    def test_board_priority_then_lead_count_then_change(self):
        stocks = [
            {"code": "1", "board": "3连板", "lead_count": 2, "change_pct": 5.0},
            {"code": "2", "board": "首板", "lead_count": 5, "change_pct": 9.0},
            {"code": "3", "board": "", "lead_count": 3, "change_pct": 10.0},
            {"code": "4", "board": "3连板", "lead_count": 1, "change_pct": 3.0},
        ]
        result = pick_leaders(stocks, top_n=2)
        self.assertEqual([s["code"] for s in result], ["1", "4"])


class PickGeneralsTest(unittest.TestCase):
    def test_turnover_then_mv_then_main_net(self):
        stocks = [
            {"code": "1", "turnover": 100, "total_mv": "1000", "main_net": 10},
            {"code": "2", "turnover": 200, "total_mv": "500", "main_net": 5},
            {"code": "3", "turnover": 200, "total_mv": "800", "main_net": 0},
        ]
        result = pick_generals(stocks, top_n=2)
        self.assertEqual([s["code"] for s in result], ["3", "2"])

    def test_total_mv_string_is_sorted_numerically(self):
        stocks = [
            {"code": "a", "turnover": 0, "total_mv": "900", "main_net": 0},
            {"code": "b", "turnover": 0, "total_mv": "1000", "main_net": 0},
        ]
        result = pick_generals(stocks, top_n=1)
        self.assertEqual(result[0]["code"], "b")


class CollectSonPlatesTest(unittest.TestCase):
    class _FakeCollector:
        def __init__(self, mapping):
            self._mapping = mapping
            self.calls = []

        def fetch_son_plates(self, plate_id, date, latest=False):
            self.calls.append((plate_id, date, latest))
            return self._mapping.get(plate_id, [])

    def test_strong_filter_and_son_truncate_and_latest(self):
        plates = [
            {"code": "1", "name": "芯片", "strength": 100},
            {"code": "2", "name": "银行", "strength": 90},
            {"code": "3", "name": "机器人", "strength": 50},
            {"code": "4", "name": "农业", "strength": -10},
        ]
        sons = [
            {"code": f"s{i}", "name": f"细分{i}", "strength": 10 - i}
            for i in range(6)
        ]
        collector = self._FakeCollector({"1": sons})
        result = collect_son_plates(
            collector, "2026-11-23", plates, top_n=3, son_top_n=3, latest=True
        )
        # 排除银行与负强度，仅走强板块
        self.assertEqual([p["name"] for p in result], ["芯片", "机器人"])
        # 每板块细分截断到 son_top_n
        self.assertEqual(len(result[0]["sons"]), 3)
        self.assertEqual(result[0]["sons"][0]["name"], "细分0")
        # latest 透传给采集器
        self.assertTrue(collector.calls[0][2])

    def test_empty_son_is_kept(self):
        plates = [{"code": "1", "name": "芯片", "strength": 100}]
        collector = self._FakeCollector({"1": []})
        result = collect_son_plates(collector, "2026-11-23", plates, top_n=3)
        self.assertEqual(result[0]["sons"], [])


if __name__ == "__main__":
    unittest.main()
