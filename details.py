"""Интервалы SHAP, изменение за сутки, выборки групп и товаров, отдельный расчёт будущих дней."""
import csv
import io
import json
import threading
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from features import CATS
from model import fit, importance, mean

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
"""
CACHE = {}
CACHE_LOCK = threading.Lock()


def display(v):
    if pd.isna(v):
        return "нет данных"
    return f"{v:.4g}" if isinstance(v,(float,np.floating)) else str(v)


def intervals(vals,effect,target,units):
    """Интервалы по рангам для числа, до 12 значений для категории. vals без пропусков."""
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


def dependence(db,run,te,sh):
    for shop, whole in te.groupby("shop",observed=True):
        for group,part in [("",whole),*whole.groupby("group_key",observed=True)]:
            factors = db.execute("""SELECT feature FROM ml_importance
                WHERE run_id=? AND shop=? AND grp=? ORDER BY magnitude DESC""",
                (run,shop,group)).fetchall()
            for (c,) in factors:
                for b in intervals(part[c].dropna(),sh[c],part.target,part.units):
                    db.execute("INSERT INTO ml_dependence VALUES(?,?,?,?,?,?,?,?,?)",
                        (run,shop,group,c,b["seq"],b["label"],b["effect"],b["discount"],b["units"]))


def points(db,run,te,sh):
    """Строки проверки со значениями и вкладами: из них считаются любые выборки."""
    cols = list(sh.columns)
    vals = te[cols].astype(object).where(te[cols].notna(),None)
    db.executemany("INSERT INTO ml_points VALUES(?,?,?,?,?,?,?,?,?)",
        [(run,str(s),str(k),"" if pd.isna(g) else str(g),str(d.date()),float(u),float(t),
          json.dumps(xv,ensure_ascii=False,default=float),json.dumps(sv))
         for s,k,g,d,u,t,xv,sv in zip(te.shop,te.sku,te.group_key,te.day,te.units,te.target,
                                      vals.to_dict("records"),sh.round(5).to_dict("records"))])
    # Храним строки только последних удачных расчётов демо и своих данных.
    db.execute("""DELETE FROM ml_points WHERE run_id<>? AND run_id NOT IN
        (SELECT coalesce(max(id),-1) FROM ml_runs WHERE status='ok' AND source='demo'
         UNION SELECT coalesce(max(id),-1) FROM ml_runs WHERE status='ok' AND source<>'demo')""",(run,))


def names(db,run,src):
    """Артикул и название для выбора товаров. Не входят в признаки модели."""
    try:
        rows = src.execute("""SELECT shop,sku,offer_id,name,max(date_msk) FROM mart_daily_sku
            WHERE offer_id IS NOT NULL OR name IS NOT NULL GROUP BY shop,sku""").fetchall()
    except Exception:
        return
    db.executemany("INSERT OR REPLACE INTO ml_names VALUES(?,?,?,?,?)",
                   [(run,str(s),str(k),o,n) for s,k,o,n,_ in rows])


def load_points(db,run,shop):
    key = (run,shop)
    with CACHE_LOCK:
        if key in CACHE:
            return CACHE[key]
    rows = db.execute("""SELECT sku,grp,day,units,target,x,shap FROM ml_points
        WHERE run_id=? AND shop=? ORDER BY day,sku""",(run,shop)).fetchall()
    base = pd.DataFrame([r[:5] for r in rows],columns=["sku","grp","day","units","target"])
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
    items = importance(part,sh[m],list(sh.columns))
    names = [i["feature"] for i in items]
    feature = feature if feature in names else (names[0] if names else None)
    bins = intervals(part[feature].dropna(),sh[feature],base.target,base.units) if feature else []
    return dict(items=items,bins=bins,feature=feature,units=int(base.units[m].sum()),rows=int(m.sum()))


def number(v):
    return "" if v is None or pd.isna(v) else (f"{v:.2f}".replace(".",",") if isinstance(v,float) else str(v))


def report(db,run,shop,groups,skus,features,labels,separate=True,together=True,demo=False,title=""):
    """CSV для Excel: важность и интервалы по каждому объекту и по всем вместе, прогноз по товарам."""
    base,x,sh = load_points(db,run,shop)
    titles = {r[0]:r[1:] for r in db.execute("SELECT sku,offer_id,name FROM ml_names WHERE run_id=? AND shop=?",
                                             (run,shop))}
    def sku_title(k):
        o,n = titles.get(k,(None,None))
        return " · ".join(str(v) for v in (k,o,n) if v)
    objects = []
    if separate:
        objects += [("Группа",g,"",choose(base,[g],[])) for g in groups]
        objects += [("Товар","",sku_title(k),choose(base,[],[k])) for k in skus]
    if together or not objects:
        objects.append(("Все выбранные" if groups or skus else "Весь магазин","","",choose(base,groups,skus)))
    out = io.StringIO()
    w = csv.writer(out,delimiter=";",lineterminator="\r\n")
    w.writerow([title])
    w.writerow([])
    w.writerow(["Раздел","Магазин","Объект","Группа","Товар","Фактор","Важность, п. п.","Направление",
                "Интервал или дата","Штук","Влияние, п. п.","Скидка, %"])
    for kind,grp,sku,m in objects:
        if not m.any():
            w.writerow(["Нет продаж в проверке",shop,kind,grp,sku])
            continue
        part = x[m].assign(units=base.units[m])
        items = {i["feature"]:i for i in importance(part,sh[m],list(sh.columns))}
        chosen = [f for f in features if f in sh.columns] or list(items)[:10]
        for f in chosen:
            i = items.get(f,dict(magnitude=0.,direction=""))
            name = labels.get(f,f)
            w.writerow(["Важность",shop,kind,grp,sku,name,number(i["magnitude"]),i["direction"]])
            for b in intervals(part[f].dropna(),sh[f],base.target,base.units):
                w.writerow(["Интервалы",shop,kind,grp,sku,name,"","",b["label"],b["units"],
                            number(b["effect"]),number(b["discount"])])
    table = "demo_predictions" if demo else "ml_predictions"
    rows = db.execute("SELECT p.sku,p.grp,date_msk,discount_pct FROM "+table+""" JOIN ml_products p
        USING(run_id,shop,sku) WHERE run_id=? AND shop=? ORDER BY p.sku,date_msk""",(run,shop)).fetchall()
    for k,g,day,value in rows:
        if (not groups and not skus) or g in groups or k in skus:
            w.writerow(["Прогноз",shop,"Товар",g,sku_title(k),"","","",day,"","",number(value)])
    return "\ufeff"+out.getvalue()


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


def forecast(db,x,cols,run,today,demo):
    # Отдельная модель на всех известных целях. Не используем её в проверке.
    full = fit(x[x.target.notna()],cols)
    stamp = datetime.now(timezone(timedelta(hours=3))).isoformat(timespec="seconds")
    flag = db.execute("SELECT preliminary FROM ml_metrics WHERE run_id=?",(run,)).fetchone()[0]
    table = "demo_predictions" if demo else "ml_predictions"
    db.execute("DELETE FROM "+table)
    previous = None
    for offset in (0,1):
        date = today+timedelta(days=offset)
        part = x[x.day==pd.Timestamp(date)].copy()
        if previous is not None:
            part["lag"] = [previous[(s,k)] for s,k in zip(part.shop,part.sku)]
        if offset==0:
            db.executemany("INSERT INTO ml_products VALUES(?,?,?,?)",
                [(run,s,k,"" if pd.isna(g) else g) for s,k,g in
                 zip(part.shop,part.sku,part.group_key)])
        predicted = full.predict(part[cols])
        previous = dict(zip(zip(part.shop,part.sku),predicted))
        db.executemany("INSERT INTO "+table+" VALUES(?,?,?,?,?,?,?)",
            [(s,k,str(date),float(p),stamp,int(demo or flag),run) for (s,k),p in previous.items()])


def get(db,run,demo):
    def rows(query,args=(run,)):
        return [dict(r) for r in db.execute(query,args)]
    return dict(changes=rows("SELECT * FROM ml_explain_day WHERE run_id=? ORDER BY abs(effect) DESC"),
                predictions=rows("SELECT * FROM "+("demo_predictions" if demo else "ml_predictions")+
                                 " JOIN ml_products USING(run_id,shop,sku) WHERE run_id=? ORDER BY date_msk"),
                catalog=rows("""SELECT c.shop,c.sku,c.grp,sum(c.units) units,n.offer_id,n.name FROM
                    (SELECT shop,sku,grp,units FROM ml_points WHERE run_id=?
                     UNION ALL SELECT shop,sku,grp,0 FROM ml_products WHERE run_id=?) c
                    LEFT JOIN ml_names n ON n.run_id=? AND n.shop=c.shop AND n.sku=c.sku
                    GROUP BY c.shop,c.sku,c.grp ORDER BY c.shop,c.grp,c.sku""",(run,run,run)))
