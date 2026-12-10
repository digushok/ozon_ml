"""Ход расчёта для шкалы в интерфейсе: процент, этап и граница этапа в маленьком JSON-файле.

Пишет процесс расчёта, читает сервер. Файл, а не ml.db: база в расчёте занята одной транзакцией."""
import json
import os
import time
from pathlib import Path

FILE = None
_span = None


def start(path):
    global FILE, _span
    FILE = Path(path) if path else None
    _span = None


def step(pct, stage, upto=None):
    """pct — сделано, upto — где закончится текущий этап (шкала плавно идёт к нему по времени)."""
    if FILE is None:
        return
    data = dict(pct=round(float(pct), 1), upto=round(float(max(pct, upto if upto is not None else pct)), 1),
                stage=stage, at=time.time())
    tmp = FILE.with_name(FILE.name+".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, FILE)
    except OSError:
        pass


def span(a, b, n, stage):
    """Этап из n одинаковых шагов (обучений модели) от a до b процентов."""
    global _span
    n = max(int(n), 1)
    _span = [a, b, n, 0, stage]
    step(a, stage+" · 0 из "+str(n), a+(b-a)/n)


def tick():
    """Один шаг текущего этапа: вызывается после каждого обучения модели."""
    if _span is None:
        return
    a, b, n, i, stage = _span
    i = min(i+1, n)
    _span[3] = i
    pct = a+(b-a)*i/n
    step(pct, stage+" · "+str(i)+" из "+str(n), min(b, pct+(b-a)/n))


def read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
