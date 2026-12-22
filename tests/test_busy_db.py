"""Страница открывается, пока расчёт пишет в базу, а ошибка сервера приходит текстом, не пустым ответом."""
import contextlib
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app


class BusyDbTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/"ml.db"
        for p in (patch.object(app,"DATA",Path(tmp.name)),contextlib.redirect_stderr(io.StringIO())):
            p.__enter__()
            self.addCleanup(p.__exit__,None,None,None)
        self.server = app.ThreadingHTTPServer(("127.0.0.1",0),app.Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, data=None):
        req = Request(f"http://127.0.0.1:{self.server.server_port}{path}",
                      json.dumps(data).encode() if data else None,{"X-Ozon-ML":"1"})
        try:
            with urlopen(req,timeout=10) as r:
                return r.status,json.loads(r.read())
        except HTTPError as e:
            with e:
                return e.code,json.loads(e.read())

    def test_state_while_run_writes(self):
        # База прежней версии: обычный журнал, настройки уже сохранены.
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE settings(id INTEGER PRIMARY KEY, value TEXT)")
            db.execute("INSERT INTO settings VALUES(1,?)",(json.dumps({"days":77,"target":"change"}),))
        app.init()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE big(x)")
            db.commit()
            # Больше кеша SQLite (2 МБ): без WAL запись уходит на диск и закрывает базу для чтения.
            db.executemany("INSERT INTO big VALUES(?)",[("x"*3000,)]*3000)
            code,state = self.call("/api/state")
            self.assertEqual((code,state["config"]["days"]),(200,77))
            db.rollback()

    def test_errors_are_json(self):
        app.init()
        for exc,want in ((sqlite3.OperationalError("database is locked"),503),(RuntimeError("сбой"),500),(KeyError("x"),500)):
            with patch.object(app,"state",side_effect=exc):
                code,body = self.call("/api/state")
                self.assertEqual(code,want)
                self.assertTrue(body["error"])
        with patch.object(app,"advising",side_effect=sqlite3.OperationalError("database is locked")):
            self.assertEqual(self.call("/api/advice",{"shop":"1"})[0],503)
        with patch.object(app,"advising",side_effect=ValueError("Нет готового расчёта")):
            self.assertEqual(self.call("/api/advice",{"shop":"1"}),(400,{"error":"Нет готового расчёта"}))


if __name__=="__main__":
    unittest.main()
