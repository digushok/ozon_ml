"""Реакция скидки на смену цены (0.12.0): примеры аудита, крайние случаи, состав заказов, утечка будущего."""
import datetime
import sqlite3
import unittest
from contextlib import closing

import numpy as np
import pandas as pd

import demo
import features
import reprice

TODAY = datetime.date(2026, 12, 11)


def lines(rows):
    """rows: (sku, время 'ДД.ММ ЧЧ', цена, оплата, штук[, карта, отмена])."""
    out = []
    for r in rows:
        sku, t, p, b, q = r[:5]
        bank = r[5] if len(r) > 5 else 0
        out.append(dict(sku=str(sku), t=pd.Timestamp("2026-"+t[3:5]+"-"+t[:2]+" "+t[6:]+":00"), price=float(p),
                        paid=float(b) if b is not None else np.nan, q=float(q), premium=0., bank=float(bank),
                        cancelled=bool(r[6]) if len(r) > 6 else False, inst=0.))
    x = pd.DataFrame(out)
    x["day"] = x.t.dt.normalize()
    return x


class AbsorbTest(unittest.TestCase):
    def test_registrator_and_dzh1_differ(self):
        r = reprice.absorb(4129, 4549, 1809.62, 1825.74)
        self.assertAlmostEqual(r["b_expected"], 1993.69, places=1)
        self.assertAlmostEqual(r["absorbed"], 167.95, places=1)
        self.assertAlmostEqual(r["pp"], 3.69, places=2)
        self.assertAlmostEqual(r["share"], .91, places=2)
        self.assertAlmostEqual(r["buyer_change"], 16.12, places=2)
        # Покупатель доплатил 0,9% — в допуске ±1%: «оплата практически сохранилась», доля 91% остаётся точной.
        self.assertEqual(r["case"], "hold")
        j = reprice.absorb(4300, 5300, 1892.86, 2295.45)
        self.assertAlmostEqual(j["pp"], .71, places=2)
        self.assertAlmostEqual(j["absorbed"], 38, delta=1)
        self.assertAlmostEqual(j["share"], .09, places=2)
        self.assertEqual(j["case"], "partial")
        self.assertGreater(r["share"]-j["share"], .5)

    def test_other_audit_examples(self):
        d = reprice.absorb(2799, 2950, 1233.96, 1248.31)
        self.assertAlmostEqual(d["pp"], 1.77, places=2)
        self.assertAlmostEqual(d["absorbed"], 52, delta=1)
        self.assertAlmostEqual(d["share"], .78, places=2)
        r = reprice.absorb(4120, 4730, 1667.62, 1869.82)
        self.assertAlmostEqual(r["pp"], .95, places=2)
        self.assertAlmostEqual(r["absorbed"], 45, delta=1)
        self.assertAlmostEqual(r["share"], .18, places=2)

    def test_zero_full_and_over_compensation(self):
        a = reprice.absorb(2000, 2200, 1000, 1100)
        self.assertAlmostEqual(a["d0"], 50)
        self.assertAlmostEqual(a["d1"], 50)
        self.assertAlmostEqual(a["share"], 0)
        self.assertEqual(a["case"], "flat")
        b = reprice.absorb(2000, 2200, 1000, 1000)
        self.assertAlmostEqual(b["share"], 1)
        self.assertEqual(b["case"], "hold")
        c = reprice.absorb(2000, 2200, 1000, 980)
        self.assertAlmostEqual(c["share"], 1.2)
        self.assertEqual(c["case"], "cheaper")

    def test_hold_tolerance_keeps_exact_numbers(self):
        r = reprice.absorb(2000, 2200, 1000, 1008)
        self.assertEqual(r["case"], "hold")
        self.assertAlmostEqual(r["share"], .92)
        self.assertEqual(reprice.absorb(2000, 2200, 1000, 1008, hold=.5)["case"], "partial")

    def test_small_denominator_only_rubles_and_pp(self):
        r = reprice.absorb(2000, 2004, 1000, 1001)
        self.assertIsNone(r["share"])
        self.assertIsNotNone(r["pp"])
        self.assertIsNotNone(r["absorbed"])

    def test_price_down_labels(self):
        r = reprice.absorb(2200, 2000, 1100, 1050)
        self.assertEqual(r["direction"], "down")
        self.assertIn("съела", r["case_text"])
        self.assertAlmostEqual(r["share"], .5)


