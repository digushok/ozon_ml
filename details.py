"""Интервалы SHAP, изменение за сутки, выборки групп и товаров, отдельный расчёт будущих дней."""
import csv
import io
import json
import re
import threading
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from features import CATS, shop_names
from model import Model, importance, mean
import explain as ex

SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_dependence(
 run_id INTEGER,shop TEXT,grp TEXT,feature TEXT,seq INTEGER,label TEXT,
 effect REAL,discount REAL,units INTEGER,PRIMARY KEY(run_id,shop,grp,feature,seq));
CREATE TABLE IF NOT EXISTS ml_explain_day(
 run_id INTEGER,shop TEXT,grp TEXT,sku TEXT,day TEXT,feature TEXT,
 old_value TEXT,new_value TEXT,effect REAL,actual REAL,estimated REAL,
 PRIMARY KEY(run_id,shop,sku,feature));
CREATE TABLE IF NOT EXISTS ml_predictions(
 shop TEXT,sku TEXT,date_msk TEXT,discount_pct REAL,calculated_at TEXT,
 preliminary INTEGER,run_id INTEGER,PRIMARY KEY(shop,sku,date_msk));
CREATE TABLE IF NOT EXISTS ml_products(run_id INTEGER,shop TEXT,sku TEXT,grp TEXT,
 PRIMARY KEY(run_id,shop,sku));
CREATE TABLE IF NOT EXISTS demo_predictions AS SELECT * FROM ml_predictions WHERE 0;
CREATE TABLE IF NOT EXISTS ml_points(run_id INTEGER,shop TEXT,sku TEXT,grp TEXT,day TEXT,
 units REAL,target REAL,x TEXT,shap TEXT,PRIMARY KEY(run_id,shop,sku,day));
CREATE TABLE IF NOT EXISTS ml_names(run_id INTEGER,shop TEXT,sku TEXT,offer_id TEXT,name TEXT,
 PRIMARY KEY(run_id,shop,sku));
CREATE TABLE IF NOT EXISTS ml_shops(run_id INTEGER,shop TEXT,name TEXT,PRIMARY KEY(run_id,shop));
CREATE TABLE IF NOT EXISTS ml_groups(run_id INTEGER,shop TEXT,grp TEXT,manual INTEGER,PRIMARY KEY(run_id,shop,grp));
"""
NO_GROUP = "без группы"


def group_title(g):
    """Название группы. Пусто или автоключ-дата создания карточки («2026-10-26») — «без группы»."""
    g = "" if g is None or (isinstance(g,float) and np.isnan(g)) else str(g)
    return NO_GROUP if not g or re.fullmatch(r"\d{4}-\d{2}-\d{2}",g) else g
CACHE = {}
CACHE_LOCK = threading.Lock()


def display(v):
    if pd.isna(v):
        return "нет данных"
    return f"{v:.4g}" if isinstance(v,(float,np.floating)) else str(v)


def intervals(values,effect,target,units,rename=None):
    """Интервалы по рангам для числа, до 12 значений для категории и отдельно «нет данных»."""
    out = ranked(values.dropna(),effect,target,units)
    for b in out:
        b["label"] = (rename or {}).get(b["label"],b["label"])
    missing = values.index[values.isna()]
    if len(missing):
        w = units.loc[missing]
        out.append(dict(seq=len(out),label="нет данных",effect=mean(effect.loc[missing],w),
                        discount=mean(target.loc[missing],w),units=int(w.sum()),missing=1))
    return out


def ranked(vals,effect,target,units):
    if vals.empty:
        return []
    cat = isinstance(vals.dtype,pd.CategoricalDtype)
    if cat:
        top = vals.value_counts().head(12).index
        codes = vals.astype("string").where(vals.isin(top),"Остальные")
    elif vals.nunique()<=10:
        codes = vals
    else:
        codes = pd.qcut(vals.rank(method="average",pct=True),10,labels=False,duplicates="drop")
    out = []
    for i,(_,idx) in enumerate(codes.groupby(codes,observed=True).groups.items()):
        v = vals.loc[idx]
        label = str(codes.loc[idx[0]]) if cat else display(v.min())
        if not cat and v.min()!=v.max():
            label += " – "+display(v.max())
        w = units.loc[idx]
        out.append(dict(seq=i,label=label,effect=mean(effect.loc[idx],w),
                        discount=mean(target.loc[idx],w),units=int(w.sum())))
    return out


def renames(db,run,feature):
    """Подписи значений категорий: магазин — по названию, группа — «без группы» для автоключа."""
    if feature=="shop":
        return {r[0]:r[1] for r in db.execute("SELECT shop,name FROM ml_shops WHERE run_id=?",(run,))}
    if feature=="group_key":
        return {r[0]:group_title(r[0]) for r in db.execute("SELECT DISTINCT grp FROM ml_points WHERE run_id=?",(run,))}
    return None


def dependence(db,run,te,sh):
    for shop, whole in te.groupby("shop",observed=True):
        for group,part in [("",whole),*whole.groupby("group_key",observed=True)]:
            factors = db.execute("""SELECT feature FROM ml_importance
                WHERE run_id=? AND shop=? AND grp=? ORDER BY magnitude DESC""",
                (run,shop,group)).fetchall()
            for (c,) in factors:
                for b in intervals(part[c],sh[c],part.target,part.units,renames(db,run,c)):
                    db.execute("INSERT INTO ml_dependence VALUES(?,?,?,?,?,?,?,?,?)",
                        (run,shop,group,c,b["seq"],b["label"],b["effect"],b["discount"],b["units"]))


def points(db,run,te,sh):
    """Строки проверки со значениями и вкладами: из них считаются любые выборки."""
    cols = list(sh.columns)
    vals = te[cols].astype(object).where(te[cols].notna(),None)
    if "pred" not in {r[1] for r in db.execute("PRAGMA table_info(ml_points)")}:
        db.execute("ALTER TABLE ml_points ADD COLUMN pred REAL")
    pred = te["pred"] if "pred" in te else pd.Series(np.nan,index=te.index)
    db.executemany("""INSERT INTO ml_points(run_id,shop,sku,grp,day,units,target,x,shap,pred)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        [(run,str(s),str(k),"" if pd.isna(g) else str(g),str(d.date()),float(u),float(t),
          json.dumps(xv,ensure_ascii=False,default=float),json.dumps(sv),None if pd.isna(f) else float(f))
         for s,k,g,d,u,t,xv,sv,f in zip(te.shop,te.sku,te.group_key,te.day,te.units,te.target,
                                        vals.to_dict("records"),sh.round(5).to_dict("records"),pred)])
    # Храним строки только последних удачных расчётов демо и своих данных.
    db.execute("""DELETE FROM ml_points WHERE run_id<>? AND run_id NOT IN
        (SELECT coalesce(max(id),-1) FROM ml_runs WHERE status='ok' AND source='demo'
         UNION SELECT coalesce(max(id),-1) FROM ml_runs WHERE status='ok' AND source<>'demo')""",(run,))


