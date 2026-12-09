import datetime
import sqlite3
import unittest
from contextlib import closing

import demo
import features
import model


class ModelTest(unittest.TestCase):
    def test_effect(self):
        today = datetime.date(2026,10,1)
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            demo.generate(db,today)
            x,cols = features.frame(db,today)
            estimator,te,sh = model.train(db,x,cols,1,today,dict(days=90,gain=10))
            r = model.results(db,1)
            m = r["metrics"]
            print("MAE, curve, lag, gain",m["mae"],m["curve"],m["lag"],m["gain"])
            self.assertEqual(m["days"],28)
            self.assertEqual(m["preliminary"],0)
            self.assertLess(m["mae"],1.5)
            self.assertIn(sh.abs().mean().idxmax(),["price","ratio"])
            self.assertGreater(m["gain"],10)
            self.assertEqual(len(te),28*22)
            self.assertEqual(te.day.min().date(),today-datetime.timedelta(days=28))

    def test_change_target(self):
        today = datetime.date(2026,10,1)
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            demo.generate(db,today)
            x,cols = features.frame(db,today)
            model.train(db,x,cols,1,today,dict(days=90,gain=10,target="change"))
            m = model.results(db,1)["metrics"]
            self.assertAlmostEqual(m["mae"],m["mae_change"])
            self.assertIsNotNone(m["mae_level"])
            self.assertLess(m["mae"],2)
            tr = x[x.target.notna()]
            level,change = model.Model(tr,cols),model.Model(tr,cols,"change")
            part = tr.tail(5)
            self.assertEqual(len(change.predict(part)),5)
            self.assertTrue(abs(change.predict(part)-level.predict(part)).max()<5)

    def test_no_current_payment(self):
        with closing(sqlite3.connect(":memory:")) as db:
            day = datetime.date(2026,10,1)
            demo.generate(db,day,45)
            x,cols = features.frame(db,day)
            db.execute("UPDATE hist_posting_item SET customer_price=0 WHERE date_msk='2026-09-30'")
            db.execute("UPDATE discount_curve SET ozon_disc_median=100 WHERE date_msk='2026-09-30'")
            y,_ = features.frame(db,day)
            self.assertTrue(x[cols].equals(y[cols]))
            self.assertFalse(x.target.equals(y.target))
