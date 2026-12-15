"""Магазин, где все товары — партии (карты, флешки): советов «на одной карточке» нет, расчёт не падает (0.17.2)."""
import datetime
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import app
import demo
import explain

TODAY = datetime.date(2026, 12, 9)


class BatchOnlyTest(unittest.TestCase):
    def test_run_without_single_card_items(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "DATA", Path(tmp)), \
                patch.object(explain, "chosen", lambda *a, **k: set()):
            app.init()
            with app.local() as db, closing(sqlite3.connect(":memory:")) as src:
                db.execute("""INSERT INTO ml_runs(id,started,path,source,status,version)
                    VALUES(1,?,?,'manual','running',?)""", (TODAY.isoformat(), app.DEFAULT["path"], app.VERSION))
                demo.generate(src, TODAY)
                app.process(db, src, 1, TODAY, dict(days=90, gain=10))
                self.assertEqual(db.execute("SELECT count(*) FROM ml_advice").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