def shop_title(db,run,shop):
    row = db.execute("SELECT name FROM ml_shops WHERE run_id=? AND shop=?",(run,shop)).fetchone()
    return row[0] if row else shop


def names(db,run,src):
    """Артикул и название для выбора товаров и магазинов. Не входят в признаки модели."""
    shops = shop_names(src)
    known = {r[0] for r in db.execute("SELECT DISTINCT shop FROM ml_points WHERE run_id=?",(run,))}
    db.executemany("INSERT OR REPLACE INTO ml_shops VALUES(?,?,?)",
                   [(run,s,shops.get(s,s)) for s in known])
    try:
        rows = src.execute("""SELECT shop,sku,offer_id,name,max(date_msk) FROM mart_daily_sku
            WHERE offer_id IS NOT NULL OR name IS NOT NULL GROUP BY shop,sku""").fetchall()
    except Exception:
        return
    db.executemany("INSERT OR REPLACE INTO ml_names VALUES(?,?,?,?,?)",
                   [(run,str(s),str(k),o,n) for s,k,o,n,_ in rows])
    # Группы, заданные вручную в Статистике, показываются в списке первыми.
    try:
        have = {r[1] for r in src.execute("PRAGMA table_info(sku_groups)")}
        manual = "max(source='manual')" if "source" in have else "0"
        groups = src.execute("SELECT shop,group_key,"+manual+" FROM sku_groups WHERE group_key IS NOT NULL GROUP BY shop,group_key").fetchall()
    except Exception:
        return
    db.executemany("INSERT OR REPLACE INTO ml_groups VALUES(?,?,?,?)",[(run,str(s),str(g),int(m or 0)) for s,g,m in groups])


def load_points(db,run,shop):
    # Номер расчёта уникален только внутри своей базы: ключ кэша включает файл базы.
    key = (db.execute("PRAGMA database_list").fetchone()[2],run,shop)
    with CACHE_LOCK:
        if key in CACHE:
            return CACHE[key]
    rows = db.execute("""SELECT sku,grp,day,units,target,pred,x,shap FROM ml_points
        WHERE run_id=? AND shop=? ORDER BY day,sku""",(run,shop)).fetchall()
    base = pd.DataFrame([r[:6] for r in rows],columns=["sku","grp","day","units","target","pred"])
    base["pred"] = pd.to_numeric(base.pred,errors="coerce")
    rows = [r[:5]+r[6:] for r in rows]
    x = pd.DataFrame([json.loads(r[5]) for r in rows])
    sh = pd.DataFrame([json.loads(r[6]) for r in rows],columns=x.columns).fillna(0.)
    for c in x:
        x[c] = x[c].astype("string").astype("category") if c in CATS else pd.to_numeric(x[c],errors="coerce")
    value = (base,x,sh)
    with CACHE_LOCK:
        if len(CACHE)>3:
            CACHE.clear()
        CACHE[key] = value
    return value


UNUSED = "не используется моделью"


def with_unused(items,cols):
    """Признаки без вклада тоже показываем, в конце списка: иначе не видно, что они есть."""
    used = {i["feature"] for i in items}
    return items+[dict(feature=c,magnitude=0.,direction=UNUSED) for c in cols if c not in used]


def coverage(part):
    """Доля штук с известным значением признака, %."""
    w = part.units.sum()
    return {c:float(100*part.units[part[c].notna()].sum()/w) if w else 0. for c in part if c!="units"}


def choose(base,groups,skus):
    if not groups and not skus:
        return pd.Series(True,index=base.index)
    return base.grp.isin(groups) | base.sku.isin(skus)


def analyze(db,run,shop,groups,skus,feature=None):
    base,x,sh = load_points(db,run,shop)
    m = choose(base,groups,skus)
    if base.empty or not m.any():
        return dict(items=[],bins=[],feature=feature,units=0,rows=0)
    part = x[m].assign(units=base.units[m])
    items = with_unused(importance(part,sh[m],list(sh.columns)),list(sh.columns))
    fill = coverage(part)
    for i in items:
        i["filled"] = fill[i["feature"]]
    names = [i["feature"] for i in items]
    feature = feature if feature in names else (names[0] if names else None)
    bins = intervals(part[feature],sh[feature],base.target,base.units,renames(db,run,feature)) if feature else []
    return dict(items=items,bins=bins,feature=feature,units=int(base.units[m].sum()),rows=int(m.sum()),
                fill=ex.fill_table(db,run,shop,picked(db,run,shop,groups,skus)))


