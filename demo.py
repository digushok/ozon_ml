"""Синтетические данные, типы полей из словаря ozon_data."""
import math
from datetime import date, timedelta
from random import Random

from features import DEFAULT_SALES, sale_days

SCHEMA = """
CREATE TABLE event_windows(
  "shop" TEXT,
  "event_key" TEXT,
  "hours" INTEGER,
  "type" TEXT,
  "scope" TEXT,
  "sku" INTEGER,
  "group_key" TEXT,
  "date_msk" TEXT,
  "before_from" TEXT,
  "before_to" TEXT,
  "after_from" TEXT,
  "after_to" TEXT,
  "complete" INTEGER,
  "orders_before" REAL,
  "orders_after" REAL,
  "orders_change_pct" REAL,
  "seller_price_before" REAL,
  "seller_price_after" REAL,
  "buyer_price_before" REAL,
  "buyer_price_after" REAL,
  "ozon_disc_before" REAL,
  "ozon_disc_after" REAL,
  "ozon_disc_change" REAL,
  "group_share_before" REAL,
  "group_share_after" REAL,
  "collected_at" TEXT);
CREATE TABLE runs(
  "run_id" INTEGER,
  "trigger" TEXT,
  "what" TEXT,
  "shops" TEXT,
  "started_at" TEXT,
  "finished_at" TEXT,
  "status" TEXT,
  "summary" TEXT);
CREATE TABLE snapshot_slots(
  "shop" TEXT,
  "kind" TEXT,
  "slot" TEXT,
  "status" TEXT,
  "run_id" INTEGER,
  "done_at" TEXT);
CREATE TABLE sku_groups(
  "shop" TEXT,
  "sku" INTEGER,
  "offer_id" TEXT,
  "group_key" TEXT,
  "source" TEXT,
  "collected_at" TEXT);
CREATE TABLE dim_category(
  "description_category_id" INTEGER,
  "category_name" TEXT,
  "type_id" INTEGER,
  "type_name" TEXT,
  "collected_at" TEXT);
CREATE TABLE dim_product(
  "shop" TEXT,
  "product_id" INTEGER,
  "sku" INTEGER,
  "offer_id" TEXT,
  "name" TEXT,
  "barcode" TEXT,
  "description_category_id" INTEGER,
  "type_id" INTEGER,
  "model_id" INTEGER,
  "created_at" TEXT,
  "updated_at" TEXT,
  "is_archived" INTEGER,
  "is_discounted" INTEGER,
  "is_super" INTEGER,
  "status" TEXT,
  "moderate_status" TEXT,
  "visible" INTEGER,
  "vat" TEXT,
  "volume_weight" REAL,
  "first_seen_at" TEXT,
  "collected_at" TEXT);
CREATE TABLE hist_posting(
  "shop" TEXT,
  "posting_number" TEXT,
  "scheme" TEXT,
  "order_id" INTEGER,
  "order_number" TEXT,
  "created_at" TEXT,
  "in_process_at" TEXT,
  "date_msk" TEXT,
  "status" TEXT,
  "substatus" TEXT,
  "payment_type" TEXT,
  "is_ozon_bank" INTEGER,
  "is_premium" INTEGER,
  "is_legal" INTEGER,
  "delivery_type" TEXT,
  "city" TEXT,
  "region" TEXT,
  "cluster_from" TEXT,
  "cluster_to" TEXT,
  "warehouse_id" INTEGER,
  "warehouse_name" TEXT,
  "delivery_date_begin" TEXT,
  "delivery_date_end" TEXT,
  "cancel_reason" TEXT,
  "cancellation_initiator" TEXT,
  "cancellation_type" TEXT,
  "is_external" INTEGER,
  "platform_name" TEXT,
  "items" INTEGER,
  "amount" REAL,
  "customer_amount" REAL,
  "ozon_discount_pct" REAL,
  "payout" REAL,
  "collected_at" TEXT);
CREATE TABLE hist_posting_item(
  "shop" TEXT,
  "scheme" TEXT,
  "posting_number" TEXT,
  "order_number" TEXT,
  "sku" INTEGER,
  "offer_id" TEXT,
  "name" TEXT,
  "created_at" TEXT,
  "date_msk" TEXT,
  "status" TEXT,
  "quantity" REAL,
  "price" REAL,
  "old_price" REAL,
  "customer_price" REAL,
  "ozon_discount_pct" REAL,
  "buyer_discount_pct" REAL,
  "total_discount_value" REAL,
  "total_discount_percent" REAL,
  "commission_amount" REAL,
  "commission_percent" REAL,
  "payout" REAL,
  "actions" TEXT,
  "is_marketplace_buyout" INTEGER,
  "collected_at" TEXT);
CREATE TABLE snap_price(
  "shop" TEXT,
  "slot" TEXT,
  "snapshot_at" TEXT,
  "date_msk" TEXT,
  "product_id" INTEGER,
  "sku" INTEGER,
  "offer_id" TEXT,
  "price" REAL,
  "old_price" REAL,
  "min_price" REAL,
  "marketing_seller_price" REAL,
  "net_price" REAL,
  "retail_price" REAL,
  "currency" TEXT,
  "auto_action_enabled" INTEGER,
  "auto_add_to_actions_enabled" INTEGER,
  "ozon_actions_exist" INTEGER,
  "seller_actions_count" INTEGER,
  "seller_actions_json" TEXT,
  "color_index" TEXT,
  "idx_ozon_value" REAL,
  "idx_ozon_color" TEXT,
  "idx_ozon_min_price" REAL,
  "idx_external_value" REAL,
  "idx_external_color" TEXT,
  "idx_external_min_price" REAL,
  "idx_self_value" REAL,
  "idx_self_color" TEXT,
  "idx_self_min_price" REAL,
  "sales_percent_fbo" REAL,
  "fbo_deliv_to_customer" REAL,
  "fbo_direct_flow_min" REAL,
  "fbo_direct_flow_max" REAL,
  "fbo_return_flow" REAL,
  "acquiring" REAL);
CREATE TABLE mart_daily_sku(
  "shop" TEXT,
  "date_msk" TEXT,
  "sku" INTEGER,
  "product_id" INTEGER,
  "offer_id" TEXT,
  "name" TEXT,
  "group_key" TEXT,
  "price_eod" REAL,
  "old_price_eod" REAL,
  "min_price_eod" REAL,
  "seller_price_eod" REAL,
  "seller_price_avg" REAL,
  "customer_price_eod" REAL,
  "customer_price_avg" REAL,
  "buyer_share_eod" REAL,
  "buyer_share_avg" REAL,
  "ozon_discount_pct_eod" REAL,
  "color_index_eod" TEXT,
  "idx_ozon_value_eod" REAL,
  "idx_external_value_eod" REAL,
  "auto_action_enabled_eod" INTEGER,
  "seller_actions_count_eod" INTEGER,
  "price_changes" INTEGER,
  "revenue" REAL,
  "ordered_units" REAL,
  "hits_view" REAL,
  "hits_tocart" REAL,
  "session_view" REAL,
  "conv_tocart" REAL,
  "position_category" REAL,
  "ads_expense_cpc" REAL,
  "ads_expense_cpo" REAL,
  "ads_expense" REAL,
  "ads_views" REAL,
  "ads_clicks" REAL,
  "ads_orders" REAL,
  "ads_sales" REAL,
  "drr_total" REAL,
  "drr_ads" REAL,
  "ads_share" REAL,
  "orders_qty" REAL,
  "orders_sum" REAL,
  "orders_old_sum" REAL,
  "orders_returned_qty" REAL,
  "orders_returned_sum" REAL,
  "orders_net_sum" REAL,
  "drr_net" REAL,
  "orders_customer_sum" REAL,
  "orders_customer_qty" REAL,
  "orders_customer_seller_sum" REAL,
  "orders_customer_old_sum" REAL,
  "orders_ozon_discount_sum" REAL,
  "orders_buyer_discount_sum" REAL,
  "ozon_discount_orders_pct" REAL,
  "buyer_discount_orders_pct" REAL,
  "customer_order_price_avg" REAL,
  "customer_paid_share" REAL,
  "orders_payout" REAL,
  "orders_commission" REAL,
  "orders_premium_qty" REAL,
  "orders_ozon_bank_qty" REAL,
  "orders_legal_qty" REAL,
  "orders_all_qty" REAL,
  "orders_cancelled_qty" REAL,
  "order_price_avg" REAL,
  "premium_share" REAL,
  "ozon_bank_share" REAL,
  "cancel_share" REAL,
  "stock_available" REAL,
  "stock_transit" REAL,
  "stock_clusters" INTEGER,
  "stock_idc" REAL,
  "local_qty" REAL,
  "local_total_qty" REAL,
  "local_index" REAL,
  "local_overpayment" REAL,
  "ozon_actions" INTEGER,
  "action_price_min" REAL,
  "content_rating" REAL,
  "product_rating" REAL,
  "product_reviews" INTEGER,
  "product_reviews_new" INTEGER,
  "shop_localization" REAL,
  "shop_review_avg" REAL,
  "shop_price_green" REAL,
  "fin_revenue" REAL,
  "fin_qty" REAL,
  "fin_commission" REAL,
  "fin_logistics" REAL,
  "fin_services" REAL,
  "fin_payout" REAL,
  "cogs" REAL,
  "cogs_missing_qty" REAL,
  "vat" REAL,
  "tax" REAL,
  "profit" REAL,
  "profit_margin" REAL,
  "snapshots" INTEGER,
  "snapshot_missed" INTEGER,
  "collected_at" TEXT,
  "comp_wb_median" REAL,
  "comp_wb_gap_median" REAL,
  "elastic_boost" INTEGER,
  "pricing_strategy" TEXT);
CREATE TABLE hist_accrual(
  "shop" TEXT, "date_msk" TEXT, "accrual_id" INTEGER, "unit_number" TEXT, "sku" INTEGER, "quantity" REAL,
  "line" TEXT, "kind" TEXT, "amount" REAL);
CREATE TABLE dim_cost("shop" TEXT, "sku" INTEGER, "cost" REAL);
CREATE TABLE events(
  "shop" TEXT,
  "event_key" TEXT,
  "at" TEXT,
  "at_msk" TEXT,
  "date_msk" TEXT,
  "scope" TEXT,
  "sku" INTEGER,
  "offer_id" TEXT,
  "group_key" TEXT,
  "cluster" TEXT,
  "type" TEXT,
  "title" TEXT,
  "old_value" TEXT,
  "new_value" TEXT,
  "change_pct" REAL,
  "source" TEXT,
  "precision" TEXT,
  "detail" TEXT,
  "comment" TEXT,
  "collected_at" TEXT);
CREATE TABLE discount_batch(
  "shop" TEXT,
  "group_key" TEXT,
  "category" TEXT,
  "skus" INTEGER,
  "first_sale_date" TEXT,
  "first_price" REAL,
  "start_date" TEXT,
  "start_price" REAL,
  "start_rule" TEXT,
  "last_date" TEXT,
  "collected_at" TEXT,
  "action_start_date" TEXT,
  "presale_days" INTEGER);
CREATE TABLE discount_curve(
  "shop" TEXT,
  "level" TEXT,
  "item" TEXT,
  "group_key" TEXT,
  "day_n" INTEGER,
  "date_msk" TEXT,
  "units" REAL,
  "paid_share_median" REAL,
  "paid_share_p25" REAL,
  "paid_share_p75" REAL,
  "paid_share_mean" REAL,
  "ozon_disc_median" REAL,
  "ozon_disc_mean" REAL,
  "seller_price_avg" REAL,
  "buyer_price_avg" REAL,
  "batches" INTEGER,
  "collected_at" TEXT);
CREATE TABLE discount_recent(
  "shop" TEXT,
  "days" INTEGER,
  "date_from" TEXT,
  "date_to" TEXT,
  "units" REAL,
  "paid_share_median" REAL,
  "paid_share_p25" REAL,
  "paid_share_p75" REAL,
  "ozon_disc_median" REAL,
  "ozon_disc_mean" REAL,
  "collected_at" TEXT);
CREATE TABLE snap_action(
  "shop" TEXT,
  "date_msk" TEXT,
  "action_id" INTEGER,
  "title" TEXT,
  "action_type" TEXT,
  "date_start" TEXT,
  "date_end" TEXT,
  "freeze_date" TEXT,
  "is_participating" INTEGER,
  "participating_products_count" INTEGER,
  "potential_products_count" INTEGER,
  "discount_type" TEXT,
  "discount_value" REAL,
  "is_voucher_action" INTEGER,
  "with_targeting" INTEGER,
  "collected_at" TEXT);
CREATE TABLE snap_action_product(
  "shop" TEXT,
  "date_msk" TEXT,
  "action_id" INTEGER,
  "product_id" INTEGER,
  "sku" INTEGER,
  "action_price" REAL,
  "price" REAL,
  "max_action_price" REAL,
  "marketplace_seller_price" REAL,
  "min_seller_price" REAL,
  "current_boost" REAL,
  "add_mode" TEXT,
  "is_quarantined" INTEGER,
  "stock" INTEGER,
  "collected_at" TEXT);
CREATE TABLE discount_event_effect(
  "shop" TEXT,
  "type" TEXT,
  "hours" INTEGER,
  "events" INTEGER,
  "disc_change_median" REAL,
  "disc_change_p25" REAL,
  "disc_change_p75" REAL,
  "orders_change_median" REAL,
  "collected_at" TEXT);
CREATE TABLE hist_supply_order(
  "shop" TEXT, "order_id" INTEGER, "supply_id" INTEGER, "state" TEXT, "supply_state" TEXT,
  "accepted_at" TEXT, "accepted_date" TEXT, "qty_accepted" INTEGER,
  PRIMARY KEY("shop","order_id","supply_id"));
CREATE TABLE hist_supply_order_item(
  "shop" TEXT, "order_id" INTEGER, "supply_id" INTEGER, "sku" INTEGER, "offer_id" TEXT,
  "qty_declared" INTEGER, "qty_accepted" INTEGER, PRIMARY KEY("shop","order_id","supply_id","sku"));
CREATE TABLE supply_arrival(
  "shop" TEXT, "order_id" INTEGER, "supply_id" INTEGER, "sku" INTEGER, "state" TEXT,
  "acceptance_started_at" TEXT, "acceptance_started_date" TEXT, PRIMARY KEY("shop","order_id","supply_id","sku"));
"""


