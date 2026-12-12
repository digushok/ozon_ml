"""Два этапа прогноза суточного изменения скидки магазина по сопоставимым SKU."""
import numpy as np
import pandas as pd

THRESHOLDS = (3, 5, 10)
WINDOWS = (3, 7, 10, 14, 21, 30)
MIN_HISTORY = 42
MIN_EVENTS = 5
MIN_CHECK = 28
CHECK_DAYS = 84


def indicators(d):
    """Строка датирована последним завершённым днём окна. Пропуск не равен нулю."""
    data = {}
    for n in WINDOWS:
        totals = d[["spend", "revenue", "drr_spend", "drr_revenue", "units"]].rolling(n).sum()
        for key in ("spend", "revenue", "units"):
            previous = totals[key].shift(n)
            data[f"{key}_{n}"] = 100 * (totals[key] / previous.where(previous > 0) - 1)
        drr = 100 * totals.drr_spend / totals.drr_revenue.where(totals.drr_revenue > 0)
        data[f"drr_{n}"] = drr - drr.shift(n)
        data[f"price_{n}"] = 100 * d.price_change.rolling(n).mean()
    return pd.DataFrame(data, index=d.index).replace([np.inf, -np.inf], np.nan)


def features(d, history):
    x = history.copy()
    x["last"] = d.y
    x["trend"] = d.y.rolling(7, min_periods=5).mean()
    x["coverage"] = d.n
    for lag in (1, 3, 7, 10, 14, 21, 30):
        x[f"ad_lag_{lag}"] = d.ratio.shift(lag - 1)
        x[f"drr_lag_{lag}"] = d.drr.shift(lag - 1)
    return x.replace([np.inf, -np.inf], np.nan)


def estimate(train, target, test):
    """Вероятности взаимоисключающих диапазонов и регрессия величины с учётом диапазона."""
    from sklearn.linear_model import LogisticRegression, Ridge

    y = target.to_numpy(float)
    # Масштаб, заполнение и состав признаков определяются внутри каждого обучения.
    scale = train.std()
    keep = scale.index[(scale > 1e-8) & (train.count() >= 15)]
    center = train[keep].mean()

    def transform(frame):
        z = ((frame[keep] - center) / scale[keep]).fillna(0).clip(-4, 4)
        return z.to_numpy(float)

    a, b = transform(train), transform(test)
    bands = np.digitize(y, THRESHOLDS)
    freq = np.bincount(bands, minlength=4) / len(y)
    probs = np.tile(freq, (len(b), 1))
    if len(np.unique(bands)) > 1 and a.shape[1]:
        classifier = LogisticRegression(C=0.03, max_iter=300).fit(a, bands)
        probs[:, classifier.classes_] = classifier.predict_proba(b)
    # Регрессия остатков внутри диапазона. В прогноз поступают вероятности,
    # фактический диапазон известен только на обучающих датах.
    means = np.array([y[bands == k].mean() if freq[k] else 0. for k in range(4)])
    adjustment = np.zeros(len(b))
    if a.shape[1]:
        adjustment = Ridge(alpha=100).fit(a, y - means[bands]).predict(b)
    conditional = np.clip(means + adjustment[:, None], [-100, 3, 5, 10], [3, 5, 10, 100])
    change = (probs * conditional).sum(axis=1)
    cumulative = probs[:, :0:-1].cumsum(axis=1)[:, ::-1]
    return change, cumulative, np.cumsum(freq[::-1])[::-1][1:]


def forecast(x, y, today, horizon):
    # Признаки с конца вчерашнего дня общие для трёх дат.
    # Прогнозируем суточное изменение именно в указанный день.
    offset = pd.Timedelta(days=horizon - 1)
    day = today + offset
    available = x.shift(horizon).reindex(y.index)
    available_day = y.index[y.notna() & (y.index < today)]
    result = dict(day=day, horizon=horizon, dates=0, thresholds=[], status="мало истории")
    if len(available_day) < MIN_HISTORY:
        return result
    checks = []
    for start in pd.date_range(today - offset - pd.Timedelta(days=CHECK_DAYS), today - offset, freq="7D", inclusive="left"):
        # На начало прогноза последняя известная цель строго раньше start.
        train = available_day[available_day < start]
        test = available_day[(available_day >= start + offset) &
                             (available_day < start + offset + pd.Timedelta(days=7))]
        if len(train) < MIN_HISTORY or not len(test):
            continue
        change, prob, base = estimate(available.loc[train], y.loc[train], available.loc[test])
        checks.extend((value, pred, p, base) for value, pred, p in zip(y.loc[test], change, prob))
    result["dates"] = len(checks)
    if len(checks) < MIN_CHECK:
        return result
    future = x.loc[[today - pd.Timedelta(days=1)]]
    change, prob, _ = estimate(available.loc[available_day], y.loc[available_day], future)
    actual = np.array([row[0] for row in checks])
    predicted = np.array([row[1] for row in checks])
    error = np.abs(actual - predicted)
    jumps = actual >= THRESHOLDS[0]
    result.update(status="", change=change[0], mae=error.mean(), baseline=np.abs(actual).mean(),
                  jump_mae=error[jumps].mean() if jumps.any() else None)
    for i, threshold in enumerate(THRESHOLDS):
        event = (actual >= threshold).astype(float)
        score = np.mean([(r[2][i] - hit)**2 for r, hit in zip(checks, event)])
        reference = np.mean([(r[3][i] - hit)**2 for r, hit in zip(checks, event)])
        enough = min(event.sum(), len(event) - event.sum()) >= MIN_EVENTS
        result["thresholds"].append(dict(threshold=threshold, events=int(event.sum()),
            probability=prob[0, i] if enough else None, brier=score, base_brier=reference,
            status=("мало событий" if not enough else
                    "лучше частоты" if score < reference else "нет выигрыша у частоты")))
    return result


def analyze(d, today):
    prior = d.loc[d.index < today].copy()
    if prior.empty:
        return dict(forecasts=[], events=[], comparisons=[])
    prior = prior.reindex(pd.date_range(prior.index.min(), today - pd.Timedelta(days=1)))
    prior["y"] = pd.to_numeric(prior.y, errors="coerce")
    prior.loc[prior.skip != 0, "y"] = np.nan
    prior.loc[prior.spend.isna(), ["drr_spend", "drr_revenue"]] = np.nan
    history = indicators(prior)
    x = features(prior, history)
    y = prior.y.dropna().astype(float)
    events = []
    comparisons = []
    before = history.shift(1)
    for day, value in y[y >= THRESHOLDS[0]].items():
        events.append(dict(day=day, change=value, sale=bool(prior.at[day, "sale"]),
                           values=before.loc[day].to_dict()))
    # Сравниваем с обычными днями вне распродаж. Это описание истории.
    regular = y[prior.loc[y.index, "sale"] == 0]
    for limit in THRESHOLDS:
        high = before.loc[regular.index[regular >= limit]]
        low = before.loc[regular.index[regular < THRESHOLDS[0]]]
        for col in before:
            a, b = high[col].dropna(), low[col].dropna()
            if min(len(a), len(b)) >= MIN_EVENTS:
                comparisons.append(dict(threshold=limit, factor=col, events=len(a), controls=len(b),
                                        before=a.median(), normal=b.median()))
    forecasts = [forecast(x, prior.y, today, h) for h in (1, 2, 3)]
    return dict(forecasts=forecasts, events=events, comparisons=comparisons)
