"""Интервалы SHAP, изменение за сутки и отдельный расчёт будущих дней."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from model import fit, mean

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
"""


def display(v):
    if pd.isna(v):
        return "нет данных"
    return f"{v:.4g}" if isinstance(v,(float,np.floating)) else str(v)


def dependence(db,run,te,sh):
    for shop, whole in te.groupby("shop",observed=True):
        for group,part in [("",whole),*whole.groupby("group_key",observed=True)]:
            factors = db.execute("""SELECT feature FROM ml_importance
                WHERE run_id=? AND shop=? AND grp=? ORDER BY magnitude DESC""",
                (run,shop,group)).fetchall()
            for (c,) in factors:
                vals = part[c].dropna()
                if vals.empty:
                    continue
                cat = isinstance(vals.dtype,pd.CategoricalDtype)
                if cat:
                    top = vals.value_counts().head(12).index
                    codes = vals.astype("string").where(vals.isin(top),"Остальные")
                elif vals.nunique()<=10:
                    codes = vals
                else:
                    codes = pd.qcut(vals.rank(method="average",pct=True),10,
                                    labels=False,duplicates="drop")
                for i,(_,idx) in enumerate(codes.groupby(codes,observed=True).groups.items()):
                    v = vals.loc[idx]
                    label = str(codes.loc[idx[0]]) if cat else display(v.min())
                    if not cat and v.min()!=v.max():
                        label += " – "+display(v.max())
                    w = part.loc[idx,"units"]
                    db.execute("INSERT INTO ml_dependence VALUES(?,?,?,?,?,?,?,?,?)",
                        (run,shop,group,c,i,label,mean(sh.loc[idx,c],w),
                         mean(part.loc[idx,"target"],w),int(w.sum())))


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
    def rows(query):
        return [dict(r) for r in db.execute(query,(run,))]
    return dict(bins=rows("SELECT * FROM ml_dependence WHERE run_id=? ORDER BY seq"),
                changes=rows("SELECT * FROM ml_explain_day WHERE run_id=? ORDER BY abs(effect) DESC"),
                predictions=rows("SELECT * FROM "+("demo_predictions" if demo else "ml_predictions")+
                                 " JOIN ml_products USING(run_id,shop,sku) WHERE run_id=? ORDER BY date_msk"))
