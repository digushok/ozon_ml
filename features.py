"""Только завершённые московские дни. Белый список входов модели."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import tempfile

import numpy as np
import pandas as pd


@contextmanager
def source(path):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=20)) as db:
        db.execute("PRAGMA query_only=1")
        yield db


@contextmanager
def snapshot(path, folder):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        file = Path(tmp) / "snapshot.db"
        with source(path) as db, closing(sqlite3.connect(file)) as copy:
            db.backup(copy, pages=512, sleep=.1)
        with source(file) as db:
            yield db


KEY = ["shop", "sku"]
DAY = KEY + ["day"]
CATS = ["shop", "sku", "group_key", "category", "color_index_eod"]
MART = """idx_ozon_value_eod idx_external_value_eod color_index_eod ozon_actions stock_available stock_clusters
ads_expense drr_total position_category hits_view conv_tocart shop_review_avg local_index
content_rating product_rating product_reviews product_reviews_new""".split()
BASE = CATS + ["price", "delta", "ratio", "age", "since_first", "weekday", "cancel", "premium",
               "bank", "lag", "recent", "curve"] + [x for x in MART if x not in CATS] + \
       ["comp_ozon_gap", "comp_external_gap", "comp_ozon_change", "comp_external_change"]

# Последний снимок дня с индексом цен. Минимальные цены конкурентов Ozon подбирает сам.
COMPETITORS = """
SELECT shop,sku,date_msk day,marketing_seller_price seller,
 idx_ozon_min_price ozon,idx_external_min_price external
FROM (SELECT *,row_number() OVER(PARTITION BY shop,sku,date_msk ORDER BY snapshot_at DESC) n
      FROM snap_price WHERE date_msk<? AND sku IS NOT NULL
      AND (idx_ozon_min_price>0 OR idx_external_min_price>0))
WHERE n=1
"""

ORDERS = """
WITH lines AS (
 SELECT i.shop, i.sku, i.date_msk day, i.quantity q, i.price p, i.customer_price c,
 h.is_premium premium, h.is_ozon_bank bank,
 (coalesce(i.status,'') LIKE 'cancelled%' OR
  coalesce(h.status,'') LIKE 'cancelled%') cancelled
 FROM hist_posting_item i LEFT JOIN hist_posting h
 USING(shop,scheme,posting_number)
 WHERE i.scheme='FBO' AND i.quantity>0 AND i.sku IS NOT NULL AND i.date_msk<?
), eligible AS (
 SELECT *, CASE WHEN NOT cancelled AND p>0 AND c IS NOT NULL AND c>=0 THEN q ELSE 0 END w
 FROM lines
)
SELECT shop,sku,day,sum(w) units,
 sum(w*100.0*(p-c)/p)/sum(w) target,
 1.0*sum(p*q) FILTER(WHERE NOT cancelled AND p>0)/
 sum(q) FILTER(WHERE NOT cancelled AND p>0) price,
 1.0*sum(q*cancelled)/sum(q) cancel,
 1.0*sum(q*premium)/sum(q) FILTER(WHERE premium IS NOT NULL) premium,
 1.0*sum(q*bank)/sum(q) FILTER(WHERE bank IS NOT NULL) bank
