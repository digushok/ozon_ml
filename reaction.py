"""Реакция на цену (с 1.1.0): проверка модели спроса на партиях, которых она не видела.

Партии — группы SKU Статистики. Модель — те же две величины, что в «Ценах» «Поставок» (pricing.py): EPS — общий спрос
партии, B — переход между объёмами, плюс обычный ход партии по дням. Числа свои у каждой линейки каждого магазина,
а у B — ещё и у каждого объёма (поправка, если цену этого объёма меняли достаточно раз). Там они одни на всех, здесь подобраны по партиям.
Каждая партия предсказывается моделью, обученной только на том, что было до её старта, и сравнивается с нынешней
формулой и с «как вчера» на одних и тех же заказах. В прогноз скидки и в «Поставки» отсюда ничего не идёт.

Партии «только пропорции» (3сд, 4сд — решение владельца 23.12.2026): у карточки был другой общий спрос, поэтому они
учат лишь переходу между объёмами. Заказы — с отменами (отмены входят в спрос), без опта и заказов за 1 ₽.
"""
import json
import math
import re

import numpy as np
import pandas as pd

import progress
from shopads import clean

SCHEMA = "CREATE TABLE IF NOT EXISTS ml_reaction(run_id INTEGER, shop TEXT, data TEXT, PRIMARY KEY(run_id, shop));"

# Линейки: магазин, название, шаблон группы (номер — первая скобка), какие партии проверять, какие только в пропорции,
# есть ли в нынешней формуле план скидки по дням (у карт — да). «Проверять»: None — все.
LINES = (
    dict(shop="discon", key="micro", title="Карты Discon (микро)", rx=r"(\d+)\s*микро", test=None, shares=(), sigma=True),
    dict(shop="discon", key="usb", title="Флешки Discon (юсб)", rx=r"(\d+)\s*юсб", test=None, shares=(), sigma=False),
    dict(shop="birshop", key="sd", title="Карты birshop (6сд и 7сд)", rx=r"(\d+)\s*сд", test=(6, 7), shares=(3, 4), sigma=True),
)

# ---- нынешняя формула «Цен» («Поставки» 6.3.0, pricing.py): менять только вслед за ней
NOW_EPS, NOW_B, A = 1.5, 3.5, 5.0
PROFILE = np.array([.025, .014, .008, .006, .004, .007, .016, .026, .035, .044, .050, .053,
                    .057, .059, .061, .066, .065, .060, .060, .066, .070, .061, .049, .038])
SIGMA = (.47, .47, .32, .34, .375, .415, .45)          # доля покупателя по дням партии, с 7-го — постоянная

# ---- подбор
EPS_GRID = np.round(np.arange(0, 3.01, .1), 2)
B_GRID = np.round(np.arange(.2, 6.01, .2), 2)
SD_EPS, SD_B = 1.0, 1.5       # мало данных — ближе к нынешним числам
VOL_GRID = np.round(np.arange(-3, 3.01, .2), 2)
SD_VOL, MIN_VOL = .8, 4       # поправка объёма к общему B: обычный размах; смен цены этого объёма не меньше
DAY_K = 100.0                 # ход партии по дням: столько штук «без изменений» примешивается к каждому дню
MAX_AGE = 20                  # дней от старта
STEP = .03                    # смена цены от 3% — событие для проверки
CHANGE = .015                 # меньше — не смена
MIN_E, MIN_N = .15, 10        # окно проверки: доля средних суток и штук не меньше
CLEARANCE = .70               # половина объёмов дешевле 70% рабочей цены — распродажа остатков
BULK = 3
MIN_TESTS, MIN_WINDOWS = 3, 5 # меньше проверенных партий (окон в партии) — вывода нет
BETTER = .95                  # ошибка модели должна быть хотя бы на 5% меньше


# ------------------------------------------------------------------ расчёт
def exposure(a, b):
    """Сколько «средних суток спроса» между a и b (время — дни от эпохи, МСК)."""
    h0, h1, total = a*24, b*24, 0.0
    while h0 < h1-1e-9:
        nxt = min(h1, math.floor(h0+1e-9)+1)
        total += PROFILE[int(math.floor(h0+1e-9)) % 24]*(nxt-h0)
        h0 = nxt
    return total


def multipliers(rate, m, eps, b):
    """Во сколько раз изменится темп каждого объёма, если цены умножить на m. rate — [G, V], eps — [G], b — [G] или
    [G, V] (у каждого объёма своя реакция на свою цену; общий спрос — через среднее B, взвешенное по заказам)."""
    share = rate/np.maximum(rate.sum(1, keepdims=True), 1e-9)
    b = np.broadcast_to(b[:, None], rate.shape) if b.ndim == 1 else b
    mean = (share*b).sum(1)
    mb = m[None, :]**-b
    idx = np.maximum((share*mb).sum(1), 1e-12)**(-1/mean)
    return mb*(idx**np.maximum(mean-eps, 0))[:, None]


