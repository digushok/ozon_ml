import datetime
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing

import app
import demo
import features


class TestPipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"ozon.db"
        self.today = datetime.date(2026,10,1)
        with closing(sqlite3.connect(self.path)) as db:
            demo.generate(db,self.today,40)

    def test_readonly(self):
        before = self.path.read_bytes()
        with features.source(self.path) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM events")
        with features.snapshot(self.path,self.path.parent) as db:
            x,cols = features.frame(db,self.today)
            self.assertGreater(x.target.count(),100)
            self.assertNotIn("target",cols)
        self.assertEqual(self.path.read_bytes(),before)

    def test_daily(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("INSERT INTO runs(run_id,finished_at,status) VALUES(1,'2026-10-01T04:00:00Z','ok')")
            self.assertFalse(app.ready(db,str(self.today)))
            for shop in ("М1","М2"):
                db.execute("INSERT INTO snapshot_slots VALUES(?,'daily','2026-10-01T06:30','ok',1,NULL)",(shop,))
            self.assertTrue(app.ready(db,str(self.today)))

    def test_target(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DELETE FROM hist_posting_item")
            for status,q,cp in [('ok',3,90),('ok',1,70),('cancelled',20,1),('ok',4,None)]:
                db.execute("""INSERT INTO hist_posting_item(shop,scheme,sku,date_msk,status,quantity,price,customer_price)
                              VALUES('X','FBO',1,'2026-09-01',?,?,100,?)""",(status,q,cp))
            r = db.execute(features.ORDERS,(str(self.today),)).fetchone()
            self.assertEqual(r[3:5],(4,15))

    def test_exact_unit_median(self):
        import pandas as pd
        x = pd.DataFrame(dict(shop=["A"]*3,age=[1]*3,day=pd.date_range("2026-01-01",periods=3)))
        lines = pd.DataFrame(dict(shop=["A"]*4,age=[1]*4,
            day=["2026-01-01"]*3+["2026-01-02"],paid=[60,75,90,85],units=[4,3,3,20]))
        y = features.historical_curve(x,lines)
        self.assertTrue(pd.isna(y[0]))
        self.assertEqual(list(y[1:]),[25,15])
