"""Реклама магазина и скидка Озона: проверки без базы, на синтетических кадрах."""
import unittest
from random import Random

import numpy as np
import pandas as pd

import shopads as sa

TODAY = pd.Timestamp("2026-10-01")


def fixture(days=200, skus=12, bursts=(), lag=10, effect=4., hold=5, smooth=False, burst_sku="0", burst_len=1,
            stable_ads=(), seed=5, skip_day=None, burst_skus=1):
    """Магазин: у каждого SKU ровный расход, у burst_sku — всплески. Через lag дней скидка всех остальных
    поднимается на effect (одним днём или плавно), держится hold дней и возвращается."""
    rng = Random(seed)
    first = TODAY-pd.Timedelta(days=days)
    rise = {}
    for b in bursts:
        for k in range(hold):
            t = b+pd.Timedelta(days=lag+k)
            rise[t] = effect*min(1., (k+1)/hold) if smooth else effect
    panel, ads = [], []
    for i in range(days):
        t = first+pd.Timedelta(days=i)
        if t == skip_day:
            continue
        for k in range(skus):
            s = str(k)
            group = "g"+s if k else "promo"
            boost = 0. if s == burst_sku else rise.get(t, 0.)
            panel.append(dict(shop="m", sku=s, group_key=group, day=t, units=6, card=k % 2 == 0,
                              target=20+k+boost+rng.uniform(-.4, .4)))
            spend = 100.+rng.uniform(-5, 5)
            if k < burst_skus and any(b <= t < b+pd.Timedelta(days=burst_len) for b in bursts):
                spend += 2000.
            ads.append(dict(shop="m", sku=s, day=t, spend=spend, cpc=spend, cpo=0., revenue=10*spend+1000,
                            orders_sum=None))
    return pd.DataFrame(panel), pd.DataFrame(ads)


def bursts(n=8, every=19, start=30):
    return [TODAY-pd.Timedelta(days=200)+pd.Timedelta(days=start+every*i) for i in range(n)]


def shop(panel, ads, today=TODAY, **kw):
    return sa.Shop("m", panel, ads, pd.DataFrame(columns=["shop", "day"]), today, **kw)


class ContributionTest(unittest.TestCase):
    def test_sku_share(self):
        c = sa.contribution(10000, 12000, 1000, 2500)
        self.assertEqual(c["delta"], 2000)
        self.assertEqual(c["sku"], 1500)
        self.assertEqual(c["others"], 500)
        self.assertAlmostEqual(c["share"], .75)

    def test_opposite_moves_are_not_budget_burst(self):
        c = sa.contribution(10000, 9000, 1000, 2000)
        self.assertIsNone(c["share"])
        self.assertIn("не всплеск бюджета", c["note"])
        # День магазина 9 000 при ровных 10 000 до этого — не повышенный.
        days = pd.date_range(TODAY-pd.Timedelta(days=10), periods=10)
        ads = pd.DataFrame([dict(shop="m", sku=s, day=t, spend=(1000 if s == "a" else 9000) if i < 9 else
                                 (2000 if s == "a" else 7000), cpc=None, cpo=None, revenue=None, orders_sum=None)
                            for i, t in enumerate(days) for s in ("a", "b")])
        panel = pd.DataFrame([dict(shop="m", sku=s, group_key=s, day=t, units=6, card=True, target=10.)
                              for t in days for s in ("a", "b")])
        s = shop(panel, ads, today=days[-1]+pd.Timedelta(days=1))
        self.assertEqual(s.d.spend.iloc[-2], 9000)
        self.assertEqual(s.d.elevated.iloc[-2], 0)
        self.assertEqual(s.eps, [])

    def test_near_zero_and_unknown(self):
        self.assertIn("почти не изменился", sa.contribution(10000, 10010, 100, 300)["note"])
        self.assertIsNone(sa.contribution(None, 100, 1, 2)["share"])


class DrrTest(unittest.TestCase):
    def test_ratio_of_sums(self):
        self.assertAlmostEqual(sa.drr([100, 900], [1000, 3000]), 25.)
        self.assertAlmostEqual(sa.drr([100, 900], [1000, 1000]), 50.)
        self.assertIsNone(sa.drr([100], [0]))
        self.assertIsNone(sa.drr([None], [100]))

    def test_split(self):
        # Выручка упала с 4 000 до 2 000 при прежнем расходе 1 000: рост целиком из-за выручки.
        s = sa.drr_split(1000, 4000, 1000, 2000)
        self.assertAlmostEqual(s["before"], 25.)
        self.assertAlmostEqual(s["after"], 50.)
        self.assertAlmostEqual(s["spend"], 0.)
        self.assertAlmostEqual(s["revenue"], 25.)
        s = sa.drr_split(1000, 4000, 1500, 3000)
        self.assertAlmostEqual(s["spend"]+s["revenue"], s["change"])