def walk(batch, eps, b, day=None, freeze=None):
    """Идём по отрезкам партии: прогноз отрезка по прошлому темпу → заказы отрезка поправляют темп (как chain в «Ценах»).
    eps, b — массивы [G] (None — «как вчера», цена не влияет). day — множитель перехода к дню партии d.
    freeze — с этого отрезка заказами больше не поправляем. → список прогнозов [G, V] (nan — объём ещё не виден)."""
    g = 1 if eps is None else len(eps)
    rate = np.full((g, len(batch["skus"])), np.nan)
    out, age = [], None
    for i, s in enumerate(batch["segs"]):
        known = s["on"] & np.isfinite(rate[0])
        if age is not None and s["age"] != age and day is not None:
            for d in range(age+1, s["age"]+1):
                rate = rate*day[min(d, len(day)-1)]
        age = s["age"]
        if eps is not None and known.any() and (s["m"][known] != 1).any():
            rate[:, known] *= multipliers(rate[:, known], s["m"][known], eps, b if b.ndim == 1 else b[:, known])
        pred = rate*s["e"]
        pred[:, ~s["on"]] = np.nan
        out.append(pred)
        if freeze is not None and i >= freeze:
            continue
        old = s["on"] & np.isfinite(rate[0])
        rate[:, old] = (s["n"][old]+A)/(s["e"]+A/np.maximum(rate[:, old], 1e-6))
        new = s["on"] & ~np.isfinite(rate[0])
        rate[:, new] = (s["n"][new]+.5)/(s["e"]+.02)
    return out


def _dev(n, p):
    p = np.maximum(p, 1e-6)
    return 2*(np.where(n > 0, n*np.log(np.maximum(n, 1e-9)/p), 0)-(n-p))


def usable(batch, i, until=None):
    s = batch["segs"]
    return i > 0 and not s[i]["bad"] and not s[i-1]["bad"] and (until is None or s[i]["b"] <= until)


def by_volume(batch, b, vols):
    """B по объёмам партии: [G] общих чисел + поправки объёмов {название: число или массив [G]}."""
    if not vols:
        return b
    return np.stack([b+vols.get(v, 0.) for v in batch["names"]], axis=1)


def loss(batches, eps, b, day=None, until=None, vols=None):
    """Отклонение прогнозов на отрезок вперёд, отдельно: общий спрос и доли объёмов; и число степеней свободы.
    Партия «только пропорции» в общий спрос не входит."""
    total, shares, nt, ns = np.zeros(len(eps)), np.zeros(len(eps)), 0, 0
    for x in batches:
        for i, p in enumerate(walk(x, eps, by_volume(x, b, vols), day)):
            if not usable(x, i, until):
                continue
            ok = np.isfinite(p[0])
            if not ok.any():
                continue
            n, q = x["segs"][i]["n"][ok], np.maximum(p[:, ok], 1e-6)
            if not x["shares_only"]:
                total += _dev(n.sum(), q.sum(1))
                nt += 1
            if ok.sum() > 1 and n.sum() > 0:
                shares += _dev(n[None, :], q/q.sum(1, keepdims=True)*n.sum()).sum(1)
                ns += ok.sum()-1
    return total, shares, nt, ns


def fit_volumes(batches, eps, b, day, until, spread):
    """Своя реакция объёма: поправка к общему B по дням, когда менялась цена именно этого объёма. Мало смен — поправка
    остаётся около нуля. → {объём: dict(add, lo, hi, changes)}; объёмы с меньше чем MIN_VOL сменами — без поправки."""
    seen = {}
    for x in batches:
        for i, s in enumerate(x["segs"]):
            if usable(x, i, until):
                for j in np.flatnonzero(s["on"] & (np.abs(s["m"]-1) >= STEP)):
                    seen[x["names"][j]] = seen.get(x["names"][j], 0)+1
    grid = VOL_GRID[b+VOL_GRID >= .2]
    one = np.ones(len(grid))
    out = {v: dict(add=0., lo=0., hi=0., changes=k) for v, k in seen.items() if k >= MIN_VOL}
    for _ in range(2):                       # объёмы влияют друг на друга — два круга
        for v in out:
            vols = {w: o["add"] for w, o in out.items() if w != v}
            _, shares, _, _ = loss(batches, eps*one, b*one, day, until, {**vols, v: grid})
            crit = shares/spread+(grid/SD_VOL)**2
            k, near = int(np.argmin(crit)), crit <= crit.min()+4
            out[v].update(add=float(grid[k]), lo=float(grid[near].min()), hi=float(grid[near].max()))
    return out