class MixTest(unittest.TestCase):
    def test_only_shares_change(self):
        # Скидка внутри типа постоянна: с картой 60%, без — 50%. Доля карт растёт с 25% до 75%.
        before = lines([(1, "01.11 10", 2000, 1000, 3, 0), (1, "01.11 11", 2000, 800, 1, 1)])
        after = lines([(1, "02.11 10", 2000, 1000, 1, 0), (1, "02.11 11", 2000, 800, 3, 1)])
        obs0 = reprice.paid_stats(before)["disc_sums"]
        obs1 = reprice.paid_stats(after)["disc_sums"]
        self.assertGreater(obs1-obs0, 4)
        m = reprice.standardized(before, after)
        self.assertAlmostEqual(m["pp_standardized"], 0)
        self.assertAlmostEqual(m["bank_before"], .25)
        self.assertAlmostEqual(m["bank_after"], .75)

    def test_same_price_two_windows(self):
        x = lines([(1, "01.11 10", 2000, 1000, 3), (1, "05.11 10", 2000, 900, 3)])
        x["period"] = [0, 1]
        r = reprice.compare_same_price(x)
        self.assertTrue(r["available"])
        self.assertAlmostEqual(r["rows"][0]["d0"], 50)
        self.assertAlmostEqual(r["rows"][0]["d1"], 55)
        y = lines([(1, "01.11 10", 2000, 1000, 3), (1, "05.11 10", 2100, 900, 3)])
        y["period"] = [0, 1]
        self.assertFalse(reprice.compare_same_price(y)["available"])

    def test_matched_card_comparison(self):
        x = lines([(1, "01.11 10", 2000, 1000, 3, 0), (1, "01.11 11", 2000, 930, 3, 1),
                   (1, "02.11 10", 2000, 1000, 2, 0), (1, "02.11 11", 2000, 930, 3, 1)])
        r = reprice.matched(x, "bank")
        self.assertEqual(r["cells"], 1)
        self.assertEqual(r["higher"], 1)
        self.assertAlmostEqual(r["median"], 3.5)


class EventsTest(unittest.TestCase):
    def rows(self, absorbed=True):
        # Цена 4129 → 4549 в 12:00 02.11; затем мелкая смена 4549 → 4560 в 20:00 02.11 обрезает окно после.
        r = [(7, "01.11 %02d" % h, 4129, 1809.62, 1) for h in (8, 12, 16, 20)]
        r += [(7, "02.11 %02d" % h, 4549, 1825.74 if absorbed else 1993.69, 1) for h in (12, 14, 16, 18)]
        r += [(7, "02.11 19", 4549, None, 2, 0, True)]
        r += [(7, "02.11 20", 4560, 1830, 1), (7, "03.11 09", 4560, 1830, 1)]
        return lines(r)

    def test_event_window_cut_and_orders(self):
        evs = reprice.events(self.rows(), pd.Timestamp("2026-11-10"))
        self.assertEqual(len(evs), 1)
        e = evs[0]
        self.assertEqual(e["t"], pd.Timestamp("2026-11-02 12:00"))
        self.assertAlmostEqual(e["hours_after"], 8)
        self.assertTrue(e["incomplete"])
        self.assertEqual(e["lines_before"], 3)      # 08:00 01.11 — раньше 24 часов
        self.assertEqual(e["lines_after"], 4)
        self.assertEqual(e["orders_after"], 6)      # с отменённой позицией
        self.assertEqual(e["cancel_after"], 2)
        self.assertAlmostEqual(e["m"]["share"], .91, places=2)

    def test_too_few_lines(self):
        x = self.rows()
        x = x[~((x.t.dt.day == 1) & (x.t.dt.hour < 16))]
        e = reprice.events(x, pd.Timestamp("2026-11-10"))[0]
        self.assertFalse(e["ok"])
        self.assertIsNone(e["m"])

    def test_episodes_and_scenario(self):
        rows = []
        base = pd.Timestamp("2026-09-01")
        price, pay = 2000., 1000.
        # Пять разнесённых эпизодов повышения: два подряд (+5% и +5% через 2 дня) — один эпизод.
        for k, gap in enumerate((0, 2, 20, 40, 60, 80)):
            t = base+pd.Timedelta(days=gap)
            for h in (8, 10, 12, 14):
                rows.append(dict(t=t-pd.Timedelta(hours=h), price=price, paid=pay))
            price, pay = price*1.05, pay*1.01
            for h in (0, 2, 4, 6):
                rows.append(dict(t=t+pd.Timedelta(hours=h), price=price, paid=pay))
        x = pd.DataFrame(rows).assign(sku="9", q=1., premium=0., bank=0., cancelled=False, inst=0.)
        x["day"] = x.t.dt.normalize()
        evs = reprice.events(x, pd.Timestamp("2026-12-01"))
        self.assertEqual(len(evs), 6)
        self.assertEqual(len({e["episode"] for e in evs}), 5)
        sc = reprice.scenario(evs, "9", price, pay)
        up = sc["cases"][0]
        self.assertEqual(up["episodes"], 5)
        self.assertTrue(1.5 < up["pp"] < 50*(1-1.01/1.05)+1e-9)
        self.assertGreater(up["share"], .7)
        self.assertEqual(up["check"]["n"], 4)
        self.assertLess(up["check"]["mae"], up["check"]["mae_naive"])
        self.assertEqual(len(up["examples"]), 3)
        down = sc["cases"][1]
        self.assertIn("Нет ответа", down["status"])


