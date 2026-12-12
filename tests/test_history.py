import sqlite3
import unittest
from contextlib import closing
from datetime import date

import numpy as np
import pandas as pd

import demo
import features
import model
import shopads


class ForecastHistoryTest(unittest.TestCase):
    def test_future_catalog_and_calendar_lag(self):
        days = pd.date_range("2026-01-01", periods=70)
        ads = pd.DataFrame([(day, "A", str(i), 20 if day == days[8] else 10)
                            for day in days for i in range(2 if day < days[30] else 10)],
                           columns=["day", "shop", "sku", "spend"])
        before = shopads.lag_features(ads[ads.day < days[30]], days[29])
        full = shopads.lag_features(ads, days[-1])
        pd.testing.assert_frame_equal(before, full.iloc[:30])
        self.assertEqual(full.loc[29, "shop_ads_21"], 2)
        missing = shopads.lag_features(ads[ads.day != days[8]], days[-1])
        self.assertTrue(pd.isna(missing.loc[29, "shop_ads_21"]))

    def test_store_gap_only_uses_yesterday_and_earlier(self):
        today = date(2026, 10, 1)
        with closing(sqlite3.connect(":memory:")) as db:
            demo.generate(db, today, 45)
            frame, cols = features.frame(db, today, forecast=True)
        self.assertIn("shop_gap_prev", cols)
        self.assertIn("shop_ads_21", cols)
        day = pd.Timestamp(today)
        for _, part in frame.groupby("shop", observed=True):
            def level(start, end):
                rows = part[(part.day >= start) & (part.day < end) & part.target.notna()]
                return np.average(rows.target, weights=rows.units)
            yesterday = day - pd.Timedelta(days=1)
            expected = level(yesterday, day) - level(yesterday - pd.Timedelta(days=28), yesterday)
            np.testing.assert_allclose(part.loc[part.day == day, "shop_gap_prev"], expected)
            self.assertTrue(part.loc[part.day > day, "shop_gap_prev"].isna().all())

    def test_shop_spikes_use_unit_weights(self):
        rows = pd.DataFrame(dict(shop=["A","A","B"], day=pd.to_datetime(["2026-01-01"]*3),
                                 target=[60.,50.,51.], units=[3,1,1], recent=[50.]*3,
                                 lag=[50.]*3, curve=[50.]*3, category=["X"]*3, age=[5]*3, ratio=[1.]*3))
        scores = model.segments(rows, np.array([55.,50.,52.]), rows.recent, {"A":"One","B":"Two"})
        data = {row[0]: row[1:] for row in scores}
        self.assertEqual(data["Магазин «One» · всплеск"], (4,3.75,7.5,7.5,-3.75))
        self.assertEqual(data["Магазин «Two»"][1], 1)
        self.assertNotIn("Магазин «Two» · всплеск", data)
