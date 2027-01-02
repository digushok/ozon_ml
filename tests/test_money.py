"""Кто платит скидку и деньги за штуку (1.0.0)."""
import datetime
import json
import sqlite3
import unittest
from contextlib import closing

import demo
import features
import money

TODAY = datetime.date(2026, 12, 9)
FULL = dict(share=100., commission=20., logistics=100., cost=None)


class MoneyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = sqlite3.connect(":memory:")
        demo.generate(cls.src, TODAY)

    @classmethod
    def tearDownClass(cls):
        cls.src.close()

    def rows(self, src):
        with closing(sqlite3.connect(":memory:")) as db:
            money.run(db, src, 1, TODAY)
            return {(s, k): json.loads(d) for s, k, d in db.execute("SELECT shop,sku,data FROM ml_money")}

    def test_share_commission_logistics(self):
        r = self.rows(self.src)
        a, b = r[("Северный", "201")], r[("Северный", "203")]
        self.assertAlmostEqual(a["share"], 100, 4)
        self.assertAlmostEqual(b["share"], 90, 4)
        self.assertAlmostEqual(a["commission"], 19, 4)
        self.assertAlmostEqual(a["logistics"], 95, 4)
        self.assertEqual((a["cost"], r[("Северный", "202")]["cost"]), (1500, None))
        self.assertTrue(90 < r[("Северный", "")]["share"] < 100)

    def test_cost_by_supply_prices(self):
        """Цены поставок из «Статистики» главнее вписанной там же себестоимости."""
        with closing(sqlite3.connect(":memory:")) as src:
            self.src.backup(src)
            src.execute("CREATE TABLE dim_cost_lot (shop TEXT, sku INTEGER, cost REAL)")
            src.execute("INSERT INTO dim_cost_lot VALUES ('Северный', 201, 1700)")
            self.assertEqual(self.rows(src)[("Северный", "201")]["cost"], 1700)

    def test_returned_order_is_skipped(self):
        with closing(sqlite3.connect(":memory:")) as src:
            self.src.backup(src)
            n = self.rows(src)[("Северный", "201")]["units"]
            unit = src.execute("""SELECT unit_number FROM hist_accrual WHERE shop='Северный' AND sku=201
                                  AND kind='sale_price' ORDER BY date_msk DESC LIMIT 1""").fetchone()[0]
            src.execute("""INSERT INTO hist_accrual SELECT shop,date_msk,accrual_id+1000000,unit_number,sku,quantity,line,
                           kind,-amount FROM hist_accrual WHERE shop='Северный' AND unit_number=?""", (unit,))
            self.assertEqual(self.rows(src)[("Северный", "201")]["units"], n-1)

    def test_no_accruals_table(self):
        with closing(sqlite3.connect(":memory:")) as src:
            self.assertEqual(self.rows(src), {})

    def test_compare(self):
        # Скидка возмещена полностью: рост скидки сам по себе денег продавца не меняет.
        self.assertAlmostEqual(money.receive(FULL, 1000, 30), money.receive(FULL, 1000, 40))
        c = money.compare(FULL, 1000, 30, 900, 33)
        self.assertAlmostEqual(c["now"], 700)
        self.assertAlmostEqual(c["then"], 620)
        self.assertAlmostEqual(c["need"], 100*(700/620-1))
        c = money.compare(dict(FULL, cost=500), 1000, 30, 900, 33)
        self.assertAlmostEqual(c["need"], 100*(200/120-1))
        self.assertTrue(c["by_cost"])
        self.assertIsNone(money.compare(dict(FULL, cost=650), 1000, 30, 900, 33)["need"])     # станет в убыток
        self.assertAlmostEqual(money.receive(dict(FULL, share=50.), 1000, 40), 1000*.8*.8-100)

    def test_wb_gap_has_no_discount_inside(self):
        """Разница с WB — от цены продавца: готовая колонка Статистики содержит цену покупателя, то есть скидку."""
        self.assertNotIn("comp_wb_gap_median", features.MART+features.MART_RAW)
        x, cols = features.frame(self.src, TODAY)
        self.assertIn("comp_wb_gap", cols)
        r = x[(x.sku == "201") & x.comp_wb_gap.notna()].iloc[-1]
        self.assertAlmostEqual(r.comp_wb_gap, 100*(r.seller_price_eod/3300-1))
        self.assertFalse([c for c in cols if c.endswith("_same_day")])


if __name__ == "__main__":
    unittest.main()