def picked(db,run,shop,groups,skus):
    """SKU выбранных групп и товаров; None — весь магазин."""
    if not groups and not skus:
        return None
    rows = db.execute("SELECT sku,grp FROM ml_products WHERE run_id=? AND shop=?",(run,shop)).fetchall()
    rows += db.execute("SELECT DISTINCT sku,grp FROM ml_points WHERE run_id=? AND shop=?",(run,shop)).fetchall()
    return sorted({str(k) for k,g in rows if g in groups}|{str(k) for k in skus})


def number(v):
    return "" if v is None or pd.isna(v) else (f"{v:.2f}".replace(".",",") if isinstance(v,float) else str(v))


def report(db,run,shop,groups,skus,features,labels,separate=True,together=True,demo=False,title="",window=3,
           batches=False):
    """CSV для Excel: точность по неделям, заполненность, важность, интервалы и дни по каждому объекту,
    прогноз, объяснение для товаров на одной карточке и «до и после» по событиям."""
    base,x,sh = load_points(db,run,shop)
    place = shop_title(db,run,shop)
    titles = {r[0]:r[1:] for r in db.execute("SELECT sku,offer_id,name FROM ml_names WHERE run_id=? AND shop=?",
                                             (run,shop))}
    def sku_title(k):
        o,n = titles.get(k,(None,None))
        return " · ".join(str(v) for v in (k,o,n) if v)
    objects = []
    if separate:
        objects += [("Группа",group_title(g),"",choose(base,[g],[])) for g in groups]
        objects += [("Товар","",sku_title(k),choose(base,[],[k])) for k in skus]
    if together or not objects:
        objects.append(("Все выбранные" if groups or skus else "Весь магазин","","",choose(base,groups,skus)))
    out = io.StringIO()
    w = csv.writer(out,delimiter=";",lineterminator="\r\n")
    w.writerow([title])
    m = db.execute("SELECT * FROM ml_metrics WHERE run_id=?",(run,)).fetchone()
    if m:
        keys = m.keys()
        w.writerow(["Проверка "+m["test_from"]+" — "+m["test_to"]+" (все магазины), ошибка в п. п., меньше — лучше"])
        w.writerow(["Модель",number(m["mae"]),"Как вчера",number(m["lag"]),"По дню партии",number(m["curve"]),
                    "Выигрыш, %",number(m["gain"])]+
                   (["Смещение модели",number(m["bias"]),"Модель без «Скидки вчера»",number(m["no_lag"]),
                     "Модель без признаков магазина",number(m["no_shop"])] if "no_lag" in keys else [])+
                   (["Цель «скидка дня»",number(m["mae_level"]),"Цель «изменение за сутки»",number(m["mae_change"])]
                    if "mae_level" in keys else []))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='ml_segments'").fetchone():
        w.writerow([])
        w.writerow(["Точность по срезам (все магазины)","Штук","Ошибка модели, п. п.","Как вчера, п. п.",
                    "По дню партии, п. п.","Смещение модели, п. п."])
        for r in db.execute("SELECT * FROM ml_segments WHERE run_id=? ORDER BY seq",(run,)):
            w.writerow([r["segment"],r["units"],number(r["mae"]),number(r["lag"]),number(r["curve"]),number(r["bias"])])
    weeks = [dict(r) for r in db.execute("SELECT * FROM ml_weeks WHERE run_id=? ORDER BY mode,seq",(run,))] \
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='ml_weeks'").fetchone() else []
    if weeks:
        w.writerow([])
        w.writerow(["Проверка по неделям: каждая неделя — моделью, обученной на всём до неё","Режим","Штук",
                    "Ошибка модели, п. п.","Как вчера, п. п.","По дню партии, п. п.","Фон Озона + разница товара, п. п."])
        for r in weeks:
            w.writerow([r["label"],"Прогноз" if r["mode"]=="forecast" else "Объяснение",r["units"],number(r["mae"]),
                        number(r["lag"]),number(r["curve"]),number(r["base"])])
    pick = picked(db,run,shop,groups,skus)
    w.writerow([])
    w.writerow(["Заполненность признаков · "+("выбранные товары" if pick is not None else "весь магазин")+
                " · доля дней с продажами, где значение есть","Заполнено, %","Дней с продажами","Разных значений у товара (макс.)",
                "Данные с","Товаров","Что значит"])
    for r in ex.fill_table(db,run,shop,pick):
        w.writerow([labels.get(r["feature"],r["feature"]),number(r["pct"]),r["rows"],r["distinct"],r["first"] or "",
                    r["products"],r["note"]])
    w.writerow([])
    w.writerow(["Раздел","Магазин","Объект","Группа","Товар","Фактор","Важность, п. п.","Направление",
                "Интервал или дата","Штук","Влияние, п. п.","Скидка, %","Оценка модели, %","Как вчера, %",
                "Заполнено, %","Главные вклады"])
    for kind,grp,sku,m in objects:
        if not m.any():
            w.writerow(["Нет продаж в проверке",place,kind,grp,sku])
            continue
        part = x[m].assign(units=base.units[m])
        rows = base[m]
        items = {i["feature"]:i for i in importance(part,sh[m],list(sh.columns))}
        fill = coverage(part)
        chosen = [f for f in features if f in sh.columns] or list(items)[:10]
        for f in chosen:
            i = items.get(f,dict(magnitude=0.,direction=UNUSED))
            name = labels.get(f,f)
            w.writerow(["Важность",place,kind,grp,sku,name,number(i["magnitude"]),i["direction"],
                        "","","","","","",number(fill.get(f,0.))])
            for b in intervals(part[f],sh[f],base.target,base.units,renames(db,run,f)):
                w.writerow(["Интервалы",place,kind,grp,sku,name,"","",b["label"],b["units"],
                            number(b["effect"]),number(b["discount"])])
        lag = pd.to_numeric(part["lag"],errors="coerce") if "lag" in part else pd.Series(np.nan,index=part.index)
        for day,idx in rows.groupby("day").groups.items():
            u = rows.units.loc[idx]
            contrib = (sh.loc[idx].mul(u,axis=0).sum()/u.sum())
            top = contrib.reindex(contrib.abs().sort_values(ascending=False).index[:3])
            have = lag.loc[idx].notna()
            w.writerow(["По датам",place,kind,grp,sku,"","","",day,int(u.sum()),"",
                        number(mean(rows.target.loc[idx],u)),
                        number(mean(rows.pred.loc[idx],u)) if rows.pred.loc[idx].notna().all() else "",
                        number(mean(lag.loc[idx][have],u[have])) if have.any() else "","",
                        ", ".join(labels.get(k,k)+" "+("+" if v>0 else "")+number(float(v)) for k,v in top.items())])
        for label,idx in batch_days(part):
            u = rows.units.loc[idx]
            age = [c for c in AGE if c in sh.columns]
            effect = float(sh.loc[idx,age].sum(axis=1).mul(u).sum()/u.sum()) if age else 0.
            fact = mean(rows.target.loc[idx],u)
            pred = rows.pred.loc[idx]
            model = mean(pred,u) if pred.notna().all() else None
            w.writerow(["По дню партии",place,kind,grp,sku,"","","",label,int(u.sum()),number(effect),
                        number(fact),"" if model is None else number(model),"","",
                        "" if model is None else "ошибка "+number(mean((pred-rows.target.loc[idx]).abs(),u))])
    table = "demo_predictions" if demo else "ml_predictions"
    rows = db.execute("SELECT p.sku,p.grp,date_msk,discount_pct FROM "+table+""" JOIN ml_products p
        USING(run_id,shop,sku) WHERE run_id=? AND shop=? ORDER BY p.sku,date_msk""",(run,shop)).fetchall()
    for k,g,day,value in rows:
        if (not groups and not skus) or g in groups or k in skus:
            w.writerow(["Прогноз",place,"Товар",group_title(g),sku_title(k),"","","",day,"","",number(value)])
    advised(w,db,run,shop,pick,place,sku_title,labels)
    advertised(w,db,run,shop,pick,place,sku_title)
    priced(w,db,run,shop,pick,place,sku_title)
    explained(w,ex.analyze(db,run,shop,pick,window,batches),place,sku_title,labels)
    return "\ufeff"+out.getvalue()