def day_curve(batches, eps, b, until=None):
    """Обычный ход партии: во сколько раз спрос дня d отличается от дня d−1 сверх влияния цен (сюда входит и скидка
    Озона по дням). Мало штук или партий — ближе к 1. По партиям «только пропорции» не считается."""
    fact, pred, seen = np.zeros(MAX_AGE+2), np.zeros(MAX_AGE+2), [set() for _ in range(MAX_AGE+2)]
    for x in batches:
        if x["shares_only"]:
            continue
        for i, p in enumerate(walk(x, np.array([eps]), np.array([b]))):
            s = x["segs"][i]
            if not usable(x, i, until) or s["age"] == x["segs"][i-1]["age"]:
                continue
            ok = np.isfinite(p[0])
            fact[s["age"]] += s["n"][ok].sum()
            pred[s["age"]] += p[0][ok].sum()
            seen[s["age"]].add(x["key"])
    out = np.ones(MAX_AGE+2)
    for d in range(1, len(out)):
        k = len(seen[d])
        if k:
            out[d] = ((fact[d]+DAY_K)/(pred[d]+DAY_K))**(k/(k+1))
    return out


def fit(batches, until=None):
    """EPS, B и ход партии по данным до until. Возвращает и границы, где подбор почти так же хорош (≈95%)."""
    e, b = (v.ravel() for v in np.meshgrid(EPS_GRID, B_GRID, indexing="ij"))
    ok = b >= e                     # иначе подорожание одного объёма отнимало бы покупателей у остальных
    e, b = e[ok], b[ok]
    day, best = None, None
    for step in range(3):
        t, s, nt, ns = loss(batches, e, b, day, until)
        if not ns+nt:
            return None
        # Разброс заказов больше чистой случайности — делим на него, иначе границы слишком узкие.
        ft, fs = max(1., t.min()/max(nt-1, 1)), max(1., s.min()/max(ns-1, 1))
        crit = t/ft+s/fs+((e-NOW_EPS)/SD_EPS)**2+((b-NOW_B)/SD_B)**2
        if not nt:                  # только пропорции: об общем спросе ничего не узнали — он как в нынешней формуле
            crit = np.where(np.isclose(e, NOW_EPS), crit, np.inf)
        best = int(np.argmin(crit))
        if step < 2:
            day = day_curve(batches, e[best], b[best], until)
    near = crit <= crit[best]+4
    vols = fit_volumes(batches, float(e[best]), float(b[best]), day, until, fs)
    changes = sum(int(x["segs"][i]["ch"]) for x in batches for i in range(1, len(x["segs"])) if usable(x, i, until))
    return dict(eps=float(e[best]), b=float(b[best]), eps_lo=float(e[near].min()), eps_hi=float(e[near].max()),
                b_lo=float(b[near].min()), b_hi=float(b[near].max()), day=day, changes=changes, vols=vols,
                batches=[x["key"] for x in batches])


def sigma_days(on):
    """Ход дня в нынешней формуле: план скидки Озона (только карты)."""
    s = np.array(SIGMA)
    out = np.ones(MAX_AGE+2)
    if on:
        for d in range(1, len(s)):
            out[d] = (s[d]/s[d-1])**-NOW_EPS
    return out


def methods(batch, model, sigma):
    """Кого сравниваем: модель со своей реакцией объёмов, она же с одним числом на линейку, нынешняя формула, «как вчера»."""
    def one(v):
        return np.array([float(v)])
    own = by_volume(batch, one(model["b"]), {v: o["add"] for v, o in model["vols"].items()})
    return dict(model=(one(model["eps"]), own, model["day"]), line=(one(model["eps"]), one(model["b"]), model["day"]),
                now=(one(NOW_EPS), one(NOW_B), sigma_days(sigma)), same=(None, None, None))


def check(batch, how):
    """Окна сразу после смены цены (до следующей смены, не дольше суток): заказы каждого объёма против прогноза."""
    preds = {k: walk(batch, *v) for k, v in how.items()}
    err = dict.fromkeys(how, 0.0)
    units = noise = 0.0
    n_win = 0
    for i, s in enumerate(batch["segs"]):
        if not usable(batch, i) or not s["ch"] or s["e"] < MIN_E:
            continue
        ok = np.all([np.isfinite(p[i][0]) for p in preds.values()], axis=0)
        n = s["n"][ok]
        if n.sum() < MIN_N:
            continue
        n_win += 1
        units += n.sum()
        noise += (.8*np.sqrt(n)).sum()        # средняя случайная ошибка даже у идеального прогноза
        for k, p in preds.items():
            err[k] += np.abs(n-p[i][0][ok]).sum()
    return dict(windows=n_win, units=units, noise=noise/units if units else None,
                **{k: v/units if units else None for k, v in err.items()})


