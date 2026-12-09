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
                self.assertEqual(len(result["predictions"]),32)
                self.assertTrue(all(p["preliminary"]==1 for p in result["predictions"]))
                self.assertGreater(len(result["bins"]),0)
                items = result["changes"]
                self.assertGreater(len(items),0)
                match = [r for r in items if r["sku"]==items[0]["sku"] and r["shop"]==items[0]["shop"]]
                self.assertAlmostEqual(sum(r["effect"] for r in match),match[0]["estimated"])

    def test_skip_shop_during_collection(self):
        started = (app.now()-datetime.timedelta(minutes=5)).astimezone(datetime.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, patch.object(app,"DATA",Path(tmp)):
            app.init()
            with app.local() as db, closing(sqlite3.connect(":memory:")) as source:
                demo.generate(source,app.now().date())
                source.execute("INSERT INTO runs(run_id,shops,started_at,status) VALUES(7,'М2',?,'running')",
                               (started.strftime("%Y-%m-%dT%H:%M:%SZ"),))
                db.execute("""INSERT INTO ml_runs(id,started,path,source,status,version)
                    VALUES(1,?,?,'manual','running',?)""",(app.now().isoformat(),app.DEFAULT["path"],app.VERSION))
                app.process(db,source,1,app.now().date(),dict(days=200,gain=10))
                shops = {r[0] for r in db.execute("SELECT DISTINCT shop FROM ml_predictions WHERE run_id=1")}
                self.assertEqual(shops,{"М1"})
                warning = db.execute("SELECT warning FROM ml_runs WHERE id=1").fetchone()[0]
                self.assertEqual(warning,"Магазин М2 пропущен: идёт сбор в Статистике")
                self.assertEqual(db.execute("SELECT preliminary FROM ml_metrics WHERE run_id=1").fetchone()[0],1)
                source.execute("UPDATE runs SET shops='М1,М2'")
                db.execute("""INSERT INTO ml_runs(id,started,path,source,status,version)
                    VALUES(2,?,?,'manual','running',?)""",(app.now().isoformat(),app.DEFAULT["path"],app.VERSION))
                with self.assertRaisesRegex(ValueError,"по всем магазинам"):
                    app.process(db,source,2,app.now().date(),dict(days=200,gain=10))

    def test_closed_event_windows(self):
        with closing(sqlite3.connect(":memory:")) as db:
            today = datetime.date(2026,10,1)
            demo.generate(db,today,40)
            db.execute("""INSERT INTO event_windows(shop,type,hours,after_to,complete,ozon_disc_change)
                       VALUES('М1','action_in',24,'2026-09-28T22:00:00Z',1,5)""")
            x,cols = features.frame(db,today,True)
            self.assertIn("effect_action_in",cols)
            self.assertTrue(x[x.day<"2026-09-30"].effect_action_in.isna().all())
            self.assertEqual(x[x.day=="2026-09-30"].effect_action_in.max(),5)
            self.assertTrue(x[x.day>="2026-10-01"].target.isna().all())
