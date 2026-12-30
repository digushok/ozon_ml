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
                    for path in ["/","/app.js","/adalerts.js","/style.css","/strict.css","/duo.css","/duo.js","/webfonts/inter-cyrillic-400-normal.woff2","/api/ping","/sw.js","/favicon.ico","/?mode=explain","/?mode=advice","/?mode=ads",
                                 "/icons/icon-192.png","/icons/icon-512.png","/icons/maskable-512.png","/apple-touch-icon.png"]:
                        self.assertTrue(call(path),path)
                    self.assertEqual(json.loads(call("/api/ad_alerts")),{"alerts":[],"ui_url":None})
                    manifest = json.loads(call("/manifest.webmanifest"))
                    self.assertEqual((manifest["display"],manifest["start_url"][:1]),("standalone","/"))
                    sizes = {i["sizes"] for i in manifest["icons"]}
                    self.assertTrue({"192x192","512x512"} <= sizes)
                    self.assertTrue(any(i.get("purpose")=="maskable" for i in manifest["icons"]))
                    for i in manifest["icons"]:
                        png = call(i["src"])
                        self.assertEqual(png[:8],b"\x89PNG\r\n\x1a\n")
                        w,h = int.from_bytes(png[16:20],"big"),int.from_bytes(png[20:24],"big")
                        self.assertEqual(f"{w}x{h}",i["sizes"])
                    page = call("/").decode()
                    for tag in ('rel="manifest"','rel="apple-touch-icon"','name="theme-color"'):
                        self.assertIn(tag,page)
                    call("/api/config",dict(app.DEFAULT,path=str(Path(tmp)/"ozon.db")))
                    call("/api/start",{"demo":True})
                    seen = []
                    while app.LOCK.locked():
                        p = json.loads(call("/api/demo"))["progress"]
                        if p:
                            seen.append(p)
                    self.assertTrue(seen)
                    self.assertTrue(all(0<=p["pct"]<=p["upto"]<=100 and p["stage"] for p in seen))
                    self.assertEqual([p["pct"] for p in seen],sorted(p["pct"] for p in seen))
                    self.assertIsNone(seen[0]["expected"])
                    self.assertIsNone(json.loads(call("/api/demo"))["progress"])
                    self.assertFalse(list(Path(tmp).glob("progress-*")))
                    demo = json.loads(call("/api/demo"))
                    self.assertEqual(demo["runs"][0]["status"],"ok",demo["runs"])
                    self.assertGreater(demo["last"]["peak_mib"],0)
                    self.assertEqual(len(json.loads(demo["last"]["top10"])),10)
                    self.assertEqual(len(demo["predictions"]),44)
                    self.assertIsNone(json.loads(call("/api/state"))["last"])
                    # Страница уже показала эти результаты — второй раз они не читаются и не шлются.
                    light = json.loads(call("/api/demo?have="+demo["token"]))
                    self.assertTrue(light["same"])
                    self.assertNotIn("predictions",light)
                    self.assertEqual({k:light[k] for k in ("last","stale","runs","token")},
                                     {k:demo[k] for k in ("last","stale","runs","token")})
                    call("/api/config",dict(app.DEFAULT,path=str(Path(tmp)/"ozon.db")))
                    self.assertIn("predictions",json.loads(call("/api/demo?have="+demo["token"])))
                    grp = next(c["grp"] for c in demo["catalog"] if c["grp"])
                    sku = next(c["sku"] for c in demo["catalog"] if c["grp"]!=grp)
                    shop = demo["catalog"][0]["shop"]
                    whole = json.loads(call("/api/explore",{"demo":True,"shop":shop,"feature":"age"}))
                    some = json.loads(call("/api/explore",{"demo":True,"shop":shop,"groups":[grp],
                                                          "skus":[sku],"feature":"age"}))
                    self.assertEqual((whole["feature"],some["feature"]),("age","age"))
                    self.assertLess(0,some["units"])
                    self.assertLess(some["units"],whole["units"])
                    text = call("/api/report",{"demo":True,"shop":shop,"groups":[grp],"skus":[sku],
                                               "features":["age"],"labels":{"age":"День партии"}}).decode("utf-8")
                    self.assertTrue(text.startswith("\ufeff"))
                    lines = text.splitlines()
                    self.assertIn("День партии",text)
                    for kind in ("Группа","Товар","Все выбранные"):
                        self.assertTrue(any(l.startswith("Важность;"+shop+";"+kind+";") for l in lines),kind)
                    self.assertTrue(any(l.startswith("Прогноз;") for l in lines))
                    advice = json.loads(call("/api/advice",{"demo":True,"shop":shop}))
                    self.assertTrue(advice["products"])
                    self.assertTrue(all("recs" in p and "steps" in p for p in advice["products"]))
                    # Главная: видеоняню «Северного» не привозили 75 дней (свежая отмена и акт «0 шт» не в счёт).
                    for name,hidden in (("Северный",["203"]),("Южный",[])):
                        a = json.loads(call("/api/advice",{"demo":True,"shop":name}))
                        self.assertTrue(a["supply_known"])
                        self.assertEqual([h["sku"] for h in a["hidden"]],hidden)
                        self.assertEqual(sorted(p["sku"] for p in a["products"])+hidden,
                                         sorted(["201","202","203"]),name)
                    self.assertTrue(any(l.startswith("Что если: цена;") for l in lines))
                    for part in ("Реклама: лаги;","Реклама: проверка;","Реклама: эпизод;","Реклама: по дням;","Реклама: товар;"):
                        self.assertTrue(any(l.startswith(part) for l in lines),part)
                    ads = json.loads(call("/api/ads",{"demo":True,"shop":shop,"skus":[sku]}))
                    self.assertEqual([r["lag"] for r in ads["lag_table"]][:9],[1,2,3,5,7,9,10,11,14])
                    self.assertEqual(ads["cards"][0]["sku"],sku)
                    self.assertIn("verdict",ads["check"])
                    self.assertEqual(ads["min_units"],1)
                finally:
                    server.shutdown()