def finish(batch, how, lo=.5, hi=.8):
    """Когда продано lo партии — предсказать, когда будет hi (цены дальше — как были на деле). Ошибка в днях,
    плюс — партия кончилась раньше прогноза. Партия ещё не дошла до hi или в середине искажённые дни — None."""
    size, segs = batch["size"], batch["segs"]
    if not size:
        return None
    cum = np.cumsum([s["n"].sum()+s["other"] for s in segs])
    if cum[-1] < hi*size:
        return None
    i0, i1 = int(np.argmax(cum >= lo*size)), int(np.argmax(cum >= hi*size))
    if i0 < 1 or i1 <= i0 or any(s["bad"] for s in segs[:i1+1]):
        return None
    need = hi*size-cum[i0]

    def crossing(amounts):
        left = need
        for s, n in zip(segs[i0+1:], amounts):
            if n >= left:
                return s["a"]+(s["b"]-s["a"])*left/n
            left -= n
        rate = amounts[-1]/max(segs[-1]["e"], .01) if len(amounts) else 0
        return segs[-1]["b"]+min(left/rate, 30) if rate > 0 else segs[-1]["b"]+30
    fact = crossing([s["n"].sum()+s["other"] for s in segs[i0+1:]])
    other = sum(s["other"] for s in segs[:i0+1])/max(sum(s["e"] for s in segs[:i0+1]), .01)     # опт — прежним темпом
    out = {}
    for k, v in how.items():
        p = walk(batch, *v, freeze=i0+1)
        out[k] = crossing([float(np.nansum(p[j][0]))+other*segs[j]["e"] for j in range(i0+1, len(segs))])-fact
    return out


def example(eps, b, share=.25, up=1.10, own=None):
    """Подняли цену одного объёма (четверть заказов) на 10%: что станет с ним, с остальными и со всей партией, %.
    own — своё B этого объёма."""
    f = multipliers(np.array([[share, 1-share]]), np.array([up, 1.]), np.array([eps]), np.array([[own or b, b]]))[0]
    return dict(own=100*(f[0]-1), rest=100*(f[1]-1), all=100*(share*f[0]+(1-share)*f[1]-1))


def verdict(tests):
    """Вывод по линейке: лучше ли модель и нынешней формулы, и «как вчера»."""
    good = [t for t in tests if t["windows"] >= MIN_WINDOWS]
    if not good:
        return "few", None
    w = sum(t["units"] for t in good)
    total = {k: sum(t[k]*t["units"] for t in good)/w for k in ("model", "line", "now", "same", "noise")}
    total["wins"] = sum(t["model"] < min(t["now"], t["same"]) for t in good)
    total["of"] = len(good)
    better = total["wins"]*2 > len(good) and total["model"] <= BETTER*min(total["now"], total["same"])
    if len(good) < MIN_TESTS:
        return "few", total
    return ("better" if better else "no"), total


# ------------------------------------------------------------------ данные
def _cols(src, table):
    return {r[1] for r in src.execute("PRAGMA table_info("+table+")")}


def _msk(values):
    """UTC-строки → дни от эпохи по Москве (дробные)."""
    t = pd.to_datetime(pd.Series(values), errors="coerce", utc=True, format="ISO8601")
    return ((t-pd.Timestamp("1970-01-01", tz="UTC"))/pd.Timedelta(days=1)+3/24).to_numpy(float)


def day_no(d):
    return (pd.Timestamp(d)-pd.Timestamp("1970-01-01")).days


def groups_of(src, shop, line):
    """{номер: (ключ группы, [SKU])} — группы магазина, чьё имя целиком подходит под шаблон линейки."""
    name = "coalesce(nullif(group_name,''),group_key)" if "group_name" in _cols(src, "sku_groups") else "group_key"
    out = {}
    for key, title, sku in src.execute("SELECT group_key,"+name+",sku FROM sku_groups WHERE shop=? AND sku IS NOT NULL", (shop,)):
        m = re.fullmatch(line["rx"], str(title or "").strip().lower()) or re.fullmatch(line["rx"], str(key or "").strip().lower())
        if m:
            out.setdefault(int(m.group(1)), (str(key), []))[1].append(int(sku))
    return out


def start_day(src, shop, key):
    for table in ("batch_start", "discount_batch"):
        if {"shop", "group_key", "start_date"} <= _cols(src, table):
            r = src.execute("SELECT start_date FROM "+table+" WHERE shop=? AND group_key=?", (shop, key)).fetchone()
            if r and r[0]:
                return day_no(str(r[0])[:10])
    return None


def volume(name):
    v = [(float(n.replace(",", ".")), u) for n, u in re.findall(r"(\d+(?:[.,]\d+)?)\s*(тб|tb|гб|gb)\b", str(name or "").lower())]
    tb = [n for n, u in v if u in ("тб", "tb")]
    gb = [n for n, u in v if u in ("гб", "gb")]
    return "%g ТБ" % tb[0] if tb else "%g ГБ" % gb[0] if gb else None


