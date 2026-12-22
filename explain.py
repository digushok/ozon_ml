"""Режим «Объяснение» для товаров на одной карточке, отчёт «до и после» по событиям, заполненность признаков.

Объяснение не прогноз: фон Озона берётся за тот же день. В прогнозную модель ничего отсюда не входит."""
import json
import re

import numpy as np
import pandas as pd

import advice as adv
import progress
from features import CATS, DEFAULT_SALES, KEY, sale_days
from model import WEEKS, Model, contributions, importance, mean, rolling, save_weeks, week_rows

SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_fill(run_id INTEGER,shop TEXT,sku TEXT,feature TEXT,rows INTEGER,filled INTEGER,
 distinct_values INTEGER,first_day TEXT,PRIMARY KEY(run_id,shop,sku,feature));
CREATE TABLE IF NOT EXISTS ml_explain_points(run_id INTEGER,shop TEXT,sku TEXT,grp TEXT,day TEXT,units REAL,
 target REAL,background REAL,pred REAL,x TEXT,shap TEXT,PRIMARY KEY(run_id,shop,sku,day));
CREATE TABLE IF NOT EXISTS ml_explain_sku(run_id INTEGER,shop TEXT,sku TEXT,days INTEGER,batch INTEGER DEFAULT 0,
 PRIMARY KEY(run_id,shop,sku));
CREATE TABLE IF NOT EXISTS ml_events(run_id INTEGER,shop TEXT,sku TEXT,grp TEXT,day TEXT,type TEXT,detail TEXT,
 window INTEGER,before REAL,after REAL,bg_before REAL,bg_after REAL,effect REAL,status TEXT);
