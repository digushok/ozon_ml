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


class SnapshotProgressTest(unittest.TestCase):
    def test_copy_moves_the_bar(self):
        """Копия базы Статистики двигает шкалу этапа «prep» по страницам, без «N из M» в подписи."""
        import sqlite3
        from contextlib import closing
        import features
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/"ozon.db"
            with closing(sqlite3.connect(src)) as c:
                c.execute("CREATE TABLE t(x TEXT)")
                c.executemany("INSERT INTO t VALUES(?)", [("x"*2000,) for _ in range(3000)])
                c.commit()
            f = Path(tmp)/"progress-2.json"
            progress.start(f, "real")
            progress.stage("prep", "Копия базы Статистики")
            seen = []
            orig = progress._write

            def spy():
                orig()
                seen.append(progress.read(f))
            progress._write = spy
            try:
                with features.snapshot(src, Path(tmp)) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM t").fetchone()[0], 3000)
            finally:
                progress._write = orig
            self.assertGreaterEqual(len(seen), 2)
            self.assertEqual(seen[-1]["stage"], "Копия базы Статистики")
            pcts = [s["pct"] for s in seen]
            self.assertEqual(pcts, sorted(pcts))
            self.assertGreater(pcts[-1], pcts[0])