def size_gb(v):
    m = re.fullmatch(r"([\d.]+) (ГБ|ТБ)", v)
    return float(m.group(1))*(1024 if m.group(2) == "ТБ" else 1) if m else 1e9


def series_changes(obs, guard):
    """[(время, цена)] → [(время, было, стало)]. guard — одиночный заказ с другой ценой не считается сменой."""
    out, cur = [], None
    for i, (t, p) in enumerate(obs):
        if cur is None:
            cur = p
        elif abs(p/cur-1) > CHANGE:
            if guard and (i+1 >= len(obs) or abs(obs[i+1][1]/p-1) > CHANGE):
                continue
            out.append((t, cur, p))
            cur = p
    return out


def merged(a, b):
    """Смены по заказам и по снимкам цен: одна и та же — раньшее время."""
    out = list(a)
    for x in b:
        same = [i for i, y in enumerate(out) if abs(x[0]-y[0]) <= 4/24 and (x[2] > x[1]) == (y[2] > y[1])]
        if not same:
            out.append(x)
        elif x[0] < out[same[0]][0]:
            out[same[0]] = (x[0], *out[same[0]][1:])
    out.sort()
    # Два источника могли разойтись — цепочка «было → стало» должна быть непрерывной.
    fixed, cur = [], None
    for t, old, new in out:
        old = cur if cur is not None else old
        if abs(new/old-1) > CHANGE:
            fixed.append((t, old, new))
        cur = new
    return fixed


def read_batch(src, shop, no, key, skus, today, sales, skip):
    """Партия, разрезанная на отрезки: полночь и каждая смена цены. None — старта или заказов нет."""
    end = float(day_no(today))
    q = ",".join("?"*len(skus))
    x = pd.read_sql_query(
        "SELECT i.sku,i.order_number ord,i.posting_number post,i.created_at,i.date_msk,i.quantity q,i.price,i.name,"
        "coalesce(h.cluster_from,'') cf,coalesce(h.cluster_to,'') ct FROM hist_posting_item i "
        "LEFT JOIN hist_posting h USING(shop,scheme,posting_number) WHERE i.shop=? AND i.scheme='FBO' AND i.quantity>0 "
        "AND i.price>1.5 AND i.date_msk<? AND i.sku IN ("+q+")", src, params=[shop, str(today), *skus])
    if x.empty:
        return None
    x["t"] = _msk(x.created_at)
    x = x[x.t.notna() & (x.t < end)].sort_values("t")
    if x.empty:
        return None
    start = start_day(src, shop, key)
    start = int(x.t.iloc[0]) if start is None else start
    x = x[x.t >= start].copy()
    if x.empty:
        return None
    x["age"] = (x.t.astype(int)-start)
    ids = sorted(x.sku.unique(), key=lambda s: float(x[x.sku == s].price.median()))
    names = {s: volume(x[x.sku == s].name.dropna().iloc[-1] if x[x.sku == s].name.notna().any() else "") or str(s) for s in ids}
    order = x.ord.fillna(x.post).astype(str)+"/"+x.sku.astype(str)
    x["bulk"] = x.q.groupby(order).transform("sum") >= BULK
    retail = x[~x.bulk]

    snaps = {}
    if {"sku", "snapshot_at", "marketing_seller_price", "price"} <= _cols(src, "snap_price"):
        rows = src.execute("SELECT sku,snapshot_at,coalesce(nullif(marketing_seller_price,0),price) FROM snap_price WHERE shop=? "
                           "AND date_msk<? AND sku IN ("+q+") ORDER BY snapshot_at", (shop, str(today), *skus)).fetchall()
        for (sku, _, p), t in zip(rows, _msk([r[1] for r in rows]) if rows else ()):
            if p and start <= t < end:
                snaps.setdefault(sku, []).append((t, float(p)))
    zero, stock_last = {}, {}
    for sku, d, v in src.execute("SELECT sku,date_msk,stock_available FROM mart_daily_sku WHERE shop=? AND date_msk<=? AND "
                                 "stock_available IS NOT NULL AND sku IN ("+q+") ORDER BY date_msk", (shop, str(today), *skus)):
        stock_last[sku] = (day_no(d), float(v))
        if v <= 0:                          # утром пусто — и прошлые сутки могли быть неполными
            zero.setdefault(sku, set()).update((day_no(d), day_no(d)-1))

    changes = {s: merged(series_changes(list(zip(g.t, g.price)), True), series_changes(snaps.get(s, []), False))
               for s, g in ((s, x[x.sku == s]) for s in ids)}
    first = {s: float(x[x.sku == s].t.iloc[0]) for s in ids}
    last = {s: float(x[x.sku == s].t.iloc[-1]) for s in ids}
    stop = min(float(x.t.iloc[-1]), start+MAX_AGE+.999, end)
    points = []                            # смены в пределах часа — одна
    for t, s, m in sorted((t, s, new/old) for s in ids for t, old, new in changes[s]):
        if points and t-points[-1][0] <= 1/24:
            points[-1][1][s] = points[-1][1].get(s, 1.)*m
        else:
            points.append((t, {s: m}))
    begin = math.floor(float(x.t.iloc[0])*24)/24
    cuts = {begin: {}}
    cuts.update({float(d): {} for d in range(int(begin)+1, int(stop)+1)})
    for t, m in points:
        if begin < t < stop:
            cuts.setdefault(t, {}).update(m)
    ts = sorted(cuts)
    base = {s: float(np.median(g)) for s in ids
            for g in [x[(x.sku == s) & (x.age <= 2)].price.to_numpy()] if len(g)}
    price = {s: None for s in ids}
    pos = {s: 0 for s in ids}
    rt, rs, rq = retail.t.to_numpy(), retail.sku.to_numpy(), retail.q.to_numpy(float)
    bt, bq = x[x.bulk].t.to_numpy(), x[x.bulk].q.to_numpy(float)
    segs = []
    for a, b in zip(ts, ts[1:]+[stop]):
        e = exposure(a, b)
        if e <= 1e-6:
            continue
        inside = (rt >= a) & (rt < b)
        n = np.array([rq[inside & (rs == s)].sum() for s in ids])
        for s in ids:
            while pos[s] < len(changes[s]) and changes[s][pos[s]][0] <= a+1e-9:
                price[s] = changes[s][pos[s]][2]
                pos[s] += 1
        d = int(a)
        gone = {s: last[s] < x.t.iloc[-1]-1 and b > last[s] for s in ids}
        on = np.array([first[s] <= a+1e-9 and not gone[s] and d not in zero.get(s, ()) for s in ids])
        cheap = [price[s]/base[s] <= CLEARANCE for s in ids if price[s] and s in base]
        day = pd.Timestamp("1970-01-01")+pd.Timedelta(days=d)
        bad = day in sales or skip(d-start, day) or sum(cheap)*2 >= max(len(ids), 1)
        m = np.array([cuts[a].get(s, 1.) for s in ids])
        segs.append(dict(a=a, b=b, e=e, age=d-start, n=n, m=m, on=on, bad=bool(bad),
                         ch=bool((np.abs(m[on]-1) >= STEP).any()), other=float(bq[(bt >= a) & (bt < b)].sum())))
    # Размер партии: продано (вместе с отменами) + свежий остаток. Остатка не знаем — партия должна была закончиться.
    sold = float(x.q.sum())
    fresh = [stock_last[s][1] for s in ids if s in stock_last and stock_last[s][0] >= end-2]
    size = sold+sum(fresh) if fresh else sold if end-float(x.t.iloc[-1]) > 3 else None
    return dict(no=no, key=key, start=start, skus=[str(s) for s in ids], names=[names[s] for s in ids], segs=segs,
                size=size, sold=sold, shares_only=False, frame=x)


