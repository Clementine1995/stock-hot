"""开盘啦采集器纯函数的单测（不碰真实接口）。"""

import unittest

from src.collectors.kaipanla import _is_eligible_abnormal_stock


class IsEligibleAbnormalStockTest(unittest.TestCase):
    def test_normal_a_stock_kept(self):
        self.assertTrue(_is_eligible_abnormal_stock("002771", "真视通"))
        self.assertTrue(_is_eligible_abnormal_stock("603324", "盛剑科技"))
        self.assertTrue(_is_eligible_abnormal_stock("301313", "凡拓数创"))
        self.assertTrue(_is_eligible_abnormal_stock("688836", "宇树科技-W"))

    def test_st_removed(self):
        self.assertFalse(_is_eligible_abnormal_stock("301030", "*ST仕净"))
        self.assertFalse(_is_eligible_abnormal_stock("600000", "ST某某"))
        self.assertFalse(_is_eligible_abnormal_stock("600000", "SST某某"))

    def test_convertible_bond_removed(self):
        # 可转债代码（110/113/123 等开头）
        self.assertFalse(_is_eligible_abnormal_stock("123273", "三江转债"))
        self.assertFalse(_is_eligible_abnormal_stock("110000", "某某转债"))

    def test_bse_removed(self):
        # 北交所代码（4/8/92 开头）
        self.assertFalse(_is_eligible_abnormal_stock("830000", "某某"))
        self.assertFalse(_is_eligible_abnormal_stock("430000", "某某"))

    def test_none_code_removed(self):
        self.assertFalse(_is_eligible_abnormal_stock(None, "某某"))
        self.assertFalse(_is_eligible_abnormal_stock("", "某某"))


if __name__ == "__main__":
    unittest.main()
