"""Ретроспективный разбор. Только завершённые дни из снимка Статистики."""
from collections import defaultdict
from datetime import date, datetime
from functools import lru_cache
import json
import math
import re

from features import shop_names, sale_days

LAGS = (0, 1, 2, 3, 5, 7, 10, 14, 21, 30)
LABEL = {
    "up": "Цена ↑ от 3%", "down": "Цена ↓ от 3%",
    "bid": "Ставка за клик ↑", "lower": "Ставка за клик ↓",
    "on": "Реклама включена", "off": "Реклама выключена",
    "budget": "Бюджет кампании ↑", "limit": "Бюджет кампании ↓",
    "cir": "Изменился целевой ДРР", "cpo": "Изменилась ставка за заказ",
    "enter": "Вход в акцию", "exit": "Выход из акции", "boost": "Буст акции ↑",
    "super": "Индекс стал «Супервыгодный»", "green": "Индекс стал зелёным", "supply": "Поставка появилась в продаже",
    "stock": "Остаток ↑ от 20%", "clusters": "Больше кластеров с товаром",
    "fast": "Доставка быстрее", "cancel": "Меньше отмен", "returns": "Меньше возвратов",
    "rating": "Рейтинг магазина ↑", "reviews": "Больше отзывов", "score": "Оценка товара ↑",
    "conversion": "Конверсия в корзину ↑", "buy": "Заказов на просмотр ↑",
    "orders": "Заказы ↑ от 20%", "volume": "Оборот магазина ↑ от 20%",
    "ad": "Расход на товар ↑ от 20%", "less": "Расход на товар ↓ от 20%",
    "shop": "Расход магазина ↑ от 20%", "drr": "ДРР магазина ↑ от 20%",
    "installment_on": "Подключили рассрочку", "installment_off": "Отключили рассрочку",
    "bank": "Доля оплат картой Ozon ↑", "premium": "Доля Premium ↑",
}
for n in (3, 7, 14, 21, 30):
    LABEL["promo"+str(n)] = f"В акции подряд {n} дн."
for n in (7, 14, 28):
    LABEL["spend"+str(n)] = f"Расход магазина ↑ за {n} дн."
    LABEL["ratio"+str(n)] = f"ДРР магазина ↑ за {n} дн."
for n in (5, 10, 15):
    LABEL["threshold"+str(n)] = f"ДРР за неделю пересёк {n}% вверх"
ACTIONS = set("up down bid lower on off budget limit cir cpo enter exit supply installment_on installment_off".split())
SOURCE = {"ad_control": "Настройки рекламы", "ads_bids": "Дневные ставки",
          "reviews": "Отзывы", "price_details": "Цена без заказов", "finance": "Начисления",
          "ozon_actions": "Акции", "prices": "Цены и индекс", "stocks_cluster": "Остатки",
          "returns": "Возвраты", "supply_orders": "Поставки"}
STATUS = {"data": "есть", "empty": "пустой ответ", "no_access": "нет доступа",
          "not_configured": "нет ключей", "missing": "пропуск"}
METRICS = "ads_expense revenue ordered_units orders_all_qty orders_cancelled_qty hits_view conv_tocart stock_available stock_clusters shop_review_avg product_reviews product_rating color_index_eod seller_price_eod action_days boost_max ozon_bank_share premium_share fin_points fin_partner profit".split()


def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def day(v):
    if not v:
        return None
    s = str(v)[:10]
    try:
        return date.fromisoformat(s).toordinal()
    except ValueError:
        try:
            return datetime.strptime(s, "%d.%m.%Y").date().toordinal()
        except ValueError:
            return None


def iso(d):
    return date.fromordinal(d).isoformat()