def skipper(shop_name, key):
    """Искажённые дни партии из конспекта (как в «Исследовании»). Опыты с ценами 6сд с 07.12 здесь нужны и остаются."""
    from research import compact
    s, g = compact(shop_name), compact(key)

    def skip(age, day):
        if s == "birshop":
            return g == "5сд" and day >= pd.Timestamp("2026-11-25")
        if s == "discon":
            return (g == "8юсб" and age in (8, 9)) or (g == "11микро" and age >= 11)
        return False
    return skip


# ------------------------------------------------------------------ кластеры и рейтинг
def cluster_effect(src, shop, batches, today):
    """Сколько заказов кластера остаётся, когда в нём кончился свой товар. Ожидание — обычная доля кластера в заказах
    объёма в дни, когда свой товар был, × заказы объёма в остальные кластеры. Только дни со снимком остатков утром и на
    следующее утро; день, когда товар кончился, не входит никуда. Кончился товар вообще везде — не считаем."""
    if not {"shop", "date_msk", "sku", "cluster_name", "available"} <= _cols(src, "snap_stock_cluster"):
        return dict(rows=[], days=0)
    cells = []
    for x in batches:
        ids = [int(s) for s in x["skus"]]
        q = ",".join("?"*len(ids))
        stock = {}
        for sku, d, c, v in src.execute(
                "SELECT sku,date_msk,cluster_name,sum(available) FROM snap_stock_cluster WHERE shop=? AND date_msk<=? AND sku IN ("+q+
                ") GROUP BY 1,2,3", (shop, str(today), *ids)):
            stock.setdefault((sku, day_no(d)), {})[c] = v or 0
        ever = {}
        for (sku, _), cl in stock.items():
            ever.setdefault(sku, set()).update(c for c, v in cl.items() if v > 0)
        f = x["frame"]
        f = f[~f.bulk & (f.ct != "")]
        n = f.groupby([f.sku, f.t.astype(int), f.ct]).q.sum().to_dict()
        bad = {int(s["a"]) for s in x["segs"] if s["bad"]}
        last = max((int(s["a"]) for s in x["segs"]), default=-1)
        for (sku, d), now in stock.items():
            nxt = stock.get((sku, d+1))
            if nxt is None or not x["start"] <= d < last or d in bad or sum(now.values()) <= 0 or sum(nxt.values()) <= 0:
                continue
            for c in ever.get(sku, ()):
                a, b = now.get(c, 0), nxt.get(c, 0)
                state = 1 if a > 0 and b > 0 else 0 if a <= 0 and b <= 0 else None
                if state is not None:
                    cells.append((x["key"], sku, d, c, state, n.get((sku, d, c), 0.)))
    if not cells:
        return dict(rows=[], days=0)
    k = pd.DataFrame(cells, columns=["batch", "sku", "day", "c", "has", "n"])
    tot = pd.concat([x["frame"][~x["frame"].bulk].assign(day=lambda f: f.t.astype(int)) for x in batches])
    tot = tot.groupby(["sku", "day"]).q.sum().rename("total").reset_index()
    k = k.merge(tot, on=["sku", "day"], how="left").fillna({"total": 0})
    k["rest"] = k.total-k.n
    has = k[k.has == 1].groupby("c")[["n", "rest"]].sum()
    odds = (has.n/has.rest.where(has.rest > 0)).where(has.n >= 20)       # заказов кластера на один заказ остальных
    out = k[k.has == 0].copy()
    out["exp"] = out.rest*out.c.map(odds)
    out = out[out.exp.notna()]
    if out.empty or out.exp.sum() < 10:
        return dict(rows=[], days=int(k.day.nunique()))
    rng = np.random.default_rng(7)
    parts = [g[["n", "exp"]].sum().to_numpy() for _, g in out.groupby(["batch", "sku", "c"])]
    arr = np.array(parts)
    boot = [r[0]/r[1] for r in (arr[rng.integers(0, len(arr), len(arr))].sum(0) for _ in range(400)) if r[1] > 0]
    rows = [dict(cluster=c, keep=float(g.n.sum()/g.exp.sum()), expected=float(g.exp.sum()), fact=float(g.n.sum()),
                 days=int(g[["sku", "day"]].drop_duplicates().shape[0]))
            for c, g in out.groupby("c") if g.exp.sum() >= 10]
    return dict(keep=float(out.n.sum()/out.exp.sum()), lo=float(np.percentile(boot, 5)), hi=float(np.percentile(boot, 95)),
                expected=float(out.exp.sum()), fact=float(out.n.sum()), days=int(k.day.nunique()),
                batches=sorted(out.batch.unique()), rows=sorted(rows, key=lambda r: -r["expected"]))


