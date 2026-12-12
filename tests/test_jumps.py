import csv
import io
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import details
import jumps
import shopads


def example():
    dates = pd.date_range("2026-01-01", periods=180)
    days = np.arange(len(dates))
    spend = 100 + days % 13
    return pd.DataFrame(dict(spend=spend, revenue=1000., drr=spend/10, drr_spend=spend, drr_revenue=1000.,
                             price_change=0.01, units=40., ratio=spend/100, n=7, sale=0, skip=0,
                             y=np.select([days%12 == 1, days%12 == 3, days%12 == 5], [3., 5., 10.], 0.)),
                        index=dates)


class JumpTest(unittest.TestCase):
    def test_nested_and_export(self):
        d = example()
        today = d.index[-1] + pd.Timedelta(days=1)
        result = shopads.clean(jumps.analyze(d, today))
        self.assertEqual(len(result["forecasts"]), 3)
        for i, f in enumerate(result["forecasts"]):
            self.assertEqual(f["day"], str((today + pd.Timedelta(days=i)).date()))
            self.assertEqual(f["dates"], 84)
            low, middle, high = f["thresholds"]
            self.assertEqual([low["events"], middle["events"], high["events"]], [21, 14, 7])
            self.assertTrue(1 >= low["probability"] >= middle["probability"] >= high["probability"] >= 0)
            self.assertIsNotNone(f["jump_mae"])
        self.assertTrue(result["comparisons"])
        stream = io.StringIO()
        details.jump_report(csv.writer(stream), "Demo", result)
        self.assertIn("Скачки · события", stream.getvalue())
        self.assertIn("Скачки · прогноз", stream.getvalue())

    def test_forecast_origin_and_training_cutoff(self):
        d = example()
        today = d.index[-1]
        x = pd.DataFrame({"when": d.index.dayofyear}, index=d.index)
        def verify(train, target, test):
            self.assertLess(target.index.max().dayofyear, test.when.iloc[0] + 1)
            self.assertEqual(test.when.iloc[0], test.index[0].dayofyear - 3
                             if len(test) > 1 else today.dayofyear - 1)
            return np.zeros(len(test)), np.zeros((len(test), 3)), np.zeros(3)
        with patch.object(jumps, "estimate", side_effect=verify):
            jumps.forecast(x.iloc[:-1], d.y.iloc[:-1], today, 3)

    def test_event_uses_only_preceding_days(self):
        d = example()
        day = d.index[121]
        d.loc[day:, "spend"] = 99999
        d.loc[d.index[115], "revenue"] = np.nan
        d.loc[d.index[120], "drr_spend"] = 300
        d.loc[day, "sale"] = 1
        result = jumps.analyze(d, d.index[-1])
        event = next(e for e in result["events"] if e["day"] == day)
        self.assertTrue(event["sale"])
        self.assertTrue(np.isnan(event["values"]["revenue_7"]))
        self.assertAlmostEqual(event["values"]["price_7"], 1)
        self.assertAlmostEqual(event["values"]["spend_7"],
                               100*(d.spend.iloc[114:121].sum()/d.spend.iloc[107:114].sum()-1))

    def test_no_events_or_short_history(self):
        d = example()
        d["y"] = 0.
        result = jumps.analyze(d, d.index[-1])
        self.assertFalse(result["events"])
        for f in result["forecasts"]:
            self.assertTrue(all(t["probability"] is None for t in f["thresholds"]))
        result = jumps.analyze(d, d.index[15])
        self.assertTrue(all(f["status"] for f in result["forecasts"]))
