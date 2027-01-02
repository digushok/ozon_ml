"""Кто платит скидку и что остаётся продавцу (с 1.0.0).

По начислениям Озона (hist_accrual): покупатель платит sale_price, скидку Озон возмещает продавцу баллами (bonus)
и партнёрскими программами (coinvestment). Возмещённая доля = (bonus + coinvestment) / (цена продавца − оплата
покупателя). Отсюда же комиссия и логистика за штуку — чтобы рядом с советом «изменить цену» было видно, сколько
продавец получит. Только прошлые начисления; в признаки моделей ничего отсюда не входит."""
import json
from statistics import median

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_money(run_id INTEGER,shop TEXT,sku TEXT,data TEXT,PRIMARY KEY(run_id,shop,sku));
"""
DAYS = 90
MIN_UNITS = 5        # продаж с начислением, чтобы показывать доли по товару
MIN_CHANGES = 3      # смен цены, чтобы говорить о заказах
FULL = 97.           # от стольких процентов скидка возмещена полностью (округления)

# Только отправления с одной штукой: у нескольких неясно, за штуку или за строку указана цена покупателя.
# Продажа с возвратом даёт вторую строку sale_price — такое отправление не берётся.
UNITS = """
WITH a AS (
 SELECT shop,unit_number,sku,
  sum(CASE WHEN kind='sale_price' THEN 1 ELSE 0 END) sales,
  max(CASE WHEN kind='sale_price' THEN quantity END) q,
  max(CASE WHEN kind='sale_price' THEN date_msk END) day,
  sum(CASE WHEN kind='sale_price' THEN amount ELSE 0 END) sale,
  sum(CASE WHEN kind IN ('bonus','coinvestment') THEN amount ELSE 0 END) back,
  sum(CASE WHEN kind='commission' THEN amount END) commission,
  sum(CASE WHEN kind='sale_commission' THEN amount END) sale_commission,
  sum(CASE WHEN kind='delivery_total' THEN amount END) delivery,
  sum(CASE WHEN kind='delivery_service' THEN amount END) services
 FROM hist_accrual WHERE date_msk<? AND unit_number IS NOT NULL AND sku IS NOT NULL
 GROUP BY shop,unit_number,sku)
SELECT a.shop,a.sku,a.sale,a.back,coalesce(a.commission,a.sale_commission) commission,
 coalesce(a.delivery,a.services) delivery,i.price,i.customer_price paid
FROM a JOIN hist_posting_item i ON i.shop=a.shop AND i.posting_number=a.unit_number AND i.sku=a.sku
WHERE i.scheme='FBO' AND i.quantity=1 AND a.sales=1 AND a.q=1 AND a.sale>0 AND a.day>=?
 AND i.price>0 AND i.customer_price>0
