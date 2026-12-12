"""Проверка на последних 28 завершённых днях по неделям, прогноз на один шаг."""
import numpy as np
import pandas as pd

import progress



SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_metrics(
 run_id INTEGER PRIMARY KEY, mae REAL, curve REAL, lag REAL, gain REAL, preliminary INTEGER,
 days INTEGER, batches INTEGER, history INTEGER, test_from TEXT, test_to TEXT,
 units INTEGER, curve_coverage REAL, lag_coverage REAL);
CREATE TABLE IF NOT EXISTS ml_segments(
 run_id INTEGER, seq INTEGER, segment TEXT, units INTEGER, mae REAL, curve REAL, lag REAL, bias REAL,
 PRIMARY KEY(run_id,seq));
CREATE TABLE IF NOT EXISTS ml_weeks(
 run_id INTEGER, mode TEXT, seq INTEGER, label TEXT, date_from TEXT, date_to TEXT, units INTEGER,
 mae REAL, lag REAL, curve REAL, base REAL, PRIMARY KEY(run_id,mode,seq));
CREATE TABLE IF NOT EXISTS ml_importance(
 run_id INTEGER, shop TEXT, grp TEXT, feature TEXT, magnitude REAL, direction TEXT,
 PRIMARY KEY(run_id,shop,grp,feature));
"""


def fit(x, cols, y=None):
    import lightgbm as lgb
    model = lgb.LGBMRegressor(n_estimators=105, learning_rate=.06, num_leaves=15,
        max_depth=6, min_child_samples=12, n_jobs=3, random_state=42,
        max_bin=127, verbosity=-1, force_col_wise=True, deterministic=True)
    model.fit(x[cols],x.target if y is None else y,sample_weight=x.units)
    return model


def base(x,fill):
    """Опора режима «изменение за сутки»: скидка вчера, иначе магазин за 28 дней, иначе среднее обучения."""
    return x.lag.fillna(x.recent).fillna(fill).to_numpy()


class Model:
    """Уровень скидки или её изменение к опоре. predict всегда возвращает уровень, %."""

    def __init__(self,x,cols,mode="level",fill=None):
        self.cols,self.mode = cols,mode
        self.fill = mean(x.target,x.units) if fill is None else fill
        y = None if mode=="level" else x.target-base(x,self.fill)
        self.booster = fit(x,cols,y)
        progress.tick()

    def predict(self,x):
        raw = self.booster.predict(x[self.cols])
        return raw if self.mode=="level" else base(x,self.fill)+raw


def contributions(model,x,cols):
    # Встроенный точный TreeSHAP LightGBM поддерживает категориальные разбиения.
    import shap
    raw = model.booster_.predict(x[cols],pred_contrib=True,num_threads=3)
    exp = shap.Explanation(values=raw[:,:-1],base_values=raw[:,-1],feature_names=cols)
    return pd.DataFrame(exp.values,index=x.index,columns=cols)


def mean(a,w):
    return float(np.average(a,weights=w))


WEEKS = 4


def weeks(end,n=WEEKS):
    """Недели проверки подряд до вчерашнего дня включительно: [начало, конец)."""
    return [(end-pd.Timedelta(days=7*(n-k)),end-pd.Timedelta(days=7*(n-k-1))) for k in range(n)]


def rolling(valid,cols,mode,end,shap=False,minimum=30):
    """Каждая неделя проверяется моделью, обученной на всех днях до её начала."""
    pred = pd.Series(np.nan,index=valid.index)
    parts,model = [],None
    for a,b in weeks(end):
        tr = valid[valid.day<a]
        te = valid[(valid.day>=a)&(valid.day<b)]
        if te.empty or len(tr)<minimum:
            progress.tick()  # неделя без модели — шаг шкалы всё равно пройден
            continue
        model = Model(tr,cols,mode)
        pred.loc[te.index] = model.predict(te)
        if shap:
            parts.append(contributions(model.booster,te,cols))
    sh = pd.concat(parts) if parts else pd.DataFrame(columns=cols,dtype=float)
    return pred,sh,model


def week_rows(te,pred,end,baselines):
    """Ошибка по каждой неделе, за все недели и отдельно по дням распродаж Озона."""
    out = []
    def row(label,m,a=None,b=None):
        if not m.any():
            return
        w,y = te.units[m],te.target[m]
        vals = {k:(mean(np.abs(v[m]-y),w) if v is not None else None) for k,v in baselines.items()}
        out.append(dict(label=label,date_from=a,date_to=b,units=int(w.sum()),
                        mae=mean(np.abs(pred[m]-y),w),**vals))
    for a,b in weeks(end):
        m = ((te.day>=a)&(te.day<b)).to_numpy()
        last = b-pd.Timedelta(days=1)
        row(a.strftime("%d.%m")+"–"+last.strftime("%d.%m"),m,str(a.date()),str(last.date()))
    have = pred.notna().to_numpy()
    row("Все недели",have)
    if "sale" in te:
        sale = (te.sale>0).to_numpy()
        row("Дни распродаж Озона",have&sale)
        row("Без распродаж",have&~sale)
    return out


def save_weeks(db,run,mode,rows):
    db.executemany("""INSERT INTO ml_weeks(run_id,mode,seq,label,date_from,date_to,units,mae,lag,curve,base)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        [(run,mode,i,r["label"],r["date_from"],r["date_to"],r["units"],r["mae"],
          r.get("lag"),r.get("curve"),r.get("base")) for i,r in enumerate(rows)])


