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

    def test_price_reaction_saved_and_in_report(self):
        import reprice
        with app.local() as db:
            r = reprice.load(db, 1, "Северный", ["201"])
            self.assertTrue(r["events"])
            self.assertEqual(r["skus"][0]["sku"], "201")
            self.assertEqual(r["levers"][1]["key"], "ads")
            text = details.report(db, 1, "Северный", [], ["201"], [], {}, title="t")
        self.assertIn("Цена → скидка: смены", text)
        self.assertIn("Цена → скидка: сценарий", text)
        self.assertIn("Как увеличить скидку", text)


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
        x = pd.DataFrame(dict(shop=["A"]*3+["B"], sku=[1, 2, 3, 1], day=[t]*4, target=[10., 20., 40., 5.], units=[1., 3., 1., 2.]))
        bg = explain.background(x).tolist()
        self.assertAlmostEqual(bg[0], (60+40)/4)
        self.assertAlmostEqual(bg[2], (10+60)/4)
        self.assertTrue(pd.isna(bg[3]))

    def test_background_without_batches_and_own_group(self):
        """Фон — по товарам на карточке из других групп; без них — по другим группам; источник один на группу."""
        days = pd.date_range("2026-01-01", periods=4)
        def line(sku, grp, disc):
            return [dict(shop="A", sku=sku, group_key=grp, day=d, target=v, units=1.) for d, v in zip(days, disc)]
        x = pd.DataFrame(line(1, "камера", [10., 11, 12, 13])+line(2, None, [20., 21, 22, 23]) +
                         line(3, "партия", [50., 55, 60, 65])+line(4, "партия", [52., 57, 62, 67]))
        bg = explain.background(x, {("A", "1"), ("A", "2")}).to_numpy().reshape(4, 4)
        self.assertEqual(bg[0].tolist(), [20, 21, 22, 23])        # камера видит только второй товар на карточке
        self.assertEqual(bg[1].tolist(), [10, 11, 12, 13])
        self.assertEqual(bg[2].tolist(), [15, 16, 17, 18])        # партия — без соседнего объёма
        self.assertEqual(bg[3].tolist(), bg[2].tolist())
        only = explain.background(x[x.sku != 2], {("A", "1")})
        self.assertEqual(only[x.sku == 1].tolist(), [51, 56, 61, 66])   # других карточек нет — по партиям
        self.assertEqual(only[x.sku == 3].tolist(), [10, 11, 12, 13])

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
        self.assertEqual(([p["sku"] for p in r["products"]], r["skipped"]), (["201"], []))
        self.assertEqual(r["hidden"], ["101"])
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
        x["background"] = explain.background(x, {(s, k) for s in ("Северный", "Южный") for k in ("201", "202", "203")})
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