CONFIDENCE = {"high":"высокая","medium":"средняя","low":"низкая"}
PLACES = {"product":"было у товара","model":"было у других товаров","none":"вне опыта модели"}


def earn(row):
    m = row.get("money") or {}
    return number(m.get("then")),number(m.get("need"))


def advised(w,db,run,shop,pick,place,sku_title,labels):
    """Раздел «Что сделать»: советы, «что если» по цене и другим рычагам, уроки партий."""
    import advice
    import money
    db.executescript(ex.SCHEMA)
    cases = [dict(r) for r in db.execute("SELECT sku,type,effect,status FROM ml_events WHERE run_id=? AND shop=? AND window=3",
                                         (run,shop))]
    r = money.attach(db,run,shop,advice.advise(db,run,shop,pick,ex.summary,ex.event_name,cases))
    w.writerow([])
    w.writerow(["Что сделать: оценка связи по модели объяснения при неизменном фоне Озона, не прогноз и не причина"])
    w.writerow(["Раздел","Магазин","Товар","Действие","Рычаг","Скидка, %","Изменение, п. п.","Цена продавца, ₽",
                "Цена покупателя, ₽","Где значение","Уверенность","Почему",
                "Получите за шт., ₽","Нужно заказов, %"])
    for p in r["products"]:
        title = sku_title(p["sku"])
        w.writerow(["Что сделать: сейчас",place,title,"Без изменений · "+p["day"],"",number(p["pred"]),"",number(p["price"]),
                    number(p["buyer"]),"","","Фон Озона "+number(p["background"])+" %",number((p["money"] or {}).get("now")),""])
        for kind,c in [("Что сделать: совет",c) for c in p["recs"]]+[("Что сделать: гипотеза",c) for c in p["ideas"]]:
            w.writerow([kind,place,title,c["title"],r["lever_names"][c["lever"]],number(c["disc"]),
                        number(c["delta"]),"",number(c.get("buyer")),PLACES[c["place"]],CONFIDENCE[c["confidence"]],c["why"],*earn(c)])
        for s in p["steps"]:
            w.writerow(["Что если: цена",place,title,"Цена × "+number(s["m"]),r["lever_names"]["price"],number(s["disc"]),
                        number(s["delta"]),number(s["price"]),number(s["buyer"]),PLACES[s["place"]],"","",*earn(s)])
        for s in p["levers"]:
            what = "; ".join(labels.get(c,c)+": "+number(a)+" → "+number(b) for c,(a,b) in s["changes"].items())
            w.writerow(["Что если: рычаг",place,title,s["title"],r["lever_names"][s["lever"]],number(s["disc"]),
                        number(s["delta"]),"","",PLACES[s["place"]],"",what])
        if p["quiet"]:
            w.writerow(["Что сделать: почти не влияет",place,title,", ".join(p["quiet"])])
    for b in r["batches"]:
        if not b["enough"]:
            w.writerow(["Партии",place,b["category"],"Партий "+str(b["batches"])+", нужно не меньше "+str(r["min_batches"])])
            continue
        for t in b["tips"]:
            w.writerow(["Партии",place,b["category"],t,"","лучшие "+number(b["best_disc"])+" / худшие "+number(b["worst_disc"])])


def share(v):
    return "" if v is None else number(100*v)