class GeneralEffectTest(unittest.TestCase):
    def frame(self):
        t0, t1 = TODAY-pd.Timedelta(days=2), TODAY-pd.Timedelta(days=1)
        rows = []
        moves = {"a": 7.5, "b": 4, "c": 5, "d": 6, "e": 7, "f": 8}
        for s, v in moves.items():
            rows += [dict(shop="m", sku=s, group_key="G" if s == "a" else s, day=t0, units=6, card=True, target=10.),
                     dict(shop="m", sku=s, group_key="G" if s == "a" else s, day=t1, units=6, card=True, target=10+v)]
        return pd.DataFrame(rows), t1

    def test_background_excess_and_jump_without_a(self):
        panel, t1 = self.frame()
        ch = sa.changes(panel, 5)
        bg = sa.background(ch, t1, skus=["a"])
        self.assertEqual(bg["median"], 6)
        self.assertEqual(bg["n"], 5)
        own = float(ch[ch.sku == "a"].change.iloc[0])
        self.assertAlmostEqual(own-bg["median"], 1.5)
        self.assertGreaterEqual(bg["median"], sa.JUMP)      # скачок есть и без A
        self.assertEqual(sa.background(ch, t1, groups=["G"])["n"], 5)
        self.assertIsNotNone(bg["weighted"])

    def test_control_keeps_stable_ads(self):
        panel, t1 = self.frame()
        days = pd.date_range(TODAY-pd.Timedelta(days=12), TODAY-pd.Timedelta(days=1))
        ads = pd.DataFrame([dict(shop="m", sku=s, day=t, spend=100. if s != "b" or t < t1 else 300.,
                                 cpc=None, cpo=None, revenue=None, orders_sum=None)
                            for t in days for s in "abcdef"])
        s = shop(panel, ads, min_skus=4)
        st = s.stable(t1)
        self.assertTrue(st["c"] and st["f"] and st["a"])
        self.assertFalse(st["b"])
        o = s.outcome(t1, ["a"], ["G"], stable_on=t1)
        self.assertEqual(o["n"], 4)
        self.assertEqual(o["median"], 6.5)

    def test_few_skus_not_enough(self):
        panel, t1 = self.frame()
        ch = sa.changes(panel, 5)
        self.assertEqual(sa.background(ch[ch.sku.isin(["a", "b", "c"])], t1)["status"], sa.NOT_ENOUGH)
        self.assertEqual(len(sa.changes(panel.assign(units=4), 5)), 0)


class LagTest(unittest.TestCase):
    def test_lag_10_found_on_exact_calendar_day(self):
        panel, ads = fixture(bursts=bursts())
        s = shop(panel, ads)
        self.assertEqual(len(s.eps), 8)
        rows = {r["lag"]: r for r in s.lag_table(sa.LAGS)}
        r10 = rows[10]["all"]
        self.assertEqual(r10["rate"], 1.)
        self.assertLess(r10["base_rate"], .05)
        self.assertEqual(rows[10]["episodes"]["hits"], rows[10]["episodes"]["known"])
        self.assertEqual(rows[10]["status"], "")
        for L in (1, 3, 7, 9, 11, 14):
            self.assertLess(rows[L]["all"]["rate"], .5, L)
        # Признак для даты t — отношение расхода ровно за 10 календарных дней до неё.
        f = s.table(sa.LAGS)
        b = bursts()[2]
        self.assertGreater(f.at[b+pd.Timedelta(days=10), "C_r10"], 2)
        self.assertLess(f.at[b+pd.Timedelta(days=9), "C_r10"], 1.2)
        self.assertEqual(sa.pick_lag(f, f.index[f.index < TODAY], sa.LAGS), 10)
        # Контроль: товары со стабильной своей рекламой тоже показывают скачок.
        self.assertEqual(rows[10]["control"]["rate"], 1.)

    def test_missing_calendar_day_does_not_shorten_lag(self):
        b = bursts()
        skip = b[3]+pd.Timedelta(days=4)
        panel, ads = fixture(bursts=b, skip_day=skip)
        s = shop(panel, ads)
        self.assertTrue(pd.isna(s.d.at[skip, "spend"]))     # пропуск — не ноль расхода
        f = s.table(sa.LAGS)
        self.assertGreater(f.at[b[3]+pd.Timedelta(days=10), "C_r10"], 2)
        self.assertTrue(pd.isna(f.at[b[3]+pd.Timedelta(days=9), "C_r10"]) or f.at[b[3]+pd.Timedelta(days=9), "C_r10"] < 1.2)
        rows = {r["lag"]: r for r in s.lag_table(sa.LAGS)}
        self.assertEqual(rows[10]["all"]["rate"], 1.)
        self.assertLess(rows[9]["all"]["rate"], .5)

    def test_smooth_rise_without_one_day_jump(self):
        panel, ads = fixture(bursts=bursts(), smooth=True, effect=5, hold=7)
        s = shop(panel, ads)
        rows = {r["lag"]: r for r in s.lag_table(sa.LAGS)}
        self.assertLess(s.d.y.max(), sa.JUMP)                 # однодневного скачка нет
        self.assertEqual(rows[10]["all"]["rate"], 0.)
        g = rows[10]["gradual"]
        self.assertGreater(g["mean"], g["base_mean"]+1)       # постепенный подъём виден

    def test_cumulative_spend_for_10_days(self):
        panel, ads = fixture(bursts=bursts(), burst_len=1)
        s = shop(panel, ads)
        f = s.table(sa.LAGS)
        b = bursts()[2]
        self.assertGreater(f.at[b+pd.Timedelta(days=5), "C_c10"], 1.15)
        self.assertLess(f.at[b, "C_c10"], 1.05)

    def test_reverse_order(self):
        panel, ads = fixture(bursts=bursts())
        s = shop(panel, ads)
        rows = {r["lag"]: r for r in s.reverse(sa.LAGS)}
        # Скидки растут после рекламы, а не до: после скачка расход через 10 дней не растёт.
        self.assertEqual(rows[10]["jump"]["rate"], 0.)