# Заявки на поставку (как в Статистике 1.9.0): (магазин, SKU, дней назад, статус, принято шт, только supply_arrival).
# «Видеоняня» у «Северного» последний раз принята 75 дней назад: свежая отменённая заявка и поставка с актом «0 шт»
# срок не продлевают — на главной её нет. У «Южного» видеоняня — по началу приёмки (supply_arrival).
SUPPLIES = [("Северный", 201, 12, "COMPLETED", 40, False), ("Северный", 202, 30, "COMPLETED", 60, False),
            ("Северный", 203, 75, "COMPLETED", 30, False), ("Северный", 203, 5, "CANCELLED", None, False),
            ("Северный", 203, 9, "COMPLETED", 0, False),
            ("Южный", 201, 20, "COMPLETED", 40, False), ("Южный", 202, 45, "COMPLETED", 50, False),
            ("Южный", 203, 3, "ACCEPTANCE_AT_STORAGE_WAREHOUSE", None, True)]


def supplies(db, today):
    for n, (shop, sku, ago, state, qty, arrival_only) in enumerate(SUPPLIES, 1):
        day = str(today-timedelta(days=ago))
        db.execute("INSERT INTO hist_supply_order VALUES(?,?,1,?,?,?,?,?)",
                   (shop, n, state, state, None if arrival_only or state == "CANCELLED" else day+"T08:00:00Z",
                    None if arrival_only or state == "CANCELLED" else day, qty))
        db.execute("INSERT INTO hist_supply_order_item VALUES(?,?,1,?,?,?,?)", (shop, n, sku, "A-"+str(sku), 50, qty))
        if state != "CANCELLED":
            db.execute("INSERT INTO supply_arrival VALUES(?,?,1,?,?,?,?)", (shop, n, sku, state, day+"T08:00:00Z", day))
    # Партии (101–108) — каждая привезена в день первой продажи.
    for shop, sku, first in db.execute("SELECT shop,sku,min(date_msk) FROM hist_posting_item WHERE sku<200 GROUP BY shop,sku").fetchall():
        n += 1
        db.execute("INSERT INTO hist_supply_order VALUES(?,?,1,'COMPLETED','COMPLETED',?,?,100)", (shop, n, first+"T08:00:00Z", first))
        db.execute("INSERT INTO hist_supply_order_item VALUES(?,?,1,?,?,100,100)", (shop, n, sku, "B-"+str(sku)))