CREATE INDEX IF NOT EXISTS ml_events_run ON ml_events(run_id,shop);
"""
# Готовые итоги, а не причины: в объяснении «съедают» вклад остальных признаков.
# Расход магазина с лагом — вопрос «Рекламы магазина», в объяснении товара его заменяет фон того же дня.
DROP = {"lag", "lag_gap", "curve_jump", "recent", "shop_ads_1", "shop_ads_3", "shop_ads_7", "shop_ads_10", "shop_ads_14",
        "shop_ads_sum10"}
EXTRA = ["background", "sale"]
DEFAULT_BATCH = "карта памяти, карты памяти, карты, флеш"
HISTORY_DAYS = 120
MIN_DAYS = 60
MIN_EVENTS = 5
MIN_BACKGROUND = .5
WINDOWS = (3, 7)
NOTE_EMPTY = "не собирается — модель не может его оценить"
NOTE_FLAT = "не меняется — модель не может его оценить"
NOTE_BATCH = "только у товаров партиями"
NOTE_EVENTS = "событий этого типа не было"
BATCH_ONLY = {"age", "since_first", "before_action", "presale_days", "curve_jump", "lag_gap", "ratio"}
IDS = {"shop", "sku", "group_key", "category"}
# Товары партиями (с 0.9.1): своя модель, вся жизнь партии, разница цены с соседними объёмами группы.
NEIGHBORS = ["vol_down_gap", "vol_up_gap"]
BATCH_HISTORY_DAYS = 400
MIN_BATCH_DAYS = 21
VOLUME = re.compile(r"(\d+(?:[.,]\d+)?)\s*(тб|tb|гб|gb|мб|mb)(?![a-zа-я])")


def schema(db):
    db.executescript(SCHEMA)
    if "batch" not in {r[1] for r in db.execute("PRAGMA table_info(ml_explain_sku)")}:
        db.execute("ALTER TABLE ml_explain_sku ADD COLUMN batch INTEGER DEFAULT 0")


def volume(text):
    """Объём в ГБ из названия или артикула: «Карта 64 ГБ», «128GB», «1 ТБ»."""
    m = VOLUME.search(str(text or "").lower())
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    return v*1024 if m.group(2) in ("тб", "tb") else v/1024 if m.group(2) in ("мб", "mb") else v


def volumes(src):
    out = {}
    for q in ["SELECT shop,sku,name FROM dim_product", "SELECT shop,sku,offer_id FROM dim_product",
              "SELECT shop,sku,name FROM mart_daily_sku WHERE name IS NOT NULL GROUP BY shop,sku",
              "SELECT shop,sku,offer_id FROM mart_daily_sku WHERE offer_id IS NOT NULL GROUP BY shop,sku"]:
        try:
            for s, k, t in src.execute(q):
                v = volume(t)
                if v and (str(s), str(k)) not in out:
                    out[(str(s), str(k))] = v
        except Exception:
            pass
    return out


def neighbors(src, today):
    """Разница цены продавца с ближайшим меньшим и большим объёмом той же группы магазина на тот же день, ₽.
    Цена — на конец прошлого дня, как остальные значения витрины."""
    vol = volumes(src)
    cols = ["shop", "sku", "day"]+NEIGHBORS
    try:
        groups = pd.read_sql_query("SELECT shop,sku,group_key FROM sku_groups WHERE group_key IS NOT NULL", src)
        price = pd.read_sql_query("""SELECT shop,sku,date_msk day,seller_price_eod price FROM mart_daily_sku
                                     WHERE date_msk<? AND seller_price_eod>0""", src, params=[str(today)])
    except Exception:
        return pd.DataFrame(columns=cols)
    for d in (groups, price):
        d["shop"], d["sku"] = d.shop.astype(str), d.sku.astype(str)
    p = price.merge(groups, on=["shop", "sku"])
    p["vol"] = [vol.get((s, k)) for s, k in zip(p.shop, p.sku)]
    p = p.dropna(subset=["vol"])
    if p.empty:
        return pd.DataFrame(columns=cols)
    p["day"] = pd.to_datetime(p.day)+pd.Timedelta(days=1)
    by = p.groupby(["shop", "group_key", "day", "vol"], as_index=False).price.mean().sort_values(["shop", "group_key", "day", "vol"])
    g = by.groupby(["shop", "group_key", "day"])
    by["vol_down_gap"] = by.price-g.price.shift(1)
    by["vol_up_gap"] = g.price.shift(-1)-by.price
    return p.merge(by.drop(columns="price"), on=["shop", "group_key", "day", "vol"])[cols]


def words(text):
    return [w.strip().lower().replace("ё", "е") for w in str(text or "").split(",") if w.strip()]


def skus(text):
    return {w.strip() for w in str(text or "").replace(";", ",").split(",") if w.strip()}


def background(x, cards=None):
    """Фон Озона: средняя по штукам скидка товаров на одной карточке из других групп магазина в тот же день.

    Партии в фон не входят: их скидка растёт с возрастом партии, это не движение Озона. Своя группа — тоже:
    у неё общая цена, акция и возраст, и фон забирал бы их вклад. Если таких товаров у магазина нет или они
    продаются меньше чем в половине дней группы — фон по всем другим группам. Источник один на всю группу,
    чтобы уровень фона не прыгал между днями. cards — {(магазин, SKU)}; None — все товары равны."""
    shop, sku = x.shop.astype(str), x.sku.astype(str)
    own = x.group_key.astype("string").fillna("sku "+sku).astype(str) if "group_key" in x else sku
    ok = x.target.notna() & (x.units > 0)
    def others(use):
        t, u = (x.target*x.units).where(use, 0.), x.units.where(use, 0.)
        def total(v, *keys):
            return v.groupby(list(keys)).transform("sum")
        rest = total(u, shop, x.day)-total(u, shop, x.day, own)
        return ((total(t, shop, x.day)-total(t, shop, x.day, own))/rest.where(rest > 1e-9)).astype(float)
    every = others(ok)
    if cards is None:
        return every
    card = pd.Series([p in cards for p in zip(shop, sku)], index=x.index, dtype=bool)
    clean = others(ok & card)
    # Доля дней группы с фоном — только по строкам с продажами.
    share = clean.notna().astype(float).where(ok).groupby([shop, own]).transform("mean")
    return clean.where(share >= MIN_BACKGROUND, every)


def sale_column(x, cfg):
    years = range(x.day.min().year-1, x.day.max().year+2) if len(x) else []
    days = {pd.Timestamp(d) for d in sale_days(cfg.get("sales", DEFAULT_SALES), years)}
    return x.day.isin(days).astype(float)


def product_text(src):
    """Тип товара и название по SKU: по ним видно, идёт ли товар партиями."""
    text = {}
    queries = ["""SELECT p.shop,p.sku,c.type_name FROM dim_product p JOIN dim_category c
                  ON c.type_id=p.type_id AND c.description_category_id=p.description_category_id""",
               "SELECT shop,sku,name FROM mart_daily_sku WHERE name IS NOT NULL GROUP BY shop,sku",
               "SELECT g.shop,g.sku,b.category FROM sku_groups g JOIN discount_batch b USING(shop,group_key)"]
    for q in queries:
        try:
            for s, k, t in src.execute(q):
                if t:
                    text[(str(s), str(k))] = text.get((str(s), str(k)), "")+" "+str(t).lower().replace("ё", "е")
        except Exception:
            pass
    return text


def chosen(x, src, cfg):
    """Товары на одной карточке: тип и название без слов партий из настроек, плюс SKU, указанные вручную."""
    batch = words(cfg.get("batch_words", DEFAULT_BATCH))
    manual = skus(cfg.get("explain_skus", ""))
    text = product_text(src)
    pairs = x[KEY].drop_duplicates().astype(str)
    keep = set()
    for s, k in zip(pairs.shop, pairs.sku):
        t = text.get((s, k), "")
        if k in manual or not any(w in t for w in batch):
            keep.add((s, k))
    return keep


def fill(db, run, x, cols):
    """Заполненность признаков по товарам: дни с продажами, заполнено, разных значений, с какой даты."""
    schema(db)
    feats = [c for c in cols if c not in IDS and c in x]
    hist = x[x.target.notna()]
    if hist.empty:
        return
    keys = [hist.shop.astype(str), hist.sku.astype(str)]
    have = hist[feats].notna()
    rows = hist.groupby(keys, observed=True).size()
    filled = have.groupby(keys, observed=True).sum()
    distinct = hist[feats].groupby(keys, observed=True).nunique()
    first = pd.DataFrame({c: hist.day.where(have[c]).groupby(keys, observed=True).min() for c in feats})
    out = []
    for (s, k), n in rows.items():
        for c in feats:
            f = first.at[(s, k), c]
            out.append((run, s, k, c, int(n), int(filled.at[(s, k), c]), int(distinct.at[(s, k), c]),
                        None if pd.isna(f) else str(f.date())))
    db.executemany("INSERT OR REPLACE INTO ml_fill VALUES(?,?,?,?,?,?,?,?)", out)
    prune(db, run, "ml_fill")


def prune(db, run, table):
    # Храним строки только последних удачных расчётов демо и своих данных.
    db.execute("DELETE FROM "+table+""" WHERE run_id<>? AND run_id NOT IN
        (SELECT coalesce(max(id),-1) FROM ml_runs WHERE status='ok' AND source='demo'
         UNION SELECT coalesce(max(id),-1) FROM ml_runs WHERE status='ok' AND source<>'demo')""", (run,))


def fill_table(db, run, shop, picked):
    """Сводка заполненности по выбранным товарам; picked — SKU или None для всего магазина."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='ml_fill'").fetchone():
        return []
    rows = db.execute("SELECT sku,feature,rows,filled,distinct_values,first_day FROM ml_fill WHERE run_id=? AND shop=?",
                      (run, shop)).fetchall()
    df = pd.DataFrame([tuple(r) for r in rows], columns=["sku", "feature", "rows", "filled", "distinct", "first"])
    if picked is not None:
        df = df[df.sku.isin(picked)]
    if df.empty:
        return []
    out = []
    for f, part in df.groupby("feature", sort=False):
        n, have = int(part.rows.sum()), int(part.filled.sum())
        varied = int(part.distinct.max())
        note = ""
        if have == 0:
            note = NOTE_BATCH if f in BATCH_ONLY else NOTE_EVENTS if f.startswith(("event_", "effect_")) else NOTE_EMPTY
        elif varied <= 1:
            note = NOTE_FLAT
        out.append(dict(feature=f, rows=n, filled=have, pct=100*have/n if n else 0., distinct=varied,
                        first=part["first"].dropna().min() if part["first"].notna().any() else None,
                        products=int(len(part)), note=note))
    order = {NOTE_EMPTY: 0, NOTE_FLAT: 1, "": 2, NOTE_EVENTS: 3, NOTE_BATCH: 4}
    return sorted(out, key=lambda r: (order[r["note"]], r["pct"]))


