import sqlite3
import unittest
from datetime import date

import research as rs


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.d = rs.day("2026-04-01")
        self.a = a = rs.Study("s","Discon","2026-05-02",set())
        for k in "12345":
            a.grp[k] = k if k!="2" else "1"
            for i in range(-14,31):
                a.observe(k,self.d+i,dict(price=100,disc=45+(i>=14)*(6 if k=="1" else 2),
                                          orders=4,ads_expense=50,revenue=1000))
        a.add("bid","1",self.d)
        a.detect()

    def result(self,lag=14):
        r = rs.summarize(rs.measure(self.a,[]),["1"])
        return next((z for z in r["rows"] if z["scope"]=="sku" and z["key"]=="bid" and z["lag"]==lag),None)

    def test_delayed_and_control(self):
        self.assertEqual(self.result(7)["effect"],0)
        row = self.result()
        self.assertEqual((row["raw"],row["bg"],row["effect"]),(6,2,4))
        self.assertEqual(row["status"],"Мало сравнений")
        self.assertEqual(row["paid"],-6)
        self.assertEqual(self.result(30)["n"],1)
        self.assertFalse(rs.summarize(rs.measure(self.a,[]),[])["rows"])

    def test_mixed_and_excluded(self):
        self.a.add("up","1",self.d+5)
        self.assertIsNone(self.result()["effect"])
        self.assertEqual(self.result()["mixed"],1)
        self.a.sales.add(self.d+8)
        self.assertIsNone(self.result())
        self.assertTrue(rs.excluded("birshop","6 сд","",rs.day("2026-12-07"),4,1250))
        self.assertTrue(rs.excluded("Discon","8юсб","",self.d,9,1300))

    def test_no_fake_control_or_unfinished_day(self):
        self.a.batch.add("1")
        self.assertIsNone(self.result()["effect"])
        self.a.end = self.d+14
        self.assertIsNone(self.result())

    def test_card_mix(self):
        for i in (-3,-2,-1):
            self.a.data["1"][self.d+i]["mix"] = {0:(500,300),1:(500,250)}
        self.a.data["1"][self.d+14]["mix"] = {0:(100,60),1:(900,450)}
        self.assertEqual(self.result()["effect"],-2)

    def test_reverse_and_threshold(self):
        a = self.a
        a.spans["bid","1"].update(a.data["1"])
        for i in range(14,31):
            a.data["1"][self.d+i]["ads_expense"] = 450
        a.detect()
        self.assertTrue(a.events["threshold10",""])
        data = rs.measure(a,[])
        z = next(r for r in data["reverse"] if r[:3]==["bid","1",14])
        self.assertEqual(z[3:5],[1,1])

    def test_snapshots_and_manual(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE snap_ad_control(shop,date_msk,slot,campaign_id,sku,bid,payment);
        INSERT INTO snap_ad_control VALUES ('s','2026-03-31','a',1,3,10,'CPC'),
           ('s','2026-04-01','b',1,3,20,'CPC'),('s','2026-04-01','c',1,3,25,'CPC');
        CREATE TABLE events(shop,date_msk,sku,type,new_value);
        INSERT INTO events VALUES ('s','2026-04-01',3,'installment_on','2.5');
        """)
        rs.controls(db,{"s":self.a},date(2026,5,2))
        self.assertEqual(self.a.events["bid","3"],{self.d})
        self.assertEqual(self.a.cost["3",self.d],2.5)

    def test_snapshots_are_ordered_by_slot(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE snap_ad_control(shop,date_msk,slot,campaign_id,sku,bid,payment);
        INSERT INTO snap_ad_control VALUES ('s','2026-04-01','12',1,4,20,'CPC'),
                                          ('s','2026-04-01','09',1,4,10,'CPC');
        """)
        rs.controls(db,{"s":self.a},date(2026,5,2))
        self.assertEqual(self.a.events["bid","4"],{self.d})
        self.assertFalse(self.a.events["lower","4"])

    def test_slow_rise_and_shop_comparison(self):
        a = self.a
        for k in a.grp:
            for i in range(1,8):
                a.data[k][self.d+i]["disc"] = 45+i
        a.add("on",None,self.d)
        a.spans["on",""].update(a.shopdays)
        report = rs.measure(a,[lambda d,t: 2])
        row = next(z for z in report["samples"] if z[:5]==["on","",self.d,7,"shop"])
        self.assertEqual(row[5:8],[7,5,2])
        backward = next(z for z in report["reverse"] if z[:3]==["on","",7])
        self.assertEqual(backward[5],1)