# Товары на одной карточке: (SKU, группа, ручная, тип). Ключ-дата — автогруппа «без группы».
CARDS = [(201, "Регистраторы", "manual", "Видеорегистратор"), (202, "2026-05-10", "auto", "Геймпад"),
         (203, "Видеоняня 2026", "auto", "Видеоняня")]


def wave(day, sales):
    """Общий фон Озона: медленная волна и +7 п. п. в дни распродаж."""
    return 2.5*math.sin(day.toordinal()/35*2*math.pi) + (7 if day in sales else 0)


# Реклама магазина: всплески у SKU 202, через 10 дней Озон поднимает скидку остальных товаров магазина на 4 п. п.
# на 5 дней. Дни от начала периода и длина всплеска; у «Южного» всё на 3 дня позже.
BURSTS = ((16, 1), (35, 3), (52, 1), (73, 2), (90, 1), (109, 1), (126, 3), (138, 1))
PROMO = 202


def ads_burst(shop, day, first):
    i = (day-first).days-(3 if shop == "Южный" else 0)
    return any(b <= i < b+n for b, n in BURSTS)


def ads_push(shop, day, first, sku):
    """Рост скидки остальных товаров магазина через 10 дней после всплеска рекламы SKU 202."""
    i = (day-first).days-(3 if shop == "Южный" else 0)
    return 4. if sku != PROMO and any(b+10 <= i < b+15 for b, _ in BURSTS) else 0.