# Признаки уровня магазина: одинаковы у всех товаров магазина в один день.
SHOPWIDE = ("recent","shop_review_avg","shop_ads_1","shop_ads_3","shop_ads_7","shop_ads_10","shop_ads_14","shop_ads_21","shop_ads_sum10","shop_gap_prev")


def segments(te,pred,fallback,shop_names=None):
    """Точность по срезам проверки. Срезы по факту дня только для оценки, не для признаков."""
    daily = te.assign(total=te.target*te.units).groupby(["shop","day"],observed=True)[["total","units"]].sum()
    spike = (daily.total/daily.units).rename("shop_day")
    shop_day = te[["shop","day"]].merge(spike.reset_index(),how="left",on=["shop","day"]).shop_day.to_numpy()
    out = [("Все дни",np.ones(len(te),bool)),
           ("День партии 0–3",(te.age<=3).to_numpy()),
           ("День партии 4–7",te.age.between(4,7).to_numpy()),
           ("День партии 8 и больше",(te.age>=8).to_numpy()),
           ("Без дня партии",te.age.isna().to_numpy()),
           ("Всплеск скидки магазина (+5 п. п. к 28 дням)",(shop_day>=te.recent.to_numpy()+5)),
           ("Без всплеска",~(shop_day>=te.recent.to_numpy()+5)),
           ("Хвост: цена ниже 70% первой продажи",(te.ratio<.7).to_numpy())]
    if "sale" in te:
        out += [("Дни распродаж Озона",(te.sale>0).to_numpy()),("Без распродаж",~(te.sale>0).to_numpy())]
    for shop in te.shop.unique():
        mask = (te.shop == shop).to_numpy()
        title = (shop_names or {}).get(str(shop), str(shop))
        out.append((f"Магазин «{title}»", mask))
        out.append((f"Магазин «{title}» · всплеск", mask & (shop_day >= te.recent.to_numpy()+5)))
    cats = te.category.astype("string")
    for cat in cats.dropna().value_counts().index[:4]:
        mine = (cats==cat).fillna(False).to_numpy()
        out += [(str(cat)+": день партии 0–3",mine&(te.age<=3).to_numpy()),
                (str(cat)+": день партии 4–7",mine&te.age.between(4,7).to_numpy())]
    rows = []
    for name,m in out:
        if not m.any():
            continue
        w,y = te.units[m],te.target[m]
        rows.append((name,int(w.sum()),mean(np.abs(pred[m]-y),w),mean(np.abs(te.curve[m].fillna(fallback[m])-y),w),
                     mean(np.abs(te.lag[m].fillna(fallback[m])-y),w),mean(pred[m]-y,w)))
    return rows


