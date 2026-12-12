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
            progress.stage("features", "ничего")
            progress.tick()
            progress.done()
            self.assertFalse(list(Path(tmp).iterdir()))
            progress.start(f, "demo")
            progress.stage("prep", "Подготовка")
            first = progress.read(f)
            self.assertEqual(first["pct"], 0)
            self.assertFalse(first["known"])
            progress.stage("check", "Проверка", 16)
            got = []
            for _ in range(18):
                progress.tick()
                got.append(progress.read(f))
            self.assertTrue(got[-1]["stage"].endswith("16 из 16"))
            self.assertEqual(got[-1]["eta"], 0)
            self.assertEqual(got[-2]["pct"], got[-1]["pct"])
            self.assertTrue(all(g["pct"] <= g["upto"] <= 99.5 for g in got))
            self.assertEqual([g["pct"] for g in got], sorted(g["pct"] for g in got))
            self.assertGreater(got[0]["eta"], 0)
            for key in progress.ORDER[progress.ORDER.index("check")+1:]:
                progress.stage(key, key)
            last = progress.read(f)
            self.assertLessEqual(last["pct"], 99)
            self.assertGreater(last["pct"], got[-1]["pct"])
            progress.done()
            times = json.loads((Path(tmp)/progress.TIMES).read_text(encoding="utf-8"))
            self.assertEqual(set(times["demo"]), set(progress.ORDER))
            self.assertFalse(list(Path(tmp).glob("*.tmp")))
            self.assertIsNone(progress.read(Path(tmp)/"нет.json"))
            progress.start(None)

    def test_shares_follow_last_run(self):
        """Доли этапов — по времени прошлого расчёта того же вида: долгий последний этап занимает почти всю шкалу."""
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/"progress-2.json"
            times = {k: 0. for k in progress.ORDER}
            times["price"] = 90.
            times["check"] = 10.
            (Path(tmp)/progress.TIMES).write_text(json.dumps({"real": times}), encoding="utf-8")
            progress.start(f, "real")
            progress.stage("price", "Смены цены", 2)
            p = progress.read(f)
            self.assertTrue(p["known"])
            self.assertLess(p["pct"], 15)
            self.assertAlmostEqual(p["eta"], 45, 0)
            self.assertAlmostEqual(p["left"], 90.1, 0)
            progress.start(f, "demo")  # у демо своего замера нет — доли по умолчанию
            progress.stage("prep", "x")
            self.assertFalse(progress.read(f)["known"])
            progress.start(None)


if __name__ == "__main__":
    unittest.main()
