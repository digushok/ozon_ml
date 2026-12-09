"""Режим «Объяснение», «до и после», заполненность, проверка по неделям и мелкие правки 0.8.0 на demo.py."""
import datetime
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import app
import demo
import details
import explain
import features
import model

TODAY = datetime.date(2026, 12, 9)


class ExplainTest(unittest.TestCase):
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
            cls.x, cls.cols = features.frame(src, TODAY)

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.tmp.cleanup()

    def test_sale_days(self):
        days = features.sale_days("11.11, чёрная пятница, 28.12–02.01, 01.06.2027", [2026])
        self.assertIn(datetime.date(2026, 11, 11), days)
        self.assertEqual(sorted(d for d in days if d.month == 11 and d.day > 20),
                         [datetime.date(2026, 11, d) for d in (27, 28, 29, 30)])
        self.assertIn(datetime.date(2027, 1, 2), days)
        self.assertIn(datetime.date(2027, 6, 1), days)
        with self.assertRaises(ValueError):
            features.sale_days("завтра", [2026])

    def test_background_excludes_own(self):
        t = pd.Timestamp("2026-01-01")
        x = pd.DataFrame(dict(shop=["A"]*3+["B"], day=[t]*4, target=[10., 20., 40., 5.], units=[1., 3., 1., 2.]))
        bg = explain.background(x).tolist()
        self.assertAlmostEqual(bg[0], (60+40)/4)
        self.assertAlmostEqual(bg[2], (10+60)/4)
        self.assertTrue(pd.isna(bg[3]))

    def test_forecast_inputs_unchanged(self):
        self.assertNotIn("background", self.cols)
        self.assertNotIn("sale", self.cols)

    def test_explanation_finds_driver(self):
        with app.local() as db:
            r = explain.analyze(db, 1, "Северный", None)
        self.assertEqual([p["sku"] for p in r["products"]], ["201", "202", "203"])
        top = [i["feature"] for i in r["items"][:3]]
        self.assertIn("idx_ozon_value_eod", top)
        for slow in ("shop_review_avg", "since_first", "product_reviews"):
            self.assertNotIn(slow, top)
        used = {i["feature"] for i in r["items"]}
        self.assertTrue({"lag", "recent", "lag_gap", "curve_jump"}.isdisjoint(used))
        self.assertFalse(any(f.startswith("effect_") for f in used))
        self.assertTrue(used & {"sale", "background"})
        # Карты и флешки идут партиями: в объяснение не входят и видны как пропущенные.
        with app.local() as db:
            r = explain.analyze(db, 1, "Северный", ["101", "201"])
        self.assertEqual(([p["sku"] for p in r["products"]], r["skipped"]), (["201"], ["101"]))
        days = r["products"][0]["series"]
        self.assertTrue(any(d["sale"] for d in days))
        self.assertTrue(all(d["background"] is not None for d in days))

    def test_manual_card_and_words(self):
        x = self.x[self.x.day < pd.Timestamp(TODAY)]
        with closing(sqlite3.connect(":memory:")) as src:
            demo.generate(src, TODAY, 40)
            keep = explain.chosen(x, src, dict(batch_words="карты, флеш", explain_skus="101"))
            self.assertIn(("Северный", "101"), keep)
            self.assertNotIn(("Северный", "102"), keep)
            self.assertIn(("Южный", "203"), keep)
            keep = explain.chosen(x, src, dict(batch_words="видеоняня, карты, флеш"))
            self.assertNotIn(("Южный", "203"), keep)

    def test_weeks(self):
        with app.local() as db:
            r = model.results(db, 1)
        for rows in (r["weeks"], r["explain_weeks"]):
            weekly = [w for w in rows if w["date_from"]]
            self.assertEqual(len(weekly), 4)
            self.assertEqual(weekly[0]["date_from"], "2026-11-11")
            self.assertEqual(weekly[-1]["date_to"], "2026-12-08")
            total = next(w for w in rows if w["label"] == "Все недели")
            self.assertEqual(sum(w["units"] for w in weekly), total["units"])
            sale = next(w for w in rows if w["label"] == "Дни распродаж Озона")
            calm = next(w for w in rows if w["label"] == "Без распродаж")
            self.assertEqual(sale["units"]+calm["units"], total["units"])
        self.assertIsNotNone(r["explain_weeks"][0]["base"])
        self.assertIsNotNone(r["weeks"][0]["lag"])
        self.assertTrue(any(s["segment"] == "Дни распродаж Озона" for s in r["segments"]))

    def test_fill(self):
        with app.local() as db:
            rows = {r["feature"]: r for r in explain.fill_table(db, 1, "Северный", ["201"])}
            whole = explain.fill_table(db, 1, "Северный", None)
        self.assertEqual(rows["idx_ozon_value_eod"]["note"], "")
        self.assertGreater(rows["idx_ozon_value_eod"]["pct"], 99)
        self.assertGreater(rows["idx_ozon_value_eod"]["distinct"], 10)
        self.assertEqual(rows["content_rating"]["note"], explain.NOTE_EMPTY)
        self.assertEqual(rows["hits_view"]["note"], explain.NOTE_EMPTY)
        self.assertEqual(rows["age"]["note"], explain.NOTE_BATCH)
        self.assertEqual(rows["auto_action_enabled_eod"]["note"], explain.NOTE_EMPTY)
        self.assertTrue(rows["background"]["first"])
        self.assertNotIn("sku", rows)
        # По всему магазину «автоакции» есть у партий, но не меняются у одного товара.
        flat = {r["feature"]: r["note"] for r in whole}
        self.assertEqual(flat["auto_action_enabled_eod"], explain.NOTE_FLAT)

    def test_before_after(self):
        with app.local() as db:
            r3 = explain.analyze(db, 1, "Северный", ["202"], 3)
            r7 = explain.analyze(db, 1, "Северный", ["202"], 7)
        self.assertEqual((r3["window"], r7["window"]), (3, 7))
        kinds = {c["type"] for c in r3["cases"]}
        self.assertTrue({"price_up", "price_down", "action_in", "action_out"} <= kinds)
        clean = [c for c in r3["cases"] if c["status"] == "чистое"]
        self.assertTrue(clean)
        # Эффект = изменение скидки товара минус изменение фона за те же дни, день события не берётся.
        x = self.x.copy()
        x["background"] = explain.background(x)
        own = x[(x.shop == "Северный") & (x.sku == "202")].set_index("day")
        for c in clean[:5]:
            d = pd.Timestamp(c["day"])
            b = own[(own.index >= d-pd.Timedelta(days=3)) & (own.index < d)]
            a = own[(own.index > d) & (own.index <= d+pd.Timedelta(days=3))]
            m = lambda p, col: (p[col]*p.units).sum()/p.units.sum()
            self.assertAlmostEqual(c["effect"], (m(a, "target")-m(b, "target"))-(m(a, "background")-m(b, "background")), 6)
        # В окне распродажи или другого события товара — «смешано», в итог по типу не идёт.
        sales = {pd.Timestamp(d) for d in features.sale_days(features.DEFAULT_SALES, [2026])}
        for c in r3["cases"]:
            d = pd.Timestamp(c["day"])
            if c["status"] == "чистое":
                self.assertFalse(any(abs((s-d).days) <= 3 for s in sales))
        for e in r3["events"]:
            n = sum(1 for c in r3["cases"] if c["type"] == e["type"] and c["status"] == "чистое" and c["effect"] is not None)
            self.assertEqual(e["cases"], n)
            self.assertEqual(e["preliminary"], int(n < explain.MIN_EVENTS))
        with app.local() as db:
            names = {c["name"] for c in explain.analyze(db, 1, "Северный", ["201"])["cases"]}
        self.assertIn("Журнал: другое", names)

    def test_detect(self):
        d = pd.date_range("2026-01-01", periods=12)
        raw = pd.DataFrame(dict(day=d, seller_price_eod=[100.]*5+[90.]*7, ozon_actions=[0]*3+[1]*9,
                                color_index_eod=["GREEN"]*5+["YELLOW"]*7, ads_expense=[100.]*7+[200.]*5,
                                stock_available=[50., 40, 30, 20, 10, 9, 8, 7, 6, 5, 4, 3],
                                stock_clusters=[5]*10+[4]*2, product_reviews_new=[0]*8+[1]+[0]*3,
                                product_rating=[4.5]*11+[4.7]))
        sold = pd.Series(4., index=d)
        found = {(t, str(day.date())): text for t, day, text in explain.detect(raw, sold)}
        self.assertIn("-10%", found[("price_down", "2026-01-06")])
        self.assertIn("GREEN → YELLOW", found[("price_down", "2026-01-06")])
        self.assertNotIn(("color", "2026-01-06"), found)
        self.assertIn(("action_in", "2026-01-04"), found)
        self.assertIn(("stock_low", "2026-01-05"), found)
        self.assertIn(("cluster_out", "2026-01-11"), found)
        self.assertIn(("reviews", "2026-01-09"), found)
        self.assertIn(("reviews", "2026-01-12"), found)
        # Реклама: среднее за 7 дней к 7 дням до него, не чаще раза в неделю.
        d = pd.date_range("2026-01-01", periods=30)
        raw = pd.DataFrame(dict(day=d, ads_expense=[100.]*10+[200.]*20))
        for c in explain.RAW:
            raw[c] = raw.get(c, float("nan"))
        ads = [(t, str(day.date())) for t, day, _ in explain.detect(raw, None)]
        self.assertEqual(ads, [("ads_up", "2026-01-11")])

    def test_small_fixes(self):
        self.assertEqual(details.group_title("2026-10-26"), "без группы")
        self.assertEqual(details.group_title(""), "без группы")
        self.assertEqual(details.group_title("Регистраторы"), "Регистраторы")
        with app.local() as db:
            got = details.analyze(db, 1, "Северный", [], [], "shop")
            self.assertEqual([b["label"] for b in got["bins"]], ["Северный"])
            db.execute("UPDATE ml_shops SET name='Дискон' WHERE run_id=1 AND shop='Северный'")
            details.CACHE.clear()
            got = details.analyze(db, 1, "Северный", [], [], "shop")
            self.assertEqual([b["label"] for b in got["bins"]], ["Дискон"])
            groups = {(r[0], r[1]) for r in db.execute("SELECT grp,manual FROM ml_groups WHERE run_id=1 AND shop='Северный'")}
            self.assertIn(("Регистраторы", 1), groups)
            self.assertIn(("Флешки 1", 0), groups)
            text = details.report(db, 1, "Северный", ["2026-05-10"], ["201"], [], {}, title="t")
        self.assertIn("Группа;без группы", text.replace("Важность;Дискон;", ""))
        for part in ("Проверка по неделям", "Заполненность признаков", "Объяснение: важность",
                     "Объяснение: по дням", "До и после: итог", "До и после: случаи", "не годится"):
            self.assertIn(part, text)

    def test_settings(self):
        with app.local() as db:
            db.execute("DELETE FROM settings")
            self.assertEqual(app.config(db)["target"], "change")
            db.execute("INSERT INTO settings VALUES(1,?)", (json.dumps({"path": "/x/ozon.db"}),))
            self.assertEqual(app.config(db)["target"], "level")
            db.execute("DELETE FROM settings")