def priced(w,db,run,shop,pick,place,sku_title):
    """Раздел «Цена → скидка» (0.12.0): каждая смена цены, сценарий ±5% по выбранным товарам, «Как увеличить скидку»."""
    import reprice as rp
    w.writerow([])
    try:
        r = rp.load(db,run,shop,pick or [])
    except ValueError as exc:
        w.writerow(["Цена → скидка",str(exc)])
        return
    w.writerow(["Цена → скидка · позиции FBO с точной старой и новой ценой, до "+str(r["window_h"])+" ч с каждой стороны, "
                "окно обрезается соседней сменой цены, минимум "+str(r["min_lines"])+" позиции с оплатой · оплата — медиана по штукам · "
                "поглощено = новая цена × старая оплата / старая цена − новая оплата · доля — от ожидаемого изменения оплаты · "
                "допуск «оплата сохранилась» ±"+number(float(r["hold"]))+"%"])
    w.writerow(["Цена → скидка: смены","Магазин","Товар","Время (первая продажа по новой цене)","Время в кабинете","Эпизод",
                "Цена до, ₽","Цена после, ₽","Изменение цены, %","Позиций до","Позиций после","Оплата до (медиана), ₽",
                "Оплата после (медиана), ₽","Оплата до (средняя), ₽","Оплата после (средняя), ₽","Скидка до, %","Скидка после, %",
                "Изменение скидки, п. п.","Оплата при прежней скидке, ₽","Поглощено ростом скидки, ₽","Доля поглощения, %",
                "Изменение оплаты, ₽","Изменение оплаты, %","Итог","Скидка по суммам до/после, %","Среднее % по штукам до/после",
                "Заказано с отменами до/после, шт.","Отмен до/после, шт.","Окно до/после, ч","Заказов в сутки до/после",
                "Скидка через 1 / 2–3 / 4–7 сут., п. п. к «до»","Доля карт Ozon до/после, %","Изменение при прежних долях, п. п.",
                "Пометки"])
    want = set(pick or [])
    for e in r["events"]:
        if want and e["sku"] not in want:
            continue
        mix = e.get("mix") or {}
        flags = [x for x,on in (("неполные сутки",e["incomplete"]),("распродажа",e["sale"]),("искажённый интервал",e["skip"]),
                                ("нет остатка",e.get("no_stock")),(e["why"],not e["ok"])) if on]
        sl = lambda a,b: number(a)+" / "+number(b)
        w.writerow(["Цена → скидка: смены",place,sku_title(e["sku"]),e["t"],e.get("cabinet") or "",e["episode"],
                    number(e["p0"]),number(e["p1"]),number(e["step"]),e["lines_before"],e["lines_after"],number(e.get("b0")),
                    number(e.get("b1")),number(e.get("b0_mean")),number(e.get("b1_mean")),number(e.get("d0")),number(e.get("d1")),
                    number(e.get("pp")),number(e.get("b_expected")),number(e.get("absorbed")),
                    number(100*e["share"]) if e.get("share") is not None else "",number(e.get("buyer_change")),
                    number(e.get("buyer_pct")),e.get("case_text") or "",sl(e.get("d0_sums"),e.get("d1_sums")),
                    sl(e.get("d0_mean_pct"),e.get("d1_mean_pct")),sl(e["orders_before"],e["orders_after"]),
                    sl(e["cancel_before"],e["cancel_after"]),sl(e["hours_before"],e["hours_after"]),
                    sl(e.get("orders_day_before"),e.get("orders_day_after")),
                    " / ".join("—" if s.get("status") else number(s.get("pp")) for s in e["stages"]),
                    sl(100*mix["bank_before"],100*mix["bank_after"]) if mix else "",number(mix.get("pp_standardized")),
                    ", ".join(flags)])
    for sc in r["skus"]:
        for c in sc["cases"]:
            ck = c.get("check") or {}
            w.writerow(["Цена → скидка: сценарий",place,sku_title(sc["sku"]),"цена "+("+" if c["size"]>0 else "−")+number(abs(c["size"]))+"%",
                        "текущая "+number(sc["price"]),"сценарная "+number(c.get("scenario_price")),
                        "скидка сейчас "+number(sc.get("discount")),"изменение скидки "+number(c.get("pp")),
                        "диапазон "+number(c.get("pp_min"))+" … "+number(c.get("pp_max")),
                        "покупатель "+number(c.get("buyer_after")),"заказы, % "+number(c.get("orders_pct")),
                        "эпизодов "+str(c["episodes"]),
                        ck.get("status") or ("ошибка на отложенных "+number(ck.get("mae"))+" п. п. против "+number(ck.get("mae_naive"))+
                                             " у «не изменится», эпизодов "+str(ck.get("n"))) if c["episodes"] else "",
                        c.get("status") or ""])
            for e in c["examples"]:
                w.writerow(["Цена → скидка: пример",place,sku_title(sc["sku"]),e["day"],number(e["p0"])+" → "+number(e["p1"]),
                            number(e["b0"])+" → "+number(e["b1"]),"п. п. "+number(e["pp"]),
                            "поглощено "+number(e["absorbed"])+(" ("+number(100*e["share"])+"%)" if e["share"] is not None else ""),
                            e["case"],"заказы, % "+number(e.get("orders_pct"))])
    w.writerow(["Как увеличить скидку","Действие","Что это","Связь со скидкой","Оплата и заказы","Затраты продавца","Срок",
                "Эпизоды и проверка"])
    for l in r["levers"]:
        w.writerow(["Как увеличить скидку",l["title"],l["kind"],l["link"],l["buyer"],l["cost"],l["timing"],l["episodes"]])