class LeakTest(unittest.TestCase):
    def test_forecast_and_lag_ignore_day_d_and_later(self):
        D = TODAY-pd.Timedelta(days=20)
        panel, ads = fixture(bursts=bursts())
        a = sa.build(panel, ads, pd.DataFrame(columns=["shop", "day"]), D)["m"]["data"]
        panel2, ads2 = panel.copy(), ads.copy()
        late = ads2.day >= D
        ads2.loc[late, "spend"] = ads2.loc[late, "spend"]*7+5000
        ads2.loc[late, "revenue"] = 1.
        late = panel2.day >= D
        panel2.loc[late, "target"] = panel2.loc[late, "target"]+30
        panel2.loc[late, "units"] = 99
        b = sa.build(panel2, ads2, pd.DataFrame(columns=["shop", "day"]), D)["m"]["data"]
        self.assertEqual(a["forecast"], b["forecast"])
        self.assertEqual(a["forecast"]["lag"], b["forecast"]["lag"])
        self.assertEqual(a["check"]["lags"], b["check"]["lags"])
        self.assertEqual(a["lag_table"], b["lag_table"])


class EpisodeTest(unittest.TestCase):
    def test_three_day_burst_of_ten_skus_is_one_episode(self):
        b = [TODAY-pd.Timedelta(days=30)]
        panel, ads = fixture(days=60, bursts=b, burst_len=3, burst_skus=10)
        s = shop(panel, ads)
        self.assertEqual(len(s.eps), 1)
        e = s.eps[0]
        self.assertEqual(e["days"], 3)
        self.assertEqual(e["affected"], 10)
        self.assertEqual(e["kind"], "несколько дней подряд")

    def test_start_from_zero_and_texts(self):
        b = [TODAY-pd.Timedelta(days=30)]
        panel, ads = fixture(days=60, bursts=b)
        ads.loc[(ads.sku == "0") & (ads.day < b[0]), "spend"] = 0.
        s = shop(panel, ads)
        e = s.eps[0]
        self.assertEqual(e["main"], "0")
        self.assertTrue(e["from_zero"])
        t = sa.episode_text(s, e, {"0": "MagSafe"})
        self.assertIn("MagSafe", t["lines"][1])
        self.assertIn("старт с нуля", t["lines"][1])
        self.assertGreaterEqual(len(t["explanations"]), 3)

    def test_not_enough_episodes(self):
        panel, ads = fixture(bursts=bursts(n=2))
        s = shop(panel, ads)
        rows = {r["lag"]: r for r in s.lag_table(sa.LAGS)}
        self.assertEqual(rows[10]["status"], sa.NOT_ENOUGH)

    def test_short_history_check(self):
        panel, ads = fixture(days=30, bursts=[])
        s = shop(panel, ads)
        r = sa.check(s, sa.LAGS)
        self.assertTrue(r["verdict"].startswith(sa.NOT_ENOUGH))

    def test_missing_spend_is_not_zero(self):
        panel, ads = fixture(days=60, bursts=[])
        ads = ads[ads.day < TODAY-pd.Timedelta(days=10)]
        s = shop(panel, ads)
        tail = s.d[s.d.index >= TODAY-pd.Timedelta(days=10)]
        self.assertTrue(tail.spend.isna().all())
        self.assertTrue(tail.elevated.isna().all())


class ModelCheckTest(unittest.TestCase):
    def test_spend_adds_accuracy_when_effect_is_real(self):
        panel, ads = fixture(bursts=bursts(n=9, every=17, start=20))
        built = sa.build(panel, ads, pd.DataFrame(columns=["shop", "day"]), TODAY)["m"]["data"]
        m = built["check"]["models"]
        self.assertLess(m["C"]["mae"], m["A"]["mae"])
        self.assertTrue(all(L == 10 for L in built["check"]["lags"]))
        self.assertTrue(built["check"]["verdict"].startswith("Реклама добавила точность"))
        self.assertIn(built["forecast"]["model"], ("C", "D"))

    def test_no_effect_no_gain(self):
        panel, ads = fixture(bursts=bursts(n=9, every=17, start=20), effect=0.)
        built = sa.build(panel, ads, pd.DataFrame(columns=["shop", "day"]), TODAY)["m"]["data"]
        self.assertTrue(built["check"]["verdict"].startswith("Реклама точности не добавила"))
        self.assertIn(built["forecast"]["model"], ("A", "B"))


if __name__ == "__main__":
    unittest.main()
