"""Последняя поставка товара: на главной («Что сделать») только товары, принятые на склад Озона
за последние 2 календарных месяца (как «Планирование» в «Поставках» 3.9.0).

Дата — последняя подтверждённая приёмка SKU в магазине по заявкам на поставку из «Статистики Ozon»
(hist_supply_order.accepted_date, иначе supply_arrival.acceptance_started_date). Не считаются отменённые,
отклонённые и просроченные заявки, SKU, которого по акту принято 0 шт, приёмка позже дня расчёта.
Продажи старого остатка и возвраты срок не продлевают — их здесь нет. Дату не установить — на главной не показываем."""
import calendar
from datetime import date

MONTHS = 2
NOT_ARRIVED = ("CANCELLED", "REJECTED_AT_SUPPLY_WAREHOUSE", "OVERDUE")

SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_supply(run_id INTEGER, shop TEXT, sku TEXT, accepted TEXT, PRIMARY KEY(run_id,shop,sku));
CREATE TABLE IF NOT EXISTS ml_supply_src(run_id INTEGER PRIMARY KEY, known INTEGER);
"""


def months_back(today, n=MONTHS):
    """Тот же день n календарных месяцев назад (11.12 − 2 → 11.10; 30.04 − 2 → 28.02)."""
    y, m = today.year, today.month-int(n)
    while m <= 0:
        m += 12
        y -= 1
    return date(y, m, min(today.day, calendar.monthrange(y, m)[1]))


def _columns(src, table):
    return {r[1] for r in src.execute("PRAGMA table_info("+table+")")}


def last_acceptance(src, today):
    """{(shop, sku): "ГГГГ-ММ-ДД"} по всем магазинам; таблиц заявок нет — None."""
    oc, ic = _columns(src, "hist_supply_order"), _columns(src, "hist_supply_order_item")
    if not {"shop", "order_id", "supply_id"} <= oc or not {"shop", "order_id", "supply_id", "sku"} <= ic:
        return None
    t = str(today)
    bad = ",".join("?"*len(NOT_ARRIVED))
    cond, args = [], []
    for col in ("state", "supply_state"):
        if col in oc:
            cond.append(f"COALESCE(o.{col}, '') NOT IN ({bad})")
            args += NOT_ARRIVED
    if "qty_accepted" in ic:
        cond.append("(i.qty_accepted IS NULL OR i.qty_accepted > 0)")
    out = {}
    if "accepted_date" in oc:
        for shop, sku, d in src.execute(
                "SELECT i.shop, i.sku, MAX(substr(o.accepted_date, 1, 10)) FROM hist_supply_order o "
                "JOIN hist_supply_order_item i ON i.shop = o.shop AND i.order_id = o.order_id AND i.supply_id = o.supply_id "
                "WHERE "+" AND ".join(cond+["o.accepted_date IS NOT NULL", "substr(o.accepted_date, 1, 10) <= ?"])+
                " GROUP BY i.shop, i.sku", args+[t]):
            if d:
                out[(str(shop), str(sku))] = d
    ac = _columns(src, "supply_arrival")
    if {"shop", "sku", "acceptance_started_date"} <= ac:
        st = f"AND COALESCE(a.state, '') NOT IN ({bad}) " if "state" in ac else ""
        # Приёмка началась, но по акту принято 0 шт — такая поставка не считается.
        zero = ("AND NOT EXISTS (SELECT 1 FROM hist_supply_order_item i WHERE i.shop = a.shop AND i.order_id = a.order_id "
                "AND i.supply_id = a.supply_id AND i.sku = a.sku AND i.qty_accepted = 0) "
                if "qty_accepted" in ic and {"order_id", "supply_id"} <= ac else "")
        for shop, sku, d in src.execute(
                "SELECT a.shop, a.sku, MAX(substr(a.acceptance_started_date, 1, 10)) FROM supply_arrival a "
                "WHERE a.acceptance_started_date IS NOT NULL AND substr(a.acceptance_started_date, 1, 10) <= ? "
                + st + zero + "GROUP BY a.shop, a.sku", [t]+(list(NOT_ARRIVED) if st else [])):
            k = (str(shop), str(sku))
            if d and d > out.get(k, ""):
                out[k] = d
    return out


def save(db, src, run, today):
    db.executescript(SCHEMA)
    acc = last_acceptance(src, today)
    db.execute("INSERT OR REPLACE INTO ml_supply_src VALUES(?,?)", (run, int(acc is not None)))
    db.executemany("INSERT OR REPLACE INTO ml_supply VALUES(?,?,?,?)",
                   [(run, s, k, d) for (s, k), d in (acc or {}).items()])


def split(db, run, shop, skus, today, months=MONTHS):
    """Кого показывать на главной: (видимые SKU, скрытые [{sku, last}], заявки известны, граница «ГГГГ-ММ-ДД»).
    Видим, если последняя приёмка не раньше того же дня 2 месяца назад (на 11.12: 11.10 — виден, 10.10 — нет)."""
    db.executescript(SCHEMA)
    cut = str(months_back(today, months))
    row = db.execute("SELECT known FROM ml_supply_src WHERE run_id=?", (run,)).fetchone()
    last = {str(k): d for k, d in db.execute("SELECT sku,accepted FROM ml_supply WHERE run_id=? AND shop=?", (run, shop))}
    keep, hidden = [], []
    for k in skus:
        d = last.get(str(k))
        if d and d >= cut:
            keep.append(k)
        else:
            hidden.append(dict(sku=str(k), last=d))
    return keep, hidden, bool(row and row[0]), cut