class LeakTest(unittest.TestCase):
    def test_inputs_for_day_d_ignore_day_d_and_later(self):
        """Тест 8: оплаты, заказы, реклама, акции и скидки за D и позже не меняют входы прогноза на D."""
        D = "2026-11-19"
        with closing(sqlite3.connect(":memory:")) as src:
            demo.generate(src, TODAY, 60)
            a, cols = features.frame(src, TODAY)
            src.execute("UPDATE hist_posting_item SET customer_price=customer_price*.7, quantity=quantity+3, "
                        "actions='[\"Рассрочка 0-0-6\"]' WHERE date_msk>=?", (D,))
            src.execute("UPDATE hist_posting SET status='cancelled' WHERE posting_number LIKE '%-"+D+"%'")
            src.execute("UPDATE mart_daily_sku SET ads_expense=ads_expense*10+5000, ozon_actions=1-coalesce(ozon_actions,0) "
                        "WHERE date_msk>=?", (D,))
            src.execute("UPDATE snap_price SET idx_ozon_min_price=idx_ozon_min_price*2 WHERE date_msk>=?", (D,))
            b, _ = features.frame(src, TODAY)
        keep = [c for c in cols if c not in ("shop", "sku")]
        pa = a[a.day <= pd.Timestamp(D)].set_index(["shop", "sku", "day"])[keep].sort_index()
        pb = b[b.day <= pd.Timestamp(D)].set_index(["shop", "sku", "day"])[keep].sort_index()
        self.assertEqual(len(pa), len(pb))
        pd.testing.assert_frame_equal(pa.astype("object").where(pa.notna(), None),
                                      pb.astype("object").where(pb.notna(), None))


class DemoTest(unittest.TestCase):
    def test_demo_build(self):
        with closing(sqlite3.connect(":memory:")) as src:
            demo.generate(src, TODAY, 60)
            x = reprice.read(src, TODAY)
            b = reprice.build(x, TODAY, {"Северный": {"201", "202", "203"}})
        d = b["Северный"]["data"]
        self.assertGreater(d["card_cmp"]["cells"], 5)
        self.assertEqual(d["card_cmp"]["higher"], d["card_cmp"]["cells"])
        self.assertTrue(d["events"])
        self.assertEqual({r["key"] for r in d["levers"]}, {"price_up", "installment", "bank"})
        sc = b["Северный"]["skus"]["201"]
        self.assertEqual([c["direction"] for c in sc["cases"]], ["up", "down"])


if __name__ == "__main__":
    unittest.main()
