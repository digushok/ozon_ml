"""Сервер с настоящим фоновым процессом и отдельной временной базой."""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

import app


class HttpTest(unittest.TestCase):
    def test_server(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app,"DATA",Path(tmp)), \
                patch.dict(os.environ,{"DATA_DIR":tmp}):
            app.init()
            with app.ThreadingHTTPServer(("127.0.0.1",0),app.Handler) as server:
                threading.Thread(target=server.serve_forever,daemon=True).start()
                def call(path,data=None):
                    req = Request("http://127.0.0.1:"+str(server.server_port)+path,
                                  json.dumps(data).encode() if data else None,{"X-Ozon-ML":"1"})
                    with urlopen(req,timeout=15) as response:
                        return response.read()
                try:
                    for path in ["/","/app.js","/style.css","/api/ping"]:
                        self.assertTrue(call(path))
                    call("/api/config",dict(app.DEFAULT,path=str(Path(tmp)/"ozon.db")))
                    call("/api/start",{"demo":True})
                    self.assertTrue(app.LOCK.acquire(timeout=90))
                    app.LOCK.release()
                    demo = json.loads(call("/api/demo"))
                    self.assertEqual(demo["runs"][0]["status"],"ok",demo["runs"])
                    self.assertGreater(demo["last"]["peak_mib"],0)
                    self.assertEqual(len(json.loads(demo["last"]["top10"])),10)
                    self.assertEqual(len(demo["predictions"]),32)
                    self.assertIsNone(json.loads(call("/api/state"))["last"])
                finally:
                    server.shutdown()
