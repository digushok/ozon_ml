import sqlite3
import unittest
from contextlib import closing
from datetime import date

import supply
from demo import SCHEMA


def base():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    return db


def order(db, shop, n, sku, day, state="COMPLETED", qty=10, arrival=None):
    db.execute("INSERT INTO hist_supply_order VALUES(?,?,1,?,?,?,?,?)", (shop, n, state, state, day, day, qty))
    db.execute("INSERT INTO hist_supply_order_item VALUES(?,?,1,?,'',10,?)", (shop, n, sku, qty))
    if arrival:
        db.execute("INSERT INTO supply_arrival VALUES(?,?,1,?,?,?,?)", (shop, n, sku, state, arrival, arrival))


class SupplyTest(unittest.TestCase):
    def test_months_back(self):
        self.assertEqual(supply.months_back(date(2026, 12, 11)), date(2026, 10, 11))
        self.assertEqual(supply.months_back(date(2026, 4, 30)), date(2026, 2, 28))
        self.assertEqual(supply.months_back(date(2027, 1, 31)), date(2026, 11, 30))

    def test_split(self):
        today = date(2026, 12, 11)
        with closing(base()) as src, closing(sqlite3.connect(":memory:")) as db:
            order(src, "Discon", 1, 1, "2026-10-10")          # на 11.12 уже скрыт
            order(src, "Discon", 2, 2, "2026-10-11")          # ещё виден
            order(src, "Discon", 3, 3, "2026-09-01")
            order(src, "Discon", 4, 3, "2026-12-01", "CANCELLED", None)    # отмена не продлевает
            order(src, "Discon", 5, 3, "2026-12-02", qty=0)                # принято 0 шт — не поставка
            order(src, "Discon", 6, 4, None, "ACCEPTANCE_AT_STORAGE_WAREHOUSE", None, arrival="2026-12-05")
            order(src, "Discon", 7, 5, "2026-12-20")          # приёмка позже дня расчёта
            order(src, "birshop", 8, 1, "2026-12-01")         # тот же SKU в другом магазине
            supply.save(db, src, 1, today)
            keep, hidden, known, cut = supply.split(db, 1, "Discon", ["1", "2", "3", "4", "5", "6"], today)
            self.assertTrue(known)
            self.assertEqual(cut, "2026-10-11")
            self.assertEqual(keep, ["2", "4"])
            self.assertEqual({h["sku"]: h["last"] for h in hidden},
                             {"1": "2026-10-10", "3": "2026-09-01", "5": None, "6": None})
            self.assertEqual(supply.split(db, 1, "birshop", ["1"], today)[0], ["1"])

    def test_no_supply_tables(self):
        """Старая «Статистика» без заявок: дату не установить — на главной не показываем."""
        with closing(sqlite3.connect(":memory:")) as src, closing(sqlite3.connect(":memory:")) as db:
            supply.save(db, src, 1, date(2026, 12, 11))
            keep, hidden, known, _ = supply.split(db, 1, "Discon", ["1"], date(2026, 12, 11))
            self.assertEqual((keep, known), ([], False))
            self.assertEqual(hidden, [dict(sku="1", last=None)])


if __name__ == "__main__":
    unittest.main()