def generate(db, today, days=154):
    rng = Random(19)
    rival = Random(23)
    extra = Random(29)
    db.executescript(SCHEMA)
    sales = sale_days(DEFAULT_SALES, range(today.year-1, today.year+1))
    first = today - timedelta(days=days)
    for shop in ("Северный", "Южный"):
        for sku in range(101, 109):
            group = ("Флешки" if sku < 105 else "Карты") + " " + str((sku-101)//2+1)
            start = today - timedelta(days=days-(sku-101)//2*8)
            db.execute("INSERT INTO sku_groups(shop,sku,group_key) VALUES(?,?,?)",(shop,sku,group))
            # В группе-партии два объёма: младший и старший.
            kind,volume = ("Флешка",(32,64)[sku%2==0]) if sku<105 else ("Карта памяти",(64,128)[sku%2==0])
            db.execute("INSERT INTO dim_product(shop,sku,name,type_id,description_category_id) VALUES(?,?,?,?,1)",
                       (shop,sku,kind+" "+str(volume)+" ГБ",800+(sku>=105)))
            if shop=="Северный" and sku in (101,105):
                db.execute("INSERT INTO dim_category VALUES(1,'Электроника',?,?,NULL)",(800+(sku>=105),kind))
            if sku % 2:
                # Как в Статистике: день 0 — старт по акции (третий день продаж), первая продажа — раньше.
                act = str(start+timedelta(days=2))
                db.execute("""INSERT INTO discount_batch(shop,group_key,first_sale_date,start_date,start_rule,
                              action_start_date,presale_days,first_price,category) VALUES(?,?,?,?,'action',?,2,?,?)""",
                           (shop,group,str(start),act,act,1000,group.split()[0]))
            previous_price = 1000
            for i in range((today-start).days):
                day = str(start+timedelta(days=i))
                key = (shop,str(sku)+"-"+day)
                price = rng.randrange(7,15)*100
                discount = 12 + (previous_price-700)*.025 + (4 if shop=="Южный" else 0) + rng.uniform(-.5,.5) + \
                    wave(start+timedelta(days=i), sales) + curve(i) + ads_push(shop, start+timedelta(days=i), first, sku)
                previous_price = price
                q = rng.randint(1,5)
                db.execute("""INSERT INTO hist_posting(shop,posting_number,scheme,status,is_premium,is_ozon_bank)
                              VALUES(?,?,'FBO','delivered',?,?)""",(*key,i%2,i%3==0))
                # Первые два дня партия продаётся без акции, затем — с эластичным бустингом.
                order = shop+"-"+day if i%7==0 else key[1]
                db.execute("""INSERT INTO hist_posting_item(shop,posting_number,order_number,scheme,status,sku,
                              date_msk,quantity,price,customer_price,actions)
                              VALUES(?,?,?,'FBO','delivered',?,?,?,?,?,?)""",
                           (*key,order,sku,day,q,price,price*(1-discount/100),
                            '["Эластичный бустинг"]' if i>=2 else "[]"))
                if i>=2:
                    if sku==101:
                        db.execute("""INSERT INTO snap_action(shop,date_msk,action_id,title,action_type,
                                      is_participating) VALUES(?,?,1,'Эластичный бустинг','ELASTIC_BOOSTING',1)""",
                                   (shop,day))
                    db.execute("""INSERT INTO snap_action_product(shop,date_msk,action_id,sku,current_boost)
                                  VALUES(?,?,1,?,?)""",(shop,day,sku,extra.choice([5,10,15])))
                db.execute("""INSERT INTO mart_daily_sku(shop,sku,date_msk,stock_available,ads_expense,
                             color_index_eod,ozon_actions,content_rating,product_rating,product_reviews,
                             product_reviews_new,seller_price_eod,old_price_eod,min_price_eod,
                             auto_action_enabled_eod,shop_review_avg,revenue) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (shop,sku,day,150-i,rng.randint(0,200),"GREEN",i%2,60+(sku%4)*10,
                            None if i<5 else 4.2+(sku%5)/10,i//5,int(i%5==0 and i>0),
                            price,price*extra.choice([1.5,2,2.5]),price*.8,int(sku%2),
                            trend(start+timedelta(days=i),first),price*q))
                for hour,share in ((9,rival.uniform(.85,1.1)),(21,rival.uniform(.85,1.1))):
                    db.execute("""INSERT INTO snap_price(shop,slot,snapshot_at,date_msk,sku,price,
                                  marketing_seller_price,idx_ozon_min_price,idx_external_min_price)
                                  VALUES(?,?,?,?,?,?,?,?,?)""",(shop,day+"T%02d:00"%hour,
                               day+"T%02d:00:00Z"%(hour-3),day,sku,price,price,round(price*share),
                               round(price*share*rival.uniform(.95,1.05))))
                if i%12==0:
                    db.execute("""INSERT INTO events(shop,sku,date_msk,scope,type)
                                  VALUES(?,?,?,'sku','action_in')""",(shop,sku,day))
    cards(db, today, first, sales)
    supplies(db, today)
    accruals(db, today)
    db.execute("""UPDATE mart_daily_sku SET price_eod=seller_price_eod,seller_actions_count_eod=0,elastic_boost=0,
                  pricing_strategy='none',comp_wb_median=3300+500*(sku-201) WHERE sku>200""")
    db.execute("""INSERT INTO discount_curve(shop,level,group_key,date_msk,day_n,units,ozon_disc_median)
        SELECT i.shop,'group',g.group_key,i.date_msk,
        julianday(i.date_msk)-julianday(b.start_date),sum(quantity),
        avg(100*(1-customer_price/price)) FROM hist_posting_item i JOIN sku_groups g USING(shop,sku)
        JOIN discount_batch b USING(shop,group_key) GROUP BY i.shop,g.group_key,i.date_msk""")
    db.commit()


# Себестоимость известна не у всех товаров. Скидку «Видеоняни» Озон возмещает на 90%, остальных — полностью.
COSTS = {201: 1500, 203: 2400}


def accruals(db, today):
    """Начисления через 4 дня после заказа: цена покупателя, баллы за скидку, комиссия 19% и логистика 95 ₽."""
    rows = db.execute("""SELECT shop,posting_number,sku,date_msk,price,customer_price FROM hist_posting_item
                         WHERE sku>200 AND quantity=1""").fetchall()
    for n, (shop, number, sku, day, price, paid) in enumerate(rows, 1):
        when = date.fromisoformat(day)+timedelta(days=4)
        if when >= today:
            continue
        back = (price-paid)*(.9 if sku == 203 else 1)
        for kind, value in (("sale_price", paid), ("bonus", back*.8), ("coinvestment", back*.2),
                            ("commission", -.19*(paid+back)), ("delivery_total", -95)):
            db.execute("INSERT INTO hist_accrual VALUES(?,?,?,?,?,1,?,?,?)",
                       (shop, str(when), n, number, sku, "p:"+str(sku)+":"+kind, kind, value))
    for shop in ("Северный", "Южный"):
        for sku, cost in COSTS.items():
            db.execute("INSERT INTO dim_cost VALUES(?,?,?)", (shop, sku, cost))


def curve(i):
    """Скидка по дню партии: в начале акции выше, затем спадает. До акции (первые 2 дня) — без надбавки."""
    return 10*math.exp(-(i-2)/40) if i >= 2 else 0.


def trend(day, first):
    """Рейтинг магазина колеблется и на скидку не влияет."""
    return round(4.55 + .12*math.sin(day.toordinal()/19), 3)


def cards(db, today, first, sales):
    """Товары на одной карточке весь период. Скидку двигают вчерашний индекс цены и акции Озона, плюс фон."""
    rng = Random(31)
    for shop in ("Северный", "Южный"):
        for n, (sku, group, source, kind) in enumerate(CARDS):
            db.execute("INSERT INTO sku_groups(shop,sku,group_key,source) VALUES(?,?,?,?)", (shop, sku, group, source))
            db.execute("INSERT INTO dim_product(shop,sku,name,type_id,description_category_id) VALUES(?,?,?,?,1)",
                       (shop, sku, kind+" "+str(sku), 900+n))
            if shop == "Северный":
                db.execute("INSERT INTO dim_category VALUES(1,'Электроника',?,?,NULL)", (900+n, kind))
            price, comp, actions, stock = 3000+500*n, 3000+500*n, 0, 300
            idx_prev, act_prev = 1., 0
            for i in range((today-first).days):
                d = first+timedelta(days=i)
                day = str(d)
                if i % 11 == 5:
                    price = round(price*rng.choice([.9, .94, 1.06, 1.1]))
                comp = min(max(comp*rng.uniform(.985, 1.015), price*.85), price*1.15)
                idx = round(price/comp, 3)
                if i % 17 == 8:
                    actions = 1-actions
                stock = stock-rng.randint(2, 6) if stock > 25 else 300
                discount = 22+n*3+(3 if shop == "Южный" else 0)+wave(d, sales)-30*(idx_prev-1)+3*act_prev+rng.uniform(-.6, .6) + \
                    ads_push(shop, d, first, sku)
                q = rng.randint(2, 6)
                # По штуке на заказ со временем (с 0.12.0): покупатели с картой Ozon платят меньше (+1,7 п. п.
                # к скидке), без карты — больше; средняя скидка дня прежняя. Каждый пятый — «Ozon Рассрочка».
                banks = [(j+i) % 2 for j in range(q)]
                mean_bank = sum(banks)/q
                for j in range(q):
                    key = (shop, str(sku)+"-"+day+("" if j == 0 else "-"+str(j)))
                    extra_pp = 3.4*(banks[j]-mean_bank)
                    db.execute("""INSERT INTO hist_posting(shop,posting_number,scheme,status,is_premium,is_ozon_bank,
                                  payment_type) VALUES(?,?,'FBO','delivered',?,?,?)""",
                               (*key, i % 2, banks[j], "Ozon Рассрочка" if (i+j) % 5 == 0 else
                                "Карта Ozon Банка" if banks[j] else "Картой онлайн"))
                    db.execute("""INSERT INTO hist_posting_item(shop,posting_number,order_number,scheme,status,sku,
                                  date_msk,created_at,quantity,price,customer_price,actions)
                                  VALUES(?,?,?,'FBO','delivered',?,?,?,1,?,?,'[]')""",
                               (*key, key[1], sku, day, day+"T%02d:%02d:00Z" % (5+j*3, 7*j % 60), price,
                                price*(1-(discount+extra_pp)/100)))
                color = "GREEN" if idx < .97 else "YELLOW" if idx < 1.05 else "RED"
                db.execute("""INSERT INTO mart_daily_sku(shop,sku,date_msk,stock_available,stock_clusters,ads_expense,
                             color_index_eod,idx_ozon_value_eod,ozon_actions,product_rating,product_reviews,product_reviews_new,
                             seller_price_eod,old_price_eod,min_price_eod,shop_review_avg,revenue)
                             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (shop, sku, day, stock, 6 if stock > 60 else 4, (300, 450, 200, 380)[i//23 % 4]+rng.randint(-20, 20)+(2500 if sku == PROMO and ads_burst(shop, d, first) else 0),
                            color, idx,
                            actions, round(4.5+.1*(i//40 % 3), 1), i//40, int(i % 40 == 20), price, price*1.6, price*.8,
                            trend(d, first), price*q))
                for hour in (9, 21):
                    db.execute("""INSERT INTO snap_price(shop,slot,snapshot_at,date_msk,sku,price,marketing_seller_price,
                                  idx_ozon_min_price,idx_external_min_price) VALUES(?,?,?,?,?,?,?,?,?)""",
                               (shop, day+"T%02d:00" % hour, day+"T%02d:00:00Z" % (hour-3), day, sku, price, price,
                                round(comp), round(comp*1.02)))
                idx_prev, act_prev = idx, actions
        db.execute("""INSERT INTO events(shop,scope,sku,group_key,date_msk,type,title,source)
                      VALUES(?,'sku',201,'Регистраторы',?,'other','Сменили фото карточки','manual')""",
                   (shop, str(today-timedelta(days=20))))