def train(db,x,cols,run,today,cfg,shop_names=None):
    db.executescript(SCHEMA)
    have = {r[1] for r in db.execute("PRAGMA table_info(ml_metrics)")}
    for name in ("bias","no_lag","no_shop","mae_level","mae_change","no_rating"):
        if name not in have:
            db.execute("ALTER TABLE ml_metrics ADD COLUMN "+name+" REAL")
    end = pd.Timestamp(today)
    cutoff = end-pd.Timedelta(days=7*WEEKS)
    valid = x[x.target.notna() & (x.day<end)]
    tr = valid[valid.day<cutoff]
    te = valid[valid.day>=cutoff].copy()
    if len(tr)<30 or te.empty:
        raise ValueError("Нужно минимум 30 строк до последних четырёх недель и продажи в период проверки")
    mode = cfg.get("target","level")
    rated = "shop_review_avg" in cols and valid.shop_review_avg.nunique()>1
    # Шкала: 4 недели × (модель, без «Скидки вчера», без признаков магазина, другая цель, без рейтинга).
    progress.stage("check","Проверка прогноза по неделям",WEEKS*(5 if rated else 4))
    # Скользящая проверка: каждая из четырёх недель — моделью, обученной на всём до неё.
    pred,sh,model = rolling(valid,cols,mode,end,shap=True)
    pred = pred.loc[te.index].to_numpy()
    sh = sh.loc[te.index]
    w = te.units
    def mae(y):
        return mean(np.abs(te.target-y),w)
    fallback = te.recent.fillna(mean(tr.target,tr.units))
    score = mae(pred)
    curve = mae(te.curve.fillna(fallback))
    lag = mae(te.lag.fillna(fallback))
    best = min(curve,lag)
    gain = 100*(1-score/best) if best>0 else 0.
    days = int(valid.day.nunique())
    flag = int(days<cfg["days"] or gain<cfg["gain"] or best==0 or score>=best)
    batches = len(te.dropna(subset=["age","group_key"])[["shop","group_key"]].drop_duplicates())
    # Проверка: сколько точности дают «Скидка вчера» и признаки уровня магазина.
    def without(drop,kind=mode):
        keep = [c for c in cols if c not in drop]
        return mae(rolling(valid,keep,kind,end)[0].loc[te.index].to_numpy())
    no_lag = without({"lag","lag_gap"})
    no_shop = without({c for c in cols if c in SHOPWIDE or c.startswith("effect_")})
    other = without(set(),"change" if mode=="level" else "level")
    # Проверка рейтинга магазина: та же проверка по неделям без него. Если без рейтинга не хуже —
    # связь рейтинга со скидкой на отложенных неделях не подтверждается.
    no_rating = without({"shop_review_avg"}) if rated else None
    by_mode = {mode:score,("change" if mode=="level" else "level"):other}
    db.execute("""INSERT INTO ml_metrics(run_id,mae,curve,lag,gain,preliminary,days,batches,history,
               test_from,test_to,units,curve_coverage,lag_coverage,bias,no_lag,no_shop,mae_level,mae_change,no_rating)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (run,score,curve,lag,gain,flag,int(te.day.nunique()),batches,days,
                str(cutoff.date()),str((end-pd.Timedelta(days=1)).date()),int(w.sum()),
                mean(te.curve.notna(),w)*100,mean(te.lag.notna(),w)*100,mean(pred-te.target,w),no_lag,no_shop,
                by_mode["level"],by_mode["change"],no_rating))
    db.executemany("INSERT INTO ml_segments VALUES(?,?,?,?,?,?,?,?)",
                   [(run,i,*r) for i,r in enumerate(segments(te,pred,fallback,shop_names))])
    save_weeks(db,run,"forecast",week_rows(te,pd.Series(pred,index=te.index),end,
               dict(lag=te.lag.fillna(fallback),curve=te.curve.fillna(fallback))))
    te["pred"] = pred
    for shop, shop_rows in te.groupby("shop",observed=True):
        groups = shop_rows.groupby("group_key",observed=True)
        for group,part in [("",shop_rows),*groups]:
            for r in importance(part,sh.loc[part.index],cols):
                db.execute("INSERT INTO ml_importance VALUES(?,?,?,?,?,?)",
                           (run,str(shop),str(group),r["feature"],r["magnitude"],r["direction"]))
    return model,te,sh


def importance(part,sh,cols):
    """Средний по штукам модуль вклада и направление связи, по убыванию."""
    out = []
    for c in cols:
        values = sh[c]
        mag = mean(values.abs(),part.units)
        if mag<.00001:
            continue
        direction = "зависит от значения"
        if not isinstance(part[c].dtype,pd.CategoricalDtype):
            corr = part[c].corr(values,method="spearman") if part[c].nunique()>1 and values.nunique()>1 else 0
            if abs(corr)>.25:
                direction = "выше → больше" if corr>0 else "выше → меньше"
        out.append(dict(feature=c,magnitude=mag,direction=direction))
    return sorted(out,key=lambda r:-r["magnitude"])


def results(db,run):
    metrics = dict(db.execute("SELECT * FROM ml_metrics WHERE run_id=?",(run,)).fetchone())
    items = [dict(r) for r in db.execute("SELECT * FROM ml_importance WHERE run_id=? ORDER BY magnitude DESC",(run,))]
    def table(name,query):
        return [dict(r) for r in db.execute(query,(run,))] \
            if db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(name,)).fetchone() else []
    parts = table("ml_segments","SELECT * FROM ml_segments WHERE run_id=? ORDER BY seq")
    rows = table("ml_weeks","SELECT * FROM ml_weeks WHERE run_id=? ORDER BY mode,seq")
    return dict(metrics=metrics,items=items,segments=parts,
                weeks=[r for r in rows if r["mode"]=="forecast"],
                explain_weeks=[r for r in rows if r["mode"]=="explain"],
                batch_weeks=[r for r in rows if r["mode"]=="explain_batch"])
