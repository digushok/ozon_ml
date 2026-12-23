"""Реклама магазина и скидка Озона.

Две гипотезы считаются одновременно, потому что вычитание фона может убрать вторую:
А — скидка SKU меняется сверх общего движения остальных товаров магазина;
Б — общая скидка магазина меняется после роста его рекламных расходов или ДРР, в том числе у товаров,
чья своя реклама не росла.

Описание прошлого (эпизоды, лаги, обратный порядок) — не прогноз. Прогноз на день D строится только по данным
до D−1 включительно и показывается вместе с ошибкой на проверке по следующим неделям.
"""
import json
import math

import jumps
import progress

import numpy as np
import pandas as pd

LAGS = (1, 2, 3, 5, 7, 9, 10, 11, 14)
EXTRA_LAG = 21          # исследовательский: только при истории не меньше EXTRA_HISTORY дней
EXTRA_HISTORY = 120
SHOW_LAGS = (1, 3, 7, 10, 14)
EPISODE_LAGS = (0, 1, 3, 7, 10, 14)
ELEVATED = 1.2          # повышенный день: расход ≥ 120% среднего за 7 предыдущих календарных дней
BASE_DAYS = 7
BASE_KNOWN = 5          # из 7 дней базы известны не меньше 5
JUMP = 3.0              # скачок: медианный рост скидки остальных ≥ 3 п. п.
MIN_UNITS = 5           # у SKU не меньше 5 оплаченных штук в оба соседних дня
MIN_SKUS = 5            # в магазине не меньше 5 сопоставимых SKU
MIN_EPISODES = 5
MIN_DATES = 28
MERGE_GAP = 2           # повышенные дни с разрывом не больше одного дня — один эпизод
STABLE = .2             # контроль: свой расход в пределах ±20% своего среднего за 7 дней
KNOWN_SHARE = .5        # день без расходов у большинства SKU — расход магазина неизвестен
WEEKS = 4
REVENUE = {"revenue": "Заказано на сумму, ₽ (аналитика Озона) — тот же знаменатель, что у ДРР в «Статистике»",
           "orders_sum": "Заказано по цене продавца без отмен, ₽ (отправления FBO/FBS) — поля revenue нет"}