def baseline(xe, fill_value):
    """Опора: фон Озона + средняя по штукам разница товара с фоном за прошлые 28 дней."""
    d = xe[KEY+["day"]].copy()
    d["dw"] = ((xe.target-xe.background)*xe.units).where(xe.background.notna(), 0.)
    d["u"] = xe.units.where(xe.background.notna(), 0.)
    roll = d.set_index("day").groupby(KEY, observed=True)[["dw", "u"]].rolling("28D", closed="left").sum()
    roll = roll.reset_index()
    gap = (roll.dw/roll.u.where(roll.u > 0)).rename("gap")
    merged = d[KEY+["day"]].merge(pd.concat([roll[KEY+["day"]], gap], axis=1), how="left", on=KEY+["day"])
    merged.index = xe.index
    return (xe.background+merged.gap.fillna(0.)).fillna(fill_value)


def explain_part(db, run_id, xe, cols, end, mode, history, batch):
    """Модель объяснения на части товаров: проверка по неделям, точки для графиков и важности."""
    days = xe.groupby([xe.shop.astype(str), xe.sku.astype(str)], observed=True).day.nunique()
    db.executemany("INSERT INTO ml_explain_sku(run_id,shop,sku,days,batch) VALUES(?,?,?,?,?)",
                   [(run_id, s, k, int(n), batch) for (s, k), n in days.items()])
    fill_value = mean(xe.target, xe.units)
    base = baseline(xe, fill_value)
    pred, _, _ = rolling(xe, cols, "level", end, minimum=20)
    te = xe[pred.notna()]
    if len(te):
        save_weeks(db, run_id, mode, week_rows(te, pred[te.index], end, dict(base=base[te.index])))
    final = Model(xe, cols, "level")
    part = xe[xe.day >= end-pd.Timedelta(days=history)].copy()
    sh = contributions(final.booster, part, cols)
    part["pred"] = final.predict(part)
    vals = part[cols].astype(object).where(part[cols].notna(), None)
    db.executemany("INSERT INTO ml_explain_points VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        [(run_id, str(s), str(k), "" if pd.isna(g) else str(g), str(d.date()), float(u), float(t),
          None if pd.isna(b) else float(b), float(p), json.dumps(v, ensure_ascii=False, default=float), json.dumps(c))
         for s, k, g, d, u, t, b, p, v, c in zip(part.shop, part.sku, part.group_key, part.day, part.units,
                                                part.target, part.background, part.pred,
                                                vals.to_dict("records"), sh.round(5).to_dict("records"))])
    return final


