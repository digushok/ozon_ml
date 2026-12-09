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

    def test_collecting(self):
        from unittest.mock import patch
        with closing(sqlite3.connect(self.path)) as db, patch.object(app,"now") as clock:
            clock.return_value = datetime.datetime(2026,10,1,12,0,tzinfo=app.MSK)
            db.execute("INSERT INTO runs(run_id,shops,started_at,status) VALUES(1,'М1,М2','2026-10-01T08:30:00Z','running')")
            db.execute("INSERT INTO runs(run_id,shops,started_at,status) VALUES(2,'М3','2026-09-30T08:00:00Z','running')")
            db.execute("INSERT INTO runs(run_id,shops,started_at,status) VALUES(3,'М4','2026-10-01T08:00:00Z','ok')")
            self.assertEqual(app.collecting(db),["М1","М2"])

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

    def test_batch_day_zero_and_first_sale(self):
        import pandas as pd
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE discount_batch SET start_date='2026-09-25',first_sale_date='2026-09-20' WHERE shop='М1' AND group_key='Флешки 1'")
            db.commit()
            x,cols = features.frame(db,self.today)
        self.assertIn("since_first",cols)
        rows = x[(x.shop=="М1")&(x.group_key=="Флешки 1")].set_index("day")
        self.assertEqual(rows.loc[pd.Timestamp("2026-09-25"),"age"].iloc[0],0)
        self.assertTrue(rows.loc[pd.Timestamp("2026-09-24"),"age"].isna().all())
        self.assertEqual(rows.loc[pd.Timestamp("2026-09-24"),"since_first"].iloc[0],4)

    def test_curve_by_category_and_window(self):
        import pandas as pd
        x = pd.DataFrame(dict(shop=["A"]*3,batch_category=["карты","флешки",None],age=[1]*3,
                              day=pd.to_datetime(["2026-06-01"]*3)))
        lines = pd.DataFrame(dict(shop=["A"]*3,batch_category=["карты","флешки","карты"],age=[1]*3,
            day=["2026-05-30","2026-05-30","2025-12-01"],paid=[60,40,90],units=[1,1,50]))
        y = features.historical_curve(x,lines)
        self.assertEqual(list(y),[40,60,60])

    def test_old_mart_without_rating(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("ALTER TABLE mart_daily_sku DROP COLUMN product_rating")
            x,cols = features.frame(db,self.today)
        self.assertIn("product_rating",cols)
        self.assertTrue(x.product_rating.isna().all())

    def test_competitor_prices(self):
        import pandas as pd
        snap = pd.DataFrame(dict(shop=["A"]*3+["B"],sku=[1]*4,
            day=["2026-01-01","2026-01-02","2026-01-03","2026-01-01"],
            seller=[1100,990,1000,500],ozon=[1000,900,None,0],external=[1000,1100,1250,None]))
        out = features.competitors(snap).set_index(["shop","day"]).round(6)
        a = out.loc["A"]
        self.assertEqual(list(a.index.strftime("%Y-%m-%d")),["2026-01-02","2026-01-03","2026-01-04"])
        self.assertEqual(list(a.comp_ozon_gap.iloc[:2]),[10,10])
        self.assertTrue(pd.isna(a.comp_ozon_gap.iloc[2]))
        self.assertEqual(list(a.comp_external_change.iloc[1:]),[10,round(100*(1250/1100-1),6)])
        self.assertTrue(pd.isna(out.loc["B"].comp_ozon_gap.iloc[0]))

    def test_today_snapshots_cannot_change_inputs(self):
        import pandas as pd
        with closing(sqlite3.connect(self.path)) as db:
            def inputs():
                x,cols = features.frame(db,self.today,True)
                return x.sort_values(features.DAY)[cols].reset_index(drop=True)
            original = inputs()
            self.assertGreater(original.comp_ozon_gap.count(),100)
            db.execute("UPDATE snap_price SET idx_ozon_min_price=1,idx_external_min_price=1 WHERE date_msk>=?",
                       (str(self.today),))
            db.execute("""INSERT INTO snap_price(shop,slot,snapshot_at,date_msk,sku,marketing_seller_price,
                idx_ozon_min_price) VALUES('М1','2026-10-01T23:00','2026-10-01T20:00:00Z','2026-10-01',101,5,1)""")
            pd.testing.assert_frame_equal(original,inputs())

    def test_same_day_orders_cannot_change_inputs(self):
        import pandas as pd
        day = self.today-datetime.timedelta(days=1)
        with closing(sqlite3.connect(self.path)) as db:
            def inputs(cut,forecast):
                x,cols = features.frame(db,cut,forecast)
                return x.loc[x.day==pd.Timestamp(day),cols].sort_values(features.KEY).reset_index(drop=True)
            original = inputs(self.today,False)
            db.execute("""UPDATE hist_posting SET is_premium=1-is_premium,
                is_ozon_bank=1-is_ozon_bank,status='cancelled' WHERE posting_number LIKE '%2026-09-30'""")
            db.execute("""UPDATE hist_posting_item SET price=7,quantity=80,customer_price=1
                        WHERE date_msk='2026-09-30'""")
            pd.testing.assert_frame_equal(original,inputs(self.today,False))
            db.execute("DELETE FROM hist_posting_item WHERE date_msk='2026-09-30'")
            db.execute("DELETE FROM hist_posting WHERE posting_number LIKE '%2026-09-30'")
            # После удаления сам день без продаж восстанавливается как прогноз.
            pd.testing.assert_frame_equal(original,inputs(day,True),check_dtype=False)

    def test_gap_and_two_future_days(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DELETE FROM hist_posting_item WHERE date_msk>='2026-09-28'")
            db.execute("""UPDATE hist_posting SET is_premium=1,is_ozon_bank=0,status='cancelled'
                         WHERE shop='М1' AND posting_number='101-2026-09-27'""")
            x,_ = features.frame(db,self.today,True)
            rows = x[(x.shop=="М1")&(x.sku=="101")&(x.day>="2026-10-01")]
            self.assertEqual(rows[["cancel","premium","bank"]].values.tolist(),[[1,1,0]]*2)
            self.assertTrue(rows.lag.isna().all())

    def test_fallback_and_old_settings(self):
        from unittest.mock import patch
        import json
        with patch.object(app,"DATA",self.path.parent), patch.object(app,"now") as clock, \
                patch.object(app,"start") as launch:
            app.init()
            with app.local() as db:
                db.execute("INSERT INTO settings VALUES(1,?)",(json.dumps({"path":str(self.path)}),))
                self.assertEqual(app.config(db)["fallback"],"12:00")
            clock.return_value = datetime.datetime(2026,10,1,12,0)
            app.tick()
            launch.assert_not_called()
            with closing(sqlite3.connect(self.path)) as src:
                src.execute("INSERT INTO runs(run_id,finished_at,status) VALUES(1,'2026-10-01T04:00:00Z','ok')")
                src.execute("INSERT INTO snapshot_slots VALUES('М1','daily','2026-10-01T06:30','ok',1,NULL)")
                src.execute("INSERT INTO snapshot_slots VALUES('М2','daily','2026-10-01T06:30','failed',1,NULL)")
                src.commit()
            clock.return_value = datetime.datetime(2026,10,1,11,59)
            app.tick()
            launch.assert_not_called()
            clock.return_value = datetime.datetime(2026,10,1,12,0)
            msg = "Запуск без свежих данных по магазину М2"
            self.assertEqual(app.tick(),msg)
            launch.assert_called_once_with("auto",msg)
            with app.local() as db:
                db.execute("""INSERT INTO ml_runs(started,source,path,status,warning)
                    VALUES('2026-10-01T12:00','auto',?,'ok',?)""",(str(self.path),msg))
            self.assertEqual(app.tick(),msg)
            self.assertEqual(launch.call_count,1)
            with app.local() as db:
                db.execute("DELETE FROM ml_runs")
                db.execute("""INSERT INTO ml_runs(started,source,path,status,warning)
                    VALUES('2026-10-01T09:00','manual',?,'ok','Магазин М1 пропущен: идёт сбор в Статистике')""",
                    (str(self.path),))
            with closing(sqlite3.connect(self.path)) as src:
                src.execute("INSERT INTO runs(run_id,shops,started_at,status) VALUES(2,'М1','2026-10-01T08:55:00Z','running')")
                src.commit()
            self.assertEqual(app.tick(),"Ждём окончания сбора в Статистике: М1")
            self.assertEqual(launch.call_count,1)
            with closing(sqlite3.connect(self.path)) as src:
                src.execute("UPDATE runs SET status='ok' WHERE run_id=2")
                src.commit()
            self.assertEqual(app.tick(),msg)
            self.assertEqual(launch.call_count,2)