FROM eligible GROUP BY shop,sku,day
"""


def frame(db, today, forecast=False):
    def read(sql):
        return pd.read_sql_query(sql, db, params=[str(today)] if "?" in sql else [])

    x = read(ORDERS)
    if x.empty or not x.units.sum():
        raise ValueError("Нет завершённых заказов FBO с ценой покупателя")
    for c in ["price","cancel","premium","bank","target","units"]:
        x[c] = pd.to_numeric(x[c],errors="coerce")
    x.day = pd.to_datetime(x.day)
    if forecast:
        future = x.drop_duplicates(KEY, keep="last")[KEY]
        x = pd.concat([x] + [future.assign(day=pd.Timestamp(today)+pd.Timedelta(days=i))
                             for i in range(2)], ignore_index=True)
    x = x.merge(read("""SELECT g.shop,g.sku,g.group_key,b.start_date,b.first_sale_date,b.first_price,
                     coalesce(b.category,cast(p.type_id as text)) category,b.category batch_category
                     FROM sku_groups g LEFT JOIN discount_batch b USING(shop,group_key)
                     LEFT JOIN (SELECT shop,sku,max(type_id) type_id FROM dim_product
                                GROUP BY shop,sku) p USING(shop,sku)"""), how="left", on=KEY)
    x = x.sort_values(DAY).reset_index(drop=True)
    x["first_price"] = pd.to_numeric(x.first_price,errors="coerce")
    # День 0 известен в сам день старта: на рабочую цену выходит продавец. Дни до старта
    # не получают возраст, иначе в признак попала бы будущая дата старта.
    start = pd.to_datetime(x.start_date)
    first = pd.to_datetime(x.first_sale_date).fillna(start)
    x["age"] = (x.day-start).dt.days.where((start<=x.day) & (first<=x.day))
    x["since_first"] = (x.day-first).dt.days.where(first<=x.day)
    x["weekday"] = x.day.dt.dayofweek
    # Сначала сдвиг внутри магазина и SKU, затем заполнение пропусков.
    # Строки будущих дат не дают новых наблюдений.
    past = ["cancel","premium","bank","price"]
    keys = [x.shop,x.sku]
    shifted = x.groupby(KEY)[past].shift()
    x[past] = shifted.groupby(keys).ffill()
    prior = x.groupby(KEY).price.shift()
    x["delta"] = 100*(x.price/prior-1)
    x["ratio"] = (x.price/x.first_price.where(x.first_price>0)).where(x.since_first.notna())
    lag = x[DAY+["target"]].rename(columns={"target":"lag"})
    lag.day += pd.Timedelta(days=1)
    x = x.merge(lag, on=DAY, how="left")
    daily = x.assign(total=x.target*x.units).groupby(["day","shop"])[["total","units"]].sum()
    recent = daily.reset_index().set_index("day").groupby("shop")[["total","units"]].rolling(
        "28D", closed="left").sum()
    x = x.merge((recent.total/recent.units).rename("recent").reset_index(), how="left", on=["shop","day"])
    # Колонки витрины добавляются по версиям Статистики: отсутствующие остаются пустыми.
    have = {r[1] for r in db.execute("PRAGMA table_info(mart_daily_sku)")}
    mart = read("SELECT shop,sku,date_msk day,"+",".join(c if c in have else "NULL "+c for c in MART)+
                " FROM mart_daily_sku WHERE date_msk<?")
    mart["day"] = pd.to_datetime(mart.day) + pd.Timedelta(days=1)
    x = x.merge(mart, on=DAY, how="left")
    for col in MART:
        if col not in CATS:
            x[col] = pd.to_numeric(x[col], errors="coerce")
    x = x.merge(competitors(read(COMPETITORS)), on=DAY, how="left")
    # Строки shop не датированы. Восстанавливаем их медиану из тех же
    # позиций, привязанных к датированным строкам уровня group.
    curve = read("""SELECT i.shop,b.category batch_category,d.day_n age,i.date_msk day,
                      100.0*i.customer_price/i.price paid,sum(i.quantity) units
                   FROM hist_posting_item i
                   JOIN sku_groups g USING(shop,sku)
                   LEFT JOIN discount_batch b ON b.shop=g.shop AND b.group_key=g.group_key
                   JOIN discount_curve d ON d.shop=g.shop AND d.group_key=g.group_key
                         AND d.level='group' AND d.date_msk=i.date_msk
                   LEFT JOIN hist_posting h USING(shop,scheme,posting_number)
                   WHERE i.scheme='FBO' AND i.date_msk<? AND d.day_n>=0
                     AND i.price>0 AND i.customer_price>0 AND i.quantity>0
                     AND coalesce(i.status,'') NOT LIKE 'cancelled%'
                     AND coalesce(h.status,'') NOT LIKE 'cancelled%'
                   GROUP BY i.shop,b.category,d.day_n,i.date_msk,paid""")
    x["curve"] = historical_curve(x,curve)
    events = read("SELECT shop,sku,group_key,scope,type,date_msk day FROM events WHERE date_msk<?")
    events.day = pd.to_datetime(events.day)
    x = x.sort_values("day").reset_index(drop=True)
    cols = BASE.copy()
    for typ, sub in events.groupby("type"):
        col = "event_"+typ
        x[col] = np.nan
        cols.append(col)
        for scope, keys in [("shop",["shop"]),("group",["shop","group_key"]),("sku",KEY)]:
            e = sub[sub.scope==scope].dropna(subset=keys)
            if e.empty:
                continue
            e = e[keys+["day"]].rename(columns={"day":"last"}).sort_values("last")
            for k in keys:
                e[k] = e[k].astype(x[k].dtype)
            last = pd.merge_asof(x[keys+["day"]], e, by=keys, left_on="day",
                                 right_on="last", allow_exact_matches=False)["last"]
            x[col] = np.fmin(x[col], (x.day-last).dt.days)
    # Недатированные эффекты нельзя подмешивать в историю. Восстанавливаем
    # их по закончившимся окнам, выбирая кратчайшее окно каждого типа.
    windows = read("""SELECT shop,type,hours,date(after_to,'+3 hours') day,
                       ozon_disc_change effect FROM event_windows WHERE complete=1
                       AND ozon_disc_change IS NOT NULL AND date(after_to,'+3 hours')<?""")
    windows["day"] = pd.to_datetime(windows.day)
    for typ,sub in windows.groupby("type"):
        event = "event_"+typ
        if event not in x:
            continue
        col = "effect_"+typ
        sub = sub[sub.hours==sub.hours.min()].sort_values("day").copy()
        sub["value"] = sub.groupby("shop").effect.transform(lambda v:v.expanding().median())
        history = pd.merge_asof(x[["shop","day"]],sub[["shop","day","value"]],
                                by="shop",on="day",allow_exact_matches=False)
        x[col] = history.value.where(x[event].notna())
        cols.append(col)
    if forecast:
        for shop,val in db.execute("""SELECT shop,ozon_disc_mean FROM discount_recent
                       WHERE days=28 AND date_to=? AND ozon_disc_mean IS NOT NULL""",
                       (str((pd.Timestamp(today)-pd.Timedelta(days=1)).date()),)):
            x.loc[(x.shop==shop)&(x.day>=pd.Timestamp(today)),"recent"] = val
        # Использовать итог только если все его окна заведомо в прошлом.
        for shop,typ,val in db.execute("""SELECT d.shop,d.type,d.disc_change_median
            FROM discount_event_effect d JOIN event_windows w USING(shop,type,hours)
            WHERE w.complete=1 AND w.ozon_disc_change IS NOT NULL
            GROUP BY d.shop,d.type,d.hours
            HAVING max(date(w.after_to,'+3 hours'))<? ORDER BY d.hours DESC""",(str(today),)):
            if "effect_"+typ in cols:
                x.loc[(x.shop==shop)&(x.day>=pd.Timestamp(today))&
                      x["event_"+typ].notna(),"effect_"+typ] = val
    for c in CATS:
        x[c] = x[c].astype("string").astype("category")
    return x, cols


def competitors(snap):
    """Разрыв с минимальной ценой конкурентов и её изменение. Значения дня доступны со следующего дня."""
    for c in ["seller","ozon","external"]:
        snap[c] = pd.to_numeric(snap[c], errors="coerce").where(lambda v: v>0)
    snap["day"] = pd.to_datetime(snap.day)
    snap = snap.sort_values(DAY)
    out = snap[DAY].copy()
    for c in ["ozon","external"]:
        out["comp_"+c+"_gap"] = 100*(snap.seller/snap[c]-1)
        out["comp_"+c+"_change"] = 100*(snap[c]/snap.groupby(KEY)[c].shift()-1)
    out["day"] += pd.Timedelta(days=1)
    return out


CURVE_DAYS = 120


def historical_curve(x,curve):
    """Медиана по штукам за CURVE_DAYS до начала дня: по категории партии, иначе по магазину."""
    by_category = median_by(x,curve,["shop","batch_category","age"])
    return np.where(np.isnan(by_category),median_by(x,curve,["shop","age"]),by_category)


def median_by(x,curve,keys):
    """Скользящая медиана без размножения штук: дерево Фенвика с добавлением и удалением."""
    result = np.full(len(x),np.nan)
    if curve.empty or any(k not in curve or k not in x for k in keys):
        return result
    curve = curve.dropna(subset=keys).copy()
    curve["day"] = pd.to_datetime(curve.day)
    wanted = x.groupby(keys,observed=True,dropna=True).indices
    dates = x.day.to_numpy()
    window = np.timedelta64(CURVE_DAYS,"D")
    for key,group in curve.groupby(keys):
        if key not in wanted:
            continue
        group = group.sort_values("day")
        values, ranks = np.unique(group.paid.to_numpy(),return_inverse=True)
        tree = [0.]*(len(values)+1)
        times = group.day.to_numpy()
        weights = group.units.to_numpy()
        def add(pos,sign):
            i = int(ranks[pos])+1
            while i<len(tree):
                tree[i] += sign*float(weights[pos])
                i += i & -i
        total = 0.
        head = tail = 0
        ids = wanted[key]
        for idx in ids[np.argsort(dates[ids])]:
            while head<len(times) and times[head]<dates[idx]:
                add(head,1)
                total += float(weights[head])
                head += 1
            while tail<head and times[tail]<dates[idx]-window:
                add(tail,-1)
                total -= float(weights[tail])
                tail += 1
            if total>1e-9:
                k,remaining = 0,total/2
                step = 1 << (len(values).bit_length()-1)
                while step:
                    j = k+step
                    if j<len(tree) and tree[j]<remaining:
                        remaining -= tree[j]
                        k = j
                    step >>= 1
                result[idx] = round(100-values[k],2)
    return result
