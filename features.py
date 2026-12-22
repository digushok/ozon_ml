"""Только завершённые московские дни. Белый список входов модели."""
from contextlib import closing, contextmanager
from datetime import date, timedelta
from pathlib import Path
import re
import sqlite3
import tempfile

import numpy as np
import pandas as pd


def shop_names(src):
    """Название магазина по внутреннему ключу из dim_shop Статистики. Без таблицы — ключ как есть."""
    try:
        return {str(s):str(n).strip() for s,n in src.execute("SELECT shop,name FROM dim_shop")
                if n and str(n).strip()}
    except Exception:
        return {}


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
            import progress
            # шкала по страницам копии: база Статистики в сотни МБ копируется минуты
            db.backup(copy, pages=512, sleep=.1,
                      progress=lambda _st, left, total: progress.at(total-left, total) if total else None)
        with source(file) as db:
            yield db


# Календарь распродаж Озона: известен заранее, в прогнозную модель не входит.
DEFAULT_SALES = "11.11, чёрная пятница"


def sale_days(spec, years):
    """Дни распродаж из строки настроек: «ДД.ММ», «ДД.ММ–ДД.ММ», «ДД.ММ.ГГГГ», «чёрная пятница»
    (последняя пятница ноября и ещё 3 дня). Даты без года повторяются каждый год."""
    out = set()
    for token in re.split(r"[,;\n]+", spec or ""):
        t = token.strip().lower().replace("ё", "е")
        if not t:
            continue
        if t in ("черная пятница", "чп", "black friday"):
            for y in years:
                d = date(y, 11, 30)
                while d.weekday() != 4:
                    d -= timedelta(days=1)
                out |= {d+timedelta(days=i) for i in range(4)}
            continue
        m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?(?:\s*[-–—]\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?)?", t)
        if not m:
            raise ValueError("Не понимаю день распродажи «"+token.strip()+"». Пишите ДД.ММ, ДД.ММ–ДД.ММ или «чёрная пятница».")
        a, b, ya, c, e, yb = m.groups()
        for y in ([int(ya)] if ya else years):
            try:
                first = date(y, int(b), int(a))
                last = date(int(yb) if yb else y, int(e), int(c)) if c else first
            except ValueError:
                raise ValueError("Нет такой даты: «"+token.strip()+"»")
            if last < first:
                last = date(last.year+1, last.month, last.day)
            out |= {first+timedelta(days=i) for i in range((last-first).days+1)}
    return out


def sale_flags(days, spec):
    days = pd.to_datetime(pd.Series(days))
    if days.dropna().empty:
        return pd.Series(0., index=days.index)
    years = range(days.min().year-1, days.max().year+2)
    sales = {pd.Timestamp(d) for d in sale_days(spec, years)}
    return days.isin(sales).astype(float)


KEY = ["shop", "sku"]
DAY = KEY + ["day"]
CATS = ["shop", "sku", "group_key", "category", "color_index_eod", "pricing_strategy"]
MART = """idx_ozon_value_eod idx_external_value_eod color_index_eod ozon_actions stock_available stock_clusters
ads_expense_cpc ads_expense_cpo drr_total position_category hits_view conv_tocart shop_review_avg local_index
content_rating product_rating product_reviews product_reviews_new auto_action_enabled_eod
seller_actions_count_eod elastic_boost pricing_strategy""".split()
# Читаются из витрины только для расчёта отношений, в модель не идут.
# comp_wb_gap_median готовым не берём: в нём цена покупателя, то есть сама скидка. Считаем от цены продавца.
MART_RAW = ["seller_price_eod","old_price_eod","min_price_eod","price_eod","comp_wb_median"]
BASE = CATS + ["price", "delta", "ratio", "age", "since_first", "before_action", "presale_days",
               "action_days", "boost", "action_share", "multi", "weekday", "month_day", "cancel", "premium",
               "bank", "lag", "recent", "curve_jump", "lag_gap", "old_ratio", "min_ratio",
               "promo_ratio", "comp_wb_gap"] + \
       [x for x in MART if x not in CATS] + \
       ["comp_ozon_gap", "comp_external_gap", "comp_ozon_change", "comp_external_change"] + \
       ["shop_ads_1", "shop_ads_3", "shop_ads_7", "shop_ads_10", "shop_ads_14", "shop_ads_21", "shop_ads_sum10", "shop_gap_prev"]
