import json
import tempfile
import unittest
from pathlib import Path

import progress


class ProgressTest(unittest.TestCase):
    def test_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/"progress-1.json"
            progress.start(None)
            progress.step(5,"ничего")
            progress.tick()
            self.assertFalse(f.exists())
            progress.start(f)
            progress.step(5,"Признаки",12)
            self.assertEqual(progress.read(f)["upto"],12)
            progress.span(12,66,16,"Проверка")
            got = []
            for _ in range(18):
                progress.tick()
                got.append(progress.read(f))
            self.assertAlmostEqual(got[0]["pct"],12+54/16,1)
            self.assertEqual(got[-1]["pct"],66)
            self.assertTrue(got[-1]["stage"].endswith("16 из 16"))
            self.assertTrue(all(g["pct"]<=g["upto"]<=66 for g in got))
            self.assertFalse(list(Path(tmp).glob("*.tmp")))
            self.assertIsNone(progress.read(Path(tmp)/"нет.json"))
            progress.start(None)
