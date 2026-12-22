"""Режим «Что сделать» 0.9.0: рычаги и фон, «что если», уверенность по «до и после», уроки партий — на demo.py."""
import datetime
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import advice
import app
import demo
import details
import explain

TODAY = datetime.date(2026, 12, 9)


def advise(db, shop="Северный", picked=None):
    cases = [dict(r) for r in db.execute("SELECT sku,type,effect,status FROM ml_events WHERE run_id=1 AND shop=? AND window=3",
                                         (shop,))]
    return advice.advise(db, 1, shop, picked, explain.summary, explain.event_name, cases)


class AdviceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.patch = patch.object(app, "DATA", Path(cls.tmp.name))
        cls.patch.start()
        app.init()
        with app.local() as db, closing(sqlite3.connect(":memory:")) as src:
            db.execute("""INSERT INTO ml_runs(id,started,path,source,status,version)
                VALUES(1,?,?,'manual','running',?)""", (TODAY.isoformat(), app.DEFAULT["path"], app.VERSION))
            demo.generate(src, TODAY)
            app.process(db, src, 1, TODAY, dict(days=90, gain=10))

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.tmp.cleanup()

    def test_levers_and_background(self):
        self.assertEqual(advice.kind("shop_review_avg"), "shop")
        self.assertEqual(advice.kind("idx_ozon_value_eod"), "price")
        self.assertEqual(advice.kind("ozon_actions"), "actions")
        self.assertEqual(advice.kind("age"), "batch")
        self.assertEqual(advice.split([dict(feature="age")]), ([], []))
        for c in ("background", "sale", "weekday", "since_first", "comp_ozon_change"):
            self.assertEqual(advice.kind(c), "background", c)
        levers, rest = advice.split([dict(feature="shop_review_avg"), dict(feature="background")])
        self.assertEqual([i["feature"] for i in levers], ["shop_review_avg"])
        self.assertEqual([i["feature"] for i in rest], ["background"])
        with app.local() as db:
            items = explain.analyze(db, 1, "Северный", None)["items"]
        self.assertTrue(all("lever" in i for i in items))
        self.assertEqual(next(i for i in items if i["feature"] == "idx_ozon_value_eod")["lever"], "price")

    def test_price_what_if(self):
        with app.local() as db:
            r = advise(db)
        by = {p["sku"]: p for p in r["products"]}
        self.assertEqual(set(by), {"201", "202", "203"})
        for k in ("201", "203"):
            p = by[k]
            steps = {s["m"]: s for s in p["steps"]}
            # В демо скидку снижает вчерашний индекс цены: дешевле — скидка больше.
            self.assertGreater(steps[.9]["disc"], steps[1.1]["disc"])
            self.assertAlmostEqual(steps[.95]["price"], p["price"]*.95)
            self.assertAlmostEqual(steps[.95]["buyer"], p["price"]*.95*(1-steps[.95]["disc"]/100))
            # В демо только 2 чистых снижения цены: по 1–2 случаям это гипотеза, а не совет.
            self.assertFalse([c for c in p["recs"] if c["lever"] == "price"])
            top = p["ideas"][0]
            self.assertEqual(top["lever"], "price")
            self.assertTrue(top["title"].startswith("Снизить цену"))
            self.assertGreaterEqual(top["delta"], advice.MIN_GAIN)
            self.assertEqual(top["confidence"], "low")
            self.assertIn("было связано", top["why"])

    def test_shop_rating_is_lever_without_effect(self):
        # Рейтинг магазина в демо колеблется и на скидку не влияет: рычаг есть, совета по нему нет.
        with app.local() as db:
            r = advise(db)
            m = db.execute("SELECT mae,no_rating FROM ml_metrics WHERE run_id=1").fetchone()
        self.assertIsNotNone(m[1])
        self.assertEqual(r["rating"], dict(mae=m[0], no_rating=m[1]))
        for p in r["products"]:
            self.assertTrue([s for s in p["levers"] if s["lever"] == "shop"])
            self.assertFalse(any(c["lever"] == "shop" for c in p["recs"]))

    def test_gate(self):
        rating = dict(mae=2., no_rating=1.9)
        rec = lambda lever: dict(lever=lever, confidence="high", why="")
        self.assertEqual(advice.judge(rec("price"), 10, 40, rating)["confidence"], "low")
        self.assertIn("Мало данных: значение есть 10 дн. из 40", advice.judge(rec("price"), 10, 40, rating)["why"])
        self.assertEqual(advice.judge(rec("price"), 40, 40, rating)["confidence"], "high")
        self.assertEqual(advice.judge(rec("shop"), 40, 40, rating)["confidence"], "low")
        self.assertEqual(advice.judge(rec("shop"), 40, 40, None)["confidence"], "low")
        self.assertEqual(advice.judge(rec("shop"), 40, 40, dict(mae=2., no_rating=2.3))["confidence"], "high")
        # Случаи «до и после» в разные стороны (как ДЖ1: −7,4% → +17 п. п., −10,7% → −2 п. п.) — только гипотеза.
        mixed = {"price_down": dict(cases=6, median=1., pos=3, neg=3)}
        conf, why = advice.check(2., "product", "price_down", 1, mixed, {}, explain.event_name)
        self.assertEqual(conf, "low")
        self.assertIn("противоречат", why)
        with app.local() as db:
            for p in advise(db)["products"]:
                self.assertTrue(all(c["confidence"] != "low" for c in p["recs"]))
                self.assertTrue(all(c["confidence"] == "low" for c in p["ideas"]))

    def test_reprice(self):
        hist = pd.DataFrame(dict(idx_ozon_value_eod=[.9, 1.0, 1.1], color_index_eod=pd.Categorical(["GREEN", "YELLOW", "RED"])))
        row = pd.DataFrame(dict(price=[1000.], ratio=[1.], old_ratio=[1.6], min_ratio=[.8], delta=[0.],
                                idx_ozon_value_eod=[1.0], comp_ozon_gap=[10.],
                                color_index_eod=pd.Categorical(["YELLOW"], categories=["GREEN", "RED", "YELLOW"])))
        r = advice.reprice(row, .9, hist)
        self.assertAlmostEqual(r.price[0], 900)
        self.assertAlmostEqual(r.idx_ozon_value_eod[0], .9)
        self.assertAlmostEqual(r.old_ratio[0], 1.6/.9)
        self.assertAlmostEqual(r.delta[0], -10)
        self.assertAlmostEqual(r.comp_ozon_gap[0], 100*(1.1*.9-1))
        self.assertEqual(r.color_index_eod[0], "GREEN")
        self.assertEqual(row.price[0], 1000)

    def test_confidence(self):
        names = explain.event_name
        many = {"price_down": dict(cases=6, median=1.5)}
        few = {"price_down": dict(cases=2, median=1.5)}
        self.assertEqual(advice.check(2., "product", "price_down", 1, many, {}, names)[0], "high")
        self.assertEqual(advice.check(2., "product", "price_down", 1, few, {}, names)[0], "low")
        three = {"price_down": dict(cases=3, median=1.5)}
        self.assertEqual(advice.check(2., "product", "price_down", 1, three, {}, names)[0], "medium")
        self.assertEqual(advice.check(2., "model", "price_down", 1, many, {}, names)[0], "low")
        self.assertEqual(advice.check(-2., "product", "price_down", 1, many, {}, names)[0], "low")
        self.assertEqual(advice.check(2., "product", None, 1, many, {}, names)[0], "low")
        # Мало своих случаев — берутся все товары на карточке.
        conf, why = advice.check(2., "product", "price_down", 1, few, many, names)
        self.assertEqual(conf, "high")
        self.assertIn("всех товаров", why)

    def test_batch_lessons(self):
        rows = [("A", "Карты", "2026-01-01", .9, 1, 30., 10), ("B", "Карты", "2026-02-01", .92, 2, 29., 10),
                ("C", "Карты", "2026-03-01", 1.1, 8, 20., 10), ("D", "Карты", "2026-04-01", 1.05, 9, 21., 10),
                ("E", "Флешки", "2026-01-01", 1., 2, 25., 10)]
        out = {b["category"]: b for b in advice.lessons(rows)}
        self.assertFalse(out["Флешки"]["enough"])
        cards = out["Карты"]
        self.assertTrue(cards["enough"])
        self.assertAlmostEqual(cards["best_disc"], 29.5)
        text = " ".join(cards["tips"])
        self.assertIn("ниже", text)
        self.assertIn("раньше", text)
        with app.local() as db:
            stored = db.execute("SELECT count(*),min(presale_days) FROM ml_batches WHERE run_id=1 AND shop='Северный'").fetchone()
            self.assertEqual(tuple(stored), (4, 2))
            self.assertTrue(all(not b["enough"] for b in advise(db)["batches"]))

    def test_report(self):
        with app.local() as db:
            text = details.report(db, 1, "Северный", [], ["201"], [], {}, title="t")
        self.assertIn("Что сделать: гипотеза;Северный;", text)
        self.assertIn("Что если: цена;", text)
        self.assertIn("Партии;", text)
        self.assertNotIn("Что сделать: совет;Северный;Флешки", text)


if __name__ == "__main__":
    unittest.main()