CURVE_BATCHES = 5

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
WITH baskets AS (
 SELECT shop,order_number,count(*) k FROM hist_posting_item
 WHERE scheme='FBO' AND date_msk<? AND order_number IS NOT NULL GROUP BY shop,order_number
), lines AS (
 SELECT i.shop, i.sku, i.date_msk day, i.quantity q, i.price p, i.customer_price c,
 h.is_premium premium, h.is_ozon_bank bank,
 -- Участие в акции: в списке есть акция, кроме одного «Округления» (оно стоит и без настоящей акции).
 CASE WHEN json_valid(i.actions) THEN EXISTS(SELECT 1 FROM json_each(i.actions) a
        WHERE trim(coalesce(a.value,''))<>'' AND a.value NOT LIKE 'Округлен%')
      ELSE coalesce(i.actions,'') NOT IN ('','[]','null') AND i.actions NOT LIKE 'Округлен%' END act,
 coalesce(o.k,1)>1 multi,
 (coalesce(i.status,'') LIKE 'cancelled%' OR
  coalesce(h.status,'') LIKE 'cancelled%') cancelled
 FROM hist_posting_item i LEFT JOIN hist_posting h
 USING(shop,scheme,posting_number)
 LEFT JOIN baskets o ON o.shop=i.shop AND o.order_number=i.order_number
 WHERE i.scheme='FBO' AND i.quantity>0 AND i.sku IS NOT NULL AND i.date_msk<?
), eligible AS (
 SELECT *, CASE WHEN NOT cancelled AND p>0 AND c IS NOT NULL AND c>0 THEN q ELSE 0 END w
 FROM lines
)
-- Скидка дня — как в Статистике (discount._agg): 1 − оплата/цена по суммам в рублях, нулевая оплата не берётся.
SELECT shop,sku,day,sum(w) units,
 100.0*(1-sum(w*c)/sum(w*p)) target,
 1.0*sum(p*q) FILTER(WHERE NOT cancelled AND p>0)/
 sum(q) FILTER(WHERE NOT cancelled AND p>0) price,
 1.0*sum(q*cancelled)/sum(q) cancel,
 1.0*sum(q*premium)/sum(q) FILTER(WHERE premium IS NOT NULL) premium,
 1.0*sum(q*bank)/sum(q) FILTER(WHERE bank IS NOT NULL) bank,
 sum(q) FILTER(WHERE NOT cancelled AND p>0) units_all,
 sum(q*act) FILTER(WHERE NOT cancelled AND p>0) act_units,
 sum(q*multi) FILTER(WHERE NOT cancelled AND p>0) multi_units
FROM eligible GROUP BY shop,sku,day
"""

# Позиции с известной оплатой по значению доли оплаты: для кривой по дню партии.
LINES = """
SELECT i.shop,g.group_key,i.date_msk day,100.0*i.customer_price/i.price paid,sum(i.quantity) units
FROM hist_posting_item i JOIN sku_groups g USING(shop,sku)
LEFT JOIN hist_posting h USING(shop,scheme,posting_number)
WHERE i.scheme='FBO' AND i.date_msk<? AND i.price>0 AND i.customer_price>0 AND i.quantity>0
  AND coalesce(i.status,'') NOT LIKE 'cancelled%' AND coalesce(h.status,'') NOT LIKE 'cancelled%'