def jump_report(w, place, report):
    w.writerow(["Скачки · прогноз", "Магазин", "Дата", "Горизонт", "Изменение, п. п.", "Порог",
                "Вероятность, %", "Проверено дат", "Скачков", "Брайер", "Брайер частоты",
                "Ошибка, п. п.", "Без изменения", "При росте от 3 п. п.", "Статус"])
    for f in report["forecasts"]:
        for t in f["thresholds"] or [{}]:
            w.writerow(["Скачки · прогноз", place, f["day"], f["horizon"], number(f.get("change")),
                        t.get("threshold", ""), share(t.get("probability")), f["dates"], t.get("events", ""),
                        t.get("brier", ""), t.get("base_brier", ""), number(f.get("mae")),
                        number(f.get("baseline")), number(f.get("jump_mae")), t.get("status", f["status"])])
    labels = {"spend":"Расход, %", "revenue":"Выручка, %", "units":"Штуки, %",
              "price":"Средний дневной сдвиг цены, %", "drr":"ДРР, п. п."}
    w.writerow(["Скачки · события", "Магазин", "Дата", "Рост, п. п.", "Распродажа", "Дней до события",
                "Показатель", "Изменение к предыдущему окну, для цены — среднее в окне"])
    for e in report["events"]:
        for key, value in e["values"].items():
            factor, days = key.split("_")
            w.writerow(["Скачки · события", place, e["day"], number(e["change"]), "да" if e["sale"] else "нет",
                        days, labels[factor], number(value)])
    w.writerow(["Скачки · вне распродаж", "Магазин", "Порог", "Дней", "Показатель", "Скачков",
                "Медиана перед скачком", "Обычных дней", "Медиана в обычные дни"])
    for row in report["comparisons"]:
        factor, days = row["factor"].split("_")
        w.writerow(["Скачки · вне распродаж", place, row["threshold"], days, labels[factor],
                    row["events"], number(row["before"]), row["controls"], number(row["normal"])])


def advertised(w,db,run,shop,pick,place,sku_title):
    """Раздел «Реклама магазина»: что было в прошлом (эпизоды, лаги, обратный порядок) и прогноз с проверенной точностью."""
    import shopads as sa
    w.writerow([])
    try:
        r = sa.load(db,run,shop,pick or [])
    except ValueError as exc:
        w.writerow(["Реклама магазина",str(exc)])
        return
    w.writerow(["Реклама магазина · расход — сумма по SKU из витрины (ads_expense, иначе CPC + CPO), московские сутки · "+
                r["drr_note"]+" · выручка: "+r["revenue_note"]+" · изменение скидки — SKU к себе вчера, не меньше "+
                str(r["min_units"])+" оплаченных шт. в оба дня, медиана по не меньше "+str(r["min_skus"])+" SKU · скачок — от +"+
                number(float(r["jump"]))+" п. п. · повышенный день — расход от "+number(100*float(r["elevated"]))+"% среднего за 7 дней"])
    if r.get("jumps"):
        jump_report(w, place, r["jumps"])
    f = r["forecast"]
    w.writerow(["Реклама: прогноз (проверенная точность)","Магазин","День","Модель","Изменение скидки, п. п.",
                "Вероятность скачка, %","Ошибка на проверке, п. п.","Дат проверки","Brier","Brier по обычной частоте","Лаг"])
    if f.get("status"):
        w.writerow(["Реклама: прогноз",place,f.get("day",""),"",f["status"]])
    else:
        w.writerow(["Реклама: прогноз",place,f["day"],r["models_names"][f["model"]],number(f["change"]),share(f["prob"]),
                    number(f["mae"]),f["dates"],number(f["brier"]),number(f["base_brier"]),f.get("lag") or ""])
    c = r["check"]
    w.writerow(["Реклама: проверка на будущих неделях",place,"Вывод: "+c.get("verdict","")])
    w.writerow(["Реклама: проверка","Магазин","Модель","Дат","Эпизодов","Ошибка, п. п.","Ошибка вне распродаж","Ошибка в распродажи",
                "Brier","Brier по обычной частоте","Обычная частота скачка, %","Скачков","Ложных срабатываний","Пойманных",
                "Недель лучше А","Лаги, выбранные на обучении"])
    for m,x in c.get("models",{}).items():
        if x.get("status"):
            w.writerow(["Реклама: проверка",place,r["models_names"][m],x["status"]])
            continue
        w.writerow(["Реклама: проверка",place,r["models_names"][m],x["dates"],"" if x["episodes"] is None else x["episodes"],
                    number(x["mae"]),number(x["mae_ordinary"]),number(x["mae_sale"]),number(x["brier"]),number(x["base_brier"]),
                    share(x["base_rate"]),x["jumps"],x["false_alarms"],x["caught"],
                    "" if x["weeks_better"] is None else x["weeks_better"],", ".join(str(v) for v in c.get("lags",[]))])
    for part,text in r.get("parts",{}).items():
        w.writerow(["Реклама: проверка",place,"Только "+("постоянные карточки" if part=="cards" else "партии"),text])
    k = r.get("sku_check",{})
    if not k.get("status"):
        w.writerow(["Реклама: модель SKU",place,"Ошибка по общему фону "+number(k["background"])+" п. п., со своими расходами и "
                    "расходами остальных "+number(k["with_spend"])+" п. п. · строк "+str(k["rows"])])
    w.writerow(["Реклама: лаги (описание прошлого)","Магазин","Лаг, дн.","Повышенных дат","Скачок после них, %","Остальных дат",
                "Скачок в остальные даты, %","Среднее изменение после, п. п.","Среднее в остальные, п. п.","Эпизодов","Эпизодов со скачком",
                "Ожидаемо при обычной частоте, %","Контроль: стабильная своя реклама, %","Контроль: остальные даты, %",
                "Вне распродаж, %","Распродажи, %","Карточки, %","Партии, %","Постепенный подъём, п. п.","Накопленный расход: скачок, %",
                "Статус","Замечания"])
    for x in r.get("lag_table",[]):
        a = x["all"]
        w.writerow(["Реклама: лаги",place,x["lag"],a["dates"],share(a["rate"]),a["other_dates"],share(a["base_rate"]),
                    number(a["mean"]),number(a["base_mean"]),x["episodes"]["known"],x["episodes"]["hits"],share(x["episodes"]["expected"]),
                    share(x["control"]["rate"]),share(x["control"]["base_rate"]),share(x["ordinary"]["rate"]),share(x["sale"]["rate"]),
                    share(x["cards"]["rate"]),share(x["batches"]["rate"]),number(x["gradual"]["mean"]),share(x["cum"]["rate"]),
                    x["status"],x["note"]])
    w.writerow(["Реклама: обратный порядок","Магазин","Лаг, дн.","После скачка скидок: повышенный расход, %","Дат",
                "Без скачка, %","После роста заказов: повышенный расход, %","Без роста заказов, %"])
    for x in r.get("reverse",[]):
        w.writerow(["Реклама: обратный порядок",place,x["lag"],share(x["jump"]["rate"]),x["jump"]["dates"],share(x["jump"]["base_rate"]),
                    share(x["orders"]["rate"]),share(x["orders"]["base_rate"])])
    for e in r.get("episodes",[])[::-1]:
        w.writerow(["Реклама: эпизод",place,e["start"],e["kind"],sku_title(e["main"]) if e["main"] else ""," ".join(e["lines"])])
        w.writerow(["Реклама: возможные объяснения",place,e["start"],"","","; ".join(e["explanations"])])
    for x in r.get("outlook",[]):
        w.writerow(["Реклама: чего ждать (по прошлому, не прогноз)",place,x["day"],"Через "+str(x["lag"])+" дн. после всплеска "+x["episode"],
                    "раньше скачок в "+share(x["rate"])+"% случаев, в обычные дни "+share(x["base_rate"])+"%",x["status"]])
    w.writerow(["Реклама: по дням","Магазин","День","Расход по SKU, ₽","CPC, ₽","CPO, ₽","Итог кампаний, ₽","Не распределено по SKU, ₽",
                "Выручка, ₽","ДРР, %","Среднее за 7 дней, ₽","Повышенный","Медиана изменения скидки, п. п.","С весами, п. п.","SKU",
                "Штук","Распродажа","Искажённый интервал"])
    for x in r.get("daily",[])[-60:]:
        w.writerow(["Реклама: по дням",place,x["day"],number(x["spend"]),number(x["cpc"]),number(x["cpo"]),number(x["campaigns"]),
                    number(x["unallocated"]),number(x["revenue"]),number(x["drr"]),number(x["base"]),
                    "" if x["elevated"] is None else ("да" if x["elevated"] else "нет"),number(x["y"]),number(x["yw"]),x["n"],
                    number(x["n_units"]),"да" if x["sale"] else "","да" if x["skip"] else ""])
    for cd in r.get("cards",[]):
        w.writerow(["Реклама: товар","Магазин","Товар","День","Своё изменение, п. п.","Фон без него, п. п.","Фон без его группы, п. п.",
                    "Сверх фона, п. п.","SKU в фоне","Свой расход, ₽","Расход остальных, ₽","Расход магазина, ₽","Прирост магазина к вчера, ₽",
                    "Его вклад, ₽","Доля, %","Пояснение"])
        for x in cd["rows"][-30:]:
            w.writerow(["Реклама: товар",place,sku_title(cd["sku"]),x["day"],number(x["change"]),number(x["background"]),
                        number(x["background_group"]),number(x["excess"]),x["n"],number(x["spend"]),number(x["others"]),number(x["shop"]),
                        number(x["delta"]),number(x["sku_delta"]),share(x["share"]),x["note"]])