"""


def economy(part):
    """Доля скидки, возмещённая Озоном, комиссия от цены и логистика за штуку."""
    disc = part.price-part.paid
    gap = float(disc.sum())
    revenue = part.sale+part.back
    com = part.commission.notna() & (revenue > 0)
    log_ = part.delivery.dropna()
    return dict(units=int(len(part)), price=float(part.price.mean()), paid=float(part.paid.mean()), disc=float(disc.mean()),
                back=float(part.back.mean()), share=100*float(part.back.sum())/gap if gap > 0 else None,
                commission=-100*float(part.commission[com].sum())/float(revenue[com].sum()) if com.any() else None,
                logistics=-float(log_.mean()) if len(log_) else None)


def costs(src):
    """Себестоимость: по ценам поставок (Статистика 2.20.0+), иначе вписанная вручную, иначе из кабинета."""
    out = {}
    for table in ("dim_cost_cabinet", "dim_cost", "dim_cost_lot"):
        try:
            for s, k, v in src.execute("SELECT shop,sku,cost FROM "+table+" WHERE cost>0"):
                out[(str(s), str(k))] = float(v)
        except Exception:
            pass
    return out


def run(db, src, run_id, today):
    db.executescript(SCHEMA)
    since = str((pd.Timestamp(today)-pd.Timedelta(days=DAYS)).date())
    if not src.execute("SELECT 1 FROM sqlite_master WHERE name='hist_accrual'").fetchone():
        return
    x = pd.read_sql_query(UNITS, src, params=[str(today), since])
    if x.empty:
        return
    for c in ("sale", "back", "commission", "delivery", "price", "paid"):
        x[c] = pd.to_numeric(x[c], errors="coerce")
    x["shop"], x["sku"] = x.shop.astype(str), x.sku.astype("int64").astype(str)
    cost = costs(src)
    rows = [(run_id, s, "", json.dumps(economy(p))) for s, p in x.groupby("shop")]
    rows += [(run_id, s, k, json.dumps(dict(economy(p), cost=cost.get((s, k))))) for (s, k), p in x.groupby(["shop", "sku"])]
    db.executemany("INSERT OR REPLACE INTO ml_money VALUES(?,?,?,?)", rows)


def receive(e, price, disc):
    """Сколько продавец получит за штуку после комиссии и логистики. Скидку сверх возмещения платит он сам."""
    share = 100. if e["share"] is None or e["share"] >= FULL else max(0., e["share"])
    return price*(1-disc/100*(1-share/100))*(1-(e["commission"] or 0)/100)-(e["logistics"] or 0)


def compare(e, p0, d0, p1, d1):
    """Было и станет за штуку и на сколько больше (меньше) заказов нужно, чтобы заработать столько же.
    Себестоимость неизвестна — считаем от того, что начислит Озон, и говорим об этом."""
    a, b = receive(e, p0, d0), receive(e, p1, d1)
    cost = e.get("cost")
    base, new = (a-cost, b-cost) if cost else (a, b)
    need = 100*(base/new-1) if base > 0 and new > 0 else None
    return dict(now=a, then=b, change=b-a, profit=new if cost else None, need=need, by_cost=bool(cost))


def order_history(db, run_id, shop, sku):
    """Заказы за сутки после смены цены к суткам до: свои случаи товара, если их 3 и больше, иначе весь магазин."""
    try:
        row = db.execute("SELECT data FROM ml_price WHERE run_id=? AND shop=?", (run_id, shop)).fetchone()
    except Exception:
        return {}
    events = [e for e in (json.loads(row[0])["events"] if row else [])
              if e.get("orders_pct") is not None and not (e.get("sale") or e.get("skip") or e.get("no_stock") or e.get("incomplete"))]
    out = {}
    for side, sign in (("down", -1), ("up", 1)):
        every = [e for e in events if e["step"]*sign > 0]
        mine = [e for e in every if str(e["sku"]) == sku]
        use, own = (mine, True) if len(mine) >= MIN_CHANGES else (every, False)
        if len(use) >= MIN_CHANGES:
            out[side] = dict(orders=float(median(e["orders_pct"] for e in use)), step=float(median(e["step"] for e in use)),
                             cases=len(use), own=own)
    return out


def attach(db, run_id, shop, out):
    """Дополняет ответ «Что сделать»: деньги за штуку у цен и советов по цене, кто платит скидку."""
    db.executescript(SCHEMA)
    data = {r[0]: json.loads(r[1]) for r in db.execute("SELECT sku,data FROM ml_money WHERE run_id=? AND shop=?", (run_id, shop))}
    out["money_days"], out["money_min"] = DAYS, MIN_UNITS
    whole = data.get("")
    out["money"] = whole if whole and whole["units"] >= MIN_UNITS else None
    for p in out["products"]:
        e = data.get(p["sku"])
        e = e if e and e["units"] >= MIN_UNITS and e["commission"] is not None else None
        p["money"], p["orders"] = e, order_history(db, run_id, shop, p["sku"])
        if e and p["price"]:
            p["money"] = dict(e, now=receive(e, p["price"], p["pred"]))
            for s in p["steps"]:
                s["money"] = compare(e, p["price"], p["pred"], s["price"], s["disc"])
        for r in p["recs"]+p["ideas"]:
            if r["lever"] == "price" and r.get("m"):
                r["money"] = next((s.get("money") for s in p["steps"] if s["m"] == r["m"]), None)
                r["orders"] = p["orders"].get("down" if r["m"] < 1 else "up")
    return out
