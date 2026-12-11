# Salesbench

Учебное сравнение четырёх архитектур аналитического помощника для SQL-данных. Команда — Романов Сергей и Александра Железнова.

Pipeline, Agent, MAS-1 и MAS-2 работают через общее ядро. Пользователь получает сводку, проверяемую таблицу, график, SQL, шаги и ресурсы. Доступны искусственная база из 48 заказов и реальный набор Olist. Реальные измерения по новой схеме ещё не выполнены. [Исторический эксперимент](docs/historical-experiment.md) · [Решения ADR](docs/adr/README.md) · [Handoff](docs/handoff.md)

## Запуск с Docker

Нужны Docker Engine и Docker Compose. В корне проекта выполните:

```bash
cp .env.example .env
docker compose up --build --wait db web
```

Веб-приложение доступно на [127.0.0.1:8000](http://127.0.0.1:8000). PostgreSQL доступен с хоста на порту 55432. Compose создаёт учебные таблицы и роль чтения. Задайте локально в `.env` ключ, ID модели и URL провайдера для анализа. Административное подключение используется только сервисом импорта и тестами.

```bash
docker compose run --build --rm tests
docker compose run --rm app ask --dataset fixture --variant mas2 'Сколько всего заказов с любым статусом?'
```

При изменении `.env` пересоздайте веб-контейнер через `docker compose up -d web`. Для остановки контейнеров с сохранением данных выполните `docker compose down`.

## Локальный запуск

Нужны Python 3.11+, PostgreSQL 14+ и `psql`. Порт в примере `.env` — 5432. Если PostgreSQL запущен на другом порту, замените его в DSN и в команде `psql`.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
psql -d postgres -f scripts/setup_local.sql
.venv/bin/python init_db.py
.venv/bin/python -m salesbench.web --port 8000
```

`psql` запускается от администратора PostgreSQL. При необходимости укажите подходящего пользователя через `-U` и хост через `-h`. В интерфейсе выберите «Учебные продажи», Pipeline и вопрос «Сколько всего заказов с любым статусом?». Ожидается 48. Эквивалентная команда:

```bash
.venv/bin/python main.py ask --dataset fixture --variant pipeline 'Сколько всего заказов с любым статусом?'
.venv/bin/python -m unittest discover -s tests -v
```

Чтобы прогнать сохранённые демонстрационные сценарии без ключа, выполните `.venv/bin/python main.py --backend demo`. [Команды исторической версии](docs/legacy-readme.md)

## Настройка модели

В `.env` заполните `OPENAI_API_KEY`, `LLM_ENDPOINT=https://polza.ai/api/v1` и `LLM_MODEL=qwen/qwen3.6-flash` для основного кандидата пилота. Укажите актуальные цены за миллион токенов через `LLM_CURRENCY=RUB`, `LLM_INPUT_PRICE_RUB` и `LLM_OUTPUT_PRICE_RUB`. Для USD используйте одноимённые переменные с суффиксом `_USD`. Без ставок итоговая стоимость неизвестна. [Модели, параметры и верификация](docs/adr/002-model.md)

## Импорт Olist v2

Скачайте архив версии 2 с Kaggle CLI и распакуйте в `data/olist/v2/`. Для CLI может понадобиться локальная авторизация Kaggle. При ручном скачивании выберите версию 2 в карточке, затем распакуйте девять CSV в ту же папку. [Olist на Kaggle](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)

```bash
mkdir -p data/olist/v2
kaggle datasets download -d olistbr/brazilian-ecommerce -p data/olist
unzip -n data/olist/brazilian-ecommerce.zip -d data/olist/v2
```

Команда Kaggle CLI скачивает текущую версию. Если источник переключится на новую, для воспроизведения V2 используйте ручной выбор версии и сверку SHA-256. Проверенный при разработке архив можно также получить по [прямому URL версии 2 на Kaggle](https://www.kaggle.com/api/v1/datasets/download/olistbr/brazilian-ecommerce?datasetVersionNumber=2).

```bash
# Локально, с OLIST_ADMIN_URL и OLIST_DATABASE_URL из .env
.venv/bin/python -m salesbench.olist data/olist/v2 --version 2
.venv/bin/python -m experiments.verify data/olist/v2

# Через Docker, на томе Compose и в отдельной схеме olist
docker compose run --build --rm olist-import
```

Импорт сохраняет манифест в PostgreSQL и печатает его как JSON. Сравните хеши и статистику с [проверенным импортом](docs/olist-import-v2.json). Сырые CSV исключены из Git и Docker build context. Пример для Olist — «Сколько всего заказов в Olist с любым статусом?», ожидается 99 441.

## Эксперименты

```bash
.venv/bin/python -m experiments.run --phase pilot --check-gold
.venv/bin/python -m experiments.run --phase full --repeat 3
.venv/bin/python -m experiments.run --phase full --check-gold
```

Проверка эталонов и расчёт плана без `--execute` бесплатны. Python в Docker запускается с `docker compose run --rm --entrypoint python app -m experiments.run ...`.

После согласования бюджета сначала запустите пилот `--phase pilot --repeat 1 --execute --budget N`, где N — согласованная сумма в настроенной валюте. По пилоту зафиксируйте модель, маршрут, лимиты и цены. Основное сравнение с двумя абляциями запускается отдельно через `--phase full --repeat 3 --execute --budget N`. Результаты сохраняются в новой папке под `results/`. [План, таблица конфигураций и статус результатов](docs/experiment.md)

После пилота откройте `pilot.html` из папки результатов или выберите «Разбор пилота» на сайте и загрузите `plan.json` и `runs.jsonl`. Разбор работает без дополнительных обращений к модели. [Состав записи и восстановление отчёта](docs/experiment.md#разбор-записи-пилота)