def run(db, src, run_id, x, cols, today, cfg):
    """Обучение и проверка режима «Объяснение», точки для графиков и события «до и после».
    Товары на одной карточке и товары партиями — разными моделями."""
    schema(db)
    end = pd.Timestamp(today)
    keep = chosen(x, src, cfg)
    hist = x[x.target.notna() & (x.day < end)].copy()
    # Объяснение разрешает факты того же дня: старт партии, цена, акция и состав покупателей.
    for c in ("age", "before_action", "presale_days", "price", "delta", "ratio", "action_share", "multi",
              "premium", "bank"):
        if c+"_same_day" in hist:
            hist[c] = hist[c+"_same_day"]
    mine = pd.Series([(str(s), str(k)) in keep for s, k in zip(hist.shop, hist.sku)], index=hist.index).to_numpy()
    ecols = [c for c in cols if c not in DROP and not c.startswith("effect_")]+EXTRA
    xe = hist[mine].copy()
    if len(xe):
        progress.stage("explain", "Объяснение: товары на одной карточке", WEEKS+2)
        final = explain_part(db, run_id, xe, ecols, end, "explain", HISTORY_DAYS, 0)
        adv.save(db, run_id, adv.scenarios(final, xe, ecols))
        events(db, src, run_id, xe, today, cfg)
        progress.tick()
    # Партии: «День партии» и «Дней с первой продажи» остаются, «Скидка вчера», кривая и прошлые эффекты — нет.
    xb = hist[~mine].copy()
    if len(xb) >= 30:
        progress.stage("explain_batch", "Объяснение: товары партиями", WEEKS+1)
        nb = neighbors(src, today)
        keys = pd.DataFrame(dict(shop=xb.shop.astype(str), sku=xb.sku.astype(str), day=xb.day), index=xb.index)
        got = keys.merge(nb, how="left", on=["shop", "sku", "day"])
        for c in NEIGHBORS:
            xb[c] = pd.to_numeric(got[c], errors="coerce").to_numpy()
        explain_part(db, run_id, xb, ecols+NEIGHBORS, end, "explain_batch", BATCH_HISTORY_DAYS, 1)
    db.executescript(adv.SCHEMA)   # без товаров «на одной карточке» советов нет, а таблица нужна для чистки
    for table in ("ml_explain_points", "ml_explain_sku", "ml_events", "ml_advice"):
        prune(db, run_id, table)