def explained(w,r,place,sku_title,labels):
    """Разделы режима «Объяснение» и «до и после» в отчёте CSV."""
    if not r["products"]:
        w.writerow([])
        w.writerow(["Объяснение","Нет товаров на одной карточке в выбранном. Карты и флешки идут партиями — "
                    "включите «Товары партиями» в «Объяснении»."])
        return
    w.writerow([])
    w.writerow(["Объяснение: использует данные того же дня, для прогноза не годится"])
    w.writerow(["Раздел","Магазин","Товар","Фактор","Важность, п. п.","Направление","Дата","Штук","Скидка, %",
                "Фон Озона, %","Оценка модели, %","Предварительно"])
    for p in r["products"]+[dict(sku="",items=r["items"],series=[],preliminary="")]:
        title = sku_title(p["sku"]) if p["sku"] else "Все выбранные"
        flag = "" if p["preliminary"]=="" else ("да" if p["preliminary"] else "нет")
        for i in p["items"][:15]:
            w.writerow(["Объяснение: важность",place,title,labels.get(i["feature"],i["feature"]),number(i["magnitude"]),
                        i["direction"],"","","","","",flag])
        for d in p["series"]:
            w.writerow(["Объяснение: по дням",place,title,"","","",d["day"],number(d["units"]),number(d["target"]),
                        number(d["background"]),number(d["pred"]),flag])
    if r["curve"]["rows"]:
        w.writerow(["Раздел","Магазин","Товары","День партии","Партий","Штук","Скидка, %","Оценка модели, %","Вклад дня партии от средней, %","Дата распродажи"])
        for c in r["curve"]["rows"]:
            w.writerow(["Объяснение: день партии",place,"Выбранные партии",c["age"],c["batches"],number(c["units"]),
                        number(c["target"]),number(c["pred"]),number(c["effect"]),""])
        for c in r["curve"]["sales"]:
            w.writerow(["Объяснение: день партии",place,"Выбранные партии",c["age"],"",number(c["units"]),
                        number(c["target"]),"","",c["day"]])
    w.writerow([])
    w.writerow(["До и после · окно "+str(r["window"])+" дн. до и после, день события не берётся · эффект = изменение скидки "
                "товара − изменение фона Озона"])
    w.writerow(["Раздел","Магазин","Товар","Событие","Случаев без смешивания","Всего","Медиана эффекта, п. п.",
                "Мин., п. п.","Макс., п. п.","Предварительно"])
    for title,rows in [("Все выбранные",r["events"])]+[(sku_title(p["sku"]),p["events"]) for p in r["products"]]:
        for e in rows:
            w.writerow(["До и после: итог",place,title,e["name"],e["cases"],e["total"],number(e["median"]),
                        number(e["low"]),number(e["high"]),"да" if e["preliminary"] else "нет"])
    w.writerow(["Раздел","Магазин","Товар","Событие","Дата","Подробности","Скидка до, %","Скидка после, %",
                "Фон до, %","Фон после, %","Эффект, п. п.","Статус"])
    for c in r["cases"]:
        w.writerow(["До и после: случаи",place,sku_title(c["sku"]),c["name"],c["day"],c["detail"],number(c["before"]),
                    number(c["after"]),number(c["bg_before"]),number(c["bg_after"]),number(c["effect"]),c["status"]])


