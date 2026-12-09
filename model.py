"""Проверка на последних 28 завершённых днях, прогноз на один шаг."""
import numpy as np
import pandas as pd



SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_metrics(
 run_id INTEGER PRIMARY KEY, mae REAL, curve REAL, lag REAL, gain REAL, preliminary INTEGER,
 days INTEGER, batches INTEGER, history INTEGER, test_from TEXT, test_to TEXT,
 units INTEGER, curve_coverage REAL, lag_coverage REAL);
CREATE TABLE IF NOT EXISTS ml_importance(
 run_id INTEGER, shop TEXT, grp TEXT, feature TEXT, magnitude REAL, direction TEXT,
 PRIMARY KEY(run_id,shop,grp,feature));
"""


def fit(x, cols):
    import lightgbm as lgb
    model = lgb.LGBMRegressor(n_estimators=105, learning_rate=.06, num_leaves=15,
        max_depth=6, min_child_samples=12, n_jobs=3, random_state=42,
        max_bin=127, verbosity=-1, force_col_wise=True, deterministic=True)
    model.fit(x[cols],x.target,sample_weight=x.units)
    return model


def contributions(model,x,cols):
    # Встроенный точный TreeSHAP LightGBM поддерживает категориальные разбиения.
    import shap
    raw = model.booster_.predict(x[cols],pred_contrib=True,num_threads=3)
    exp = shap.Explanation(values=raw[:,:-1],base_values=raw[:,-1],feature_names=cols)
    return pd.DataFrame(exp.values,index=x.index,columns=cols)


def mean(a,w):
    return float(np.average(a,weights=w))


def train(db,x,cols,run,today,cfg):
    db.executescript(SCHEMA)
    end = pd.Timestamp(today)
    cutoff = end-pd.Timedelta(days=28)
    valid = x[x.target.notna() & (x.day<end)]
    tr = valid[valid.day<cutoff]
    te = valid[valid.day>=cutoff].copy()
    if len(tr)<30 or te.empty:
        raise ValueError("Нужно минимум 30 строк до последних четырёх недель и продажи в период проверки")
    model = fit(tr,cols)
    pred = model.predict(te[cols])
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
    db.execute("INSERT INTO ml_metrics VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (run,score,curve,lag,gain,flag,int(te.day.nunique()),batches,days,
                str(cutoff.date()),str((end-pd.Timedelta(days=1)).date()),int(w.sum()),
                mean(te.curve.notna(),w)*100,mean(te.lag.notna(),w)*100))
    sh = contributions(model,te,cols)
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
    return dict(metrics=metrics,items=items)