# Типы событий журнала, которые уже находятся по данным: не дублируем. buyer_price — следствие скидки.
COVERED = {"seller_price", "buyer_price", "action_in", "action_out", "price_index", "ad_bid", "ad_campaign",
           "stock_low", "cluster_out"}
RAW = ["seller_price_eod", "ozon_actions", "color_index_eod", "ads_expense", "stock_available", "stock_clusters",
       "product_reviews_new", "product_rating"]


def num(v):
    return f"{v:,.0f}".replace(",", " ") if abs(v) >= 100 else f"{v:.2f}".rstrip("0").rstrip(".")


def ad_changes(v, days=7, share=.2):
    """Расход рекламы скачет по дням: сравниваем 7 дней с этого дня и 7 дней до него. Из подряд идущих
    дней со сдвигом ≥ 20% берём день с наибольшим сдвигом — день смены."""
    out, run = {}, []
    def close():
        if run:
            i = max(run, key=lambda j: abs(np.log((v_after[j]+1)/(v_before[j]+1))))
            out[i] = (v_before[i], v_after[i])
            run.clear()
    n = len(v)
    v_before = np.full(n, np.nan)
    v_after = np.full(n, np.nan)
    for i in range(days, n-days+1):
        b, a = v[i-days:i], v[i:i+days]
        if not (np.isnan(b).any() or np.isnan(a).any()):
            v_before[i], v_after[i] = b.mean(), a.mean()
    for i in range(n):
        b, a = v_before[i], v_after[i]
        hit = not np.isnan(b) and (a > 0 or b > 0) and (b == 0 or a == 0 or abs(a/b-1) >= share)
        if hit:
            run.append(i)
        else:
            close()
    close()
    return out


def detect(raw, sales):
    """События по дневным значениям витрины: тип, день, подробности."""
    out = []
    raw = raw.sort_values("day")
    prev = raw.shift()
    avg = sales.reindex(raw.day).to_numpy() if sales is not None else np.full(len(raw), np.nan)
    # Расход рекламы скачет по дням: сравниваем среднее за 7 дней по этот день и за 7 дней до него.
    ads = ad_changes(raw.ads_expense.to_numpy(float))
    for i, (r, p) in enumerate(zip(raw.itertuples(), prev.itertuples())):
        if i == 0:
            continue
        d = r.day
        a, b = p.seller_price_eod, r.seller_price_eod
        if pd.notna(a) and pd.notna(b) and a > 0 and abs(b/a-1) >= .03:
            out.append(("price_up" if b > a else "price_down", d, num(a)+" → "+num(b)+" ₽ ("+f"{100*(b/a-1):+.0f}%)"))
        a, b = p.ozon_actions, r.ozon_actions
        if pd.notna(a) and pd.notna(b) and a != b:
            out.append(("action_in" if b > a else "action_out", d, "акций Озона: "+num(a)+" → "+num(b)))
        a, b = p.color_index_eod, r.color_index_eod
        if pd.notna(a) and pd.notna(b) and a != b:
            # Цвет сменился из-за своей же цены — это одно действие, пишем в подробности цены.
            if out and out[-1][1] == d and out[-1][0] in ("price_up", "price_down"):
                out[-1] = (out[-1][0], d, out[-1][2]+", цвет индекса "+str(a)+" → "+str(b))
            else:
                out.append(("color", d, str(a)+" → "+str(b)))
        if i in ads:
            a, b = ads[i]
            out.append(("ads_up" if b > a else "ads_down", d, "в среднем за день "+num(a)+" → "+num(b)+" ₽ (7 дней до и после)"))
        a, b, need = p.stock_available, r.stock_available, 3*avg[i]
        if pd.notna(a) and pd.notna(b) and need > 0 and b < need <= a:
            out.append(("stock_low", d, "остаток "+num(b)+" шт., продаж в день ~"+num(need/3)))
        a, b = p.stock_clusters, r.stock_clusters
        if pd.notna(a) and pd.notna(b) and b < a:
            out.append(("cluster_out", d, "кластеров "+num(a)+" → "+num(b)))
        a, b = p.product_rating, r.product_rating
        if pd.notna(a) and pd.notna(b) and abs(b-a) >= .1-1e-9:
            out.append(("reviews", d, "оценка "+num(a)+" → "+num(b)))
        elif pd.notna(r.product_reviews_new) and r.product_reviews_new > 0:
            quiet = raw.product_reviews_new.iloc[max(0, i-3):i].fillna(0).sum() == 0
            if quiet:
                out.append(("reviews", d, "новых отзывов: "+num(r.product_reviews_new)))
    return out


