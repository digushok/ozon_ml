"""Реакция на цену: формула как в «Поставках», известный спрос находится, будущее не подсматривается, 3сд/4сд — доли."""
import datetime
import sqlite3
import unittest
from contextlib import closing

import numpy as np

import reaction
import reaction_demo

TODAY = datetime.date(2026, 12, 23)
CFG = {"sales": "11.11, чёрная пятница"}


def batches(src, shop="B", line=2):
    from features import sale_days
    import pandas as pd
    ln, out = reaction.LINES[line], []
    sales = {pd.Timestamp(d) for d in sale_days(CFG["sales"], [2026])}
    for no, (key, skus) in sorted(reaction.groups_of(src, shop, ln).items()):
        x = reaction.read_batch(src, shop, no, key, skus, TODAY, sales, reaction.skipper(reaction_demo.NAMES[shop], key))
        x["shares_only"] = no in ln["shares"]
        out.append(x)
    return out


class FormulaTest(unittest.TestCase):
    def test_same_as_prices_tab(self):
        # 128 ГБ: 2 599 → 3 199 при доле 38,6% — числа pricing.forecast («Поставки» 6.3.0)
        f = reaction.multipliers(np.array([[.386, .614]]), np.array([3199/2599, 1.]), np.array([1.5]), np.array([3.5]))[0]
        self.assertAlmostEqual(f[0], .55, places=2)
        self.assertAlmostEqual(f[1], 1.14, places=2)

    def test_exposure(self):
        self.assertAlmostEqual(reaction.exposure(10., 11.), 1., places=6)
        self.assertAlmostEqual(reaction.exposure(10.5, 10.5+1/24), .057, places=6)
        self.assertAlmostEqual(reaction.exposure(10.2, 10.7)+reaction.exposure(10.7, 11.2), 1., places=6)

    def test_changes(self):
        one = [(1., 100.), (2., 100.), (3., 80.), (4., 100.), (5., 120.), (6., 120.)]
        self.assertEqual(reaction.series_changes(one, True), [(5., 100., 120.)])
        both = reaction.merged([(5., 100., 120.)], [(4.95, 100., 120.), (8., 120., 90.)])
        self.assertEqual(both, [(4.95, 100., 120.), (8., 120., 90.)])

    def test_volume(self):
        self.assertEqual(reaction.volume("Карта 1024 ГБ 1 ТБ"), "1 ТБ")
        self.assertEqual(reaction.volume("microSD 64 GB"), "64 ГБ")

    def test_verdict(self):
        t = dict(windows=9, units=100, noise=.1, model=.2, line=.2, now=.3, same=.4)
        self.assertEqual(reaction.verdict([t]*3)[0], "better")
        self.assertEqual(reaction.verdict([t]*2)[0], "few")
        self.assertEqual(reaction.verdict([dict(t, now=.205)]*3)[0], "no")
        self.assertEqual(reaction.verdict([])[0], "few")


class KnownDemandTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with reaction_demo.source(TODAY) as src:
            cls.out = reaction.build(src, TODAY, CFG, reaction_demo.NAMES)
            cls.sd = batches(src)

    def test_known_numbers_found(self):
        true = reaction_demo.TRUE
        for shop in ("D", "B"):
            m = self.out[shop]["lines"][0]["model"]
            self.assertAlmostEqual(m["b"], true["b"], delta=.9)
            self.assertLessEqual(m["eps_lo"], true["eps"])
            self.assertGreaterEqual(m["eps_hi"], true["eps"])
            c = self.out[shop]["clusters"]
            self.assertAlmostEqual(c["keep"], true["keep"], delta=.12)

    def test_learns_only_from_earlier(self):
        tests = {t["key"]: t for t in self.out["D"]["lines"][0]["tests"]}
        self.assertEqual(tests["9микро"]["learned"], [])
        self.assertEqual(tests["11микро"]["learned"], ["9микро", "10микро"])
        self.assertEqual([t["key"] for t in self.out["B"]["lines"][0]["tests"]], ["6сд", "7сд"])
        self.assertEqual(self.out["B"]["lines"][0]["verdict"], "few")
        # Заказы после границы обучения на числа модели не влияют.
        cut = float(self.sd[2]["start"]+5)
        a = reaction.fit(self.sd[:3], until=cut)
        for s in self.sd[2]["segs"]:
            if s["b"] > cut:
                s["n"] = s["n"]*7
        b = reaction.fit(self.sd[:3], until=cut)
        self.assertEqual((a["eps"], a["b"]), (b["eps"], b["b"]))
        np.testing.assert_allclose(a["day"], b["day"])

    def test_shares_only_ignores_volume(self):
        """3сд и 4сд: сколько всего продано — неважно, учат только переходу между объёмами."""
        with reaction_demo.source(TODAY, add={"B": {}, "D": {}}) as src:
            sd = batches(src)[:2]
        self.assertTrue(all(x["shares_only"] for x in sd))
        m = reaction.fit(sd)
        self.assertEqual(m["eps"], reaction.NOW_EPS)
        np.testing.assert_array_equal(m["day"], 1)
        self.assertLess(m["b"], 2.6)

    def test_own_reaction_of_volume(self):
        """У birshop 128 ГБ задан чувствительнее остальных, у Discon объёмы одинаковые; мало смен — поправки нет."""
        vol = {s: {v["name"]: v for v in self.out[s]["lines"][0]["volumes"]} for s in ("D", "B")}
        big = vol["B"]["128 ГБ"]
        self.assertTrue(big["sure"])
        self.assertGreater(big["b"], max(v["b"] for k, v in vol["B"].items() if k != "128 ГБ"))
        self.assertFalse(any(v["sure"] for v in vol["D"].values()))
        x = self.sd[0]
        few = reaction.fit_volumes([dict(x, segs=x["segs"][:3])], 1., 2., None, None, 1.)
        self.assertEqual(few, {})

    def test_formula_kept_when_it_is_right(self):
        with reaction_demo.source(TODAY, true=dict(eps=1.5, b=3.5, keep=.6), add={"D": {}, "B": {}}) as src:
            out = reaction.build(src, TODAY, CFG, reaction_demo.NAMES)
        self.assertEqual(out["D"]["lines"][0]["verdict"], "no")
        t = out["D"]["lines"][0]["total"]
        self.assertLess(t["now"], t["same"])


class DataTest(unittest.TestCase):
    def test_groups_and_missing(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE sku_groups(shop,sku,group_key,group_name)")
            db.executemany("INSERT INTO sku_groups VALUES('D',?,?,?)", [
                (1, "2026-10-26", "11 микро"), (2, "11микро", "11микро"), (3, "старые 11микро хвост", None), (4, "8юсб", "")])
            got = reaction.groups_of(db, "D", reaction.LINES[0])
            self.assertEqual(list(got), [11])
            self.assertEqual(got[11][1], [1, 2])
            self.assertEqual(list(reaction.groups_of(db, "D", reaction.LINES[1])), [8])

    def test_distorted_days(self):
        import pandas as pd
        skip = reaction.skipper("birshop", "6сд")
        self.assertFalse(skip(5, pd.Timestamp("2026-12-08")))        # опыты с ценами 6сд нужны
        self.assertTrue(reaction.skipper("Discon", "11микро")(11, pd.Timestamp("2026-11-28")))
        with reaction_demo.source(TODAY) as src:
            four = next(x for x in batches(src) if x["key"] == "4сд")
        day = reaction.day_no("2026-11-11")
        self.assertTrue(all(s["bad"] == (int(s["a"]) == day) for s in four["segs"]))

    def test_other_shop_and_empty(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE sku_groups(shop,sku,group_key)")
            db.execute("INSERT INTO sku_groups VALUES('X',1,'11микро')")
            self.assertEqual(reaction.build(db, TODAY, CFG, {"X": "Другой"}), {})
            self.assertTrue(reaction.load(db, 1, "X")["none"])


if __name__ == "__main__":
    unittest.main()
