"""Режим «Что сделать»: рычаги продавца, «что если» по модели объяснения, уверенность по «до и после», уроки партий.

Модель объяснения видит фон Озона того же дня, поэтому «что если» — оценка связи при неизменном фоне,
а не прогноз. Рычаги — то, что продавец меняет сам; фон — то, что от него не зависит."""
import json

import numpy as np
import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_advice(run_id INTEGER,shop TEXT,sku TEXT,day TEXT,data TEXT,PRIMARY KEY(run_id,shop,sku));
CREATE TABLE IF NOT EXISTS ml_batches(run_id INTEGER,shop TEXT,grp TEXT,category TEXT,start TEXT,ratio REAL,
 presale_days REAL,disc REAL,units REAL,PRIMARY KEY(run_id,shop,grp));
"""
# Рейтинг магазина — рычаг: продавец поднимает его сервисом, сроками и ответами на отзывы.
LEVERS = {
    "price": ["price", "delta", "ratio", "old_ratio", "min_ratio", "idx_ozon_value_eod", "idx_external_value_eod",
              "color_index_eod", "comp_ozon_gap", "comp_external_gap", "comp_wb_gap", "promo_ratio",
              "pricing_strategy", "vol_down_gap", "vol_up_gap"],
    "actions": ["ozon_actions", "action_days", "boost", "auto_action_enabled_eod", "action_share", "before_action",
                "presale_days", "elastic_boost", "seller_actions_count_eod"],
    "ads": ["ads_expense_cpc", "ads_expense_cpo", "drr_total", "ads_expense"],
    "stock": ["stock_available", "stock_clusters", "local_index"],
    "card": ["content_rating", "product_rating", "product_reviews", "product_reviews_new"],
    "shop": ["shop_review_avg"],
    # Не рычаг и не фон: жизнь партии, отдельный раздел объяснения. Советов по нему нет.
    "batch": ["age"],
}
LEVER_NAMES = {"price": "Цена и индекс цены", "actions": "Акции Озона", "ads": "Реклама",
               "stock": "Остатки и кластеры", "card": "Карточка и отзывы", "shop": "Рейтинг магазина",
               "batch": "Жизнь партии"}
KIND = {c: k for k, cols in LEVERS.items() for c in cols}
PRICE_STEPS = (.9, .95, .97, 1.03, 1.05, 1.1)
MIN_GAIN = .3
MIN_BATCHES = 4
BATCH_DAYS = 7
TOP = 5


def kind(feature):
    """Группа рычага или «background» для всего, на что продавец не влияет."""
    return KIND.get(feature, "background")


def split(items):
    """Список важности → рычаги и фон, уровень товара (SKU, магазин) уже исключён."""
    levers = [dict(i, lever=kind(i["feature"])) for i in items if kind(i["feature"]) not in ("background", "batch")]
    rest = [i for i in items if kind(i["feature"]) == "background"]
    return levers, rest


def nearest_color(hist, idx):
    h = hist.dropna(subset=["idx_ozon_value_eod", "color_index_eod"])
    if h.empty or pd.isna(idx):
        return None
    return h.color_index_eod.iloc[int(np.argmin((h.idx_ozon_value_eod-idx).abs().to_numpy()))]


def reprice(row, m, hist):
    """Строка с ценой продавца × m: индексы и отношения к цене меняются вместе с ценой."""
    r = row.copy()
    for c in ("price", "ratio", "idx_ozon_value_eod", "idx_external_value_eod"):
        if c in r:
            r[c] = r[c]*m
    for c in ("old_ratio", "min_ratio"):
        if c in r:
            r[c] = r[c]/m
    for c in ("delta", "comp_ozon_gap", "comp_external_gap", "comp_wb_gap"):
        if c in r:
            r[c] = 100*((1+r[c]/100)*m-1)
    if "color_index_eod" in r and "idx_ozon_value_eod" in r:
        color = nearest_color(hist, r["idx_ozon_value_eod"].iloc[0])
        if color is not None:
            r["color_index_eod"] = pd.Categorical([color], categories=row["color_index_eod"].cat.categories)
    return r


def where(values, hist, train):
    """Где новые значения: в опыте товара, только в опыте модели или вне опыта."""
    place = "product"
    for c, v in values.items():
        if v is None or pd.isna(v) or c not in hist or isinstance(hist[c].dtype, pd.CategoricalDtype):
            continue
        h, t = hist[c].dropna(), train[c].dropna()
        if len(h) and h.min()-1e-9 <= v <= h.max()+1e-9:
            continue
        if len(t) and t.min()-1e-9 <= v <= t.max()+1e-9:
            place = "model"
        else:
            return "none"
    return place


def typical(hist, train, col, mask_hist, mask_train):
    v = hist.loc[mask_hist, col].dropna()
    if not len(v):
        v = train.loc[mask_train, col].dropna()
    return float(v.median()) if len(v) else None


def lever_rows(row, hist, train, cols):
    """Сценарии по рычагам, кроме цены: (рычаг, ключ, название, новые значения)."""
    have = lambda c: c in cols and c in row and pd.notna(row[c].iloc[0]) and train[c].nunique() > 1
    out = []
    if have("ozon_actions"):
        now = float(row.ozon_actions.iloc[0])
        on = now <= 0
        mh, mt = (hist.ozon_actions > 0, train.ozon_actions > 0) if on else (hist.ozon_actions <= 0, train.ozon_actions <= 0)
        new = {}
        for c in LEVERS["actions"]:
            if c in cols and c in train and c not in ("before_action", "presale_days", "seller_actions_count_eod"):
                v = typical(hist, train, c, mh, mt)
                if v is not None:
                    new[c] = v
        if new:
            out.append(("actions", "action_in" if on else "action_out",
                        "Войти в акцию Озона" if on else "Выйти из акций Озона", new))
    ads = [c for c in LEVERS["ads"] if have(c)]
    for m in (0, .5, 1.5, 2):
        if ads and any(row[c].iloc[0] for c in ads):
            title = "Отключить рекламу" if m == 0 else ("Реклама × " + str(m).replace(".", ","))
            out.append(("ads", "ads_up" if m > 1 else "ads_down", title, {c: float(row[c].iloc[0])*m for c in ads}))
    stock = {}
    if have("stock_available") and hist.stock_available.notna().any():
        top = float(hist.stock_available.quantile(.9))
        if top > row.stock_available.iloc[0]:
            stock["stock_available"] = top
    for c in ("stock_clusters", "local_index"):
        if have(c) and hist[c].notna().any() and hist[c].max() > row[c].iloc[0]:
            stock[c] = float(hist[c].max())
    if stock:
        out.append(("stock", "stock", "Пополнить остатки и кластеры до обычного максимума", stock))
    if have("product_rating"):
        out.append(("card", "reviews", "Оценка товара +0,1", {"product_rating": min(5., float(row.product_rating.iloc[0])+.1)}))
    if have("product_reviews"):
        out.append(("card", "reviews", "Отзывов на 20% больше", {"product_reviews": float(row.product_reviews.iloc[0])*1.2}))
    if have("content_rating"):
        out.append(("card", "content", "Контент-рейтинг +5", {"content_rating": min(100., float(row.content_rating.iloc[0])+5)}))
    if have("shop_review_avg"):
        for step in (.05, .1):
            out.append(("shop", "shop", "Рейтинг магазина +" + str(step).replace(".", ","),
                        {"shop_review_avg": min(5., float(row.shop_review_avg.iloc[0])+step)}))
    return out


def scenarios(model, xe, cols):
    """«Что если» на последней строке каждого товара: цена по шагам и остальные рычаги."""
    out = []
    for (s, k), hist in xe.groupby([xe.shop.astype(str), xe.sku.astype(str)], observed=True):
        hist = hist.sort_values("day")
        row = hist.iloc[[-1]].copy()
        p0 = float(model.predict(row)[0])
        price = row.price.iloc[0] if "price" in row else np.nan
        steps = []
        if "price" in cols and pd.notna(price) and price > 0:
            for m in PRICE_STEPS:
                r = reprice(row, m, hist)
                d = float(model.predict(r)[0])
                changed = {c: r[c].iloc[0] for c in ("idx_ozon_value_eod", "idx_external_value_eod", "comp_ozon_gap")
                           if c in r and pd.notna(r[c].iloc[0])} or {"price": r.price.iloc[0]}
                steps.append(dict(m=m, price=float(price*m), disc=d, delta=d-p0,
                                  buyer=float(price*m*(1-d/100)), place=where(changed, hist, xe)))
        cover = {c: int(hist[c].notna().sum()) for c in ("price", "idx_ozon_value_eod") if c in hist}
        levers = []
        for lever, key, title, new in lever_rows(row, hist, xe, cols):
            r = row.copy()
            for c, v in new.items():
                r[c] = v
            d = float(model.predict(r)[0])
            levers.append(dict(lever=lever, key=key, title=title, disc=d, delta=d-p0, place=where(new, hist, xe),
                               days=min(int(hist[c].notna().sum()) for c in new),
                               changes={c: [None if pd.isna(row[c].iloc[0]) else float(row[c].iloc[0]), float(v)]
                                        for c, v in new.items()}))
        last = hist.iloc[-1]
        out.append((s, k, str(last.day.date()), dict(
            day=str(last.day.date()), actual=float(last.target), pred=p0,
            background=None if pd.isna(last.background) else float(last.background),
            price=None if pd.isna(price) else float(price),
            buyer=None if pd.isna(price) else float(price*(1-p0/100)), steps=steps, levers=levers,
            history=int(len(hist)), cover=cover if "price" in cols and pd.notna(price) else {})))
    return out


def save(db, run, rows):
    db.executescript(SCHEMA)
    db.executemany("INSERT OR REPLACE INTO ml_advice VALUES(?,?,?,?,?)",
                   [(run, s, k, d, json.dumps(v, ensure_ascii=False)) for s, k, d, v in rows])


def batches(db, run, x, today):
    """Партии: цена на старте акции к первой цене, дни продаж до акции, скидка первых 7 дней акции."""
    db.executescript(SCHEMA)
    end = pd.Timestamp(today)
    b = x[x.target.notna() & (x.day < end) & x.batch_start.notna() & x.batch_category.notna() & x.age.notna()]
    out = []
    for (s, g), part in b.groupby([b.shop.astype(str), b.group_key.astype(str)], observed=True):
        if part.age.max() < BATCH_DAYS-1:
            continue
        first = part[part.age < BATCH_DAYS]
        if first.empty or not first.units.sum():
            continue
        w = first.units
        ratio = first.ratio.where(first.ratio.notna())
        out.append((run, s, g, str(part.batch_category.iloc[0]), str(pd.Timestamp(part.batch_start.iloc[0]).date()),
                    float(np.average(ratio.dropna(), weights=w[ratio.notna()])) if ratio.notna().any() else None,
                    float(part.presale_days.dropna().iloc[0]) if part.presale_days.notna().any() else None,
                    float(np.average(first.target, weights=w)), float(w.sum())))
    db.executemany("INSERT OR REPLACE INTO ml_batches VALUES(?,?,?,?,?,?,?,?,?)", out)


def lessons(rows):
    """По категории с ≥4 партиями: лучшая и худшая половины по скидке первых 7 дней акции."""
    df = pd.DataFrame(rows, columns=["grp", "category", "start", "ratio", "presale_days", "disc", "units"])
    out = []
    for cat, part in df.groupby("category", sort=True):
        item = dict(category=cat, batches=int(len(part)), enough=int(len(part) >= MIN_BATCHES))
        if len(part) >= MIN_BATCHES:
            part = part.sort_values("disc", ascending=False)
            half = len(part)//2
            best, worst = part.iloc[:half], part.iloc[-half:]
            med = lambda p, c: None if p[c].isna().all() else float(p[c].median())
            item.update({k+"_"+c: med(p, c) for k, p in (("best", best), ("worst", worst))
                         for c in ("disc", "ratio", "presale_days")})
            tips = []
            if item["best_ratio"] is not None and item["worst_ratio"] is not None and \
                    abs(item["best_ratio"]-item["worst_ratio"]) >= .02:
                tips.append("Цена на старте акции к первой цене: в лучших партиях " + f"{item['best_ratio']:.2f}" +
                            ", в худших " + f"{item['worst_ratio']:.2f}" + " — " +
                            ("ниже" if item["best_ratio"] < item["worst_ratio"] else "выше") +
                            " стартовая цена была связана с большей скидкой.")
            if item["best_presale_days"] is not None and item["worst_presale_days"] is not None and \
                    item["best_presale_days"] != item["worst_presale_days"]:
                tips.append("Дней продаж до входа в акцию: в лучших " + f"{item['best_presale_days']:g}" +
                            ", в худших " + f"{item['worst_presale_days']:g}" + " — " +
                            ("раньше" if item["best_presale_days"] < item["worst_presale_days"] else "позже") +
                            " вход был связан с большей скидкой.")
            item["tips"] = tips or ["Цена на старте и срок входа в акцию у лучших и худших партий почти одинаковые."]
        out.append(item)
    return out


# Сценарий → тип события «до и после» и знак: какой знак эффекта события подтверждает сценарий.
def event_for(lever, key, m=None):
    if lever == "price":
        return ("price_down", 1) if m < 1 else ("price_up", 1)
    if lever == "actions":
        return key, 1
    if lever == "ads":
        return key, 1
    if lever == "card" and key == "reviews":
        return "reviews", 1
    if lever == "stock":
        return "stock_low", -1
    return None, 1


def check(delta, place, kind_, sign, own, pooled, names):
    """Уверенность: высокая — знак совпадает с ≥5 чистыми случаями и случаи согласны между собой (≥70% за);
    средняя — совпадает, случаев 3–4; низкая — только модель, расхождение, разнобой случаев или вне опыта товара."""
    if kind_ is None:
        return "low", "Событий для проверки нет — только оценка модели."
    use, where_ = own.get(kind_), "этого товара"
    if not use or use["cases"] < 5:
        if pooled.get(kind_) and pooled[kind_]["cases"] > (use["cases"] if use else 0):
            use, where_ = pooled[kind_], "всех товаров на карточке"
    if not use or not use["cases"]:
        return "low", "Чистых случаев «" + names(kind_) + "» нет — только оценка модели."
    med = use["median"]*sign
    agree = (med > 0) == (delta > 0) and abs(med) > 1e-9
    up = (delta > 0) == (sign > 0)
    pro = use.get("pos" if up else "neg", use["cases"])
    con = use.get("neg" if up else "pos", 0)
    text = "«" + names(kind_) + "» у " + where_ + " было связано с изменением скидки на " + \
           ("+" if use["median"] > 0 else "") + f"{use['median']:.1f}".replace(".", ",") + \
           " п. п. (медиана, " + str(use["cases"]) + " чист. случ.: за " + str(pro) + ", против " + str(con) + ")"
    if not agree:
        return "low", text + " — расходится с моделью."
    if pro < AGREE*use["cases"]:
        return "low", text + " — случаи противоречат друг другу."
    if use["cases"] < MIN_CASES:
        return "low", text + " — случаев мало, нужно не меньше " + str(MIN_CASES) + "."
    if place != "product":
        return "low", text + ", но такого значения у товара не было."
    return ("high" if use["cases"] >= 5 else "medium"), text + "."


RANK = {"high": 0, "medium": 1, "low": 2}
AGREE = .7
MIN_CASES = 3   # по 1–2 случаям выводов не делаем
MIN_LEVER_DAYS = 28
KEEP = {"actions": {"action_out": "Не выходить из акций Озона"}, "ads": {"ads_down": "Не сокращать рекламу"}}


def pct(m):
    return f"{abs(m-1)*100:g}".replace(".", ",") + "%"


def rating_check(db, run):
    """Ошибка проверки по неделям с рейтингом магазина и без него (None — рейтинг не проверялся)."""
    try:
        r = db.execute("SELECT mae,no_rating FROM ml_metrics WHERE run_id=?", (run,)).fetchone()
    except Exception:
        return None
    return None if not r or r[1] is None else dict(mae=float(r[0]), no_rating=float(r[1]))


def fmt(v):
    return f"{v:.2f}".replace(".", ",")


def judge(rec, days, history, rating):
    """Понижает до гипотезы совет без данных: мало дней со значением рычага или рейтинг не подтверждён проверкой."""
    if days is not None and days < MIN_LEVER_DAYS:
        rec["confidence"] = "low"
        rec["why"] = "Мало данных: значение есть " + str(days) + " дн. из " + str(history) + \
                     ", нужно " + str(MIN_LEVER_DAYS) + ". " + rec["why"]
    if rec["lever"] == "shop":
        if rating is None:
            rec["confidence"] = "low"
            rec["why"] += " Проверки рейтинга по неделям нет."
        elif rating["no_rating"] <= rating["mae"]:
            rec["confidence"] = "low"
            rec["why"] += " На проверке по неделям без рейтинга ошибка " + fmt(rating["no_rating"]) + \
                          " п. п., с ним " + fmt(rating["mae"]) + " — связь не подтверждается."
        else:
            rec["why"] += " Проверка по неделям: с рейтингом ошибка " + fmt(rating["mae"]) + ", без него " + \
                          fmt(rating["no_rating"]) + " п. п."
    return rec


def advise(db, run, shop, picked, summary, event_name, cases):
    """Советы по выбранным товарам на одной карточке и уроки партий магазина.
    Совет — только при уверенности высокой или средней; остальное — гипотезы для проверки."""
    db.executescript(SCHEMA)
    rows = {r[0]: json.loads(r[1]) for r in db.execute("SELECT sku,data FROM ml_advice WHERE run_id=? AND shop=?", (run, shop))}
    mine = sorted(rows) if picked is None else [k for k in picked if k in rows]
    clean = [c for c in cases if c["status"] == "чистое"]
    pooled = {e["type"]: e for e in summary(clean)}
    rating = rating_check(db, run)
    products = []
    for k in mine:
        a = rows[k]
        history = a.get("history", 0)
        own = {e["type"]: e for e in summary([c for c in clean if c["sku"] == k])}
        recs, quiet = [], []
        steps = a["steps"]
        price_days = a.get("cover", {}).get("price")
        if steps:
            best = max(steps, key=lambda s: s["delta"])
            if best["delta"] >= MIN_GAIN and best["place"] != "none":
                ev, sign = event_for("price", None, best["m"])
                conf, why = check(best["delta"], best["place"], ev, sign, own, pooled, event_name)
                recs.append(judge(dict(lever="price", title=("Снизить" if best["m"] < 1 else "Поднять") + " цену на " + pct(best["m"]) +
                                       " (до " + f"{best['price']:,.0f}".replace(",", " ") + " ₽)", disc=best["disc"],
                                       delta=best["delta"], buyer=best["buyer"], confidence=conf, why=why, place=best["place"], m=best["m"]),
                                  price_days, history, rating))
            ups = []
            for s in sorted((s for s in steps if s["m"] > 1), key=lambda s: s["m"]):
                if s["delta"] <= -MIN_GAIN or s["place"] == "none":
                    break      # меньший шаг уже снижает скидку — больший не советуем
                ups.append(s)
            if ups:
                up = max(ups, key=lambda s: s["m"])
                recs.append(judge(dict(lever="price", title="Цену можно поднять на " + pct(up["m"]) + ": скидка Озона почти не меняется",
                                       disc=up["disc"], delta=up["delta"], buyer=up["buyer"], confidence="low",
                                       why="Модель не видит заметного снижения скидки при такой цене. Проверьте на одном товаре.",
                                       place=up["place"], info=1, m=up["m"]), price_days, history, rating))
            if all(abs(s["delta"]) < MIN_GAIN for s in steps):
                quiet.append("price")
        by = {}
        for s in a["levers"]:
            by.setdefault(s["lever"], []).append(s)
        for lever, items in by.items():
            best = max(items, key=lambda s: s["delta"])
            if best["delta"] >= MIN_GAIN and best["place"] != "none":
                ev, sign = event_for(lever, best["key"])
                conf, why = check(best["delta"], best["place"], ev, sign, own, pooled, event_name)
                recs.append(judge(dict(lever=lever, title=best["title"], disc=best["disc"], delta=best["delta"],
                                       confidence=conf, why=why, place=best["place"]), best.get("days"), history, rating))
            elif all(abs(s["delta"]) < MIN_GAIN for s in items):
                quiet.append(lever)
            # Если сокращение рычага заметно снижает скидку — совет «не трогать».
            worst = min(items, key=lambda s: s["delta"])
            if lever in KEEP and worst["key"] in KEEP[lever] and worst["delta"] <= -MIN_GAIN and worst["place"] != "none":
                ev, sign = event_for(lever, worst["key"])
                conf, why = check(worst["delta"], worst["place"], ev, sign, own, pooled, event_name)
                recs.append(judge(dict(lever=lever, title=KEEP[lever][worst["key"]], disc=a["pred"], delta=-worst["delta"],
                                       confidence=conf, why=why, place=worst["place"], keep=1), worst.get("days"), history, rating))
        recs.sort(key=lambda r: (r.get("info", 0), RANK[r["confidence"]], -r["delta"]))
        sure = [r for r in recs if r["confidence"] != "low"]
        ideas = [r for r in recs if r["confidence"] == "low"]
        products.append(dict(sku=k, day=a["day"], actual=a["actual"], pred=a["pred"], background=a["background"],
                             price=a["price"], buyer=a["buyer"], steps=steps, levers=a["levers"], recs=sure[:TOP],
                             ideas=ideas[:TOP], history=history, cover=a.get("cover", {}),
                             quiet=[LEVER_NAMES[q] for q in quiet]))
    brows = [tuple(r) for r in db.execute("""SELECT grp,category,start,ratio,presale_days,disc,units FROM ml_batches
                                              WHERE run_id=? AND shop=?""", (run, shop))]
    return dict(products=products, batches=lessons(brows), lever_names=LEVER_NAMES, min_gain=MIN_GAIN,
                min_batches=MIN_BATCHES, batch_days=BATCH_DAYS, min_lever_days=MIN_LEVER_DAYS, rating=rating,
                demand=0)