def events(db, src, run_id, rows, today, cfg):
    """Скидка за окно до и после события, без дня события; эффект за вычетом изменения фона Озона."""
    end = pd.Timestamp(today)
    if rows.empty:
        return
    have = {r[1] for r in src.execute("PRAGMA table_info(mart_daily_sku)")}
    cols = ", ".join(c if c in have else "NULL "+c for c in RAW)
    raw = pd.read_sql_query("SELECT shop,sku,date_msk day,"+cols+" FROM mart_daily_sku WHERE date_msk<?", src,
                            params=[str(today)])
    raw["day"] = pd.to_datetime(raw.day)
    raw["shop"], raw["sku"] = raw.shop.astype(str), raw.sku.astype(str)
    for c in RAW:
        if c != "color_index_eod":
            raw[c] = pd.to_numeric(raw[c], errors="coerce")
    try:
        journal = pd.read_sql_query("""SELECT shop,scope,sku,group_key,type,date_msk day,title,source FROM events
                                       WHERE date_msk<? AND scope IN ('sku','group')""", src, params=[str(today)])
    except Exception:
        journal = pd.DataFrame(columns=["shop", "scope", "sku", "group_key", "type", "day", "title", "source"])
    journal["day"] = pd.to_datetime(journal.day)
    years = range(end.year-2, end.year+2)
    sales = {pd.Timestamp(d) for d in sale_days(cfg.get("sales", DEFAULT_SALES), years)}
    out = []
    for (s, k), part in rows.groupby([rows.shop.astype(str), rows.sku.astype(str)], observed=True):
        part = part.set_index("day").sort_index()
        grp = part.group_key.dropna().astype(str)
        grp = grp.iloc[-1] if len(grp) else ""
        mine = raw[(raw.shop == s) & (raw.sku == k)]
        sold = part.units_all.fillna(0).asfreq("D", fill_value=0).rolling(7, min_periods=1).mean().shift()
        found = detect(mine, sold) if len(mine) > 1 else []
        auto = {(t, d) for t, d, _ in found}
        j = journal[(journal.shop == s) & (((journal.scope == "sku") & (journal.sku.astype(str) == k)) |
                                           ((journal.scope == "group") & (journal.group_key.astype(str) == grp) & (grp != "")))]
        for r in j.itertuples():
            if r.type in COVERED and r.source != "manual":
                continue
            kind = "journal_"+str(r.type)
            if (kind, r.day) not in auto:
                found.append((kind, r.day, str(r.title or r.type)))
                auto.add((kind, r.day))
        if not found:
            continue
        dates = sorted({d for _, d, _ in found})
        for kind, d, detail in found:
            for w in WINDOWS:
                a, b = d-pd.Timedelta(days=w), d+pd.Timedelta(days=w)
                before = part[(part.index >= a) & (part.index < d) & part.background.notna()]
                after = part[(part.index > d) & (part.index <= b) & part.background.notna()]
                status = "чистое"
                if b >= end:
                    status = "окно ещё идёт"
                elif before.empty or after.empty:
                    status = "нет продаж в окне"
                elif any(a <= o <= b and o != d for o in dates) or \
                        sum(1 for t, o, _ in found if o == d) > 1 or \
                        any(a+pd.Timedelta(days=i) in sales for i in range(2*w+1)):
                    status = "смешано"
                vals = [None]*5
                if not before.empty and not after.empty:
                    vb, va = mean(before.target, before.units), mean(after.target, after.units)
                    gb, ga = mean(before.background, before.units), mean(after.background, after.units)
                    vals = [vb, va, gb, ga, (va-vb)-(ga-gb)]
                out.append((run_id, s, k, grp, str(d.date()), kind, detail, w, *vals, status))
    db.executemany("INSERT INTO ml_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", out)


