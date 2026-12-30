import json
import os
import signal
import tempfile
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from contextlib import contextmanager, closing
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from version import VERSION

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv("DATA_DIR", ROOT/"data"))
# Новые установки — цель «изменение за сутки». Настройки до 0.7.0 без цели остаются на «скидке дня».
DEFAULT = dict(path="/ozon_data/ozon.db", at="08:00", fallback="12:00", days=90, gain=10, target="change",
               sales="11.11, чёрная пятница", batch_words="карта памяти, карты памяти, карты, флеш", explain_skus="",
               ads_skip="", ads_min_units=5, price_hold=1.0)
LOCK = threading.Lock()
STOPPING = False
INTERRUPTED = "Расчёт прерван при остановке сервера"
MSK = timezone(timedelta(hours=3))
STATUS = "Ожидание расписания"
SETTINGS = time.time_ns()   # меняется при сохранении настроек: пометки «предварительно» могли стать другими


def now():
    return datetime.now(MSK)


@contextmanager
def local():
    DATA.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATA/"ml.db", timeout=20)) as db, db:
        db.row_factory = sqlite3.Row
        yield db


def init():
    # WAL: пока расчёт пишет в ml.db одной большой транзакцией, страница и шкала читают базу без ожидания.
    # Режим хранится в самой базе; прежние версии программы такую базу тоже открывают.
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(DATA/"ml.db", timeout=20)) as db:
            db.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error as exc:
        print("Журнал WAL не включён: "+str(exc),flush=True)
    with local() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS ml_runs(id INTEGER PRIMARY KEY, started TEXT, duration REAL,
          source TEXT, status TEXT, error TEXT, rows INTEGER, features INTEGER, path TEXT, version TEXT);
        UPDATE ml_runs SET status='error',error='Запуск прерван' WHERE status='running';
        """)
        fields = {r[1] for r in db.execute("PRAGMA table_info(ml_runs)")}
        for name,kind in [("warning","TEXT"),("peak_mib","REAL"),("top10","TEXT")]:
            if name not in fields:
                db.execute(f"ALTER TABLE ml_runs ADD COLUMN {name} {kind}")


def config(db):
    row = db.execute("SELECT value FROM settings WHERE id=1").fetchone()
    saved = json.loads(row[0]) if row else {}
    if row and "target" not in saved:
        saved["target"] = "level"
    return {**DEFAULT, **saved}


def progress_file(run):
    return DATA/("progress-"+str(run)+".json")


def worker(run):
    import features
    import progress
    with local() as db:
        row = db.execute("SELECT * FROM ml_runs WHERE id=?", (run,)).fetchone()
        cfg = config(db)
        today = datetime.fromisoformat(row["started"]).date()
        progress.start(os.getenv("ML_PROGRESS"),"demo" if row["source"]=="demo" else "real")
        if row["source"]=="demo":
            import demo
            progress.stage("prep","Подготовка демо-данных")
            with closing(sqlite3.connect(":memory:")) as src:
                demo.generate(src,today)
                process(db,src,run,today,cfg)
        else:
            progress.stage("prep","Копия базы Статистики")
            with features.snapshot(row["path"],Path(os.getenv("ML_WORK_DIR",DATA))) as src:
                process(db,src,run,today,cfg)
        progress.stage("save","Запись результатов")
    progress.done()


def process(db,src,run,today,cfg):
    from features import frame
    from model import train
    import details
    import advice
    import explain
    import progress
    cfg = {**DEFAULT,**cfg}
    db.executescript(details.SCHEMA)
    progress.stage("features","Признаки по заказам и снимкам")
    x,cols = frame(src,today,forecast=True)
    is_demo = db.execute("SELECT source FROM ml_runs WHERE id=?",(run,)).fetchone()[0]=="demo"
    busy = [] if is_demo else collecting(src)
    if busy:
        x = x[~x.shop.isin(busy)].copy()
        if not len(x):
            raise ValueError("Идёт сбор в Статистике по всем магазинам. Дождитесь окончания и запустите снова.")
        x["shop"] = x.shop.cat.remove_unused_categories()
        shops = details.shop_names(src)
        note = " · ".join("Магазин «"+shops.get(s,s)+"» пропущен: идёт сбор в Статистике" for s in busy)
        db.execute("UPDATE ml_runs SET warning=coalesce(warning||' · ','')||? WHERE id=?",(note,run))
    # Фон Озона и дни распродаж: только для объяснения и срезов проверки, в прогноз не входят.
    x["background"] = explain.background(x,explain.chosen(x,src,cfg))
    x["sale"] = explain.sale_column(x,cfg)
    # Проверка по неделям: 4 недели × (модель, без «Скидки вчера», без признаков магазина, другая цель).
    _,te,sh = train(db,x,cols,run,today,cfg,shop_names=details.shop_names(src))
    progress.stage("details","Важность и интервалы",4)
    details.points(db,run,te,sh)
    progress.tick()
    details.names(db,run,src)
    progress.tick()
    details.dependence(db,run,te,sh)
    progress.tick()
    details.explain(db,run,today,te,sh)
    progress.tick()
    if db.execute("SELECT warning FROM ml_runs WHERE id=?",(run,)).fetchone()[0]:
        db.execute("UPDATE ml_metrics SET preliminary=1 WHERE run_id=?",(run,))
    progress.stage("forecast","Прогноз на сегодня и завтра")
    details.forecast(db,x,cols,run,today,is_demo,cfg.get("target","level"))
    progress.stage("fill","Заполненность признаков")
    explain.fill(db,run,x[x.day<pd_day(today)],cols+explain.EXTRA)
    explain.run(db,src,run,x,cols,today,cfg)
    progress.stage("advice","Что сделать: партии и последние поставки")
    advice.batches(db,run,x,today)
    import supply
    supply.save(db,src,run,today)
    explain.prune(db,run,"ml_batches")
    import money
    money.run(db,src,run,today)
    explain.prune(db,run,"ml_money")
    progress.stage("ads","Реклама магазина и скидки",x.shop.nunique())
    import shopads
    titles = {}
    for s,k,o,n in db.execute("SELECT shop,sku,offer_id,name FROM ml_names WHERE run_id=?",(run,)):
        titles.setdefault(str(s),{})[str(k)] = " · ".join(str(v) for v in (k,o,n) if v)
    shopads.run(db,src,run,x,today,cfg,explain.chosen(x,src,cfg),is_demo,titles)
    for table in ("ml_ads","ml_ads_sku"):
        explain.prune(db,run,table)
    progress.stage("price","Смены цены и скидка",x.shop.nunique())
    import reprice
    cards = explain.chosen(x,src,cfg)
    pairs = {(str(s),str(k)) for s,k in x[["shop","sku"]].drop_duplicates().astype(str).itertuples(index=False)}
    reprice.run(db,src,run,today,cfg,cards,pairs-cards,titles)
    for table in ("ml_price","ml_price_sku"):
        explain.prune(db,run,table)
    progress.stage("reaction","Реакция на цену: проверка на партиях",10)
    import reaction
    try:
        reaction.run(db,src,run,today,cfg,details.shop_names(src),is_demo)
    except Exception:
        # Пробный раздел: сбой в нём не должен оставить без остального расчёта.
        traceback.print_exc()
        db.executescript(reaction.SCHEMA)
        db.execute("DELETE FROM ml_reaction WHERE run_id=?",(run,))
        db.execute("UPDATE ml_runs SET warning=coalesce(warning||' · ','')||? WHERE id=?",
                   ("«Реакция на цену» не посчитана: "+str(sys.exc_info()[1])[:200],run))
    explain.prune(db,run,"ml_reaction")
    import research
    progress.stage("research","Исследование скидки по действиям")
    research.run(db,src,run,x,today,cfg,cards,titles)
    explain.prune(db,run,"ml_research")
    importance = sh.abs().mul(te.units,axis=0).sum()/te.units.sum()
    top = json.dumps(importance.nlargest(10).to_dict(),ensure_ascii=False)
    peak = None
    if sys.platform.startswith("linux"):
        import resource
        peak = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1)
    db.execute("UPDATE ml_runs SET rows=?,features=?,top10=?,peak_mib=?,status='ok' WHERE id=?",
               (int(x.target.count()),len(cols),top,peak,run))


def execute(run):
    start = time.monotonic()
    error = None
    try:
        # Временной копией владеет сервер. Даже после остановки дочернего
        # процесса вместе с ней удаляются временные файлы SQLite.
        with tempfile.TemporaryDirectory(dir=DATA,prefix="ml-work-") as work:
            with subprocess.Popen([sys.executable,str(ROOT/"app.py"),str(run)],
                                  env=dict(os.environ,ML_WORK_DIR=work,ML_PROGRESS=str(progress_file(run))),
                                  stderr=subprocess.PIPE,encoding="utf-8",errors="replace") as job:
                while True:
                    try:
                        _,stderr = job.communicate(timeout=.25)
                        if job.returncode:
                            error = stderr.strip().splitlines()[-1][:400] if stderr.strip() else "Процесс остановлен. Проверьте память."
                        break
                    except subprocess.TimeoutExpired:
                        if STOPPING:
                            job.terminate()
                            try:
                                job.communicate(timeout=2)
                            except subprocess.TimeoutExpired:
                                job.kill()
                                job.communicate()
                            error = INTERRUPTED
                            break
                        if time.monotonic()-start>=900:
                            job.kill()
                            job.communicate()
                            raise
    except subprocess.TimeoutExpired:
        error = "Расчёт превысил 15 минут. Дождитесь окончания других задач на сервере и нажмите «Обучить сейчас»."
    except Exception as exc:
        error = str(exc)
    finally:
        try:
            with local() as db:
                db.execute("UPDATE ml_runs SET duration=? WHERE id=? AND status='ok'",
                           (round(time.monotonic()-start,1),run))
                db.execute("""UPDATE ml_runs SET duration=?,error=?,
                    status=CASE WHEN ? IS NULL THEN status ELSE 'error' END WHERE id=? AND status!='ok'""",
                    (round(time.monotonic()-start,1),error,error,run))
        finally:
            for f in (progress_file(run),progress_file(run).with_name(progress_file(run).name+".tmp")):
                f.unlink(missing_ok=True)
            LOCK.release()


def live(db,cfg):
    """Ход идущего расчёта: этап и проценты из файла процесса, прошло секунд, сколько шёл прошлый такой же."""
    import progress
    row = db.execute("SELECT id,started,source FROM ml_runs WHERE status='running' ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return None
    same = "source='demo'" if row["source"]=="demo" else "source<>'demo' AND path=?"
    prev = db.execute("SELECT duration FROM ml_runs WHERE status='ok' AND duration>0 AND "+same+" ORDER BY id DESC LIMIT 1",
                      () if row["source"]=="demo" else (cfg["path"],)).fetchone()
    p = progress.read(progress_file(row["id"])) or dict(pct=0,upto=1,stage="Запуск расчёта")
    elapsed = max(0.,(now()-datetime.fromisoformat(row["started"])).total_seconds())
    # age — сколько секунд назад процесс написал этот шаг; eta — сколько обычно идёт шаг, left — весь остаток.
    age = max(0.,time.time()-p["at"]) if p.get("at") else 0.
    return dict(run=row["id"],source=row["source"],pct=p["pct"],upto=p["upto"],stage=p["stage"],
                elapsed=round(elapsed,1),expected=prev[0] if prev else None,age=round(age,1),
                eta=p.get("eta"),left=p.get("left"),known=bool(p.get("known")))


def start(kind, warning=None):
    if STOPPING:
        raise ValueError("Сервер останавливается")
    if not LOCK.acquire(False):
        raise ValueError("Расчёт уже идёт")
    try:
        with local() as db:
            run = db.execute("""INSERT INTO ml_runs(started,source,status,path,version,warning)
                 VALUES(?,?,'running',?,?,?)""",(now().isoformat(timespec="seconds"),kind,
                 config(db)["path"] if kind!="demo" else "",VERSION,warning)).lastrowid
        threading.Thread(target=execute,args=(run,),daemon=True).start()
    except Exception:
        LOCK.release()
        raise


def collection(src, day):
    shops = {r[0] for r in src.execute("SELECT DISTINCT shop FROM sku_groups")}
    done = {r[0] for r in src.execute("""SELECT s.shop FROM snapshot_slots s JOIN runs r USING(run_id)
        WHERE s.kind='daily' AND substr(s.slot,1,10)=? AND s.status IN ('ok','partial')
        AND r.status IN ('ok','partial') AND date(r.finished_at,'+3 hours')=?""",(day,day))}
    return done, sorted(shops-done)


def collecting(src):
    """Магазины с незавершённым сбором ozon_data. Запуск старше 12 часов считаем зависшим."""
    since = (now()-timedelta(hours=12)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    busy = set()
    for (shops,) in src.execute("SELECT shops FROM runs WHERE status='running' AND started_at>=?",(since,)):
        busy |= {s.strip() for s in (shops or "").split(",") if s.strip()}
    return sorted(busy)


def ready(src, day):
    done, missing = collection(src,day)
    return bool(done) and not missing


def tick():
    t = now()
    day = str(t.date())
    with local() as db:
        cfg = config(db)
        if t.strftime("%H:%M") < cfg["at"]:
            return "Следующая проверка в "+cfg["at"]+" МСК"
        previous = db.execute("""SELECT warning FROM ml_runs WHERE substr(started,1,10)=?
            AND ((source='auto' AND coalesce(error,'') NOT IN (?, 'Запуск прерван')) OR (source='manual' AND status='ok' AND warning IS NULL)) AND path=?""",
            (day,INTERRUPTED,cfg["path"])).fetchone()
        if previous:
            return previous["warning"] or "Сегодня запуск уже был"
    from features import source, shop_names
    with source(cfg["path"]) as src:
        done, missing = collection(src,day)
        titles = shop_names(src)
        if not done or (missing and t.strftime("%H:%M")<cfg["fallback"]):
            return "Ждём завершения ежедневного сбора по магазинам"
        busy = collecting(src)
        if busy:
            return "Ждём окончания сбора в Статистике: "+", ".join(titles.get(s,s) for s in busy)
    warning = " · ".join("Запуск без свежих данных по магазину «"+titles.get(s,s)+"»" for s in missing)
    start("auto",warning or None)
    return warning or "Автоматический запуск"


def scheduler():
    global STATUS
    while not STOPPING:
        try:
            STATUS = tick()
        except sqlite3.Error as exc:
            STATUS = "Проверьте доступ к ozon.db · "+str(exc)
        except Exception as exc:
            STATUS = str(exc)
        time.sleep(60)


def latest(db,demo,cfg=None):
    cfg = cfg or config(db)
    return db.execute("""SELECT * FROM ml_runs WHERE status='ok' AND path=? AND version=?
                       ORDER BY id DESC LIMIT 1""",("" if demo else cfg["path"],VERSION)).fetchone()


def selection(data):
    """Магазин, группы и товары из запроса. Группа определяется внутри магазина."""
    shop = str(data["shop"])
    groups,skus = data.get("groups") or [],data.get("skus") or []
    if not isinstance(groups,list) or not isinstance(skus,list) or len(groups)+len(skus)>5000:
        raise ValueError("Неверный выбор групп и товаров")
    return shop,[str(g) for g in groups],[str(k) for k in skus]


def pd_day(day):
    import pandas as pd
    return pd.Timestamp(day)


def explanation(data):
    shop,groups,skus = selection(data)
    import details
    import explain
    window = int(data.get("window") or 3)
    if window not in explain.WINDOWS:
        raise ValueError("Окно 3 или 7 дней")
    with local() as db:
        last = latest(db,bool(data.get("demo")))
        if not last:
            raise ValueError("Нет готового расчёта")
        return explain.analyze(db,last["id"],shop,details.picked(db,last["id"],shop,groups,skus),window,
                               bool(data.get("batches")))


def advising(data):
    shop,groups,skus = selection(data)
    import advice
    import details
    import explain
    with local() as db:
        last = latest(db,bool(data.get("demo")))
        if not last:
            raise ValueError("Нет готового расчёта")
        run = last["id"]
        db.executescript(explain.SCHEMA)
        cases = [dict(r) for r in db.execute("""SELECT sku,type,effect,status FROM ml_events
                     WHERE run_id=? AND shop=? AND window=3""",(run,shop))]
        out = advice.advise(db,run,shop,details.picked(db,run,shop,groups,skus),explain.summary,explain.event_name,cases)
        import money
        money.attach(db,run,shop,out)
        # Главная: без товаров, которые не принимали на склад 2 месяца и больше (или дата приёмки неизвестна).
        import supply
        keep,hidden,known,cut = supply.split(db,run,shop,[p["sku"] for p in out["products"]],now().date())
        out["products"] = [p for p in out["products"] if p["sku"] in set(keep)]
        out.update(hidden=hidden,supply_known=known,supply_cut=cut,supply_months=supply.MONTHS)
        return out


def study(data):
    shop,groups,skus = selection(data)
    import details
    import research
    with local() as db:
        last = latest(db,bool(data.get("demo")))
        if not last:
            raise ValueError("Нет готового расчёта")
        return research.load(db,last["id"],shop,details.picked(db,last["id"],shop,groups,skus))


def ads(data):
    shop,groups,skus = selection(data)
    import details
    import shopads
    with local() as db:
        last = latest(db,bool(data.get("demo")))
        if not last:
            raise ValueError("Нет готового расчёта")
        return shopads.load(db,last["id"],shop,details.picked(db,last["id"],shop,groups,skus) or [])


def pricing(data):
    shop,groups,skus = selection(data)
    import details
    import reprice
    with local() as db:
        last = latest(db,bool(data.get("demo")))
        if not last:
            raise ValueError("Нет готового расчёта")
        return reprice.load(db,last["id"],shop,details.picked(db,last["id"],shop,groups,skus) or [])


def reacting(data):
    shop,_,_ = selection(data)
    import reaction
    with local() as db:
        last = latest(db,bool(data.get("demo")))
        if not last:
            raise ValueError("Нет готового расчёта")
        return reaction.load(db,last["id"],shop)


def explore(data):
    shop,groups,skus = selection(data)
    import details
    with local() as db:
        last = latest(db,bool(data.get("demo")))
        if not last:
            raise ValueError("Нет готового расчёта")
        return details.analyze(db,last["id"],shop,groups,skus,data.get("feature"))


def download(data):
    shop,groups,skus = selection(data)
    features,labels = data.get("features") or [],data.get("labels") or {}
    if not isinstance(features,list) or not isinstance(labels,dict):
        raise ValueError("Неверный список факторов")
    demo = bool(data.get("demo"))
    import details
    with local() as db:
        last = latest(db,demo)
        if not last:
            raise ValueError("Нет готового расчёта")
        flag = db.execute("SELECT preliminary FROM ml_metrics WHERE run_id=?",(last["id"],)).fetchone()
        title = ("Аналитика Ozon "+VERSION+" · расчёт "+last["started"][:16].replace("T"," ")+" · магазин "+details.shop_title(db,last["id"],shop)+
                 (" · демо" if demo else "")+(" · предварительно" if demo or last["warning"] or (flag and flag[0]) else ""))
        text = details.report(db,last["id"],shop,groups,skus,[str(f) for f in features],
                              {str(k):str(v) for k,v in labels.items()},bool(data.get("separate",True)),
                              bool(data.get("together",True)),demo,title,int(data.get("window") or 3),
                              bool(data.get("batches")))
    return text.encode("utf-8")


def state(demo, have=""):
    """Всё для страницы. have — метка результатов, которые у неё уже есть: пока идёт расчёт, она спрашивает ход
    каждую секунду, и те же самые прогнозы, каталог и вклады заново не читаются и не передаются (same)."""
    with local() as db:
        cfg = config(db)
        runs = [dict(r) for r in db.execute("SELECT * FROM ml_runs ORDER BY id DESC LIMIT 50")]
        last = latest(db,demo,cfg)
        out = dict(config=cfg,version=VERSION,runs=runs,busy=LOCK.locked(),status=STATUS,
                   last=dict(last) if last else None,progress=live(db,cfg))
        token = f"{last['id']}-{SETTINGS}" if last else ""
        out["token"] = token
        if last:
            out["stale"] = last["started"][:10]!=str(now().date())
        if last and have==token:
            out["same"] = True
        elif last:
            from model import results
            import details
            out.update(results(db,last['id']))
            out.update(details.get(db,last['id'],demo))
            m = out["metrics"]
            if last["warning"] or m["history"] < cfg["days"] or m["gain"] < cfg["gain"]:
                m["preliminary"] = 1
        return out


# Страница, приложение для установки (манифест, service worker) и иконки.
FILES = {"/":("index.html","text/html"),"/style.css":("style.css","text/css"),"/strict.css":("strict.css","text/css"),"/duo.css":("duo.css","text/css"),"/duo.js":("duo.js","text/javascript"),
         "/app.js":("app.js","text/javascript"),"/adalerts.js":("adalerts.js","text/javascript"),"/sw.js":("sw.js","text/javascript"),
         "/manifest.webmanifest":("manifest.webmanifest","application/manifest+json"),
         "/favicon.ico":("icons/favicon.ico","image/x-icon"),
         "/apple-touch-icon.png":("icons/apple-touch-icon.png","image/png"),
         **{"/icons/"+n:("icons/"+n,"image/x-icon" if n.endswith(".ico") else "image/png") for n in
            ("icon-192.png","icon-512.png","maskable-512.png","apple-touch-icon.png","favicon.ico")},
         **{"/webfonts/"+p.name:("webfonts/"+p.name,"font/woff2") for p in (ROOT/"static"/"webfonts").glob("*.woff2")}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Проверку готовности Docker раз в минуту в журнал не пишем.
        if not self.path.startswith("/api/ping"):
            super().log_message(fmt,*args)

    def reply(self, obj, code=200, mime="application/json", name=None, cache="no-store"):
        body = obj if isinstance(obj,bytes) else json.dumps(obj,allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type",mime+("; charset=utf-8" if mime.startswith(("text/","application/")) else ""))
        if name:
            self.send_header("Content-Disposition","attachment; filename=\""+name+"\"")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control",cache)
        if self.path=="/sw.js":
            self.send_header("Service-Worker-Allowed","/")
        self.end_headers()
        self.wfile.write(body)

    def answer(self, work):
        """Любая ошибка — ответ с текстом, а не оборванное соединение: страница покажет его и повторит запрос."""
        try:
            return work()
        except ConnectionError:
            return          # вкладку закрыли, отвечать некому
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            if self.command=="POST":
                code,text = 400,str(exc)
            else:
                traceback.print_exc()
                code,text = 500,"Ошибка сервера: "+str(exc)
        except sqlite3.OperationalError as exc:
            traceback.print_exc()
            code,text = 503,"База занята: "+str(exc) if "locked" in str(exc) else "Ошибка базы: "+str(exc)
        except Exception as exc:
            traceback.print_exc()
            code,text = 500,"Ошибка сервера: "+str(exc)
        try:
            self.reply({"error":text},code)
        except ConnectionError:
            pass

    def do_GET(self):
        self.answer(self.get)

    def do_POST(self):
        self.answer(self.post)

    def get(self):
        path = self.path.split("?",1)[0]
        if path in FILES:
            name,mime = FILES[path]
            return self.reply((ROOT/"static"/name).read_bytes(),mime=mime,
                              cache="no-cache" if name.startswith("icons/") else "no-store")
        if self.path == "/api/ping":
            return self.reply({"version":VERSION})
        if self.path == "/api/ad_alerts":
            # плашка о росте расхода на рекламу: alerts.json рядом с базой «Статистики» (только чтение)
            import adalerts
            with local() as db:
                return self.reply(adalerts.load(adalerts.path_near(config(db)["path"])))
        if path in ("/api/state","/api/demo"):
            have = parse_qs(urlsplit(self.path).query).get("have",[""])[0]
            return self.reply(state(path.endswith("demo"),have))
        self.send_error(404)

    def post(self):
        if self.headers.get("X-Ozon-ML") != "1":
            return self.send_error(403)
        size = int(self.headers.get("Content-Length","0"))
        if not 0<size<=262144:
            raise ValueError("Неверный размер запроса")
        data = json.loads(self.rfile.read(size))
        if self.path=="/api/config":
            path = Path(data["path"])
            if not path.is_absolute() or path.suffix!=".db" or path.resolve()==(DATA/"ml.db").resolve():
                raise ValueError("Укажите полный путь к базе Статистики")
            at = datetime.strptime(data["at"],"%H:%M").strftime("%H:%M")
            fallback = datetime.strptime(data.get("fallback","12:00"),"%H:%M").strftime("%H:%M")
            if fallback<at:
                raise ValueError("Запасной запуск должен быть не раньше основного")
            days,gain = int(data["days"]),float(data["gain"])
            if not 1<=days<=3650 or not 0<=gain<=100:
                raise ValueError("Проверьте пороги")
            target = data.get("target","change")
            if target not in ("level","change"):
                raise ValueError("Неизвестная цель")
            from features import sale_days
            sales = str(data.get("sales",DEFAULT["sales"]))[:500]
            sale_days(sales,[2026])
            batch_words = str(data.get("batch_words",DEFAULT["batch_words"]))[:500]
            explain_skus = str(data.get("explain_skus",""))[:2000]
            ads_skip = str(data.get("ads_skip",""))[:500]
            sale_days(ads_skip,[2026])
            ads_min_units = int(data.get("ads_min_units") or DEFAULT["ads_min_units"])
            if not 1<=ads_min_units<=100:
                raise ValueError("Порог штук для рекламы — от 1 до 100")
            price_hold = float(data.get("price_hold") or DEFAULT["price_hold"])
            if not 0<=price_hold<=10:
                raise ValueError("Допуск «оплата сохранилась» — от 0 до 10%")
            if any(not k.strip().isdigit() for k in explain_skus.replace(";",",").split(",") if k.strip()):
                raise ValueError("SKU через запятую, только цифры")
            with config_lock(), local() as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='ml_predictions'").fetchone():
                    db.execute("UPDATE ml_predictions SET preliminary=1")
                    db.execute("UPDATE ml_metrics SET preliminary=1 WHERE run_id IN (SELECT run_id FROM ml_predictions)")
                db.execute("REPLACE INTO settings VALUES(1,?)",
                           (json.dumps(dict(path=str(path),at=at,fallback=fallback,days=days,gain=gain,target=target,
                                            sales=sales,batch_words=batch_words,explain_skus=explain_skus,
                                            ads_skip=ads_skip,ads_min_units=ads_min_units,
                                            price_hold=price_hold),ensure_ascii=False),))
            global SETTINGS
            SETTINGS = time.time_ns()
        elif self.path=="/api/explore":
            return self.reply(explore(data))
        elif self.path=="/api/research":
            return self.reply(study(data))
        elif self.path=="/api/ads":
            return self.reply(ads(data))
        elif self.path=="/api/reaction":
            return self.reply(reacting(data))
        elif self.path=="/api/price":
            return self.reply(pricing(data))
        elif self.path=="/api/advice":
            return self.reply(advising(data))
        elif self.path=="/api/explain":
            return self.reply(explanation(data))
        elif self.path=="/api/report":
            return self.reply(download(data),mime="text/csv",name="ozon_ml_report.csv")
        elif self.path=="/api/start":
            start("demo" if data.get("demo") else "manual")
        else:
            return self.send_error(404)
        self.reply({"ok":True})


@contextmanager
def config_lock():
    if not LOCK.acquire(False):
        raise ValueError("Дождитесь окончания расчёта")
    try:
        yield
    finally:
        LOCK.release()


def request_stop(signum, frame):
    # В обработчике сигнала не захватываем блокировки и не обращаемся к БД.
    global STOPPING
    STOPPING = True


def serve():
    started = time.monotonic()
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    init()
    address = (os.getenv("HOST","127.0.0.1"),int(os.getenv("PORT",8765)))
    with ThreadingHTTPServer(address,Handler) as server:
        server.timeout = .25
        print(f"ozon_ml {VERSION}: порт {server.server_port} готов за {time.monotonic()-started:.2f} с",flush=True)
        threading.Thread(target=scheduler,daemon=True).start()
        while not STOPPING:
            server.handle_request()
    stopped = time.monotonic()
    print("Остановка ozon_ml",flush=True)
    if LOCK.acquire(timeout=8):
        LOCK.release()
    else:
        print("Не дождались завершения записи. При запуске SQLite проверит журнал.",flush=True)
    print(f"Остановка за {time.monotonic()-stopped:.2f} с",flush=True)


if __name__=="__main__":
    if len(sys.argv)>1:
        if hasattr(os,"nice"):
            os.nice(10)      # обучение уступает процессор «Поставкам» и «Статистике» на том же сервере
        worker(int(sys.argv[1]))
    else:
        serve()
