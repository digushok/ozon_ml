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