AGE = ("age","since_first","before_action","presale_days","curve_jump","lag_gap","action_days","boost")


def batch_days(part):
    # День партии 0–14 по отдельности, дальше одной строкой; до старта акции и без даты — отдельно.
    age = pd.to_numeric(part["age"],errors="coerce") if "age" in part else pd.Series(np.nan,index=part.index)
    before = pd.to_numeric(part["before_action"],errors="coerce").fillna(0) if "before_action" in part else 0*age
    label = pd.Series("нет данных",index=part.index,dtype=object)
    label[age.notna()] = age[age.notna()].clip(upper=15).astype(int).map(lambda a:"15+" if a>=15 else str(a))
    label[(before>0)&age.isna()] = "до старта акции"
    order = [str(a) for a in range(15)]+["15+","до старта акции","нет данных"]
    groups = label.groupby(label).groups
    return [(k,groups[k]) for k in order if k in groups]


def explain(db,run,today,te,sh):
    yesterday = pd.Timestamp(today)-pd.Timedelta(days=1)
    pair = te[te.day>=yesterday-pd.Timedelta(days=1)].sort_values("day")
    for (shop,sku),part in pair.groupby(["shop","sku"],observed=True):
        if len(part)!=2:
            continue
        a,b = part.index
        changes = sh.loc[b]-sh.loc[a]
        actual = float(te.at[b,"target"]-te.at[a,"target"])
        for c,value in changes.items():
            if abs(value)<1e-10 and c!=changes.index[0]:
                continue
            group = te.at[b,"group_key"]
            db.execute("INSERT INTO ml_explain_day VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (run,shop,"" if pd.isna(group) else group,sku,str(yesterday.date()),c,
                display(te.at[a,c]),display(te.at[b,c]),float(value),actual,float(changes.sum())))


def forecast(db,x,cols,run,today,demo,mode="level"):
    # Отдельная модель на всех известных целях. Не используем её в проверке.
    full = Model(x[x.target.notna()],cols,mode)
    stamp = datetime.now(timezone(timedelta(hours=3))).isoformat(timespec="seconds")
    flag = db.execute("SELECT preliminary FROM ml_metrics WHERE run_id=?",(run,)).fetchone()[0]
    table = "demo_predictions" if demo else "ml_predictions"
    db.execute("DELETE FROM "+table)
    previous = None
    for offset in (0,1):
        date = today+timedelta(days=offset)
        part = x[x.day==pd.Timestamp(date)].copy()
        if previous is not None:
            part["lag"] = [previous.get((s,k),np.nan) for s,k in zip(part.shop,part.sku)]
            if "lag_gap" in part:
                part["lag_gap"] = part.lag-part.curve_prev
        if offset==0:
            db.executemany("INSERT INTO ml_products VALUES(?,?,?,?)",
                [(run,s,k,"" if pd.isna(g) else g) for s,k,g in
                 zip(part.shop,part.sku,part.group_key)])
        predicted = full.predict(part)
        previous = dict(zip(zip(part.shop,part.sku),predicted))
        db.executemany("INSERT INTO "+table+" VALUES(?,?,?,?,?,?,?)",
            [(s,k,str(date),float(p),stamp,int(demo or flag),run) for (s,k),p in previous.items()])


def get(db,run,demo):
    def rows(query,args=(run,)):
        return [dict(r) for r in db.execute(query,args)]
    return dict(changes=rows("SELECT * FROM ml_explain_day WHERE run_id=? ORDER BY abs(effect) DESC"),
                predictions=rows("SELECT * FROM "+("demo_predictions" if demo else "ml_predictions")+
                                 " JOIN ml_products USING(run_id,shop,sku) WHERE run_id=? ORDER BY date_msk"),
                groups=rows("SELECT shop,grp,manual FROM ml_groups WHERE run_id=?") if has(db,"ml_groups") else [],
                explained=rows("SELECT shop,sku,days FROM ml_explain_sku WHERE run_id=?") if has(db,"ml_explain_sku") else [],
                catalog=rows("""SELECT c.shop,c.sku,c.grp,sum(c.units) units,n.offer_id,n.name FROM
                    (SELECT shop,sku,grp,units FROM ml_points WHERE run_id=?
                     UNION ALL SELECT shop,sku,grp,0 FROM ml_products WHERE run_id=?) c
                    LEFT JOIN ml_names n ON n.run_id=? AND n.shop=c.shop AND n.sku=c.sku
                    GROUP BY c.shop,c.sku,c.grp ORDER BY c.shop,c.grp,c.sku""",(run,run,run)),
                shops={r[0]:r[1] for r in db.execute("SELECT shop,name FROM ml_shops WHERE run_id=?",(run,))})


def has(db,table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(table,)).fetchone())
