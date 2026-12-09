import datetime
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

import app
import demo
import features


class DetailsTest(unittest.TestCase):
    def test_complete_run(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app,"DATA",Path(tmp)):
            app.init()
            with app.local() as db:
                for i,kind in enumerate(("manual","demo"),1):
                    db.execute("""INSERT INTO ml_runs(id,started,path,source,status,version)
                        VALUES(?,? ,?,?,'running',?)""",(i,app.now().isoformat(),
                        app.DEFAULT["path"] if i==1 else "",kind,app.VERSION))
                    with closing(sqlite3.connect(":memory:")) as source:
                        demo.generate(source,app.now().date())
                        app.process(db,source,i,app.now().date(),dict(days=200,gain=10))
                self.assertEqual(db.execute("SELECT DISTINCT run_id FROM ml_predictions").fetchone()[0],1)
            for demo_mode in (True,False):
                result = app.state(demo_mode)
                json.dumps(result,allow_nan=False)
                self.assertEqual(len(result["predictions"]),44)
                self.assertTrue(all(p["preliminary"]==1 for p in result["predictions"]))
                self.assertEqual(len({(c["shop"],c["sku"]) for c in result["catalog"]}),22)
                shop = result["catalog"][0]["shop"]
                self.assertGreater(len(app.explore(dict(demo=demo_mode,shop=shop))["bins"]),0)
                items = result["changes"]
                self.assertGreater(len(items),0)
                match = [r for r in items if r["sku"]==items[0]["sku"] and r["shop"]==items[0]["shop"]]
                self.assertAlmostEqual(sum(r["effect"] for r in match),match[0]["estimated"])

    def test_selection_matches_stored(self):
        import details
        with tempfile.TemporaryDirectory() as tmp, patch.object(app,"DATA",Path(tmp)):
            app.init()
            with app.local() as db, closing(sqlite3.connect(":memory:")) as source:
                demo.generate(source,app.now().date())
                source.execute("UPDATE mart_daily_sku SET offer_id='A-'||sku,name='Товар '||sku")
                db.execute("""INSERT INTO ml_runs(id,started,path,source,status,version)
                    VALUES(1,?,?,'manual','running',?)""",(app.now().isoformat(),app.DEFAULT["path"],app.VERSION))
                app.process(db,source,1,app.now().date(),dict(days=200,gain=10))
                self.assertEqual(db.execute("SELECT offer_id,name FROM ml_names WHERE sku='101' AND shop='Северный'").fetchone()[:],
                                 ("A-101","Товар 101"))
                for grp in ("","Флешки 1"):
                    stored = db.execute("""SELECT feature,magnitude FROM ml_importance WHERE run_id=1
                        AND shop='Северный' AND grp=? ORDER BY magnitude DESC""",(grp,)).fetchall()
                    got = details.analyze(db,1,"Северный",[grp] if grp else [],[])
                    used = [i for i in got["items"] if i["magnitude"]>0]
                    self.assertEqual([i["feature"] for i in used],[r[0] for r in stored])
                    self.assertEqual({i["feature"] for i in got["items"]},
                                     set(json.loads(db.execute("SELECT x FROM ml_points LIMIT 1").fetchone()[0])))
                    self.assertTrue(all(i["direction"]==details.UNUSED for i in got["items"][len(used):]))
                    for i,r in zip(used,stored):
                        self.assertAlmostEqual(i["magnitude"],r[1],places=4)
                    bins = db.execute("""SELECT label,units FROM ml_dependence WHERE run_id=1 AND shop='Северный'
                        AND grp=? AND feature=? ORDER BY seq""",(grp,got["feature"])).fetchall()
                    self.assertEqual([(b["label"],b["units"]) for b in got["bins"]],[tuple(b) for b in bins])
                metrics = db.execute("SELECT bias,no_lag,no_shop FROM ml_metrics WHERE run_id=1").fetchone()
                self.assertTrue(all(v is not None for v in metrics))
                names = [r[0] for r in db.execute("SELECT segment FROM ml_segments WHERE run_id=1 ORDER BY seq")]
                self.assertEqual(names[0],"Все дни")
                self.assertEqual(db.execute("SELECT count(*) FROM ml_points WHERE run_id=1 AND pred IS NULL").fetchone()[0],0)
                text = details.report(db,1,"Северный",["Флешки 1"],[],["age"],{"age":"День партии"},together=False)
                self.assertIn("Точность по срезам",text)
                self.assertIn("Модель без «Скидки вчера»",text)
                self.assertTrue(any(l.startswith("По датам;Северный;Группа;Флешки 1") for l in text.splitlines()))
                days = [l.split(";")[8] for l in text.splitlines() if l.startswith("По дню партии;Северный;Группа")]
                self.assertTrue(days and all(d in [str(a) for a in range(15)]+["15+","до старта акции","нет данных"] for d in days))
                self.assertIn("Цель «изменение за сутки»",text)
                both = details.analyze(db,1,"Северный",["Флешки 1"],["107"],"age")
                one = details.analyze(db,1,"Северный",["Флешки 1"],[],"age")
                self.assertEqual(both["feature"],"age")
                self.assertGreater(both["units"],one["units"])
                self.assertEqual(details.analyze(db,1,"Северный",["нет такой"],[])["items"],[])

    def test_skip_shop_during_collection(self):
        import details
        started = (app.now()-datetime.timedelta(minutes=5)).astimezone(datetime.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, patch.object(app,"DATA",Path(tmp)):
            app.init()
            with app.local() as db, closing(sqlite3.connect(":memory:")) as source:
                demo.generate(source,app.now().date())
                # Ключ магазина в базе и его название могут различаться: показываем название.
                source.execute("CREATE TABLE dim_shop(shop TEXT PRIMARY KEY,name TEXT,enabled INTEGER,updated_at TEXT)")
                source.execute("INSERT INTO dim_shop VALUES('Северный','Ромашка',1,''),('Южный','Василёк',1,'')")
                source.execute("INSERT INTO runs(run_id,shops,started_at,status) VALUES(7,'Южный',?,'running')",
                               (started.strftime("%Y-%m-%dT%H:%M:%SZ"),))
                db.execute("""INSERT INTO ml_runs(id,started,path,source,status,version)
                    VALUES(1,?,?,'manual','running',?)""",(app.now().isoformat(),app.DEFAULT["path"],app.VERSION))
                app.process(db,source,1,app.now().date(),dict(days=200,gain=10))
                shops = {r[0] for r in db.execute("SELECT DISTINCT shop FROM ml_predictions WHERE run_id=1")}
                self.assertEqual(shops,{"Северный"})
                warning = db.execute("SELECT warning FROM ml_runs WHERE id=1").fetchone()[0]
                self.assertEqual(warning,"Магазин «Василёк» пропущен: идёт сбор в Статистике")
                self.assertEqual([r[0] for r in db.execute("SELECT name FROM ml_shops WHERE run_id=1")],["Ромашка"])
                text = details.report(db,1,"Северный",[],[],["age"],{})
                self.assertTrue(any(l.startswith("Важность;Ромашка;") for l in text.splitlines()))
                self.assertNotIn(";Северный;",text)
                self.assertEqual(db.execute("SELECT preliminary FROM ml_metrics WHERE run_id=1").fetchone()[0],1)
                source.execute("UPDATE runs SET shops='Северный,Южный'")
                db.execute("""INSERT INTO ml_runs(id,started,path,source,status,version)
                    VALUES(2,?,?,'manual','running',?)""",(app.now().isoformat(),app.DEFAULT["path"],app.VERSION))
                with self.assertRaisesRegex(ValueError,"по всем магазинам"):
                    app.process(db,source,2,app.now().date(),dict(days=200,gain=10))

    def test_forecast_change_target(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app,"DATA",Path(tmp)):
            app.init()
            with app.local() as db, closing(sqlite3.connect(":memory:")) as source:
                demo.generate(source,app.now().date())
                db.execute("""INSERT INTO ml_runs(id,started,path,source,status,version)
                    VALUES(1,?,?,'manual','running',?)""",(app.now().isoformat(),app.DEFAULT["path"],app.VERSION))
                app.process(db,source,1,app.now().date(),dict(days=200,gain=10,target="change"))
                values = [r[0] for r in db.execute("SELECT discount_pct FROM ml_predictions")]
                self.assertEqual(len(values),44)
                self.assertTrue(all(0<=v<=60 for v in values))

    def test_missing_values_bin(self):
        import details
        import pandas as pd
        v = pd.Series([1.,2.,None,None])
        out = details.intervals(v,pd.Series([.1,.2,.3,.5]),pd.Series([10.,20,30,40]),pd.Series([1,1,1,3]))
        self.assertEqual(out[-1]["label"],"нет данных")
        self.assertEqual(out[-1]["units"],4)
        self.assertAlmostEqual(out[-1]["effect"],.45)
        self.assertEqual(sum(b["units"] for b in out),6)

    def test_closed_event_windows(self):
        with closing(sqlite3.connect(":memory:")) as db:
            today = datetime.date(2026,10,1)
            demo.generate(db,today,40)
            db.execute("""INSERT INTO event_windows(shop,type,hours,after_to,complete,ozon_disc_change)
                       VALUES('Северный','action_in',24,'2026-09-28T22:00:00Z',1,5)""")
            x,cols = features.frame(db,today,True)
            self.assertIn("effect_action_in",cols)
            self.assertTrue(x[x.day<"2026-09-30"].effect_action_in.isna().all())
            self.assertEqual(x[x.day=="2026-09-30"].effect_action_in.max(),5)
            self.assertTrue(x[x.day>="2026-10-01"].target.isna().all())