EVENT_NAMES = {"price_up": "Цена продавца выросла ≥ 3%", "price_down": "Цена продавца снизилась ≥ 3%",
               "action_in": "Вошёл в акцию Озона", "action_out": "Вышел из акции Озона",
               "color": "Сменился цвет индекса цены", "ads_up": "Реклама выросла ≥ 20%",
               "ads_down": "Реклама снизилась ≥ 20%", "stock_low": "Остаток меньше 3 дней продаж",
               "cluster_out": "Пропал из кластера", "reviews": "Отзывы: новые или оценка ± 0,1"}


JOURNAL = {"other": "другое", "card_fail": "сбой карточки", "returns_unchecked": "непроверенные возвраты",
           "cluster_refused": "кластер не принимает", "clearance": "распродажа", "price_reason": "причина смены цены",
           "auto_action": "автоакция", "cluster_in": "появился в кластере", "competitor_price": "цены конкурентов на WB",
           "seller_price": "цена продавца", "action_in": "вход в акцию", "action_out": "выход из акции",
           "price_index": "индекс цены", "ad_bid": "ставка рекламы", "ad_campaign": "рекламная кампания",
           "stock_low": "низкий остаток", "cluster_out": "ушёл из кластера"}


def event_name(kind):
    if kind in EVENT_NAMES:
        return EVENT_NAMES[kind]
    k = kind.removeprefix("journal_")
    return "Журнал: "+JOURNAL.get(k, k)


def summary(cases):
    """По типу: случаи без смешивания, медиана эффекта и разброс. Меньше 5 случаев — предварительно."""
    clean = [c for c in cases if c["status"] == "чистое" and c["effect"] is not None]
    out = []
    for kind in sorted({c["type"] for c in cases}, key=lambda t: list(EVENT_NAMES).index(t) if t in EVENT_NAMES else 99):
        vals = [c["effect"] for c in clean if c["type"] == kind]
        total = sum(1 for c in cases if c["type"] == kind)
        out.append(dict(type=kind, name=event_name(kind), cases=len(vals), total=total,
                        pos=sum(1 for v in vals if v > 0), neg=sum(1 for v in vals if v < 0),
                        median=float(np.median(vals)) if vals else None,
                        low=min(vals) if vals else None, high=max(vals) if vals else None,
                        preliminary=int(len(vals) < MIN_EVENTS)))
    return out


def load(db, run, shop):
    rows = db.execute("""SELECT sku,grp,day,units,target,background,pred,x,shap FROM ml_explain_points
                         WHERE run_id=? AND shop=? ORDER BY sku,day""", (run, shop)).fetchall()
    base = pd.DataFrame([tuple(r)[:7] for r in rows], columns=["sku", "grp", "day", "units", "target", "background", "pred"])
    x = pd.DataFrame([json.loads(r[7]) for r in rows])
    sh = pd.DataFrame([json.loads(r[8]) for r in rows], columns=x.columns).fillna(0.)
    for c in x:
        x[c] = x[c].astype("string").astype("category") if c in CATS else pd.to_numeric(x[c], errors="coerce")
    return base, x, sh