def median(seq):
    """Как statistics.median, без её проверок: вызывается миллионы раз за расчёт."""
    a = sorted(seq)
    n = len(a)
    return a[n//2] if n % 2 else (a[n//2-1]+a[n//2])/2


def med(seq):
    a = [v for v in seq if v is not None]
    return median(a) if a else None


def rows(src, table, fields, until, col="date_msk"):
    # Только заранее заданные имена. Новые столбцы могут отсутствовать на старой базе.
    have = {r[1] for r in src.execute("PRAGMA table_info("+table+")")}
    if col not in have or "shop" not in have:
        return
    names = ["shop", col] + fields.split()
    sql = ",".join('"' + k + '"' if k in have else "NULL" for k in names)
    order = col + (",slot" if "slot" in have else "")
    for row in src.execute(f"SELECT {sql} FROM {table} WHERE {col}<? ORDER BY {order}", (str(until),)):
        d = day(row[1])
        if d:
            yield (str(row[0]), d, *row[2:])


def compact(v):
    return re.sub(r"[\W_]+", "", str(v).lower()).replace("ё", "е")


def excluded(shop, group, title, d, age, price):
    g, name = compact(group), compact(shop)
    if name == "birshop":
        return (g == "5сд" and d >= day("2026-11-25")) or (g == "6сд" and d >= day("2026-12-07"))
    if name == "discon":
        if g == "8юсб" and age in (8, 9):
            return True
        if g == "11микро" and age is not None and age >= 11 and price and price <= 1200:
            return True
        if day("2026-10-19") <= d <= day("2026-11-08") and re.search("видеонаблюден|icsee|v380|390eyes|ip.камера", title.lower()):
            return True
    return False


class Study:
    def __init__(self, shop, name, until, sales):
        self.shop, self.name, self.end, self.sales = shop, name, day(until), sales
        self.data = defaultdict(dict)   # SKU → день → показатели
        self.grp, self.batch, self.age = {}, set(), {}
        self.events = defaultdict(set)
        self.block = defaultdict(set)
        self.access, self.cost, self.controls = {}, {}, {}
        self.sources = defaultdict(set)
        self.shopdays = defaultdict(dict)
        self.spans = defaultdict(set)
        self.missing = defaultdict(set)
        self.complete = defaultdict(set)

    def add(self, key, sku, d):
        if key in LABEL and d < self.end:
            self.events[key, str(sku) if sku is not None else ""].add(d)

    def valid(self, k, d):
        return d not in self.sales and d not in self.block[k] and d not in self.block[""]

    def valid_range(self, k, first, last):
        """Все дни от first до last включительно годятся для сравнения."""
        days = range(first,last+1)
        return self.sales.isdisjoint(days) and self.block[k].isdisjoint(days) and self.block[""].isdisjoint(days)

    def observe(self, k, d, values):
        self.data[k].setdefault(d, {}).update(values)

    def detect(self):
        totals = defaultdict(lambda: defaultdict(list))
        for k, series in self.data.items():
            for d, rec in sorted(series.items()):
                if not self.valid(k, d):
                    continue
                for f in ("ads_expense", "revenue", "shop_review_avg"):
                    if rec.get(f) is not None:
                        totals[d][f].append(rec[f])
                for field, keys in (("ads_expense","ad less"), ("orders","orders"), ("speed","fast"),
                                    ("returns","returns"), ("color_index_eod","green super"),
                                    ("price","up down"), ("stock_available","stock"), ("stock_clusters","clusters"),
                                    ("cancel","cancel"), ("conv_tocart","conversion"), ("buy","buy"),
                                    ("product_reviews","reviews"), ("product_rating","score"),
                                    ("action_days","enter exit promo3 promo7 promo14 promo21 promo30"),
                                    ("boost_max","boost"), ("premium_share","premium"), ("ozon_bank_share","bank")):
                    if rec.get(field) is not None:
                        for key in keys.split():
                            self.spans[key,k].add(d)
                prev = series.get(d-1, {}) if self.valid(k, d-1) else {}
                for field, key, threshold in (
                        ("price", "up", .03), ("stock_available", "stock", .20),
                        ("stock_clusters", "clusters", 0), ("product_rating", "score", 0),
                        ("product_reviews", "reviews", 0), ("boost_max", "boost", 0)):
                    a, b = prev.get(field), rec.get(field)
                    if a is None or b is None:
                        continue
                    if b > a and b >= a*(1+threshold):
                        self.add(key, k, d)
                    if key == "up" and b <= a*.97 and a > 0:
                        self.add("down", k, d)
                if rec.get("color_index_eod") == "GREEN" and prev.get("color_index_eod") not in (None, "GREEN"):
                    self.add("green", k, d)
                if rec.get("color_index_eod") == "SUPER" and prev.get("color_index_eod") not in (None, "SUPER"):
                    self.add("super", k, d)
                if rec.get("action_days") in (3, 7, 14, 21, 30):
                    n = int(rec["action_days"])
                    if all(series.get(d-i, {}).get("action_days") == n-i and self.valid(k, d-i) for i in range(n)):
                        self.add("promo"+str(n), k, d)
                for f, key in (("ads_expense","ad"), ("orders","orders"), ("conv_tocart","conversion"),
                               ("buy","buy"), ("cancel","cancel"), ("returns","returns"),
                               ("speed","fast"), ("ozon_bank_share","bank"), ("premium_share","premium")):
                    v = rec.get(f)
                    if v is None:
                        continue
                    history = [series.get(i, {}).get(f) for i in range(d-7,d) if self.valid(k,i)]
                    h = [z for z in history if z is not None]
                    if len(h) < 5 or sum(h) <= 0:
                        continue
                    rel = v*len(h)/sum(h)
                    if key in ("fast","cancel","returns"):
                        if rel <= .8:
                            self.add(key,k,d)
                    elif rel >= 1.2:
                        self.add(key,k,d)
                    elif key == "ad" and rel <= .8:
                        self.add("less",k,d)
        for d, vals in sorted(totals.items()):
            r = self.shopdays[d]
            for f, key in (("ads_expense","spend"), ("revenue","sales")):
                if vals[f]:
                    r[key] = sum(vals[f])
            r["rating"] = med(vals["shop_review_avg"])
            if r.get("sales",0)>0 and "spend" in r:
                r["ratio"] = r["spend"]/r["sales"]
            for field,keys in (("rating","rating"),("sales","volume"),("spend","shop"),("ratio","drr")):
                if r.get(field) is not None:
                    self.spans[keys,""].add(d)
            prev = self.shopdays.get(d-1, {}).get("rating")
            if prev is not None and r["rating"] is not None and r["rating"]>prev:
                self.add("rating",None,d)
            for field, key in (("ratio","drr"),("spend","shop"),("sales","volume")):
                hist = [self.shopdays.get(i,{}).get(field) for i in range(d-7,d)]
                if field in r and None not in hist and sum(hist)>0 and r[field]*7 >= 1.2*sum(hist):
                    self.add(key,None,d)
            for n in (7,14,28):
                def period(end):
                    a = [self.shopdays.get(i,{}) for i in range(end-n+1,end+1)]
                    if not all("spend" in z and "sales" in z for z in a):
                        return None
                    rev = sum(z["sales"] for z in a)
                    if rev > 0:
                        return sum(z["spend"] for z in a), rev
                old, new = period(d-n), period(d)
                if old and new:
                    for key in ("ratio","spend"):
                        self.spans[key+str(n),""].add(d)
                if n == 7 and new:
                    last = period(d-1)
                    for threshold in (5,10,15):
                        if last:
                            self.spans["threshold"+str(threshold),""].add(d)
                        if last and 100*last[0]/last[1] < threshold <= 100*new[0]/new[1]:
                            self.add("threshold"+str(threshold),None,d)
                if old and new and old[0]>0:
                    if new[0] >= old[0]*1.2:
                        self.add("spend"+str(n), None,d)
                    if new[0]/new[1] >= old[0]/old[1]*1.2:
                        self.add("ratio"+str(n), None,d)

def inputs(src, x, today, cfg, cards, titles):
    names = shop_names(src)
    sales = {d.toordinal() for d in sale_days(cfg.get("sales",""), range(today.year-3,today.year+1))}
    for y in range(today.year-3,today.year+1):
        sales.add(date(y,11,11).toordinal())
        sales.update(date(y,11,i).toordinal() for i in range(27,31))
    shops = {str(s): Study(str(s), names.get(str(s),str(s)),today,sales) for s in x.shop.unique()}
    fields = "shop sku group_key day units target seller_today age_same_day".split()
    for s,k,g,t,u,target,p,age in x[fields].itertuples(index=False,name=None):
        s,k,g,d = str(s),str(k),str(g),t.toordinal()
        a = shops[s]
        if d >= a.end:
            continue
        g = "" if g in ("nan","None","<NA>") else g
        a.grp[k] = g
        p,age = num(p),num(age)
        if (s,k) not in cards or re.fullmatch(r"\d+(микро|юсб|сд)|pb\d+[a-zа-я]*",compact(g)):
            a.batch.add(k)
            if age is not None:
                a.age[k,d] = int(age)
        if excluded(a.name,g,titles.get(s,{}).get(k,""),d,age,p):
            a.block[k].add(d)
        a.observe(k,d,dict(price=p,disc=num(target) if (num(u) or 0)>=3 else None))
    # Фактическая оплата и состав покупателей при известных ценах.
    sql = """SELECT i.shop,i.sku,i.date_msk,h.is_ozon_bank,h.is_premium,
                    sum(i.quantity),sum(i.quantity*i.price),sum(i.quantity*i.customer_price)
             FROM hist_posting_item i LEFT JOIN hist_posting h USING(shop,scheme,posting_number)
             WHERE i.scheme='FBO' AND i.date_msk<? AND i.quantity>0 AND i.price>0 AND i.customer_price>0
               AND coalesce(i.status,'') NOT LIKE 'cancelled%' AND coalesce(h.status,'') NOT LIKE 'cancelled%'
             GROUP BY i.shop,i.sku,i.date_msk,h.is_ozon_bank,h.is_premium"""
    for s,k,dt,bank,premium,q,total,paid in src.execute(sql,(str(today),)):
        a = shops.get(str(s))
        r = a.data.get(str(k),{}).get(day(dt)) if a else None
        if r is not None and r.get("disc") is not None:
            r.setdefault("mix",{})[bank,premium] = (total,paid)
            r["paid"] = r.get("paid",0)+paid
            r["pieces"] = r.get("pieces",0)+q
    for s,d,k,*values in rows(src,"mart_daily_sku","sku "+" ".join(METRICS),today):
        k = str(k)
        if s not in shops or k not in shops[s].grp:
            continue
        a = shops[s]
        r = {f:(v if f=="color_index_eod" else num(v)) for f,v in zip(METRICS,values)}
        r["orders"] = r["orders_all_qty"] if r["orders_all_qty"] is not None else r["ordered_units"]
        if r["orders"] and r["orders_cancelled_qty"] is not None:
            r["cancel"] = r["orders_cancelled_qty"]/r["orders"]
        if r["hits_view"] and r["orders"] is not None:
            r["buy"] = r["orders"]/r["hits_view"]
        if r["seller_price_eod"] and not a.data[k].get(d,{}).get("price"):
            r["price"] = r["seller_price_eod"]
        a.observe(k,d,r)
        for f in ("color_index_eod","stock_available","action_days","ads_expense","product_rating","fin_points"):
            if r[f] is not None:
                a.sources[f].add(d)
    # Доставка относится ко дню вручения, а не к дню заказа.
    times = defaultdict(list)
    for s,d,k,stamp,status in rows(src,"hist_fbo_report","sku delivery_date status",today):
        if s not in shops or str(k) not in shops[s].grp or not str(status).lower().startswith(("доставлен","delivered")):
            continue
        arrival = day(stamp)
        if arrival and d<=arrival<shops[s].end:
            times[s,str(k),arrival].append(arrival-d)
    for (s,k,d),v in times.items():
        shops[s].observe(k,d,{"speed":median(v)})
    for s,d,k,overlap in rows(src,"supply_arrival","sku overlap_orders",today,"stocked_date"):
        if s in shops and str(k) in shops[s].grp and overlap in (None,0,"0",""):
            shops[s].add("supply",k,d)
    for s,d,kind,status in rows(src,"source_observation","collector status",today):
        if s in shops and kind=="supply_orders" and status in ("data","empty"):
            for k in shops[s].grp:
                shops[s].spans["supply",k].add(d)
        if s in shops and kind in SOURCE:
            if status not in ("data","empty"):
                if d not in shops[s].complete[kind]:
                    shops[s].missing[kind].add(d)
            else:
                shops[s].complete[kind].add(d)
                shops[s].missing[kind].discard(d)
            shops[s].access[kind] = [iso(d), STATUS.get(status,status)]
    # Доля фактических возвратов за день к заказам за предыдущую неделю.
    counts = defaultdict(float)
    for s,d,k,qty,scheme,typ in rows(src,"hist_return","sku quantity schema type",today,"return_date_msk"):
        if s in shops and str(scheme).upper()=="FBO" and typ in ("ClientReturn","PartialReturn","FullReturn"):
            counts[s,str(k),d] += num(qty) or 0
    for s,a in shops.items():
        for d in a.complete["returns"]:
            for k,series in a.data.items():
                prev = [series.get(i,{}).get("orders") for i in range(d-7,d)]
                if None not in prev and sum(prev)>0 and all(a.valid(k,i) for i in range(d-7,d)):
                    a.observe(k,d,{"returns":counts[s,k,d]/sum(prev)})
    controls(src, shops, today)
    for a in shops.values():
        for k in a.batch:
            series = a.data[k]
            initial = med(r.get("price") for d,r in series.items() if 0<=a.age.get((k,d),-1)<=2)
            if initial:
                for d,r in series.items():
                    if a.age.get((k,d),-1)>=7 and r.get("price") and r["price"]<=.7*initial:
                        a.block[k].add(d)
        a.detect()
    return shops


def controls(src, shops, today):
    previous, seen = {}, set()
    for s,d,slot,c,k,state,b,w,total,bid,payment,on,cir in rows(
            src,"snap_ad_control","slot campaign_id sku state daily_budget weekly_budget budget bid payment enabled target_cir",today):
        if s not in shops:
            continue
        a = shops[s]
        k = str(k)
        key = s,c,k
        vals = (state,b,w,total,bid,on,cir)
        old = previous.get(key)
        previous[key] = slot,d,vals
        if k=="0":
            for f in ("on","off","budget","limit"):
                a.spans[f,""].add(d)
        elif k in a.grp:
            for f in (("cpo","on","off") if payment=="CPO" else ("bid","lower","cir")):
                a.spans[f,k].add(d)
        if not old or old[1] < d-1:
            continue
        p = old[2]
        def changed(i):
            return p[i] is not None and vals[i] is not None and p[i]!=vals[i]
        if k == "0":
            if changed(0) and "CAMPAIGN_STATE_RUNNING" in (state,p[0]):
                a.add("on" if state=="CAMPAIGN_STATE_RUNNING" else "off",None,d)
            for i in (1,2,3):
                if changed(i):
                    a.add("budget" if vals[i]>p[i] else "limit",None,d)
        elif k in a.grp:
            if changed(4):
                a.add("cpo" if payment=="CPO" else "bid" if bid>p[4] else "lower",k,d)
                seen.add((s,k,d))
            if changed(5):
                a.add("on" if on else "off",k,d)
            if changed(6):
                a.add("cir",k,d)
    for s,d,k,g,scope,typ,old,new,title,ctrl,extra in rows(
            src,"events","sku group_key scope type old_value new_value title control_sku exp_change",today):
        if s not in shops:
            continue
        a = shops[s]
        keys = ([str(k)] if k is not None else
                [i for i,v in a.grp.items() if v==str(g)] if scope=="group" else [""])
        for u in keys:
            if u and u not in a.grp:
                continue
            if typ in ("clearance","card_fail","returns_unchecked"):
                a.block[u].add(d)
                continue
            action = {"action_in":"enter","action_out":"exit","ads_on":"on","ads_off":"off",
                      "installment_on":typ,"installment_off":typ}.get(typ)
            lo,hi = num(old),num(new)
            if typ=="installment_on" and hi is not None:
                a.cost[u,d] = hi
            if typ=="experiment" and ctrl:
                a.controls[u,d] = str(ctrl)
            if typ=="ad_bid" and ((s,u,d) in seen or
                                   (d in a.complete["ad_control"] and d-1 in a.complete["ad_control"])):
                continue
            if typ=="ad_bid" and "Продвижение" in str(title):
                action = "on" if hi else "off"
            elif typ=="ad_bid" and "ДРР" in str(title):
                action = "cir"
            elif lo is not None and hi is not None and hi!=lo:
                if typ in ("bid_manual","ad_bid"):
                    action = "cpo" if "за заказ" in str(title) else "bid" if hi>lo else "lower"
                if typ in ("review_score","review_count") and hi>lo:
                    action = "score" if typ=="review_score" else "reviews"
                if typ=="seller_price" and lo>0 and abs(hi-lo)>=.03*lo:
                    action = "up" if hi>lo else "down"
            if action in ("enter","exit") and any(i in a.missing["ozon_actions"] for i in (d-1,d)):
                continue
            if action:
                a.add(action,u or None,d)
                if typ in ("installment_on","installment_off","bid_manual","ads_on","ads_off"):
                    # Для ручных записей считаем только период ведения журнала.
                    a.spans[action,u].update(range(d,a.end))

def measure(a, others):
    """Сравниваем одни и те же SKU, один голос на дату. Для партий убираем кривую возраста."""
    curves = defaultdict(lambda: defaultdict(list))
    by_group = defaultdict(list)
    changed = defaultdict(set)
    active = defaultdict(set)
    for (typ,k),dates in a.events.items():
        if typ in ACTIONS:
            changed[k].update(dates)
    for k,series in a.data.items():
        g = a.grp.get(k) or k
        by_group[g].append(k)
        for d,r in series.items():
            if not a.valid(k,d) or r.get("disc") is None:
                continue
            active[d].add(k)
            if k in a.batch and (k,d) in a.age:
                curves[family(g),a.age[k,d]][g].append(r["disc"])
    @lru_cache(None)
    def norm(g,age):
        pool = [median(v) for other,v in curves.get((family(g),age),{}).items() if other!=g]
        return median(pool) if len(pool)>=2 else None

    def record(k,d):
        return a.data[k].get(d,{}) if a.valid(k,d) else {}

    @lru_cache(60000)
    def change(k,d,t):
        # Окно до события не включает день действия.
        if k not in active.get(t,()) or not a.valid_range(k,d-3,t):
            return None
        dates = [i for i in range(d-3,d) if k in active.get(i,())]
        if len(dates)<2:
            return None
        r = record(k,t)
        def diff(field):
            base = med(record(k,i).get(field) for i in dates)
            return r[field]-base if r.get(field) is not None and base is not None else None
        raw = diff("disc")
        adj = raw
        if r.get("mix"):
            baseline = defaultdict(lambda: [0,0])
            for i in dates:
                for cell,(total,paid) in record(k,i).get("mix",{}).items():
                    baseline[cell][0] += total
                    baseline[cell][1] += paid
            full = sum(z[0] for z in baseline.values())
            common = sum(v[0] for c,v in baseline.items() if c in r["mix"])
            adj = (100*sum(v[1]-v[0]*r["mix"][c][1]/r["mix"][c][0]
                           for c,v in baseline.items() if c in r["mix"])/common
                   if common and common >= .7*full else None)
        if k in a.batch:
            g = a.grp[k]
            def value(i):
                ref = norm(g,a.age.get((k,i)))
                if ref is not None:
                    return record(k,i)["disc"]-ref
            before = [value(i) for i in dates]
            adj = (adj-raw+value(t)-med(before)
                   if adj is not None and value(t) is not None and None not in before else None)
        def paid(i):
            x = record(k,i)
            if x.get("pieces"):
                return x["paid"]/x["pieces"]
            if x.get("price") and x.get("disc") is not None:
                return x["price"]*(1-x["disc"]/100)
        base = med(paid(i) for i in dates)
        money = paid(t)-base if paid(t) is not None and base is not None else None
        return (raw,adj,money,diff("orders"),diff("ads_expense"),diff("profit"))

    @lru_cache(15000)
    def pool(d,t):
        return {k:v for k in sorted(active.get(t,())) if (v:=change(k,d,t)) is not None}

    def dirty(k,d,t):
        days = changed[k]
        return bool(days) and any(z in days for z in range(d-3,t+1) if z!=d)

    def jump(k,t):
        if k not in active.get(t,()):
            return None
        r = record(k,t)["disc"]
        prev = record(k,t-1).get("disc")
        week = [record(k,z).get("disc") for z in range(t-7,t+1)]
        if prev is None or None in week:
            return None
        return (r-prev, r-week[0] if max(v-u for u,v in zip(week,week[1:]))<3 else 0)

    # Обратный поиск на календарных датах, включая дни без события.
    outcomes = defaultdict(dict)
    for t,ks in active.items():
        pairs = []
        for k in sorted(ks):
            j = jump(k,t)
            if j is not None:
                outcomes[k][t] = j
                pairs.append(j)
        if len(pairs)>=3:
            outcomes[""][t] = [median(v) for v in zip(*pairs)]
    sample = []
    for (typ,k),dates in sorted(a.events.items()):
        g = a.grp.get(k) or k
        prev = -100
        for d in sorted(dates):
            if not a.valid(k,d):
                continue
            repeat = d-prev<=3
            prev = d
            if repeat:
                continue
            mixed = any(other!=typ and other in ACTIONS and u in (k,"") and d in days
                        for (other,u),days in a.events.items())
            for lag in LAGS:
                t = d+lag
                if t>=a.end:
                    continue
                same = pool(d,t)
                if not same:
                    continue
                ctrl = a.controls.get((k,d))
                local = [v[1] for u,v in same.items() if u!=k and (u==ctrl if ctrl else
                         (a.grp.get(u) or u)!=g) and v[1] is not None and not dirty(u,d,t) and d not in changed[u]]
                ref = median(local) if len(local)>=(1 if ctrl else 3) else None
                cross = med(fn(d,t) for fn in others)
                buckets = {}
                if k:
                    if k in same:
                        buckets["sku"] = ([same[k]],ref)
                    siblings = [same[u] for u in by_group[g] if u!=k and u in same and d not in changed[u]]
                    if siblings:
                        buckets["group"] = (siblings,ref)
                    rest = [v for u,v in same.items() if (a.grp.get(u) or u)!=g and d not in changed[u]]
                    if len(rest)>=3:
                        buckets["rest"] = (rest,cross)
                elif len(same)>=3:
                    buckets["shop"] = (list(same.values()),cross)
                    # Для расхода всего магазина отдельно смотрим другие группы,
                    # собственный расход которых в день всплеска почти не менялся.
                    if typ in ("shop","drr","spend7","spend14","spend28","ratio7","ratio14","ratio28"):
                        moves = {}
                        for u in active.get(d,()):
                            cost = record(u,d).get("ads_expense")
                            base = med(record(u,i).get("ads_expense") for i in range(d-7,d))
                            if cost is not None and base is not None:
                                moves[u] = (cost-base,base)
                        if moves:
                            top = max(sorted(moves),key=lambda u:moves[u][0])
                            stable = [same[u] for u,(delta,base) in moves.items() if u in same
                                      and (a.grp.get(u) or u)!=(a.grp.get(top) or top)
                                      and abs(delta)<=base*.2 and d not in changed[u]]
                            if len(stable)>=3:
                                buckets["rest"] = (stable,cross)
                for scope,(values,bg) in buckets.items():
                    vals = [med(col) for col in zip(*values)]
                    confounded = mixed or dirty(k,d,t) or dirty("",d,t)
                    adjusted = vals[1]-bg if vals[1] is not None and bg is not None and not confounded else None
                    if not k and scope=="shop":
                        base = med(a.shopdays.get(i,{}).get("spend") for i in range(d-3,d))
                        now = a.shopdays.get(t,{}).get("spend")
                        vals[4] = now-base if base is not None and now is not None else None
                    sample.append([typ,k,d,lag,scope,rounded(vals[0]),rounded(adjusted),rounded(bg),
                                   *map(rounded,vals[2:]),int(confounded),a.cost.get((k,d))])
    inverse = []
    for (typ,k),dates in sorted(a.events.items()):
        if not outcomes[k] or not a.spans[typ,k]:
            continue
        for lag in LAGS[1:]:
            counts = [0]*6
            for t,(quick,slow) in outcomes[k].items():
                anchor = t-lag
                if anchor not in a.spans[typ,k] or not a.valid_range(k,anchor,t):
                    continue
                i = 0 if quick>=3 else 2 if slow>=3 else 4
                counts[i+1] += 1
                counts[i] += int(anchor in dates)
            inverse.append([typ,k,lag,*counts])
    return dict(samples=sample,reverse=inverse,coverage=a.access,
                sources={f:[iso(min(v)),len(v)] for f,v in a.sources.items() if v},
                events=[[typ,k,len(v)] for (typ,k),v in a.events.items()],
                title=a.name,others=len(others))


def family(group):
    return re.sub(r"\d+", "", compact(group))


def rounded(x):
    return round(x,3) if x is not None else None


def reference(a):
    @lru_cache(16000)
    def ref(d,t):
        if any(i in a.sales or i in a.block[""] for i in range(d-3,t+1)):
            return None
        changes = []
        for k,series in a.data.items():
            if k in a.batch or not a.valid_range(k,d-3,t):
                continue
            v = series.get(t,{}).get("disc")
            if v is None:
                continue
            base = [series.get(i,{}).get("disc") for i in range(d-3,d) if a.valid(k,i)]
            base = [z for z in base if z is not None]
            if len(base)>=2:
                changes.append(v-median(base))
        return median(changes) if len(changes)>=3 else None
    return ref


def run(db,src,run_id,x,today,cfg,cards,titles):
    db.execute("CREATE TABLE IF NOT EXISTS ml_research(run_id INTEGER, shop TEXT, data TEXT, PRIMARY KEY(run_id,shop))")
    import progress
    shops = inputs(src,x,today,cfg,cards,titles)
    n = 1+2*len(shops)          # чтение, опора по магазину, расчёт по магазину
    progress.at(1,n)
    refs = {}
    for k,(s,a) in enumerate(shops.items()):
        if compact(a.name) in ("discon","birshop"):
            refs[s] = reference(a)
        progress.at(2+k,n)
    for k,(s,a) in enumerate(shops.items()):
        other = [v for name,v in refs.items() if name!=s and compact(a.name) in ("discon","birshop")]
        report = measure(a,other)
        db.execute("INSERT OR REPLACE INTO ml_research VALUES(?,?,?)",
                   (run_id,s,json.dumps(report,ensure_ascii=False,allow_nan=False,separators=(",",":"))))
        progress.at(2+len(shops)+k,n)

def summarize(data, picked=None):
    keep = set(map(str,picked)) if picked is not None else None
    def selected(k):
        return not k or keep is None or k in keep

    grouped = defaultdict(lambda: defaultdict(list))
    for typ,k,d,lag,scope,*values in data["samples"]:
        if selected(k):
            grouped[typ,scope,lag][d].append(values)
    result = []
    for (typ,scope,lag),dates in sorted(grouped.items()):
        # Одновременное действие по нескольким объёмам не умножает число наблюдений.
        samples = [(d,*[med(col) for col in zip(*dates[d])]) for d in sorted(dates)]
        clean = [(d,z) for d,_,z,*rest in samples if z is not None]
        vals = [z for _,z in clean]
        positive = sum(v>0 for v in vals)
        n = len(vals)
        months = len({iso(d)[:7] for d,z in clean})
        half = n//2
        if n<5:
            status = "Мало сравнений"
        elif n>=12 and months>=2 and min(median(vals[:half]),median(vals[half:]))>=.3 and positive/n>=.7:
            status = "Повторяется рост"
        elif n>=12 and months>=2 and max(median(vals[:half]),median(vals[half:]))<=-.3 and positive/n<=.3:
            status = "Повторяется спад"
        else:
            status = "Наблюдение"
        def middle(i):
            return rounded(med(row[i] for row in samples))
        result.append(dict(key=typ,scope=scope,lag=lag,total=len(samples),n=n,positive=positive,
                           raw=middle(1),effect=middle(2),bg=middle(3),paid=middle(4),orders=middle(5),
                           spend=middle(6),profit=middle(7),mixed=sum(row[8]>0 for row in samples),
                           cost=middle(9),status=status,dates=[(iso(r[0]),*r[1:]) for r in samples[-12:]]))
    backward = defaultdict(list)
    for typ,k,lag,*vals in data["reverse"]:
        if selected(k):
            backward[typ,lag].append(vals)
    inverse = [[typ,lag,*map(sum,zip(*values))] for (typ,lag),values in backward.items()]
    events = defaultdict(int)
    for typ,k,n in data["events"]:
        if selected(k):
            events[typ] += n
    return dict(rows=result,reverse=inverse,events=dict(events),labels=LABEL,actions=sorted(ACTIONS),
                coverage=[[label,*data["coverage"].get(k,["—","нет истории"])] for k,label in SOURCE.items()],
                sources=data["sources"],name=data["title"],others=data["others"],lags=LAGS)


def load(db,run_id,shop,picked):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='ml_research'").fetchone():
        row = db.execute("SELECT data FROM ml_research WHERE run_id=? AND shop=?",(run_id,shop)).fetchone()
        if row:
            return summarize(json.loads(row[0]),picked)
    return {"empty":True}