DRR = "ДРР = 100 × сумма расходов на рекламу / сумма сопоставимой выручки за те же дни (не среднее процентов)"
NOT_ENOUGH = "данных недостаточно"
MODELS = {"A": "А: вчерашняя скидка магазина, тренд, день недели, распродажи",
          "B": "Б: А + спрос, выручка, число сопоставимых SKU, смены цен",
          "C": "В: Б + расходы магазина и лаги",
          "D": "Г: В + ДРР и его составляющие"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_ads(run_id INTEGER, shop TEXT, data TEXT, PRIMARY KEY(run_id, shop));
CREATE TABLE IF NOT EXISTS ml_ads_sku(run_id INTEGER, shop TEXT, sku TEXT, data TEXT, PRIMARY KEY(run_id, shop, sku));
"""


def clean(v):
    """Числа для JSON: NaN и бесконечность — пусто, numpy — обычные числа."""
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return None if not math.isfinite(float(v)) else round(float(v), 4)
    if isinstance(v, pd.Timestamp):
        return str(v.date())
    return v


def num(v):
    return "—" if v is None or pd.isna(v) else f"{v:,.0f}".replace(",", " ") if abs(v) >= 100 else \
        f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def pct(v):
    return "—" if v is None or pd.isna(v) else f"{100*v:.0f}%"


def ddmm(t):
    return pd.Timestamp(t).strftime("%d.%m")


# ---------------------------------------------------------------- простые расчёты (проверяются тестами)

def contribution(shop0, shop1, a0, a1):
    """Вклад SKU A в изменение расхода магазина: прирост, вклад A, остальные и доля, с пояснением."""
    if any(v is None or pd.isna(v) for v in (shop0, shop1, a0, a1)):
        return dict(delta=None, sku=None, others=None, share=None, note="Расход неизвестен — долю не считаю")
    delta, own = shop1-shop0, a1-a0
    out = dict(delta=delta, sku=own, others=delta-own, share=None, note="")
    small = abs(delta) < max(.02*abs(shop0), 1.)
    if small:
        out["note"] = "Общий расход почти не изменился — доля не имеет смысла, смотрите рубли"
    elif delta < 0:
        out["note"] = ("Расход магазина снизился: рост этого SKU перекрыт снижением остальных — это не всплеск бюджета"
                       if own > 0 else "Расход магазина снизился")
    else:
        out["share"] = own/delta
        if own < 0:
            out["note"] = "Расход этого SKU снизился, рост дали остальные"
        elif own > delta:
            out["note"] = "Рост этого SKU больше роста магазина: остальные снизили расход"
    return out


def drr(spend, revenue):
    """ДРР как отношение сумм. Нулевая или неизвестная выручка — ДРР неизвестен."""
    s, r = pd.Series(spend, dtype=float), pd.Series(revenue, dtype=float)
    m = s.notna() & r.notna()
    if not m.any() or r[m].sum() <= 0:
        return None
    return 100*s[m].sum()/r[m].sum()


def drr_split(s0, r0, s1, r1):
    """Изменение ДРР: из-за расходов (при прежней выручке) и из-за выручки (при новых расходах). Сумма частей
    точно равна изменению."""
    if any(v is None or pd.isna(v) for v in (s0, r0, s1, r1)) or r0 <= 0 or r1 <= 0:
        return dict(before=None, after=None, change=None, spend=None, revenue=None)
    return dict(before=100*s0/r0, after=100*s1/r1, change=100*s1/r1-100*s0/r0,
                spend=100*(s1-s0)/r0, revenue=100*s1*(1/r1-1/r0))


def changes(panel, min_units=MIN_UNITS):
    """Изменение скидки SKU к себе вчера (календарный день, без пропусков) при достаточных оплатах в оба дня."""
    p = panel.dropna(subset=["target"])[["shop", "sku", "group_key", "day", "target", "units", "card"]].copy()
    p["shop"], p["sku"] = p.shop.astype(str), p.sku.astype(str)
    p["group_key"] = p.group_key.astype("string").fillna("sku:"+p.sku).astype(str)
    p["day"] = pd.to_datetime(p.day)
    prev = p[["shop", "sku", "day", "target", "units"]].rename(columns={"target": "before", "units": "units_before"})
    prev["day"] = prev.day+pd.Timedelta(days=1)
    m = p.merge(prev, on=["shop", "sku", "day"])
    m = m[(m.units >= min_units) & (m.units_before >= min_units)].copy()
    m["change"] = m.target-m.before
    m["weight"] = np.minimum(m.units, m.units_before)
    return m.reset_index(drop=True)


def background(ch, day=None, skus=(), groups=(), min_skus=MIN_SKUS):
    """Общее изменение скидки остальных: медиана по сопоставимым SKU, число SKU, штук и вариант с весами."""
    c = ch if day is None else ch[ch.day == pd.Timestamp(day)]
    c = c[~c.sku.isin([str(s) for s in skus]) & ~c.group_key.isin([str(g) for g in groups])]
    n, units = len(c), float(c.weight.sum()) if len(c) else 0.
    ok = n >= min_skus
    return dict(median=float(c.change.median()) if ok else None, n=n, units=units,
                weighted=float(np.average(c.change, weights=c.weight)) if ok and units > 0 else None,
                status="" if ok else NOT_ENOUGH)


# ---------------------------------------------------------------- данные

def read(src, today):
    """Расходы и выручка по SKU и дням из витрины, итоги кампаний — только для сверки. Пустое — не ноль."""
    have = {r[1] for r in src.execute("PRAGMA table_info(mart_daily_sku)")}
    cols = ["ads_expense", "ads_expense_cpc", "ads_expense_cpo", "revenue", "orders_sum"]
    a = pd.read_sql_query("SELECT shop,sku,date_msk day,"+",".join(c if c in have else "NULL "+c for c in cols) +
                          " FROM mart_daily_sku WHERE date_msk<?", src, params=[str(today)])
    for c in cols:
        a[c] = pd.to_numeric(a[c], errors="coerce")
    a["spend"] = a.ads_expense.fillna(a[["ads_expense_cpc", "ads_expense_cpo"]].sum(axis=1, min_count=1))
    a["shop"], a["sku"], a["day"] = a.shop.astype(str), a.sku.astype(str), pd.to_datetime(a.day)
    a = a.rename(columns={"ads_expense_cpc": "cpc", "ads_expense_cpo": "cpo"})
    tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    parts = []
    for table, name in (("hist_ad_campaign_day", "campaigns"), ("hist_ad_sku_day", "cpc_report"),
                        ("hist_ad_cpo_order", "cpo_report")):
        if table in tables:
            t = pd.read_sql_query("SELECT shop,date_msk day,sum(expense) value FROM "+table +
                                  " WHERE date_msk<? GROUP BY shop,date_msk", src, params=[str(today)])
            t["kind"] = name
            parts.append(t)
    camp = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["shop", "day", "value", "kind"])
    camp["shop"], camp["day"] = camp.shop.astype(str), pd.to_datetime(camp.day)
    camp = camp.pivot_table(index=["shop", "day"], columns="kind", values="value", aggfunc="sum").reset_index() \
        if len(camp) else pd.DataFrame(columns=["shop", "day"])
    return a, camp


FEATURE_LAGS = (1, 3, 7, 10, 14, 21)
FEATURES = ["shop_ads_"+str(L) for L in FEATURE_LAGS]+["shop_ads_sum10"]


def covered_spend(matrix):
    """Сравниваем охват с медианой предыдущих непустых дней этого магазина."""
    known = matrix.notna().sum(axis=1)
    usual = known.where(known > 0).expanding().median().shift(1)
    enough = known >= KNOWN_SHARE * usual.fillna(known)
    return matrix.sum(axis=1, min_count=1).where(enough)


def shop_spend(ads):
    """Расход магазина по календарным дням: сумма по SKU; день без расходов у большинства SKU — пропуск, не ноль."""
    out = []
    for shop, a in ads.groupby("shop"):
        m = a.dropna(subset=["spend"]).pivot_table(index="day", columns="sku", values="spend", aggfunc="sum")
        if m.empty:
            continue
        m = m.reindex(pd.date_range(m.index.min(), m.index.max(), freq="D"))
        out.append(pd.DataFrame(dict(shop=str(shop), day=m.index,
                                     spend=covered_spend(m).to_numpy())))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["shop", "day", "spend"])


def lag_features(ads, until):
    """Признаки основного прогноза на день t: расход магазина ровно L календарных дней назад к его среднему
    за 7 дней перед тем днём и расход за 10 дней до t к 10 дням перед ними. Только дни до t."""
    out = []
    for shop, s in shop_spend(ads).groupby("shop"):
        days = pd.date_range(s.day.min(), pd.Timestamp(until), freq="D")
        v = s.set_index("day").spend.reindex(days)
        ratio = v/v.rolling(BASE_DAYS, min_periods=BASE_KNOWN).mean().shift(1).where(lambda b: b > 0)
        f = pd.DataFrame(dict(shop=str(shop), day=days))
        for L in FEATURE_LAGS:
            f["shop_ads_"+str(L)] = ratio.shift(L).to_numpy()
        a = v.shift(1).rolling(10, min_periods=10).sum()
        b = v.shift(11).rolling(10, min_periods=10).sum()
        f["shop_ads_sum10"] = (a/b.where(b > 0)).to_numpy()
        out.append(f)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["shop", "day"]+FEATURES)


# ---------------------------------------------------------------- один магазин

class Shop:
    def __init__(self, shop, panel, ads, camp, today, sales=(), skip=(), min_units=MIN_UNITS, min_skus=MIN_SKUS,
                 moves=None):
        self.shop, self.today = str(shop), pd.Timestamp(today)
        self.min_units, self.min_skus = min_units, min_skus
        panel = panel[(panel.shop.astype(str) == self.shop) & (pd.to_datetime(panel.day) < self.today)].copy()
        ads = ads[(ads.shop.astype(str) == self.shop) & (pd.to_datetime(ads.day) < self.today)].copy()
        ads["day"] = pd.to_datetime(ads.day)
        panel["day"] = pd.to_datetime(panel.day)
        first = min([d for d in (panel.day.min(), ads.day.min()) if pd.notna(d)], default=self.today)
        self.days = pd.date_range(first, self.today, freq="D")   # последний — день прогноза D
        sku = panel.sku.astype(str)
        self.groups = dict(zip(sku, panel.group_key.astype("string").fillna("sku:"+sku).astype(str)))
        self.cards = dict(zip(panel.sku.astype(str), panel.card.astype(bool)))
        self.ch = changes(panel, min_units)
        self.by_day = {d: dict(change=g.change.to_numpy(float), weight=g.weight.to_numpy(float),
                               sku=g.sku.to_numpy(str), group=g.group_key.to_numpy(str), card=g.card.to_numpy(bool))
                       for d, g in self.ch.groupby("day")}
        # Расход по SKU: календарная матрица, пропуск остаётся пропуском.
        spend = ads.dropna(subset=["spend"]).pivot_table(index="day", columns="sku", values="spend", aggfunc="sum")
        self.own = spend.reindex(self.days)
        self.own_base = self.own.rolling(BASE_DAYS, min_periods=BASE_KNOWN).mean().shift(1)
        total = covered_spend(self.own)
        total[self.days >= self.today] = np.nan
        rev_kind = "revenue" if ads.revenue.notna().any() else "orders_sum"
        self.revenue_kind = rev_kind if ads[rev_kind].notna().any() else None
        rev = ads.groupby("day")[rev_kind].sum(min_count=1).reindex(self.days) if self.revenue_kind else \
            pd.Series(np.nan, index=self.days)
        sp_rev = ads[ads[rev_kind].notna() & ads.spend.notna()].groupby("day")[["spend", rev_kind]].sum() \
            .reindex(self.days) if self.revenue_kind else pd.DataFrame(np.nan, index=self.days, columns=["spend", rev_kind])
        d = pd.DataFrame(index=self.days)
        d["spend"] = total
        d["cpc"] = ads.groupby("day").cpc.sum(min_count=1).reindex(self.days)
        d["cpo"] = ads.groupby("day").cpo.sum(min_count=1).reindex(self.days)
        d["skus_with_spend"] = (self.own > 0).sum(axis=1).where(total.notna())
        for c in ("campaigns", "cpc_report", "cpo_report"):
            d[c] = camp.loc[camp.shop == self.shop].set_index("day")[c].reindex(self.days) \
                if c in camp and len(camp) else np.nan
        d["unallocated"] = d.campaigns-d.spend
        d["revenue"] = rev
        d["drr"] = (100*sp_rev.spend/sp_rev[rev_kind].where(sp_rev[rev_kind] > 0)) if self.revenue_kind else np.nan
        d["drr_spend"], d["drr_revenue"] = sp_rev.spend, sp_rev[rev_kind] if self.revenue_kind else np.nan
        d["base"] = d.spend.rolling(BASE_DAYS, min_periods=BASE_KNOWN).mean().shift(1)
        d["ratio"] = d.spend/d.base.where(d.base > 0)
        d["elevated"] = (d.spend >= ELEVATED*d.base).astype(float).where(d.spend.notna() & (d.base > 0))
        units = panel.groupby("day").units.sum().reindex(self.days)
        d["units"] = units.where(units > 0)
        d["units_base"] = d.units.rolling(BASE_DAYS, min_periods=BASE_KNOWN).mean().shift(1)
        d["sale"] = pd.Series(self.days.isin(pd.to_datetime(list(sales))), index=self.days).astype(float)
        d["skip"] = pd.Series(self.days.isin(pd.to_datetime(list(skip))), index=self.days).astype(float)
        # Дневная медиана сдвига цены по тем же SKU на соседних датах.
        d["price_change"] = np.nan
        if "seller_today" in panel:
            prices = panel.pivot(index="day", columns="sku", values="seller_today").reindex(self.days)
            d["price_change"] = prices.where(prices > 0).pct_change(fill_method=None).median(axis=1)
        d["moves"] = (moves.reindex(self.days) if moves is not None else np.nan)
        for part in ("all", "cards", "batches"):
            got = [self.outcome(t, part=part) for t in self.days]
            d["y" if part == "all" else "y_"+part] = [g["median"] for g in got]
            if part == "all":
                d["yw"] = [g["weighted"] for g in got]
                d["n"] = [g["n"] for g in got]
                d["n_units"] = [g["units"] for g in got]
        d["jump"] = (d.y >= JUMP).astype(float).where(d.y.notna())
        self.d = d
        self.eps = self.episodes()
        self.episode_of = {t: i for i, e in enumerate(self.eps) for t in e["dates"]}

    # ---- изменение скидки остальных
    def outcome(self, t, skus=(), groups=(), part="all", stable_on=None, min_skus=None):
        g = self.by_day.get(pd.Timestamp(t))
        need = self.min_skus if min_skus is None else min_skus
        if g is None:
            return dict(median=None, weighted=None, n=0, units=0.)
        m = np.ones(len(g["change"]), bool)
        for s in skus:                    # обычно один SKU и одна группа: сравнение быстрее np.isin
            m &= g["sku"] != str(s)
        for s in groups:
            m &= g["group"] != str(s)
        if part == "cards":
            m &= g["card"]
        elif part == "batches":
            m &= ~g["card"]
        if stable_on is not None:
            st = self.stable(stable_on)
            m &= np.array([st.get(k, False) for k in g["sku"]], bool)
        v, w = g["change"][m], g["weight"][m]
        ok = len(v) >= need
        return dict(median=float(np.median(v)) if ok else None,
                    weighted=float(np.average(v, weights=w)) if ok and w.sum() > 0 else None,
                    n=int(len(v)), units=float(w.sum()))

    def stable(self, t):
        """SKU со стабильной собственной рекламой в день t: контроль для «реклама A повлияла на остальных»."""
        t = pd.Timestamp(t)
        if not hasattr(self, "_stable"):
            s, b = self.own, self.own_base
            ok = ((s-b).abs() <= STABLE*b) & (b > 0) | ((s == 0) & (b == 0))
            self._stable = ok.where(s.notna() & b.notna())
            self._stable_cache = {}
        if t not in self._stable.index:
            return {}
        if t not in self._stable_cache:
            row = self._stable.loc[t].dropna()
            self._stable_cache[t] = {str(k): bool(v) for k, v in row.items()}
        return self._stable_cache[t]

    # ---- эпизоды
    def episodes(self):
        el = self.d.index[(self.d.elevated == 1) & (self.d.index < self.today)]
        groups, cur = [], []
        for t in el:
            if cur and (t-cur[-1]).days > MERGE_GAP:
                groups.append(cur)
                cur = []
            cur.append(t)
        if cur:
            groups.append(cur)
        out = []
        for dates in groups:
            s, b = self.own.loc[dates], self.own_base.loc[dates]
            excess = (s-b.fillna(0)).sum(min_count=1).dropna()
            main = str(excess.idxmax()) if len(excess) and excess.max() > 0 else None
            affected = ((s > ELEVATED*b) & (b > 0) | ((b == 0) | b.isna()) & (s > 0)).any()
            start, prev = dates[0], dates[0]-pd.Timedelta(days=1)
            row = self.d.loc[start]
            mb = self.own_base.at[start, main] if main else None
            out.append(dict(start=start, end=dates[-1], dates=list(dates), days=len(dates),
                            kind="один день" if len(dates) == 1 else "несколько дней подряд"
                            if (dates[-1]-dates[0]).days+1 == len(dates) else "несколько дней с перерывом",
                            main=main, group=self.groups.get(main) if main else None,
                            from_zero=None if main is None else (None if pd.isna(mb) else bool(mb == 0)),
                            affected=int(affected.sum()), spend=row.spend, base=row.base,
                            vs_day=contribution(self.d.spend.get(prev), row.spend,
                                                self.own.at[prev, main] if main and prev in self.own.index else None,
                                                self.own.at[start, main] if main else None),
                            vs_base=contribution(row.base, row.spend, mb, self.own.at[start, main] if main else None),
                            sale=bool(self.d.sale.loc[dates].any())))
        return out

    def excluded(self, t_exposure):
        """Для даты всплеска: SKU и группа главного вклада исключаются из результата, их расход остаётся во входе."""
        i = self.episode_of.get(pd.Timestamp(t_exposure))
        if i is None or not self.eps[i]["main"]:
            return [], []
        e = self.eps[i]
        return [e["main"]], [e["group"]] if e["group"] else []

    # ---- таблица лагов
    def lag_table(self, lags):
        d, rows = self.d, []
        hist = d.index[d.index < self.today]
        for L in lags:
            shift = pd.Timedelta(days=L)
            out = dict(lag=L)
            cells = {k: {"exp": [], "oth": []} for k in ("all", "ordinary", "sale", "cards", "batches", "control",
                                                       "gradual", "cum")}
            for t in hist:
                e = t-shift
                if e not in d.index or d.skip.get(t, 0) or d.skip.get(e, 0):
                    continue
                el = d.at[e, "elevated"]
                if pd.isna(el):
                    continue
                skus, groups = self.excluded(e) if el else ([], [])
                key = "exp" if el else "oth"
                o = self.outcome(t, skus, groups)
                if o["median"] is not None:
                    cells["all"][key].append(o["median"])
                    cells["sale" if d.at[t, "sale"] else "ordinary"][key].append(o["median"])
                for part in ("cards", "batches"):
                    v = self.outcome(t, skus, groups, part=part)["median"]
                    if v is not None:
                        cells[part][key].append(v)
                v = self.outcome(t, skus, groups, stable_on=e)["median"]
                if v is not None:
                    cells["control"][key].append(v)
                # Постепенный подъём: за 7 дней с t сумма медиан ≥ порога, без однодневного скачка (описание прошлого).
                w = d.y.loc[t:min(t+pd.Timedelta(days=6), self.today-pd.Timedelta(days=1))]
                if w.notna().sum() >= 5:
                    cells["gradual"][key].append(float(w.sum()) if w.max() < JUMP else -np.inf)
                # Накопленный расход: L дней до t против L дней перед ними, все дни известны.
                a = d.spend.loc[t-shift:t-pd.Timedelta(days=1)]
                b = d.spend.loc[t-2*shift:t-shift-pd.Timedelta(days=1)]
                if len(a) == L and len(b) == L and a.notna().all() and b.notna().all() and b.sum() > 0 and \
                        o["median"] is not None:
                    cells["cum"]["exp" if a.sum() >= ELEVATED*b.sum() else "oth"].append(o["median"])
            for k, c in cells.items():
                exp, oth = np.array(c["exp"], dtype=float), np.array(c["oth"], dtype=float)
                hit = (lambda v: v >= JUMP)
                out[k] = dict(dates=len(exp), other_dates=len(oth),
                              rate=float(hit(exp).mean()) if len(exp) else None,
                              base_rate=float(hit(oth).mean()) if len(oth) else None,
                              mean=float(exp[np.isfinite(exp)].mean()) if np.isfinite(exp).any() else None,
                              base_mean=float(oth[np.isfinite(oth)].mean()) if np.isfinite(oth).any() else None)
            # По эпизодам: скачок хотя бы в одну из дат эпизода + L; ожидаемо при обычной частоте.
            base = out["all"]["base_rate"]
            hits = known = 0
            expect = []
            for i, e in enumerate(self.eps):
                skus, groups = ([e["main"]], [e["group"]] if e["group"] else []) if e["main"] else ([], [])
                vals = [self.outcome(t+shift, skus, groups)["median"] for t in e["dates"] if t+shift < self.today]
                vals = [v for v in vals if v is not None]
                if not vals:
                    continue
                known += 1
                hits += max(vals) >= JUMP
                if base is not None:
                    expect.append(1-(1-base)**len(vals))
            out["episodes"] = dict(known=known, hits=int(hits), expected=float(np.mean(expect)) if expect else None)
            notes = []
            if out["all"]["dates"] < MIN_EPISODES or known < MIN_EPISODES:
                out["status"] = NOT_ENOUGH
                notes.append("повышенных дат "+str(out["all"]["dates"])+", эпизодов "+str(known) +
                             " — нужно не меньше "+str(MIN_EPISODES))
            else:
                out["status"] = ""
                if hits <= 1 and out["all"]["rate"] and out["all"]["rate"] > (base or 0):
                    notes.append("сигнал держится на одном эпизоде")
                r0, r1 = out["ordinary"]["rate"], out["ordinary"]["base_rate"]
                if out["all"]["rate"] is not None and base is not None and out["all"]["rate"] > base and \
                        (r0 is None or r1 is None or r0 <= r1):
                    notes.append("вне распродаж разницы нет")
                c0, c1 = out["control"]["rate"], out["control"]["base_rate"]
                if out["all"]["rate"] is not None and base is not None and out["all"]["rate"] > base and \
                        (c0 is None or c1 is None or c0 <= c1):
                    notes.append("у товаров со стабильной своей рекламой разницы нет")
            out["note"] = "; ".join(notes)
            rows.append(out)
        return rows

    # ---- обратный порядок
    def reverse(self, lags):
        d = self.d[self.d.index < self.today]
        grow = (d.units >= ELEVATED*d.units_base).astype(float).where(d.units.notna() & (d.units_base > 0))
        rows = []
        for L in (0,)+tuple(lags):
            el = d.elevated.shift(-L)
            out = dict(lag=L)
            for name, cause in (("jump", d.jump), ("orders", grow)):
                m = cause.notna() & el.notna() & (d.skip == 0)
                a, b = el[m & (cause == 1)], el[m & (cause == 0)]
                out[name] = dict(dates=int(len(a)), rate=float(a.mean()) if len(a) else None,
                                 other_dates=int(len(b)), base_rate=float(b.mean()) if len(b) else None)
            rows.append(out)
        return rows

    # ---- признаки для прогноза на дату t: только данные до t−1
    def table(self, lags):
        d = self.d
        f = pd.DataFrame(index=d.index)
        f["y"], f["jump"] = d.y, d.jump
        f["sale"], f["skip"] = d.sale, d.skip
        y1 = d.y.shift(1)
        f["A_prev"] = y1
        f["A_trend"] = d.y.shift(1).rolling(7, min_periods=5).mean()
        for k in range(6):
            f["A_wd"+str(k)] = (d.index.dayofweek == k).astype(float)
        f["A_sale"] = d.sale
        f["B_units"] = np.log(d.units/d.units_base).shift(1)
        rb = d.revenue.rolling(BASE_DAYS, min_periods=BASE_KNOWN).mean().shift(1)
        f["B_revenue"] = np.log(d.revenue/rb.where(rb > 0)).shift(1)
        f["B_n"] = d.n.shift(1).astype(float)
        f["B_moves"] = d.moves if d.moves.notna().any() else 0.
        cum = {}
        for L in lags:
            f["C_r"+str(L)] = d.ratio.shift(L)
            a = d.spend.shift(1).rolling(L, min_periods=L).sum()
            b = d.spend.shift(L+1).rolling(L, min_periods=L).sum()
            cum[L] = a/b.where(b > 0)
            f["C_c"+str(L)] = cum[L]
            f["D_drr"+str(L)] = d.drr.shift(L)
        f["D_drr"] = d.drr.shift(1)
        sb = d.drr_spend.rolling(BASE_DAYS, min_periods=BASE_KNOWN).mean().shift(1)
        rb2 = d.drr_revenue.rolling(BASE_DAYS, min_periods=BASE_KNOWN).mean().shift(1)
        part_s = 100*(d.drr_spend-sb)/rb2.where(rb2 > 0)
        part_r = 100*d.drr_spend*(1/d.drr_revenue.where(d.drr_revenue > 0)-1/rb2.where(rb2 > 0))
        f["D_part_spend"], f["D_part_revenue"] = part_s.shift(1), part_r.shift(1)
        return f


def pick_lag(f, rows, lags, prefix="C_r"):
    """Лаг выбирается только на обучающих датах: наибольшая по модулю связь с изменением скидки."""
    best, score = None, -1.
    for L in lags:
        c = f.loc[rows, [prefix+str(L), "y"]].dropna()
        if len(c) < MIN_DATES or c.iloc[:, 0].std() == 0 or c.y.std() == 0:
            continue
        r = abs(float(np.corrcoef(c.iloc[:, 0], c.y)[0, 1]))
        if np.isfinite(r) and r > score:
            best, score = L, r
    return best


def columns(f, model, L, avail=None):
    """Признаки модели. Признак без данных на обучении (нет выручки, нет смен цен) не используется;
    Г без ДРР совпадала бы с В — тогда её нет."""
    ok = (lambda c: avail is None or c in avail)
    a = [c for c in f if c.startswith("A_")]
    b = a+[c for c in ("B_units", "B_revenue", "B_n", "B_moves") if ok(c)]
    if model == "A":
        return a
    if model == "B":
        return b
    if L is None:
        return None
    c = b+[x for x in ("C_r"+str(L), "C_c"+str(L)) if ok(x)]
    if len(c) == len(b):
        return None
    if model == "C":
        return c
    d = [x for x in ("D_drr", "D_drr"+str(L), "D_part_spend", "D_part_revenue") if ok(x)]
    return c+d if d else None


def available(f, rows):
    """Признаки, известные хотя бы для 80% обучающих дат."""
    t = f.loc[rows]
    return {c for c in f if t[c].notna().mean() >= .8} if len(t) else set()


def fit_predict(train, test, cols):
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    keep = [c for c in cols if train[c].std() > 0]
    if not keep:
        return np.repeat(train.y.mean(), len(test)), np.repeat(train.jump.mean(), len(test))
    reg = make_pipeline(StandardScaler(), Ridge(alpha=3.)).fit(train[keep], train.y)
    if train.jump.nunique() < 2:
        prob = np.repeat(train.jump.mean(), len(test))
    else:
        clf = make_pipeline(StandardScaler(), LogisticRegression(C=.5, max_iter=1000)).fit(train[keep], train.jump)
        prob = clf.predict_proba(test[keep])[:, 1]
    return reg.predict(test[keep]), prob


def check(shop, lags, target="y"):
    """Скользящая проверка на одних будущих неделях: А, Б, В, Г на одних и тех же датах. Одна дата — одно наблюдение."""
    f = shop.table(lags)
    if target != "y":
        f["y"] = shop.d[target]
        f["jump"] = (f.y >= JUMP).astype(float).where(f.y.notna())
    rows = {m: [] for m in MODELS}
    chosen, weeks = [], []
    for k in range(WEEKS, 0, -1):
        lo, hi = shop.today-pd.Timedelta(days=7*k), shop.today-pd.Timedelta(days=7*(k-1))
        train = f[(f.index < lo) & f.y.notna() & (f.skip == 0)]
        test = f[(f.index >= lo) & (f.index < hi) & f.y.notna() & (f.skip == 0)]
        L = pick_lag(f, train.index, lags)
        avail = available(f, train.index)
        need = sorted(set().union(*[columns(f, m, L, avail) or [] for m in MODELS]))
        tr, te = train.dropna(subset=need), test.dropna(subset=need)
        if len(tr) < MIN_DATES or not len(te):
            weeks.append(dict(start=lo, dates=len(te), lag=L, status=NOT_ENOUGH))
            continue
        chosen.append(L)
        week = dict(start=lo, dates=len(te), lag=L, status="")
        base = tr.jump.mean()
        for m in MODELS:
            cols = columns(f, m, L, avail)
            if cols is None:
                continue
            pred, prob = fit_predict(tr, te, cols)
            part = pd.DataFrame(dict(day=te.index, y=te.y.to_numpy(), jump=te.jump.to_numpy(), pred=pred, prob=prob,
                                     sale=te.sale.to_numpy(), base=base, week=str(lo.date())))
            rows[m].append(part)
            week[m] = float((part.pred-part.y).abs().mean())
        weeks.append(week)
    out = dict(models={}, weeks=weeks, lags=chosen, target=target)
    eps = [e for e in shop.eps]
    for m, parts in rows.items():
        if not parts:
            out["models"][m] = dict(status=NOT_ENOUGH)
            continue
        p = pd.concat(parts)
        ordinary = p[p.sale == 0]
        test_days = set(p.day)
        lag_eps = sum(any(t+pd.Timedelta(days=L or 0) in test_days for t in e["dates"])
                      for e in eps for L in set(chosen)) if m in ("C", "D") else None
        out["models"][m] = dict(dates=int(len(p)), episodes=lag_eps, mae=float((p.pred-p.y).abs().mean()),
                                mae_ordinary=float((ordinary.pred-ordinary.y).abs().mean()) if len(ordinary) else None,
                                mae_sale=float((p[p.sale == 1].pred-p[p.sale == 1].y).abs().mean())
                                if (p.sale == 1).any() else None,
                                brier=float(((p.prob-p.jump)**2).mean()), base_brier=float(((p.base-p.jump)**2).mean()),
                                base_rate=float(p.base.mean()), jumps=int(p.jump.sum()),
                                false_alarms=int(((p.prob >= .5) & (p.jump == 0)).sum()),
                                caught=int(((p.prob >= .5) & (p.jump == 1)).sum()),
                                bias=float((p.pred-p.y).mean()), status="",
                                weeks_better=None)
    a = out["models"].get("A", {})
    for m in ("B", "C", "D"):
        r = out["models"].get(m, {})
        if r.get("status") or a.get("status"):
            continue
        better = [w for w in weeks if m in w and "A" in w and w[m] < w["A"]]
        r["weeks_better"] = len(better)
    out["verdict"] = verdict(out["models"])
    return out


def better(r, ref):
    """Модель точнее опорной: ошибка величины меньше на 2% или Brier меньше на 10%, и второе не хуже чем на 2%."""
    if not r or r.get("status") or r.get("mae") is None or not ref or ref.get("status"):
        return False
    mae = (ref["mae"]-r["mae"])/ref["mae"] if ref["mae"] else 0.
    brier = (ref["brier"]-r["brier"])/ref["brier"] if ref["brier"] else 0.
    return (mae >= .02 and brier >= -.02) or (brier >= .1 and mae >= -.02)


def verdict(models):
    a, b, c, d = (models.get(m, {}) for m in MODELS)
    if a.get("status") or not a:
        return NOT_ENOUGH+": меньше "+str(MIN_DATES)+" дат, где скидка изменилась у "+str(MIN_SKUS)+" и больше сопоставимых SKU"
    if c.get("status") or not c or c.get("mae") is None:
        return "Расходов на рекламу нет или их мало — проверить влияние рекламы нельзя"
    ref = min([m for m in (a, b) if m and not m.get("status")], key=lambda m: m["mae"])
    text = ["Расходы магазина и лаги: ошибка величины "+num(ref["mae"])+" → "+num(c["mae"])+" п. п., Brier скачка "+
            num(ref["brier"])+" → "+num(c["brier"])]
    if better(c, ref):
        text.insert(0, "Реклама добавила точность")
        if (c.get("weeks_better") or 0) <= 1:
            text.append("но выигрыш только на одной неделе — пока не доказано")
        if c.get("mae_ordinary") is not None and ref.get("mae_ordinary") is not None and \
                c["mae_ordinary"] >= ref["mae_ordinary"]:
            text.append("вне распродаж ошибка величины не меньше")
    else:
        text.insert(0, "Реклама точности не добавила")
    if not d or d.get("status"):
        text.append("ДРР не проверен: нет выручки или расходов за нужные дни")
    elif better(d, c):
        text.append("ДРР добавил точность сверх расходов")
    else:
        text.append("ДРР сверх расходов точности не добавил")
    return "; ".join(text)


def forecast(shop, lags, result):
    """Прогноз на D: модели обучены на всех датах до D, выбранная — та, что была точнее на проверке."""
    f = shop.table(lags)
    D = shop.today
    hist = f[(f.index < D) & f.y.notna() & (f.skip == 0)]
    L = pick_lag(f, hist.index, lags)
    avail = available(f, hist.index)
    out = dict(day=D, lag=L, models={})
    for m in MODELS:
        cols = columns(f, m, L, avail)
        if cols is None or D not in f.index or f.loc[[D], cols].isna().any(axis=None):
            continue
        tr = hist.dropna(subset=cols)
        if len(tr) < MIN_DATES:
            continue
        pred, prob = fit_predict(tr, f.loc[[D]], cols)
        out["models"][m] = dict(change=float(pred[0]), prob=float(prob[0]))
    checked = {m: r for m, r in result["models"].items() if not r.get("status") and m in out["models"]}
    if not checked:
        out["status"] = NOT_ENOUGH
        return out
    # Без рекламы — лучшая из А и Б; с рекламой — только если она точнее на проверке.
    best = min([m for m in ("A", "B") if m in checked], key=lambda m: checked[m]["mae"], default=None)
    for m in ("C", "D"):
        if m in checked and best and better(checked[m], checked[best]):
            best = m
    if best is None:
        out["status"] = NOT_ENOUGH
        return out
    out.update(model=best, status="", mae=checked[best]["mae"], dates=checked[best]["dates"],
               brier=checked[best]["brier"], base_brier=checked[best]["base_brier"],
               **out["models"][best])
    return out


def sku_check(shop, lags):
    """Модель SKU: свои расходы и расходы остальных против прогноза по одному общему фону, на будущих неделях."""
    f = shop.table(lags)
    ch = shop.ch.copy()
    own, base = shop.own, shop.own_base
    own_v, base_v = own.to_numpy(float), base.to_numpy(float)
    tot, tb = shop.d.spend, shop.d.base
    res = []
    for k in range(WEEKS, 0, -1):
        lo, hi = shop.today-pd.Timedelta(days=7*k), shop.today-pd.Timedelta(days=7*(k-1))
        tr_days = f.index[(f.index < lo) & f.y.notna()]
        L = pick_lag(f, tr_days, lags)
        if L is None:
            continue
        sh = pd.Timedelta(days=L)
        x = ch.copy()
        e = x.day-sh
        # Свой расход и средний за 7 дней — сразу для всех строк; нет дня или SKU — неизвестно.
        row, col = own.index.get_indexer(e), own.columns.get_indexer(x.sku)
        known = (row >= 0) & (col >= 0)
        mine, usual = np.full(len(x), np.nan), np.full(len(x), np.nan)
        mine[known], usual[known] = own_v[row[known], col[known]], base_v[row[known], col[known]]
        x["own_r"] = mine/np.where(usual > 0, usual, np.nan)
        ob = tb.reindex(e).to_numpy(float)-usual
        x["oth_r"] = (tot.reindex(e).to_numpy(float)-mine)/np.where(ob > 0, ob, np.nan)
        x = x.join(f[[c for c in f if c.startswith("A_")]], on="day")
        x["own_r"] = x.own_r.fillna(-1.)       # нет своей рекламы в базе — отдельное значение, не ноль расхода
        x["own_none"] = (x.own_r == -1.).astype(float)
        a = [c for c in f if c.startswith("A_")]
        x = x.dropna(subset=a+["oth_r"])
        x["y"], x["jump"] = x.change, (x.change >= JUMP).astype(float)
        tr, te = x[x.day < lo], x[(x.day >= lo) & (x.day < hi)]
        if len(tr) < MIN_DATES*2 or not len(te):
            continue
        p0, _ = fit_predict(tr, te, a)
        p1, _ = fit_predict(tr, te, a+["own_r", "own_none", "oth_r"])
        res.append(pd.DataFrame(dict(y=te.y, p0=p0, p1=p1, lag=L)))
    if not res:
        return dict(status=NOT_ENOUGH)
    r = pd.concat(res)
    return dict(status="", rows=int(len(r)), background=float((r.p0-r.y).abs().mean()),
                with_spend=float((r.p1-r.y).abs().mean()), lags=sorted(set(int(v) for v in r.lag)))


# ---------------------------------------------------------------- тексты

def episode_text(shop, e, names):
    """Последовательность событий и несколько возможных объяснений — без выбора одного."""
    name = names.get(e["main"], e["main"]) if e["main"] else None
    lines = [ddmm(e["start"])+(("–"+ddmm(e["end"])) if e["end"] != e["start"] else "")+": расход магазина "+num(e["spend"]) +
             " ₽ при среднем за 7 дней "+num(e["base"])+" ₽ ("+e["kind"]+", дат "+str(e["days"])+", SKU с ростом расхода "+str(e["affected"])+")."]
    if name and e["vs_day"]["delta"] is None:
        lines.append("Основной прирост — "+name+": вклад к вчера не посчитать — за прошлый день у него нет данных "
                     "о расходе (новый товар или пропуск в выгрузке).")
    elif name:
        v, b = e["vs_day"], e["vs_base"]
        lines.append("Основной прирост — "+name+": к вчера "+("+" if (v["sku"] or 0) >= 0 else "")+num(v["sku"]) +
                     " ₽ из "+num(v["delta"])+" ₽"+(" ("+pct(v["share"])+")" if v["share"] is not None else "") +
                     (", к среднему "+pct(b["share"]) if b["share"] is not None else "") +
                     ("; до этого рекламы у него не было — старт с нуля" if e["from_zero"] else "") +
                     ("; "+v["note"] if v["note"] else "")+".")
    skus, groups = ([e["main"]], [e["group"]] if e["group"] else []) if e["main"] else ([], [])
    after = []
    for L in EPISODE_LAGS:
        t = e["start"]+pd.Timedelta(days=L)
        if t >= shop.today:
            after.append("через "+str(L)+" дн. — ещё не наступило")
            continue
        o = shop.outcome(t, skus, groups)
        after.append(("в тот же день" if L == 0 else "через "+str(L)+" дн.")+" "+(
            ("+" if o["median"] > 0 else "")+num(o["median"])+" п. п. ("+str(o["n"])+" SKU)" if o["median"] is not None
            else "мало сопоставимых SKU ("+str(o["n"])+")"))
    lines.append("Скидка остальных"+(" (без него и его группы)" if name else "")+", медиана к вчера: "+"; ".join(after)+".")
    expl = ["Озон учитывает общий расход или ДРР магазина и поднял скидки многим товарам — задержку проверяет таблица лагов"]
    if e["sale"] or shop.d.sale.loc[e["start"]-pd.Timedelta(days=3):e["start"]+pd.Timedelta(days=14)].any():
        expl.append("рядом распродажа: скидки могли вырасти из-за неё, а реклама совпала по времени")
    expl.append("общий фон Озона (сезон, конкуренты, бюджет Озона) поменялся сам по себе — совпадение")
    expl.append("обратный порядок: «оплата за заказ» растёт вместе с заказами, а автоставки — с ростом скидки; "
                "порядок событий внутри одних суток не установить")
    return dict(lines=lines, explanations=expl)


def outlook(shop, lag_rows):
    """Чего ждать: даты после последних всплесков по лагам с описательной частотой — это описание прошлого."""
    by = {r["lag"]: r for r in lag_rows}
    out = []
    for e in shop.eps[-3:]:
        for L in SHOW_LAGS:
            t = e["start"]+pd.Timedelta(days=L)
            r = by.get(L)
            if t < shop.today or not r:
                continue
            out.append(dict(day=t, lag=L, episode=e["start"], rate=r["all"]["rate"], base_rate=r["all"]["base_rate"],
                            mean=r["all"]["mean"], status=r["status"]))
    return out


def card(shop, sku, days=60):
    """Для товара: своё изменение, фон без него и без его группы, разница сверх фона, свой расход и расход остальных."""
    sku = str(sku)
    group = shop.groups.get(sku)
    own = shop.ch[shop.ch.sku == sku].set_index("day").change
    out = []
    for t in shop.days[shop.days < shop.today][-days:]:
        a = shop.outcome(t, [sku], [])
        g = shop.outcome(t, [sku], [group] if group else [])
        s = shop.own.at[t, sku] if sku in shop.own else np.nan
        tot = shop.d.at[t, "spend"]
        prev = t-pd.Timedelta(days=1)
        c = contribution(shop.d.spend.get(prev), tot, shop.own.at[prev, sku] if sku in shop.own and prev in shop.own.index
                         else None, s) if not pd.isna(s) else contribution(None, None, None, None)
        v = own.get(t, np.nan)
        out.append(dict(day=t, change=v, background=a["median"], background_group=g["median"], n=a["n"],
                        excess=v-a["median"] if a["median"] is not None and not pd.isna(v) else None,
                        spend=s, others=tot-s if not pd.isna(tot) and not pd.isna(s) else None, shop=tot,
                        delta=c["delta"], sku_delta=c["sku"], share=c["share"], note=c["note"],
                        elevated=shop.d.at[t, "elevated"]))
    return dict(sku=sku, group=group, card=bool(shop.cards.get(sku)), rows=out)


# ---------------------------------------------------------------- расчёт и хранение

def build(panel, ads, camp, today, sales=(), skip=(), min_units=MIN_UNITS, min_skus=MIN_SKUS, moves=None, names=None):
    """Всё по каждому магазину. panel: shop, sku, group_key, day, target, units, card (bool)."""
    out = {}
    names = names or {}
    for shop in sorted(panel.shop.astype(str).unique()):
        mv = moves.get(shop) if moves is not None else None
        s = Shop(shop, panel, ads, camp, today, sales, skip, min_units, min_skus, mv)
        hist = (s.today-s.days[0]).days
        lags = LAGS+((EXTRA_LAG,) if hist >= EXTRA_HISTORY else ())
        spend_known = bool(s.d.spend.notna().any())
        lag_rows = s.lag_table(lags) if spend_known else []
        result = check(s, LAGS) if spend_known else dict(models={}, weeks=[], lags=[], verdict="Нет расходов на рекламу")
        parts = {p: check(s, LAGS, "y_"+p)["verdict"] for p in ("cards", "batches")} if spend_known else {}
        fc = forecast(s, LAGS, result) if spend_known else dict(status=NOT_ENOUGH)
        eps = [dict(start=e["start"], end=e["end"], days=e["days"], kind=e["kind"], main=e["main"], group=e["group"],
                    from_zero=e["from_zero"], affected=e["affected"], spend=e["spend"], base=e["base"],
                    vs_day=e["vs_day"], vs_base=e["vs_base"], sale=e["sale"], **episode_text(s, e, names.get(shop, {})))
               for e in s.eps]
        daily = s.d[s.d.index < s.today].reset_index().rename(columns={"index": "day"})
        out[shop] = dict(shop=s, data=dict(
            today=s.today, history_days=hist, lags=list(lags), min_units=min_units, min_skus=min_skus, jump=JUMP,
            elevated=ELEVATED, revenue_kind=s.revenue_kind, revenue_note=REVENUE.get(s.revenue_kind or "", "Выручки нет"),
            drr_note=DRR, spend_known=spend_known, episodes=eps, lag_table=lag_rows, reverse=s.reverse(LAGS),
            check=result, parts=parts, sku_check=sku_check(s, LAGS) if spend_known else dict(status=NOT_ENOUGH),
            jumps=jumps.analyze(s.d, s.today),
            forecast=fc, outlook=outlook(s, lag_rows),
            daily=daily[["day", "spend", "cpc", "cpo", "campaigns", "cpc_report", "cpo_report", "unallocated",
                         "revenue", "drr", "base", "ratio", "elevated", "y", "yw", "n", "n_units", "y_cards",
                         "y_batches", "sale", "skip", "skus_with_spend"]].tail(120).to_dict("records")))
        progress.tick()
    return out


def save(db, run, built):
    db.executescript(SCHEMA)
    rows, skus = [], []
    for shop, b in built.items():
        rows.append((run, shop, json.dumps(clean(b["data"]), ensure_ascii=False, allow_nan=False)))
        s = b["shop"]
        for k in sorted(set(s.ch.sku) | set(map(str, s.own.columns))):
            skus.append((run, shop, k, json.dumps(clean(card(s, k)), ensure_ascii=False, allow_nan=False)))
    db.executemany("INSERT OR REPLACE INTO ml_ads VALUES(?,?,?)", rows)
    db.executemany("INSERT OR REPLACE INTO ml_ads_sku VALUES(?,?,?,?)", skus)


def run(db, src, run_id, x, today, cfg, cards, demo=False, names=None):
    """Из прогона: панель скидок из признаков, расходы из витрины. Дни распродаж и искажённые интервалы — из настроек."""
    from features import sale_days
    a, camp = read(src, today)
    h = x[(x.day < pd.Timestamp(today)) & x.target.notna()]
    panel = pd.DataFrame(dict(shop=h.shop.astype(str), sku=h.sku.astype(str), group_key=h.group_key.astype("string"),
                              day=h.day, target=h.target, units=h.units))
    if "seller_today" in h:
        panel["seller_today"] = h.seller_today
    panel["card"] = [(s, k) in cards for s, k in zip(panel.shop, panel.sku)]
    years = range(pd.Timestamp(today).year-2, pd.Timestamp(today).year+1)
    sales = sale_days(cfg.get("sales", ""), years)
    skip = sale_days(cfg.get("ads_skip", ""), years)
    # Смены цен: доля SKU с изменением цены ≥ 1% по уже известным ценам (delta в признаках — по вчерашним).
    fx = x[x.day <= pd.Timestamp(today)]
    moves = {str(s): g.groupby("day").delta.apply(lambda v: float((v.abs() >= 1).mean()) if v.notna().any() else np.nan)
             for s, g in fx.groupby(fx.shop.astype(str), observed=True)}
    # В демо продаётся 1–6 шт. за SKU-день: порог 1 шт., это подписано в выводе.
    min_units = 1 if demo else int(cfg.get("ads_min_units") or MIN_UNITS)
    built = build(panel, a, camp, today, sales, skip, min_units, MIN_SKUS, moves, names)
    save(db, run_id, built)


def load(db, run, shop, skus=()):
    db.executescript(SCHEMA)
    row = db.execute("SELECT data FROM ml_ads WHERE run_id=? AND shop=?", (run, shop)).fetchone()
    if not row:
        raise ValueError("В этом расчёте нет разбора рекламы. Обучите модель заново.")
    out = json.loads(row[0])
    out["cards"] = []
    for k in list(skus)[:5]:
        r = db.execute("SELECT data FROM ml_ads_sku WHERE run_id=? AND shop=? AND sku=?", (run, shop, str(k))).fetchone()
        if r:
            out["cards"].append(json.loads(r[0]))
    out["models_names"] = MODELS
    return out
