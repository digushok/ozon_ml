"""Ход расчёта для шкалы в интерфейсе: процент, этап и сколько обычно длится шаг — в маленьком JSON-файле.

Пишет процесс расчёта, читает сервер. Файл, а не ml.db: база в расчёте занята одной транзакцией.

Доли этапов на шкале — по времени этапов прошлого удачного расчёта того же вида (демо или база Статистики,
файл ml-stage-times.json рядом с файлом хода). Без прошлого расчёта — по замерам на демо. Так шкала не стоит
на 97% половину расчёта, когда долгие этапы (реклама, смены цены) в конце."""
import json
import os
import time
from pathlib import Path

# Порядок этапов и сколько секунд они идут по умолчанию (замер на демо 0.14.0).
ORDER = ("prep", "features", "check", "details", "forecast", "fill", "explain", "explain_batch",
         "advice", "ads", "price", "reaction", "research", "save")
DEFAULT = dict(prep=1., features=.4, check=2.2, details=2., forecast=.1, fill=.1, explain=1.2, explain_batch=.6,
               advice=.05, ads=4., price=8., reaction=2., research=1., save=.1)
TIMES = "ml-stage-times.json"

FILE = None
_s = None


def _times_file():
    return FILE.with_name(TIMES) if FILE is not None else None


def start(path, kind="real"):
    """kind — demo или real: у демо и настоящей базы разное время этапов."""
    global FILE, _s
    FILE = Path(path) if path else None
    times, known = dict(DEFAULT), False
    f = _times_file()
    if f is not None:
        try:
            saved = json.loads(f.read_text(encoding="utf-8")).get(kind) or {}
            if all(isinstance(saved.get(k), (int, float)) for k in ORDER):
                times, known = {k: float(saved[k]) for k in ORDER}, True
        except (OSError, ValueError, AttributeError):
            pass
    # Этап, которого в прошлый раз не было (0 с), всё равно получает каплю шкалы.
    times = {k: max(v, .05) for k, v in times.items()}
    _s = dict(kind=kind, times=times, known=known, total=sum(times.values()), key=None, label="", n=1, i=0,
              began=time.monotonic(), measured={}, last=0.)


def stage(key, label, n=1):
    """Начало этапа key из ORDER из n одинаковых шагов (например, обучений модели)."""
    if _s is None:
        return
    _close()
    _s.update(key=key, label=label, n=max(int(n), 1), i=0, began=time.monotonic(), count=True)
    _write()


def tick():
    """Один шаг текущего этапа: вызывается после каждого обучения модели, магазина и т. п."""
    if _s is None or _s["key"] is None:
        return
    _s["i"] = min(_s["i"]+1, _s["n"])
    _write()


def at(i, n):
    """Ход внутри этапа, когда шагов заранее не знали: i из n (страницы копии базы, магазины исследования)."""
    if _s is None or _s["key"] is None:
        return
    _s["n"] = max(int(n), 1)
    _s["i"] = max(0, min(int(i), _s["n"]))
    _s["count"] = False          # «1234 из 50000» страниц в подписи не нужно — только шкала
    _write()


def done():
    """Расчёт удался: запоминаем время этапов для следующего раза."""
    if _s is None:
        return
    _close()
    f = _times_file()
    if f is None:
        return
    try:
        allk = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(allk, dict):
            allk = {}
    except (OSError, ValueError):
        allk = {}
    allk[_s["kind"]] = {k: round(_s["measured"].get(k, 0.), 2) for k in ORDER}
    _atomic(f, allk)


def _close():
    if _s["key"] is not None:
        _s["measured"][_s["key"]] = _s["measured"].get(_s["key"], 0.)+time.monotonic()-_s["began"]


def _write():
    if FILE is None:
        return
    t, key, n, i = _s["times"], _s["key"], _s["n"], _s["i"]
    before = sum(t[k] for k in ORDER[:ORDER.index(key)])
    w, total = t[key], _s["total"]
    done_s = before+w*i/n
    pct = max(_s["last"], min(99., 100*done_s/total))
    _s["last"] = pct
    upto = max(pct, min(99.5, 100*(before+w*min(i+1, n)/n)/total))
    label = _s["label"]+(" · "+str(i)+" из "+str(n) if n > 1 and _s.get("count", True) else "")
    _atomic(FILE, dict(pct=round(pct, 1), upto=round(upto, 1), stage=label, at=time.time(),
                       eta=round(w/n if i < n else 0., 2), left=round(max(total-done_s, 0.), 1), known=_s["known"]))


def _atomic(f, data):
    tmp = f.with_name(f.name+".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)
    except OSError:
        pass


def read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