def rating_effect(src, shop, batches, today):
    """Падения оценки товара (от 0,1 при 5+ отзывах): доля товара в заказах партии за 2 дня до и 2 дня после, цены прежние."""
    seen, res = 0, []
    if not {"product_rating", "product_reviews"} <= _cols(src, "mart_daily_sku"):
        return dict(events=0, measured=0)
    for x in batches:
        ids = [int(s) for s in x["skus"]]
        rows = src.execute("SELECT sku,date_msk,product_rating FROM mart_daily_sku WHERE shop=? AND date_msk<? AND product_rating "
                           "IS NOT NULL AND product_reviews>=5 AND sku IN ("+",".join("?"*len(ids))+") ORDER BY sku,date_msk",
                           (shop, str(today), *ids)).fetchall()
        f = x["frame"][~x["frame"].bulk]
        t = f.t.astype(int)
        for (s0, d0, r0), (s1, d1, r1) in zip(rows, rows[1:]):
            d = day_no(d1)
            if s0 != s1 or r1 > r0-.1 or not x["start"]+2 <= d < x["start"]+MAX_AGE:
                continue
            seen += 1
            near = [s for s in x["segs"] if d-2 <= s["a"] < d+3]
            if any(s["ch"] or s["bad"] for s in near):
                continue
            v = [(f[(f.sku == s0) & t.between(a, b)].q.sum(), f[t.between(a, b)].q.sum()) for a, b in ((d-2, d-1), (d+1, d+2))]
            if v[0][0] >= 10 and v[1][1] > 0:
                res.append(100*((v[1][0]/v[1][1])/(v[0][0]/v[0][1])-1))
    return dict(events=seen, measured=len(res), change=float(np.median(res)) if len(res) >= 8 else None)


