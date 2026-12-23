"""Реакция скидки Озона на смену цены продавца (с 0.12.0).

По позициям FBO с точной старой и новой ценой: скидка до и после, какую часть подорожания поглотил рост скидки,
сколько в итоге платит покупатель и что стало с заказами. Плюс состав заказов (карта Ozon, рассрочка) при прочих
равных и сценарий «цена ±5%» по прошлым эпизодам того же SKU с проверкой на отложенных эпизодах.

Только прошлое: позиции с date_msk строго раньше дня расчёта. В прогнозные признаки ничего отсюда не входит.
"""
import json
import math

import numpy as np
import pandas as pd

import progress
from shopads import clean

SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_price(run_id INTEGER, shop TEXT, data TEXT, PRIMARY KEY(run_id, shop));
CREATE TABLE IF NOT EXISTS ml_price_sku(run_id INTEGER, shop TEXT, sku TEXT, data TEXT, PRIMARY KEY(run_id, shop, sku));
"""

HOLD_PCT = 1.0        # «оплата практически сохранилась»: |B1/B0 − 1| ≤ 1% (настройка price_hold)
MIN_STEP = 3.0        # смена цены от 3% — событие; меньшие смены только обрезают окна
WINDOW_H = 24         # окно до и после смены, часов
MIN_LINES = 3         # позиций с известной оплатой с каждой стороны
EPISODE_DAYS = 7      # повышения одного SKU не дальше 7 дней друг от друга — один эпизод
SCENARIO = 5.0        # сценарий «цена ±5%»
FLAT_PP = .1          # |Δ скидки| меньше 0,1 п. п. — «не изменилась»
MIN_CELL = 3          # штук с каждой стороны в сравнении «при прочих равных»
STAGES = ((1, 0, 1, "сутки 1"), (3, 1, 3, "сутки 2–3"), (7, 3, 7, "сутки 4–7"))

UP_CASES = {"down": "скидка снизилась", "flat": "скидка не изменилась", "partial": "скидка выросла частично",
            "hold": "оплата практически сохранилась", "cheaper": "покупатель стал платить дешевле"}
DOWN_CASES = {"down": "скидка выросла — покупателю досталось больше снижения", "flat": "скидка не изменилась",
              "partial": "скидка уменьшилась и съела часть снижения", "hold": "оплата почти не снизилась",
              "cheaper": "покупатель стал платить дороже"}


# ---------------------------------------------------------------- простые расчёты (проверяются тестами)

def absorb(p0, p1, b0, b1, hold=HOLD_PCT):
    """Скидка до и после, оплата при прежней скидке, поглощённое ростом скидки подорожание.
    Доля — от ожидаемого изменения оплаты покупателя (B_expected − B0), не от изменения цены продавца.
    При слишком малом знаменателе доля не считается — только рубли и п. п."""
    if not all(v is not None and not pd.isna(v) and v > 0 for v in (p0, p1, b0, b1)):
        return None
    d0, d1 = 1-b0/p0, 1-b1/p1
    expected = p1*b0/p0
    absorbed = expected-b1
    denom = expected-b0
    share = absorbed/denom if abs(denom) >= max(1., .005*b0) else None
    up = p1 > p0
    buyer = b1/b0-1
    pp = 100*(d1-d0)
    sign = 1 if up else -1
    if abs(buyer) <= hold/100:
        case = "hold"
    elif sign*buyer < 0:
        case = "cheaper"
    elif abs(pp) < FLAT_PP:
        case = "flat"
    elif sign*pp < 0:
        case = "down"
    else:
        case = "partial"
    return dict(p0=p0, p1=p1, b0=b0, b1=b1, price_pct=100*(p1/p0-1), d0=100*d0, d1=100*d1, pp=pp,
                b_expected=expected, absorbed=absorbed, expected_change=denom, share=share,
                buyer_change=b1-b0, buyer_pct=100*buyer, direction="up" if up else "down", case=case,
                case_text=(UP_CASES if up else DOWN_CASES)[case])


def wmedian(v, w):
    """Медиана по штукам."""
    v, w = np.asarray(v, float), np.asarray(w, float)
    ok = ~np.isnan(v) & (w > 0)
    if not ok.any():
        return None
    v, w = v[ok], w[ok]
    o = np.argsort(v)
    v, w = v[o], w[o]
    c = np.cumsum(w)
    half = c[-1]/2
    i = int(np.searchsorted(c, half))
    if math.isclose(c[i], half) and i+1 < len(v):
        return float((v[i]+v[i+1])/2)
    return float(v[i])


def paid_stats(part):
    """Оплата за штуку: медиана по штукам (основная), средняя (контроль), скидка по суммам и среднее процентов."""
    p = part[part.paid.notna() & (part.paid > 0) & ~part.cancelled]
    if p.empty:
        return dict(lines=0, units=0)
    q = p.q
    return dict(lines=int(len(p)), units=float(q.sum()), median=wmedian(p.paid, q),
                mean=float((p.paid*q).sum()/q.sum()),
                disc_sums=float(100*(1-(p.paid*q).sum()/(p.price*q).sum())),
                disc_mean_pct=float((100*(1-p.paid/p.price)*q).sum()/q.sum()))


def mix_types(p):
    """Тип оплаты — карта Ozon (да, нет, неизвестно)."""
    return list(p.bank.fillna(-1).astype(int))


def standardized(before, after):
    """Наблюдаемая скидка после и та же скидка при долях типов оплаты «до» (карта Ozon).
    Если внутри каждого типа скидка не изменилась, а изменились только доли — стандартизованная равна прежней."""
    def by_type(part):
        p = part[part.paid.notna() & (part.paid > 0) & ~part.cancelled]
        if p.empty:
            return {}, {}
        g = p.assign(t=mix_types(p), pq=p.paid*p.q, cq=p.price*p.q).groupby("t")[["pq", "cq", "q"]].sum()
        return {t: 100*(1-r.pq/r.cq) for t, r in g.iterrows()}, (g.q/g.q.sum()).to_dict()
    d0, w0 = by_type(before)
    d1, w1 = by_type(after)
    common = [t for t in w0 if t in d1]
    if not common:
        return None
    ws = sum(w0[t] for t in common)
    std_after = sum(w0[t]*d1[t] for t in common)/ws
    std_before = sum(w0[t]*d0[t] for t in common)/ws
    bank0, bank1 = w0.get(1, 0.), w1.get(1, 0.)
    return dict(pp_standardized=std_after-std_before, covered=ws, bank_before=bank0, bank_after=bank1)


def matched(lines, flag, keep=("sku", "day", "price", "premium"), min_units=MIN_CELL):
    """Сравнение при прочих равных: тот же SKU, день, цена продавца и Premium (для рассрочки — и карта Ozon).
    Ячейка — не меньше min_units штук с признаком и без. Скидка — по суммам."""
    p = lines[lines.paid.notna() & (lines.paid > 0) & ~lines.cancelled & lines[flag].notna()]
    if p.empty:
        return dict(cells=0, higher=0, median=None)
    p = p.assign(pq=p.paid*p.q, cq=p.price*p.q, f=p[flag].astype(int))
    keys = list(keep)
    for k in keys:
        if k in ("premium", "bank"):
            p[k] = p[k].fillna(-1)
    g = p.groupby(keys+["f"])[["pq", "cq", "q"]].sum().reset_index()
    g["disc"] = 100*(1-g.pq/g.cq)
    on = g[(g.f == 1) & (g.q >= min_units)].set_index(keys).disc
    off = g[(g.f == 0) & (g.q >= min_units)].set_index(keys).disc
    both = on.index.intersection(off.index)
    diff = (on.loc[both]-off.loc[both]) if len(both) else pd.Series(dtype=float)
    return dict(cells=int(len(diff)), higher=int((diff > 0).sum()),
                median=float(diff.median()) if len(diff) else None)


def compare_same_price(lines, flag_col="period", min_units=MIN_CELL):
    """Тест 7: скидка одного SKU в двух окнах только при общей цене продавца. Нет общей цены — недоступно."""
    p = lines[lines.paid.notna() & (lines.paid > 0) & ~lines.cancelled]
    a, b = p[p[flag_col] == 0], p[p[flag_col] == 1]
    common = set(a.price) & set(b.price)
    if not common:
        return dict(available=False, note="нет общей цены в двух окнах — сравнение недоступно")
    out = []
    for price in sorted(common):
        x, y = a[a.price == price], b[b.price == price]
        if x.q.sum() < min_units or y.q.sum() < min_units:
            continue
        d0 = 100*(1-(x.paid*x.q).sum()/(x.price*x.q).sum())
        d1 = 100*(1-(y.paid*y.q).sum()/(y.price*y.q).sum())
        out.append(dict(price=price, d0=d0, d1=d1, pp=d1-d0))
    if not out:
        return dict(available=False, note="общая цена есть, но меньше "+str(min_units)+" шт. с одной из сторон")
    return dict(available=True, rows=out, pp=float(np.median([r["pp"] for r in out])))


# ---------------------------------------------------------------- события смены цены

def runs_of(g):
    """Подряд идущие позиции одной цены (по времени) — «режимы цены»."""
    change = g.price.ne(g.price.shift())
    rid = change.cumsum()
    r = g.groupby(rid).agg(price=("price", "first"), first=("t", "min"), last=("t", "max"))
    return rid, r.reset_index(drop=True)


def events(lines, end, min_step=MIN_STEP, window_h=WINDOW_H, min_lines=MIN_LINES, hold=HOLD_PCT,
           cabinet=None, sales=(), skip=(), stock=None):
    """Все смены цены ≥ min_step% по позициям FBO одного магазина. lines: sku, t (МСК), day, price, paid, q,
    cancelled, premium, bank, inst. end — начало дня расчёта: позже данных нет, окно обрезается («неполные сутки»).
    Время смены — первая продажа по новой цене; время в кабинете (события seller_price) — рядом, если есть."""
    out = []
    end = pd.Timestamp(end)
    W = pd.Timedelta(hours=window_h)
    sales = {pd.Timestamp(d) for d in sales}
    skip = {pd.Timestamp(d) for d in skip}
    for sku, g in lines[lines.price > 0].sort_values("t").groupby("sku", sort=False):
        g = g.reset_index(drop=True)
        rid, r = runs_of(g)
        rid = rid.to_numpy()-1
        for k in range(1, len(r)):
            p0, p1 = float(r.price[k-1]), float(r.price[k])
            step = 100*(p1/p0-1)
            if abs(step) < min_step:
                continue
            tc = r["first"][k]
            prev_start = r["first"][k-1] if k-1 > 0 else tc-W
            nxt = r["first"][k+1] if k+1 < len(r) else end
            lo, hi = max(tc-W, prev_start), min(tc+W, nxt, end)
            before = g[(rid == k-1) & (g.t >= lo)]
            after = g[(rid == k) & (g.t < hi)]
            s0, s1 = paid_stats(before), paid_stats(after)
            ev = dict(sku=str(sku), t=tc, day=tc.normalize(), p0=p0, p1=p1, step=step,
                      last_old=r["last"][k-1], hours_before=(tc-lo)/pd.Timedelta(hours=1),
                      hours_after=(hi-tc)/pd.Timedelta(hours=1), next_change=None if nxt >= end else nxt,
                      lines_before=s0["lines"], lines_after=s1["lines"], before=s0, after=s1)
            # Заказанные штуки с отменами за сопоставимое время, в пересчёте на сутки.
            u0, u1 = float(before.q.sum()), float(after.q.sum())
            ev.update(orders_before=u0, orders_after=u1,
                      orders_day_before=u0*24/ev["hours_before"] if ev["hours_before"] > 0 else None,
                      orders_day_after=u1*24/ev["hours_after"] if ev["hours_after"] > 0 else None,
                      cancel_before=float(before.q[before.cancelled].sum()), cancel_after=float(after.q[after.cancelled].sum()),
                      incomplete=ev["hours_after"] < window_h or ev["hours_before"] < window_h)
            ev["orders_pct"] = 100*(ev["orders_day_after"]/ev["orders_day_before"]-1) \
                if ev["orders_day_before"] and ev["orders_day_after"] is not None else None
            ok = s0["lines"] >= min_lines and s1["lines"] >= min_lines
            ev["ok"] = ok
            ev["why"] = "" if ok else "меньше "+str(min_lines)+" позиций с известной оплатой с одной из сторон"
            m = absorb(p0, p1, s0.get("median"), s1.get("median"), hold) if ok else None
            ev["m"] = m
            if ok:
                ev["mix"] = standardized(before, after)
            # Устойчивость: скидка по новой цене в сутки 1, 2–3, 4–7 после смены, пока нет следующей смены.
            ev["stages"] = []
            for n, a, b, label in STAGES:
                t0, t1 = tc+pd.Timedelta(days=a), tc+pd.Timedelta(days=b)
                if t0 >= min(nxt, end):
                    ev["stages"].append(dict(days=n, label=label, status="следующая смена цены или конец данных"))
                    continue
                part = g[(rid == k) & (g.t >= t0) & (g.t < min(t1, nxt, end))]
                st = paid_stats(part)
                med = st.get("median")
                ev["stages"].append(dict(days=n, label=label, lines=st["lines"], b=med,
                                         pp=100*(s0["median"]/p0-med/p1) if med and s0.get("median") else None,
                                         cut=bool(t1 > min(nxt, end))))
            span = pd.date_range(tc.normalize()-pd.Timedelta(days=1), tc.normalize()+pd.Timedelta(days=7))
            ev["sale"] = bool(sales & set(span))
            ev["skip"] = bool(skip & set(span))
            if cabinet is not None and len(cabinet):
                c = cabinet[(cabinet.sku == str(sku)) & (cabinet.t <= tc) & (cabinet.t >= ev["last_old"]-pd.Timedelta(days=2))]
                if len(c):
                    ev["cabinet"] = c.t.max()
                    ev["cabinet_lag_h"] = (tc-c.t.max())/pd.Timedelta(hours=1)
            if stock is not None:
                st0 = stock.get((str(sku), tc.normalize()-pd.Timedelta(days=1)))
                st1 = stock.get((str(sku), tc.normalize()))
                ev["stock_before"], ev["stock_after"] = st0, st1
                ev["no_stock"] = any(v is not None and v <= 0 for v in (st0, st1))
            out.append(ev)
    return episodes(out)


def episodes(evs, gap=EPISODE_DAYS):
    """Последовательные смены одного SKU в одну сторону не дальше gap дней — один эпизод со ступенями."""
    evs = sorted(evs, key=lambda e: (e["sku"], e["t"]))
    n, last = 0, None
    for e in evs:
        d = "up" if e["step"] > 0 else "down"
        if not (last and last["sku"] == e["sku"] and last["dir"] == d and (e["t"]-last["t"]).days <= gap):
            n += 1
        e["episode"] = n
        last = dict(sku=e["sku"], dir=d, t=e["t"])
    return evs


# ---------------------------------------------------------------- сценарий ±5% по SKU

def episode_values(evs, direction):
    """Один результат на эпизод: медиана по измеримым ступеням — Δ скидки на 1% цены, доля поглощения, заказы."""
    rows = {}
    for e in evs:
        m = e.get("m")
        if not m or m["direction"] != direction:
            continue
        rows.setdefault(e["episode"], []).append(e)
    out = []
    for ep, es in rows.items():
        shares = [x["m"]["share"] for x in es if x["m"]["share"] is not None]
        orders = [x["orders_pct"] for x in es if x.get("orders_pct") is not None]
        out.append(dict(episode=ep, t=es[0]["t"], steps=len(es), sale=any(x["sale"] for x in es),
                        pp_per_pct=float(np.median([x["m"]["pp"]/abs(x["m"]["price_pct"]) for x in es])),
                        pp=float(np.median([x["m"]["pp"] for x in es])),
                        share=float(np.median(shares)) if shares else None,
                        orders_pct=float(np.median(orders)) if orders else None))
    return sorted(out, key=lambda r: r["t"])


def holdout(eps, size):
    """Проверка на отложенных эпизодах: каждый эпизод (со второго) предсказывается медианой более ранних.
    Сравнение с «скидка не изменится» (0 п. п.)."""
    errs, naive = [], []
    for i in range(1, len(eps)):
        pred = float(np.median([e["pp_per_pct"] for e in eps[:i]]))*size
        fact = eps[i]["pp_per_pct"]*size
        errs.append(abs(pred-fact))
        naive.append(abs(fact))
    if len(errs) < 2:
        return dict(n=len(errs), status="меньше 3 эпизодов — проверка на отложенных событиях недоступна")
    return dict(n=len(errs), mae=float(np.mean(errs)), mae_naive=float(np.mean(naive)), status="")


def scenario(evs, sku, now_price, now_buyer, batch=False, size=SCENARIO):
    """Сценарий «цена ±5%» для SKU: по его прошлым эпизодам. Если данных нет — прямо сказать, что посчитано."""
    mine = [e for e in evs if e["sku"] == str(sku)]
    out = dict(sku=str(sku), batch=batch, price=now_price, buyer=now_buyer,
               discount=100*(1-now_buyer/now_price) if now_price and now_buyer else None, cases=[])
    for direction, sign in (("up", 1), ("down", -1)):
        eps = episode_values(mine, direction)
        price = now_price*(1+sign*size/100) if now_price else None
        c = dict(direction=direction, size=sign*size, scenario_price=price, episodes=len(eps),
                 steps=sum(1 for e in mine if e.get("m") and e["m"]["direction"] == direction),
                 unmeasured=sum(1 for e in mine if not e.get("m") and (e["step"] > 0) == (direction == "up")))
        near = sorted([e for e in mine if e.get("m") and e["m"]["direction"] == direction],
                      key=lambda e: (abs(abs(e["step"])-size), -e["t"].value))[:3]
        c["examples"] = [example(e) for e in near]
        if not eps:
            c["status"] = ("Измеримых " + ("повышений" if direction == "up" else "снижений") +
                           " цены у товара не было. Посчитано: текущая цена, оплата покупателя и скидка. "
                           "Нет ответа: как изменится скидка и заказы при " + ("+" if sign > 0 else "−") + "5%.")
            out["cases"].append(c)
            continue
        per = [e["pp_per_pct"]*size for e in eps]
        pp = float(np.median(per))
        c.update(pp=pp, pp_min=float(min(per)), pp_max=float(max(per)),
                 share=float(np.median([e["share"] for e in eps if e["share"] is not None]))
                 if any(e["share"] is not None for e in eps) else None,
                 orders_pct=float(np.median([e["orders_pct"] for e in eps if e["orders_pct"] is not None]))
                 if any(e["orders_pct"] is not None for e in eps) else None,
                 check=holdout(eps, size), sales=sum(e["sale"] for e in eps))
        if out["discount"] is not None and price:
            c["discount_after"] = out["discount"]+pp
            c["buyer_after"] = price*(1-c["discount_after"]/100)
            c["buyer_change"] = c["buyer_after"]-now_buyer
        c["status"] = "" if len(eps) >= 3 else "Мало эпизодов ("+str(len(eps))+") — это описание прошлого, не прогноз"
        out["cases"].append(c)
    if batch:
        out["note"] = ("Товар партиями: скидка растёт с возрастом партии сама. Изменение цены здесь смешано со взрослением — "
                       "смотрите «День партии» в «Объяснении».")
    return out


def example(e):
    m = e["m"]
    return dict(day=e["day"], t=e["t"], p0=m["p0"], p1=m["p1"], step=m["price_pct"], b0=m["b0"], b1=m["b1"],
                pp=m["pp"], share=m["share"], absorbed=m["absorbed"], buyer_change=m["buyer_change"],
                case=m["case_text"], orders_pct=e.get("orders_pct"), sale=e["sale"])


# ---------------------------------------------------------------- магазин целиком

def shop_summary(evs, cards):
    """Сколько повышений цены от 5% сопровождалось ростом скидки — по магазину. Не переносится на отдельный SKU."""
    out = {}
    for label, pick in (("all", lambda e: True), ("cards", lambda e: e["sku"] in cards),
                        ("batches", lambda e: e["sku"] not in cards)):
        ups = [e for e in evs if e["step"] >= 5 and e.get("m") and pick(e)]
        rose = [e for e in ups if e["m"]["pp"] >= FLAT_PP]
        out[label] = dict(ups=len(ups), rose=len(rose), rose_paid_more=sum(e["m"]["buyer_change"] > 0 for e in rose),
                          rose_paid_less=sum(e["m"]["buyer_change"] < 0 for e in rose),
                          fell=sum(e["m"]["pp"] <= -FLAT_PP for e in ups),
                          partial=sum(e["m"]["case"] == "partial" for e in ups),
                          skus=len({e["sku"] for e in ups}),
                          share_median=float(np.median([e["m"]["share"] for e in ups if e["m"]["share"] is not None]))
                          if any(e["m"]["share"] is not None for e in ups) else None)
    return out


def event_row(e, names=None):
    m = e.get("m") or {}
    r = dict(sku=e["sku"], name=(names or {}).get(e["sku"], e["sku"]), t=str(e["t"])[:16], day=e["day"],
             p0=e["p0"], p1=e["p1"], step=e["step"], episode=e["episode"], ok=e["ok"], why=e["why"],
             lines_before=e["lines_before"], lines_after=e["lines_after"],
             hours_before=e["hours_before"], hours_after=e["hours_after"], incomplete=e["incomplete"],
             b0_mean=e["before"].get("mean"), b1_mean=e["after"].get("mean"),
             d0_sums=e["before"].get("disc_sums"), d1_sums=e["after"].get("disc_sums"),
             d0_mean_pct=e["before"].get("disc_mean_pct"), d1_mean_pct=e["after"].get("disc_mean_pct"),
             orders_before=e["orders_before"], orders_after=e["orders_after"],
             orders_day_before=e["orders_day_before"], orders_day_after=e["orders_day_after"],
             orders_pct=e["orders_pct"], cancel_before=e["cancel_before"], cancel_after=e["cancel_after"],
             sale=e["sale"], skip=e["skip"], stages=e["stages"], mix=e.get("mix"),
             cabinet=str(e["cabinet"])[:16] if e.get("cabinet") is not None else None,
             cabinet_lag_h=e.get("cabinet_lag_h"), no_stock=e.get("no_stock"),
             next_change=str(e["next_change"])[:16] if e.get("next_change") is not None else None)
    r.update({k: m.get(k) for k in ("b0", "b1", "d0", "d1", "pp", "b_expected", "absorbed", "expected_change", "share",
                                     "buyer_change", "buyer_pct", "direction", "case", "case_text")})
    return r


ORDERS = """
SELECT i.shop,i.sku,i.date_msk day,i.created_at,i.quantity q,i.price,i.customer_price paid,
 h.is_premium premium,h.is_ozon_bank bank,{payment} payment,i.actions,
 (coalesce(i.status,'') LIKE 'cancelled%' OR coalesce(h.status,'') LIKE 'cancelled%') cancelled