class BatchExplainTest(unittest.TestCase):
    """0.9.1: товары партиями в «Объяснении» — отдельная модель, по умолчанию выключено."""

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
            cls.nb = explain.neighbors(src, TODAY)

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.tmp.cleanup()

    def test_batch_and_card_together(self):
        with app.local() as db:
            pick = details.picked(db, 1, "Северный", ["Флешки 1"], ["201"])
            r = explain.analyze(db, 1, "Северный", pick, 3, True)
        by = {p["sku"]: p for p in r["products"]}
        self.assertEqual(set(by), {"101", "102", "201"})
        self.assertEqual((by["101"]["batch"], by["201"]["batch"]), (1, 0))
        for k in ("101", "102"):
            top = [i["feature"] for i in by[k]["items"][:3]]
            self.assertIn("age", top, k)
            for c in ("lag", "curve", "curve_jump", "lag_gap", "recent"):
                self.assertNotIn(c, {i["feature"] for i in by[k]["items"]})
            self.assertIn("background", {i["feature"] for i in by[k]["items"]})
            # Младший объём сравнивается со старшим, старший — с младшим.
            gap, none = ("vol_up_gap", "vol_down_gap") if k == "101" else ("vol_down_gap", "vol_up_gap")
            xs = db_x(k)
            self.assertTrue(any(v.get(gap) is not None for v in xs))
            self.assertTrue(all(v.get(none) is None for v in xs))
        self.assertIsNone(by["201"]["curve"])
        self.assertEqual(r["hidden"], [])

    def test_only_batches_switched_off(self):
        with app.local() as db:
            pick = details.picked(db, 1, "Северный", ["Флешки 1"], [])
            r = explain.analyze(db, 1, "Северный", pick, 3)
            text = details.report(db, 1, "Северный", ["Флешки 1"], [], [], {}, title="t")
        self.assertEqual(r["products"], [])
        self.assertEqual(sorted(r["hidden"]), ["101", "102"])
        self.assertEqual(r["skipped"], [])
        self.assertIn("включите «Товары партиями»", text)
        js = Path(app.ROOT/"static/app.js").read_text()
        self.assertIn("Включите «Товары партиями»", js)

    def test_one_curve_for_several_batches(self):
        with app.local() as db:
            pick = details.picked(db, 1, "Северный", ["Флешки 1", "Флешки 2"], [])
            r = explain.analyze(db, 1, "Северный", pick, 3, True)
            text = details.report(db, 1, "Северный", ["Флешки 1", "Флешки 2"], [], [], {}, title="t",
                                  batches=True)
        rows, sales = r["curve"]["rows"], r["curve"]["sales"]
        ages = [c["age"] for c in rows]
        self.assertEqual(ages, sorted(set(ages)))
        self.assertEqual(rows[0]["age"], 0)
        self.assertEqual(rows[0]["batches"], 2)
        # Демо: скидка в начале акции выше, к концу спадает — видно и по чистому вкладу дня партии.
        self.assertGreater(sum(c["target"] for c in rows[2:9])/7, sum(c["target"] for c in rows[-7:])/7)
        self.assertGreater(sum(c["effect"] for c in rows[2:9])/7-sum(c["effect"] for c in rows[-30:])/30, 3)
        days = {s["day"] for s in sales}
        self.assertIn("2026-11-11", days)
        self.assertIn("2026-11-27", days)
        self.assertTrue(all(c["units"] > 0 for c in rows))
        self.assertIn("Объяснение: день партии;", text)
        self.assertIn("2026-11-11", text)

    def test_neighbors(self):
        self.assertEqual(explain.volume("Карта памяти microSD 128GB"), 128)
        self.assertEqual(explain.volume("Флешка 1 ТБ"), 1024)
        self.assertIsNone(explain.volume("Видеорегистратор"))
        with closing(sqlite3.connect(":memory:")) as src:
            src.executescript("""CREATE TABLE sku_groups(shop,sku,group_key);
                CREATE TABLE dim_product(shop,sku,name,offer_id);
                CREATE TABLE mart_daily_sku(shop,sku,date_msk,seller_price_eod,name,offer_id);
                INSERT INTO sku_groups VALUES('A',1,'10микро'),('A',2,'10микро'),('A',3,'10микро'),('B',1,'10микро');
                INSERT INTO dim_product VALUES('A',1,'Карта 32 ГБ',NULL),('A',2,'Карта 64 ГБ',NULL),('A',3,NULL,'SD-128GB'),
                                              ('B',1,'Карта 64 ГБ',NULL);
                INSERT INTO mart_daily_sku VALUES('A',1,'2026-01-01',500,NULL,NULL),('A',2,'2026-01-01',800,NULL,NULL),
                                                 ('A',3,'2026-01-01',1500,NULL,NULL),('B',1,'2026-01-01',100,NULL,NULL);""")
            nb = explain.neighbors(src, datetime.date(2026, 1, 5)).set_index(["shop", "sku"])
        self.assertEqual(str(nb.loc[("A", "2")].day.date()), "2026-01-02")
        self.assertEqual((nb.loc[("A", "2")].vol_down_gap, nb.loc[("A", "2")].vol_up_gap), (300, 700))
        self.assertTrue(pd.isna(nb.loc[("A", "1")].vol_down_gap))
        # Группа определяется внутри магазина: B не сравнивается с A.
        self.assertTrue(pd.isna(nb.loc[("B", "1")].vol_down_gap) and pd.isna(nb.loc[("B", "1")].vol_up_gap))


def db_x(sku):
    with app.local() as db:
        return [json.loads(r[0]) for r in db.execute("SELECT x FROM ml_explain_points WHERE run_id=1 AND sku=?", (sku,))]