GROUP BY i.shop,g.group_key,i.date_msk,paid
"""


def frame(db, today, forecast=False):
    def read(sql):
        return pd.read_sql_query(sql, db, params=[str(today)]*sql.count("?"))

    x = read(ORDERS)
    if x.empty or not x.units.sum():
        raise ValueError("Нет завершённых заказов FBO с ценой покупателя")
    for c in ["price","cancel","premium","bank","target","units","units_all","act_units","multi_units"]:
        x[c] = pd.to_numeric(x[c],errors="coerce")
    x.day = pd.to_datetime(x.day)
    if forecast:
        future = x.drop_duplicates(KEY, keep="last")[KEY]
        x = pd.concat([x] + [future.assign(day=pd.Timestamp(today)+pd.Timedelta(days=i))
                             for i in range(2)], ignore_index=True)
    have_batch = {r[1] for r in db.execute("PRAGMA table_info(discount_batch)")}
    extra = ",".join(("b."+c if c in have_batch else "NULL "+c) for c in ("start_rule","action_start_date"))
    x = x.merge(read("""SELECT g.shop,g.sku,g.group_key,b.start_date,b.first_sale_date,b.first_price,"""+extra+""",
                     coalesce(b.category,cast(p.type_id as text)) category,b.category batch_category
                     FROM sku_groups g LEFT JOIN discount_batch b USING(shop,group_key)
                     LEFT JOIN (SELECT shop,sku,max(type_id) type_id FROM dim_product
                                GROUP BY shop,sku) p USING(shop,sku)"""), how="left", on=KEY)
    x = x.sort_values(DAY).reset_index(drop=True)
    x["first_price"] = pd.to_numeric(x.first_price,errors="coerce")
    # Старт партии по акции — из Статистики (discount_batch.action_start_date, то же правило по основным SKU),
    # иначе первый день, когда не меньше половины штук группы продано с акцией Ozon (без одного «Округления»).
    # Без акции — день 0 из Статистики. Старт по заказам виден только по итогам дня: день известен
    # со следующего дня. В сам день старта он известен, только если задан вручную (start_rule = manual).
    x["paid_known"] = x.units/x.units_all.where(x.units_all>0)
    x["action_share"] = x.act_units/x.units_all.where(x.units_all>0)
    x["multi"] = x.multi_units/x.units_all.where(x.units_all>0)
    x["multi_today"] = x.multi
    # Факт для ретроспективы магазина. В BASE не входит.
    x["seller_today"] = x.price
    acted = x.dropna(subset=["group_key"]).groupby(["shop","group_key","day"])[["act_units","units_all"]].sum()
    acted = acted[acted.act_units>=.5*acted.units_all.where(acted.units_all>0)].reset_index()
    starts = acted.groupby(["shop","group_key"]).day.min().rename("action_start").reset_index()
    x = x.merge(starts,how="left",on=["shop","group_key"])
    action = pd.to_datetime(x.action_start_date).fillna(x.action_start)
    manual = (x.start_rule.astype("string") == "manual").fillna(False).to_numpy()
    acted_known = (action < x.day) | (manual & (action <= x.day))
    # Старт на этот день — по тому, что уже известно: старт по акции, если он уже был, иначе день 0 Статистики.
    # Что акции так и не будет — знание из будущего, поэтому общий старт партии не подставляется.
    start = pd.to_datetime(x.start_date).where(manual | ~acted_known, action)
    known = (start < x.day) | (manual & (start <= x.day))
    sold = x[x.units_all>0].groupby(["shop","group_key"]).day.min().rename("first_order").reset_index()
    x = x.merge(sold,how="left",on=["shop","group_key"])
    first = pd.concat([pd.to_datetime(x.first_sale_date),x.first_order],axis=1).min(axis=1).fillna(start)
    # Для кривой по дню партии и разбора партий — итоговый старт (по акции, иначе день 0 Статистики).
    x["batch_start"] = pd.to_datetime(x.start_date).where(manual, action.fillna(pd.to_datetime(x.start_date)))
    x["age"] = (x.day-start).dt.days.where(known & (first<=x.day))
    # Для режима «Объяснение» (факты того же дня разрешены): старт известен в сам день.
    same = pd.to_datetime(x.start_date).where(manual | ~(action <= x.day), action)
    x["age_same_day"] = (x.day-same).dt.days.where((same <= x.day) & (first<=x.day))
    x["before_action_same_day"] = (~(action <= x.day)).astype(float).where(first<=x.day)
    x["presale_days_same_day"] = (action-first).dt.days.clip(lower=0).where(action <= x.day)
    x["since_first"] = (x.day-first).dt.days.where(first<=x.day)
    x["before_action"] = (~acted_known).astype(float).where(first<=x.day)
    x["presale_days"] = (action-first).dt.days.clip(lower=0).where(acted_known)
    x["weekday"] = x.day.dt.dayofweek
    x["month_day"] = x.day.dt.day
    # Сначала сдвиг внутри магазина и SKU, затем заполнение пропусков.
    # Строки будущих дат не дают новых наблюдений.
    past = ["cancel","premium","bank","price","action_share","multi"]
    # Для «Объяснения»: те же величины за сам день. В прогноз (BASE) не входят.
    for c in ("premium","bank","price","action_share","multi"):
        x[c+"_same_day"] = x[c]
    keys = [x.shop,x.sku]
    shifted = x.groupby(KEY)[past].shift()
    x[past] = shifted.groupby(keys).ffill()
    prior = x.groupby(KEY).price.shift()
    x["delta"] = 100*(x.price/prior-1)
    first_price = x.first_price.where(x.first_price>0)
    x["ratio"] = (x.price/first_price).where(x.since_first.notna())
    x["delta_same_day"] = 100*(x.price_same_day/x.price-1)
    x["ratio_same_day"] = (x.price_same_day/first_price).where(x.since_first.notna())
    lag = x[DAY+["target"]].rename(columns={"target":"lag"})
    lag.day += pd.Timedelta(days=1)
    x = x.merge(lag, on=DAY, how="left")
    daily = x.assign(total=x.target*x.units).groupby(["day","shop"])[["total","units"]].sum()
    recent = daily.reset_index().set_index("day").groupby("shop")[["total","units"]].rolling(
        "28D", closed="left").sum()
    x = x.merge((recent.total/recent.units).rename("recent").reset_index(), how="left", on=["shop","day"])
    # Только завершённый вчерашний день против 28 дней до него, по штукам.
    daily_level = daily.total / daily.units.where(daily.units > 0)
    history = (recent.total / recent.units.where(recent.units > 0)).reorder_levels(["day", "shop"])
    gap = (daily_level - history).rename("shop_gap_prev").reset_index()
    gap["day"] += pd.Timedelta(days=1)
    x = x.merge(gap, on=["shop", "day"], how="left")
    # Колонки витрины добавляются по версиям Статистики: отсутствующие остаются пустыми.
    have = {r[1] for r in db.execute("PRAGMA table_info(mart_daily_sku)")}
    mart = read("SELECT shop,sku,date_msk day,"+",".join(c if c in have else "NULL "+c for c in MART+MART_RAW)+
                " FROM mart_daily_sku WHERE date_msk<?")
    mart["day"] = pd.to_datetime(mart.day) + pd.Timedelta(days=1)
    x = x.merge(mart, on=DAY, how="left")
    for col in MART+MART_RAW:
        if col not in CATS:
            x[col] = pd.to_numeric(x[col], errors="coerce")
    seller = x.seller_price_eod.where(x.seller_price_eod>0)
    x["old_ratio"] = x.old_price_eod/seller
    x["min_ratio"] = x.min_price_eod/seller
    x["promo_ratio"] = seller/x.price_eod.where(x.price_eod>0)
    x["comp_wb_gap"] = 100*(seller/x.comp_wb_median.where(x.comp_wb_median>0)-1)
    # Расход магазина на рекламу 1, 3, 7, 10, 14, 21 день назад и за 10 дней — только прошлые дни (с 0.11.0).
    import shopads
    ads,_ = shopads.read(db,today)
    lagged = shopads.lag_features(ads,pd.Timestamp(today)+pd.Timedelta(days=1))
    x = x.merge(lagged.assign(shop=lagged.shop.astype(str)),how="left",
                left_on=[x.shop.astype(str),"day"],right_on=["shop","day"],suffixes=("","_ads"))
    x = x.drop(columns=[c for c in x if c.endswith("_ads") or c.startswith("key_")])
    x = x.merge(action_days(db,read),on=DAY,how="left")
    x = x.merge(competitors(read(COMPETITORS)), on=DAY, how="left")
    groups = x.dropna(subset=["group_key","batch_start"]).drop_duplicates(["shop","group_key"])
    curve = BatchCurve(read(LINES),groups[["shop","group_key","batch_start","batch_category"]])
    x["curve"] = curve.values(x.shop,x.batch_category,x.day,x.age)
    x["curve_prev"] = curve.values(x.shop,x.batch_category,x.day,x.age-1)
    x["curve_jump"] = x.curve-x.curve_prev
    x["lag_gap"] = x.lag-x.curve_prev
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


def action_days(db,read):
    """Дней подряд в акциях Ozon и наибольший бустинг по вчерашнему снимку. Нет снимка магазина — пусто."""
    try:
        snap = read("""SELECT shop,sku,date_msk day,max(coalesce(current_boost,0)) boost
                       FROM snap_action_product WHERE date_msk<? AND sku IS NOT NULL
                       GROUP BY shop,sku,date_msk""")
        seen = read("SELECT DISTINCT shop,date_msk day FROM snap_action WHERE date_msk<?")
    except Exception:
        return pd.DataFrame(columns=DAY+["action_days","boost"])
    snap["day"] = pd.to_datetime(snap.day)
    snap = snap.sort_values(DAY)
    run = (snap.groupby(KEY).day.diff()!=pd.Timedelta(days=1)).cumsum()
    snap["action_days"] = snap.groupby(run).cumcount()+1
    snap["day"] += pd.Timedelta(days=1)
    seen["day"] = pd.to_datetime(seen.day)+pd.Timedelta(days=1)
    out = snap[DAY+["action_days","boost"]]
    # SKU без акции в день, когда снимок акций магазина был: 0 дней, без бустинга.
    out = seen.merge(out[KEY].drop_duplicates(),on="shop").merge(out,how="left",on=DAY)
    out[["action_days","boost"]] = out[["action_days","boost"]].fillna(0)
    out["boost"] = pd.to_numeric(out.boost,errors="coerce")
    return out


class BatchCurve:
    """Скидка по дню партии: 100 минус медиана доли оплаты по штукам у последних партий магазина
    и категории, стартовавших раньше дня строки, по продажам строго до дня строки. День считается
    от старта по акции. Без истории категории — последние партии магазина."""

    def __init__(self,lines,groups):
        self.cache = {}
        self.arrays = {}
        self.pools = {}
        if lines.empty or groups.empty:
            return
        lines = lines.merge(groups,on=["shop","group_key"])
        lines["day"] = pd.to_datetime(lines.day)
        lines["n"] = (lines.day-lines.batch_start).dt.days
        lines = lines[lines.n>=0]
        for (shop,group,n),part in lines.groupby(["shop","group_key","n"]):
            self.arrays[(shop,group,n)] = (part.day.to_numpy(),part.paid.to_numpy(float),part.units.to_numpy(float))
        for g in groups.itertuples():
            for cat in (g.batch_category,None):
                if cat is None or not pd.isna(cat):
                    self.pools.setdefault((g.shop,cat),[]).append((g.batch_start,g.group_key))
        for pool in self.pools.values():
            pool.sort()

    def one(self,shop,cat,day,n):
        key = (shop,cat,day,n)
        if key in self.cache:
            return self.cache[key]
        pool = [g for s,g in self.pools.get((shop,cat),[]) if s<day][-CURVE_BATCHES:]
        parts = [self.arrays[(shop,g,n)] for g in pool if (shop,g,n) in self.arrays]
        value = np.nan
        if parts:
            days = np.concatenate([p[0] for p in parts])
            keep = days<np.datetime64(day)
            paid = np.concatenate([p[1] for p in parts])[keep]
            units = np.concatenate([p[2] for p in parts])[keep]
            if units.sum()>0:
                order = np.argsort(paid,kind="stable")
                cum = np.cumsum(units[order])
                value = round(100-paid[order][np.searchsorted(cum,cum[-1]/2)],2)
        if np.isnan(value) and cat is not None:
            value = self.one(shop,None,day,n)
        self.cache[key] = value
        return value

    def values(self,shops,cats,days,ages):
        out = np.full(len(days),np.nan)
        for i,(shop,cat,day,n) in enumerate(zip(shops,cats,days,ages)):
            if not pd.isna(n) and n>=0:
                out[i] = self.one(shop,None if pd.isna(cat) else cat,day,int(n))
        return out