FROM hist_posting_item i LEFT JOIN hist_posting h USING(shop,scheme,posting_number)
WHERE i.scheme='FBO' AND i.quantity>0 AND i.sku IS NOT NULL AND i.price>0 AND i.date_msk<?
"""


def read(src, today):
    """Позиции FBO строго до дня расчёта. Время — created_at (UTC → МСК), без него — полдень дня."""
    have = {r[1] for r in src.execute("PRAGMA table_info(hist_posting)")}
    sql = ORDERS.format(payment="h.payment_type" if "payment_type" in have else "NULL")
    x = pd.read_sql_query(sql, src, params=[str(today)])
    if x.empty:
        return x
    x["sku"] = x.sku.astype("int64").astype(str)
    x["day"] = pd.to_datetime(x.day)
    t = pd.to_datetime(x.created_at, errors="coerce", utc=True)
    t = (t+pd.Timedelta(hours=3)).dt.tz_localize(None)
    # created_at не того дня (сбой или другая зона) — полдень дня date_msk.
    x["t"] = t.where(t.dt.normalize() == x.day, x.day+pd.Timedelta(hours=12))
    for c in ("q", "price", "paid", "premium", "bank"):
        x[c] = pd.to_numeric(x[c], errors="coerce")
    x["cancelled"] = x.cancelled.fillna(0).astype(bool)
    text = (x.payment.fillna("").astype(str)+" "+x.actions.fillna("").astype(str)).str.lower()
    x["inst"] = text.str.contains("рассрочк").astype(float)
    return x


def cabinet_changes(src, today):
    """Смены цены в кабинете из журнала Статистики (events type=seller_price, время at)."""
    try:
        c = pd.read_sql_query("""SELECT shop,sku,coalesce(at_msk,at) at FROM events
                                 WHERE type='seller_price' AND sku IS NOT NULL AND date_msk<?""", src, params=[str(today)])
    except Exception:
        return pd.DataFrame(columns=["shop", "sku", "t"])
    t = pd.to_datetime(c["at"], errors="coerce", utc=True)
    c["t"] = (t+pd.Timedelta(hours=3)).dt.tz_localize(None)
    c["sku"] = pd.to_numeric(c.sku, errors="coerce").astype("Int64").astype(str)
    return c.dropna(subset=["t"])


def stock_map(src, today):
    try:
        s = pd.read_sql_query("SELECT shop,sku,date_msk day,stock_available v FROM mart_daily_sku WHERE date_msk<?",
                              src, params=[str(today)])
    except Exception:
        return {}
    out = {}
    for shop, sku, day, v in s.itertuples(index=False):
        if v is not None and not pd.isna(v):
            out.setdefault(str(shop), {})[(str(sku), pd.Timestamp(day))] = float(v)
    return out


def build(lines, today, cards, batch_skus=(), sales=(), skip=(), hold=HOLD_PCT, cabinet=None, stock=None, names=None):
    out = {}
    end = pd.Timestamp(today)
    for shop, g in lines.groupby(lines.shop.astype(str)):
        mine = cards.get(shop, set())
        cab = cabinet[cabinet.shop.astype(str) == shop] if cabinet is not None and len(cabinet) else None
        evs = events(g, end, hold=hold, cabinet=cab, sales=sales, skip=skip, stock=(stock or {}).get(shop))
        by_sku = dict(list(g.groupby("sku")))      # один проход вместо отбора всех строк на каждый SKU
        paid = g[g.paid.notna() & (g.paid > 0) & ~g.cancelled]
        skus = {}
        for sku, p in paid.groupby("sku"):
            last = p[p.t >= p.t.max()-pd.Timedelta(days=7)]
            price = float(last.sort_values("t").price.iloc[-1])
            cur = last[last.price == price]
            buyer = wmedian(cur.paid, cur.q)
            sc = scenario(evs, sku, price, buyer, batch=sku in (batch_skus or {}).get(shop, set()))
            sc["events"] = [event_row(e, (names or {}).get(shop)) for e in evs if e["sku"] == sku]
            sc["card_cmp"] = matched(by_sku[sku], "bank")
            sc["inst_cmp"] = matched(by_sku[sku], "inst", keep=("sku", "day", "price", "premium", "bank"))
            skus[sku] = sc
        cm = matched(g, "bank")
        im = matched(g, "inst", keep=("sku", "day", "price", "premium", "bank"))
        summary = shop_summary(evs, mine)
        data = dict(today=end, hold=hold, min_step=MIN_STEP, window_h=WINDOW_H, min_lines=MIN_LINES,
                    episode_days=EPISODE_DAYS, summary=summary, card_cmp=cm, inst_cmp=im,
                    inst_seen=bool((g.inst > 0).any()),
                    events=[event_row(e, (names or {}).get(shop)) for e in evs][-400:],
                    levers=levers(summary, cm, im))
        out[shop] = dict(data=data, skus=skus)
        progress.tick()
    return out


def levers(summary, cm, im):
    """«Как увеличить скидку»: по каждому действию — связь со скидкой, оплата и заказы, затраты, срок, эпизоды.
    Не ранжируется по одному росту процента скидки."""
    s = summary["cards"]
    rows = [dict(key="price_up", kind="действие продавца", title="Поднять цену продавца",
                 link=("После "+str(s["ups"])+" повышений от 5% на постоянных карточках скидка выросла в "+str(s["rose"])+
                       " (из них покупатель всё равно платил больше — "+str(s["rose_paid_more"])+", меньше — "+
                       str(s["rose_paid_less"])+"); снизилась — в "+str(s["fell"])+". Частота по магазину, не по SKU.")
                 if s["ups"] else "Измеримых повышений цены от 5% на постоянных карточках не было",
                 buyer="Медианная доля поглощённого подорожания — "+(f"{100*s['share_median']:.0f}%".replace(".", ",")
                                                                 if s["share_median"] is not None else "—")+
                       ". Для конкретного товара — сценарий «+5%» ниже: там оплата и заказы.",
                 cost="Затрат нет, но при неизвестной себестоимости рост прибыли не обещается",
                 timing="Сутки 1, 2–3 и 4–7 после смены — в таблице событий",
                 episodes=str(s["skus"])+" SKU · "+str(s["ups"])+" ступеней")]
    rows.append(dict(key="installment", kind="метка заказа", title="Рассрочка 0-0-6",
                     link=("Заказы с рассрочкой имели скидку выше в "+str(im["higher"])+" из "+str(im["cells"])+
                           " сопоставлений (тот же SKU, день, цена, Premium, карта Ozon), медиана "+
                           (f"{im['median']:+.2f}".replace(".", ",") if im["median"] is not None else "—")+" п. п.")
                     if im["cells"] else "Сопоставлений с рассрочкой (по 3+ шт. с каждой стороны) нет",
                     buyer="Это метка уже оформленного заказа, не подключение продавцом",
                     cost="Затраты продавца на рассрочку не известны",
                     timing="Датированных подключений не найдено — срок не измерен",
                     episodes="рекомендовать «подключить» нельзя: нужны даты подключения и затраты"))
    rows.append(dict(key="bank", kind="свойство покупателя", title="Покупатели с картой Ozon",
                     link=("С картой Ozon скидка выше в "+str(cm["higher"])+" из "+str(cm["cells"])+
                           " сопоставлений (тот же SKU, день, цена, Premium), медиана "+
                           (f"{cm['median']:+.2f}".replace(".", ",") if cm["median"] is not None else "—")+" п. п.")
                     if cm["cells"] else "Сопоставлений по карте Ozon (по 3+ шт. с каждой стороны) нет",
                     buyer="Рост доли таких покупателей поднимает наблюдаемую скидку без действий продавца — "
                           "в событиях смены цены видна скидка при прежних долях",
                     cost="—", timing="—", episodes="не действие продавца"))
    return rows


def save(db, run, built):
    db.executescript(SCHEMA)
    for shop, b in built.items():
        db.execute("INSERT OR REPLACE INTO ml_price VALUES(?,?,?)",
                   (run, shop, json.dumps(clean(b["data"]), ensure_ascii=False, allow_nan=False)))
        db.executemany("INSERT OR REPLACE INTO ml_price_sku VALUES(?,?,?,?)",
                       [(run, shop, k, json.dumps(clean(v), ensure_ascii=False, allow_nan=False))
                        for k, v in b["skus"].items()])


def run(db, src, run_id, today, cfg, cards, batch=None, names=None):
    from features import sale_days
    lines = read(src, today)
    if lines.empty:
        return
    years = range(pd.Timestamp(today).year-2, pd.Timestamp(today).year+1)
    by_shop = {}
    for s, k in cards:
        by_shop.setdefault(str(s), set()).add(str(k))
    batch_by = {}
    for s, k in batch or ():
        batch_by.setdefault(str(s), set()).add(str(k))
    hold = float(cfg.get("price_hold") or HOLD_PCT)
    built = build(lines, today, by_shop, batch_by, sale_days(cfg.get("sales", ""), years),
                  sale_days(cfg.get("ads_skip", ""), years), hold, cabinet_changes(src, today), stock_map(src, today),
                  names)
    save(db, run_id, built)


def load(db, run, shop, skus=()):
    db.executescript(SCHEMA)
    row = db.execute("SELECT data FROM ml_price WHERE run_id=? AND shop=?", (run, shop)).fetchone()
    if not row:
        raise ValueError("В этом расчёте нет разбора смен цены. Обучите модель заново.")
    out = json.loads(row[0])
    out["skus"] = []
    for k in list(skus)[:5]:
        r = db.execute("SELECT data FROM ml_price_sku WHERE run_id=? AND shop=? AND sku=?", (run, shop, str(k))).fetchone()
        if r:
            out["skus"].append(json.loads(r[0]))
    # Реклама — из разбора рекламы того же расчёта (вкладка «Реклама»).
    ads = db.execute("SELECT data FROM ml_ads WHERE run_id=? AND shop=?", (run, shop)).fetchone() \
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='ml_ads'").fetchone() else None
    if ads:
        a = json.loads(ads[0])
        lags = [r for r in a.get("lag_table") or [] if not r.get("status")]
        best = max(lags, key=lambda r: (r["all"].get("rate") or 0)-(r["all"].get("base_rate") or 0)) if lags else None
        out["levers"].insert(1, dict(
            key="ads", kind="действие продавца", title="Реклама: свой SKU и весь магазин",
            link=(a.get("check") or {}).get("verdict") or "—",
            buyer="Изменение оплаты и заказов от рекламы не оценивается — только скидка",
            cost="Расход на рекламу — во вкладке «Реклама» (рубли и ДРР)",
            timing=("Чаще всего скачок через "+str(best["lag"])+" дн.: "+f"{100*(best['all'].get('rate') or 0):.0f}% после "
                    "повышенных дат против "+f"{100*(best['all'].get('base_rate') or 0):.0f}% в остальные")
            if best else "Лаги не измерены — мало данных",
            episodes=str(len(a.get("episodes") or []))+" эпизодов повышенного расхода"))
    return out
