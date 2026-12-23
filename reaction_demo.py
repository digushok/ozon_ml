"""Вымышленные партии для демо и тестов «Реакции на цену»: спрос задан формулой с известными числами TRUE."""
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta

import numpy as np

import reaction

NAMES = {"D": "Discon", "B": "birshop"}
SHOWN = {"D": "Северный", "B": "Южный"}          # в демо — под этими магазинами
TRUE = dict(eps=.6, b=1.8, keep=.6)               # общий спрос, переход, остаток заказов кластера без своего товара
ADD = {"D": {}, "B": {"128 ГБ": 2.6}}             # у birshop 128 ГБ зависит от своей цены сильнее остальных
VOLUMES = (("32 ГБ", 1899, .12), ("64 ГБ", 2199, .2), ("128 ГБ", 2549, .32), ("256 ГБ", 3099, .2), ("512 ГБ", 3599, .16))
CLUSTERS = (("Москва", .4), ("Екатеринбург", .25), ("Казань", .2), ("Самара", .15))
GROWTH = (1, 1.6, 1.3, 1.15, 1.05, 1, .95, .92, .9, .9, .9, .9, .9, .9, .9, .9, .9, .9, .9, .9, .9)
# магазин, группа, сколько дней назад старт, спрос первого дня, дней продаж
BATCHES = (("D", "9микро", 62, 150, 13), ("D", "10микро", 48, 160, 13), ("D", "11микро", 34, 150, 11),
           ("D", "12микро", 19, 140, 13), ("B", "3сд", 60, 70, 12), ("B", "4сд", 46, 80, 12),
           ("B", "6сд", 28, 150, 12), ("B", "7сд", 9, 160, 9))


def fill(db, today, true=TRUE, add=ADD, batches=BATCHES, seed=5):
    import demo
    db.executescript(demo.SCHEMA)
    rng = np.random.default_rng(seed)
    epoch, end = datetime(1970, 1, 1), reaction.day_no(today)
    db.execute("""CREATE TABLE IF NOT EXISTS snap_stock_cluster(shop TEXT,date_msk TEXT,sku INTEGER,cluster_id INTEGER,
                  warehouse_id INTEGER,cluster_name TEXT,available INTEGER)""")
    posts, items, stock, mart = [], [], [], []
    n = 0
    for g, (shop, key, ago, level, days) in enumerate(batches):
        start = end-ago
        db.execute("INSERT INTO discount_batch(shop,group_key,start_date) VALUES(?,?,?)",
                   (shop, key, str((epoch+timedelta(days=start)).date())))
        skus = [1000+g*10+i for i in range(len(VOLUMES))]
        db.executemany("INSERT INTO sku_groups(shop,sku,group_key,source) VALUES(?,?,?,'manual')", [(shop, s, key) for s in skus])
        price = np.array([p for _, p, _ in VOLUMES], float)
        rate = level*np.array([w for *_, w in VOLUMES])
        out = {(int(rng.integers(0, len(VOLUMES))), c): int(rng.integers(4, 8)) for c, _ in CLUSTERS[1:]}    # где товар кончится
        for d in range(days):
            day = start+d
            if day >= end:
                break
            rate = rate*GROWTH[d]
            moves = {int(h): int(rng.integers(0, len(VOLUMES))) for h in rng.choice(range(9, 21), 1+d % 2, replace=False)} if d else {}
            date = str((epoch+timedelta(days=day)).date())
            for i, s in enumerate(skus):
                for c, _ in CLUSTERS:
                    has = day-start < out.get((i, c), 99)
                    stock.append((shop, date, s, 1, 1, c, 50 if has else 0))
                mart.append((shop, s, date, 200.))
            for h in range(24):
                if h in moves:
                    m = np.ones(len(VOLUMES))
                    i = moves[h]
                    new = round(price[i]*rng.choice([.85, .9, 1.1, 1.18]))
                    m[i] = new/price[i]
                    rate = rate*reaction.multipliers(rate[None, :], m, np.array([true["eps"]]), 
                                                       true["b"]+np.array([[add[shop].get(v, 0) for v, *_ in VOLUMES]]))[0]
                    price[i] = new
                for i, s in enumerate(skus):
                    for c, w in CLUSTERS:
                        k = true["keep"] if day-start >= out.get((i, c), 99) else 1
                        for minute in rng.integers(0, 60, rng.poisson(rate[i]*reaction.PROFILE[h]*w*k)):
                            n += 1
                            at = epoch+timedelta(days=int(day), hours=h-3, minutes=int(minute))
                            no = "%08d-0001-1" % n
                            posts.append((shop, no, "Москва", c))
                            items.append((shop, no, no[:-2], s, "Карта памяти "+VOLUMES[i][0], at.isoformat()+"Z", date, price[i]))
    db.executemany("INSERT INTO hist_posting(shop,posting_number,scheme,status,cluster_from,cluster_to) VALUES(?,?,'FBO','delivered',?,?)", posts)
    db.executemany("""INSERT INTO hist_posting_item(shop,posting_number,order_number,sku,name,created_at,date_msk,price,
                      scheme,status,quantity) VALUES(?,?,?,?,?,?,?,?,'FBO','delivered',1)""", items)
    db.executemany("INSERT INTO snap_stock_cluster VALUES(?,?,?,?,?,?,?)", stock)
    db.executemany("INSERT INTO mart_daily_sku(shop,sku,date_msk,stock_available) VALUES(?,?,?,?)", mart)
    db.commit()


@contextmanager
def source(today, **kw):
    with closing(sqlite3.connect(":memory:")) as db:
        fill(db, today, **kw)
        yield db