# ------------------------------------------------------------------ запуск
def line_result(line, batches):
    """Проверка каждой партии на более ранних и числа модели по всем партиям."""
    batches = sorted(batches, key=lambda x: x["start"])
    how_sigma = line["sigma"]
    tests = []
    for x in batches:
        if x["shares_only"]:
            continue
        past = [p for p in batches if p["start"] < x["start"]]
        row = dict(key=x["key"], start=str((pd.Timestamp("1970-01-01")+pd.Timedelta(days=x["start"])).date()), sold=x["sold"],
                   changes=sum(int(s["ch"]) for s in x["segs"]), learned=[p["key"] for p in past],
                   shares=[p["key"] for p in past if p["shares_only"]])
        model = fit(past, until=float(x["start"])) if past else None
        if model is None or not model["changes"]:
            tests.append(dict(row, windows=0, why="раньше неё нет партии со сменами цен, учиться не на чем"))
            progress.tick()
            continue
        how = methods(x, model, how_sigma)
        c = check(x, how)
        row.update(c, eps=model["eps"], b=model["b"], finish=finish(x, how))
        if c["windows"] < MIN_WINDOWS:
            row["why"] = "мало окон после смены цены: "+str(c["windows"])
        tests.append(row)
        progress.tick()
    full = fit(batches)
    state, total = verdict([t for t in tests if t["windows"]])
    ends = [t["finish"] for t in tests if t.get("finish")]
    return dict(key=line["key"], title=line["title"], tests=tests, verdict=state, total=total,
                ends=dict(n=len(ends), **{k: float(np.mean([abs(e[k]) for e in ends])) for k in ("model", "now", "same")}) if ends else None,
                model={k: v for k, v in full.items() if k not in ("day", "vols")} if full else None,
                volumes=[dict(name=v, changes=o["changes"], b=full["b"]+o["add"], lo=full["b"]+o["lo"], hi=full["b"]+o["hi"],
                              own=example(full["eps"], full["b"], own=full["b"]+o["add"])["own"],
                              sure=bool(o["lo"] > 0 or o["hi"] < 0))
                         for v, o in sorted(full["vols"].items(), key=lambda q: size_gb(q[0]))] if full else [],
                example=dict(model=example(full["eps"], full["b"]), now=example(NOW_EPS, NOW_B)) if full else None)


def build(src, today, cfg, names, lines=LINES):
    from features import sale_days
    from research import compact
    year = pd.Timestamp(today).year
    sales = {pd.Timestamp(d) for d in sale_days(cfg.get("sales", ""), range(year-2, year+1))}
    out = {}
    for (shop,) in src.execute("SELECT DISTINCT shop FROM sku_groups").fetchall():
        title = names.get(str(shop), str(shop))
        mine = [ln for ln in lines if ln["shop"] == compact(title)]
        if not mine:
            continue
        results, every, missing = [], [], []
        for line in mine:
            found, batches = groups_of(src, shop, line), []
            for no, (key, skus) in sorted(found.items()):
                if line["test"] is not None and no not in line["test"] and no not in line["shares"]:
                    continue
                x = read_batch(src, shop, no, key, skus, today, sales, skipper(title, key))
                if x is None or len(x["segs"]) < 3:
                    missing.append(key)
                    continue
                x["shares_only"] = no in line["shares"]
                batches.append(x)
            missing += [str(n)+"сд" for n in line["test"] or () if n not in found]
            if batches:
                results.append(line_result(line, batches))
                every += [x for x in batches if not x["shares_only"]]
        out[str(shop)] = dict(today=str(today), lines=results, missing=missing,
                              clusters=cluster_effect(src, shop, every, today) if every else None,
                              rating=rating_effect(src, shop, every, today) if every else None,
                              now=dict(eps=NOW_EPS, b=NOW_B), min_windows=MIN_WINDOWS, min_tests=MIN_TESTS)
    return out


def save(db, run, built):
    db.executescript(SCHEMA)
    db.executemany("INSERT OR REPLACE INTO ml_reaction VALUES(?,?,?)",
                   [(run, s, json.dumps(clean(d), ensure_ascii=False, allow_nan=False)) for s, d in built.items()])


def run(db, src, run_id, today, cfg, names, demo=False):
    if demo:
        import reaction_demo
        with reaction_demo.source(today) as other:
            built = build(other, today, cfg, reaction_demo.NAMES)
        built = {reaction_demo.SHOWN[s]: d for s, d in built.items()}
    else:
        built = build(src, today, cfg, names)
    save(db, run_id, built)


def load(db, run, shop):
    db.executescript(SCHEMA)
    row = db.execute("SELECT data FROM ml_reaction WHERE run_id=? AND shop=?", (run, shop)).fetchone()
    return json.loads(row[0]) if row else dict(lines=[], none=True)