def batch_curve(base, x, m, sh=None):
    """Общая кривая «День партии» по выбранным партиям: средняя по штукам скидка и оценка модели по дню партии
    без дней распродаж; дни распродаж — отдельными точками, чтобы не растворялись в дне партии."""
    if "age" not in x or not m.any():
        return dict(rows=[], sales=[])
    age = x.age[m]
    sale = (x["sale"][m] > 0) if "sale" in x else pd.Series(False, index=age.index)
    d = pd.DataFrame(dict(age=age, day=base.day[m], grp=base.grp[m], u=base.units[m], t=base.target[m]*base.units[m],
                          p=base.pred[m]*base.units[m], sale=sale)).dropna(subset=["age"])
    # Вклад «Дня партии» по модели, от средней скидки выбранного: чистая кривая без цены и фона.
    d["e"] = (sh.age[m] if sh is not None and "age" in sh else 0.)*d.u
    plain = d[~d.sale].groupby("age")[["u", "t", "p", "e"]].sum()
    level = float(plain.t.sum()/plain.u.sum()) if len(plain) and plain.u.sum() else 0.
    rows = [dict(age=int(a), units=float(r.u), target=float(r.t/r.u), pred=float(r.p/r.u), effect=level+float(r.e/r.u),
                 batches=0) for a, r in plain.iterrows() if r.u > 0]
    count = d[~d.sale].groupby("age").grp.nunique()
    for r in rows:
        r["batches"] = int(count.get(r["age"], 0))
    hot = d[d.sale].groupby(["day", "age"])[["u", "t"]].sum().reset_index()
    sales = [dict(day=r.day, age=int(r.age), units=float(r.u), target=float(r.t/r.u)) for r in hot.itertuples() if r.u > 0]
    return dict(rows=rows, sales=sales)


def analyze(db, run, shop, picked, window=3, batches=False):
    """Объяснение по выбранным товарам: важность по каждому и вместе, дни, неделя, события.
    Товары партиями — только при включённом переключателе."""
    schema(db)
    rows = db.execute("SELECT sku,days,coalesce(batch,0) FROM ml_explain_sku WHERE run_id=? AND shop=?", (run, shop)).fetchall()
    known = {r[0]: r[1] for r in rows}
    is_batch = {r[0]: bool(r[2]) for r in rows}
    base, x, sh = load(db, run, shop)
    pool = sorted(known) if picked is None else [k for k in picked if k in known]
    mine = [k for k in pool if batches or not is_batch[k]]
    hidden = [k for k in pool if k not in mine]
    skipped = [] if picked is None else [k for k in picked if k not in known]
    cases = [dict(r) for r in db.execute("""SELECT sku,grp,day,type,detail,before,after,bg_before,bg_after,effect,status
        FROM ml_events WHERE run_id=? AND shop=? AND window=? ORDER BY day,sku""", (run, shop, int(window)))]
    for c in cases:
        c["name"] = event_name(c["type"])
    cases = [c for c in cases if c["sku"] in mine]
    causes = [c for c in sh.columns if c not in IDS]
    def block(m):
        # SKU, магазин, группа и категория — уровень товара, а не причина: показываем отдельно.
        part = x[m].assign(units=base.units[m])
        return [dict(i, lever=adv.kind(i["feature"])) for i in importance(part, sh[m], causes)] if m.any() else []
    def level(m):
        ids = [c for c in sh.columns if c in IDS]
        return float(np.average(sh.loc[m, ids].sum(axis=1).abs(), weights=base.units[m])) if m.any() and ids else 0.
    sale = x["sale"] if "sale" in x else pd.Series(0., index=base.index)
    products = []
    for k in mine:
        m = (base.sku == k).to_numpy()
        own = [c for c in cases if c["sku"] == k]
        types = summary(own)
        enough = max([t["cases"] for t in types], default=0) >= MIN_EVENTS
        weak = known[k] < MIN_BATCH_DAYS if is_batch[k] else known[k] < MIN_DAYS or not enough
        products.append(dict(sku=k, days=known[k], preliminary=int(weak), batch=int(is_batch[k]),
                             curve=batch_curve(base, x, m, sh) if is_batch[k] else None,
                             items=block(m), level=level(m), events=types,
                             series=[dict(day=d, target=t, background=None if pd.isna(b) else b, pred=p, units=u,
                                          sale=int(v > 0) if pd.notna(v) else 0)
                                     for d, t, b, p, u, v in zip(base.day[m], base.target[m], base.background[m],
                                                                base.pred[m], base.units[m], sale[m])]))
    every = base.sku.isin(mine).to_numpy()
    lots = base.sku.isin([k for k in mine if is_batch[k]]).to_numpy()
    return dict(products=products, items=block(every), level=level(every), skipped=skipped, hidden=hidden,
                batches=int(bool(batches)), curve=batch_curve(base, x, lots, sh), events=summary(cases), cases=cases,
                window=int(window), min_days=MIN_DAYS, min_batch_days=MIN_BATCH_DAYS, min_events=MIN_EVENTS)
