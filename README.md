# Аналитика Ozon

Скидка по заказам FBO с известной оплатой покупателя. Только локальные расчёты, без ключей и запросов к Ozon. [Установка и откат](server/README.md) · [Словарь](docs/data_dictionary.md).

Python 3.12. Установите зависимости командой `pip install -r requirements.txt`, затем `python app.py`. Откройте http://127.0.0.1:8765 и нажмите «Демо». Проверки — `python -m unittest discover -s tests -t . -v`.
