# Price Alert BY — реальные скидки магазинов Беларуси

Production-ready Telegram-бот (Python 3.11+, aiogram 3, PostgreSQL, Redis/ARQ,
FastAPI + SQLAdmin) для отслеживания **реальных** скидок, истории цен и
ценовых аномалий в интернет-магазинах Беларуси. Все цены — в **BYN**.

> **Wildberries и Ozon не поддерживаются** — сознательно, на уровне реестра
> адаптеров.

## Главная идея

Бот **не верит зачёркнутым ценам магазинов**. Для каждого товара ведётся
ежедневная история цен, а «обычная цена» — это **медиана цен за последние
30 дней** (без учёта текущей цены). Настоящая скидка:

```
discount_pct = (median_30d − current_price) / median_30d × 100
```

Уведомление отправляется, только если скидка от медианы превышает порог и
истории ≥ 7 дней, — либо цена стала новым историческим минимумом.

* **Ценовая аномалия** — скидка от медианы ≥ 40% (настраивается) при товаре в
  наличии: возможная ошибка цены или короткая акция.
* **Один fetch на всех**: если 500 человек следят за одним товаром, цена
  запрашивается один раз за цикл сканирования, а затем матчится со всеми
  подписками.

## Возможности

| Функция | Что умеет |
|---|---|
| Отслеживание по ссылке | URL товара → карточка, текущая цена, медиана; цели: −5/−10/−20/−30%, любое снижение, появление в наличии, своя цена в BYN |
| Подписки-фильтры | магазины (один/несколько/все), ключевые слова include/exclude, диапазон цен, мин. % реальной скидки, мин. экономия BYN, только в наличии, только исторический минимум, только аномалии |
| История цен | PNG-график (matplotlib Agg) за 7/30/90 дней + мин/медиана/макс/текущая |
| Аномалии | автоматическое обнаружение падения ≥ 40% от медианы (Premium/PRO) |
| Канал-воронка | лучшие скидки в публичный канал с задержкой 45 мин + кнопка на бота |
| Антиспам | повтор по тому же товару подавляется 36 ч, если цена не упала ещё ≥ 4%; перед отправкой цена/наличие перепроверяются |
| Отложенные уведомления | Free +60 мин, Premium +5 мин, PRO — сразу (очередь `notification_queue`) |
| Рефералы | +7 дней подписки рефереру за друга (до 10 бонусов) |
| Платежи | Telegram Stars (XTR), ручная выдача админом, подписанный webhook внешних BYN-провайдеров |
| Админка | SQLAdmin (`/admin`) + бот-команды `/admin`, `/grant` |
| Внешняя интеграция | исходящий signed webhook о найденных скидках (`EXTERNAL_DISCOUNT_WEBHOOK_URL`) для сравнения с б/у рынком + входящий webhook внешнего парсера |

### Тарифы (Freemium)

| | Free | Premium (12 BYN/30д) | PRO (25 BYN/30д) |
|---|---|---|---|
| Товаров по ссылке | 3 | 50 | 300 |
| Подписок-фильтров | 1 | 15 | 100 |
| История цен | 7 дн. | 90 дн. | вся |
| Задержка уведомлений | 60 мин | 5 мин | 0 |
| Ценовые аномалии | — | ✅ | ✅ |
| Фильтр по сумме экономии | — | ✅ | ✅ |

Лимиты — в одном месте: `price_alert_bot/domain/tiers.py`.

## Магазины и адаптеры

Активные адаптеры (MVP): **DNS** (`dns-shop.by`), **21vek.by**,
**5element.by**, **Onliner Каталог** (`catalog.onliner.by`, JSON API + HTML
fallback). Заготовки со статусом `disabled` в БД: sila.by, amd.by,
newton.by, 7745.by, emall.by, goldapple.by, oz.by, oma.by.

Каждый адаптер — плагин над `BaseStoreAdapter`
(`can_handle_url / fetch_product_by_url / fetch_catalog_batch / normalize_url`).
Стратегии: официальное API / JSON-эндпоинты / HTML (JSON-LD → embedded JSON →
CSS-селекторы из конфига). Общий HTTP-клиент: per-domain rate limit,
backoff на 429/5xx с учётом `Retry-After`, настраиваемые UA/прокси.

> ⚠️ **Перед production**: селекторы и эндпоинты в конфигах адаптеров
> (`price_selectors`, шаблоны API Onliner) помечены `TODO(store)` — сверьте с
> актуальной разметкой/ответами живых страниц и фидами магазинов. Капчи,
> логины и обход защит не реализованы: уважайте robots/ToS и rate limits.

**Как добавить магазин**: скопируйте HTML-адаптер, заполните
`AdapterConfig` (домены, селекторы/эндпоинты), зарегистрируйте класс в
`adapters/registry.py`, выполните сид и включите `stores.is_active` в
админке. Ядро менять не нужно. Юнит-тесты адаптеров — на fixture HTML/JSON
(`tests/fixtures/`).

## Архитектура

```
Telegram ──► bot (aiogram, FSM) ──► PostgreSQL ──► api/admin (FastAPI+SQLAdmin)
                │                        ▲                ▲ payments webhook
                └──── Redis (FSM)        │                │
                                         │                │
scheduler ──► ARQ worker ──► adapters ──► pricing (история+медиана)
                │                                  │
                ├─ matching ─► notification_queue ─┴─► delivery (с перепроверкой цены)
                └─ channel poster (задержка 45 мин) ──► Telegram-канал
                                                    └─► external webhook (signed)
```

Ключевые модули: `domain/` (чистая аналитика: медиана, аномалии, дедуп,
тарифы), `services/` (ingestion, matching, charts, billing, referrals),
`adapters/` (магазины), `workers/` (ARQ + scheduler), `bot/` (aiogram),
`api/` (FastAPI + SQLAdmin), `db/` (SQLAlchemy 2.0 + seed).

## Быстрый старт (Docker)

```bash
cp .env.example .env       # заполните BOT_TOKEN, ADMIN_PASSWORD, секреты
docker compose up -d --build
docker compose exec bot python -m price_alert_bot.db.seed
```

Сервисы: `postgres`, `redis`, `migrate` (alembic upgrade head), `bot`,
`worker` (ARQ), `scheduler`, `api` (http://localhost:8000, админка `/admin`,
health `/health`).

## Локальный запуск

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
docker compose up -d postgres redis
cp .env.example .env       # DATABASE_URL=postgresql+asyncpg://...@localhost...
alembic upgrade head
python -m price_alert_bot.db.seed
python -m price_alert_bot.bot.main
arq price_alert_bot.workers.tasks.WorkerSettings   # в отдельном терминале
python -m price_alert_bot.workers.scheduler        # в отдельном терминале
uvicorn price_alert_bot.api.main:app --host 0.0.0.0 --port 8000
```

## Конфигурация (`.env`)

См. `.env.example`. Главное: `BOT_TOKEN`, `BOT_USERNAME`,
`TELEGRAM_CHANNEL_ID/LINK`, `ADMIN_TELEGRAM_IDS`, `DATABASE_URL(_SYNC)`,
`REDIS_URL`, `PAYMENT_WEBHOOK_SECRET`, пороги скидок/аномалий
(`ANOMALY_DISCOUNT_PCT=40`, `REAL_DISCOUNT_MIN_PCT=5`), задержки по тарифам,
`CHANNEL_POST_DELAY_MINUTES=45`, rate limits, `ADMIN_USERNAME/PASSWORD`.

## Платежи

* **Telegram Stars**: тарифы → кнопка покупки → `send_invoice(XTR)` →
  `successful_payment` → Premium/PRO (+ идемпотентность по charge id).
  Курс `stars_per_byn` — в `TelegramStarsProvider`, настройте под актуальный
  курс XTR.
* **Вручную**: `/grant <telegram_id> <premium|pro> <days>` в боте или
  SQLAdmin (`payments.provider=manual`).
* **Внешний BYN-провайдер**: `POST /webhooks/payments/external` с заголовком
  `X-Signature: hex(hmac_sha256(PAYMENT_WEBHOOK_SECRET, canonical_json))`,
  тело: `{user_id, tier, period_days, external_id, amount, currency}`.

## Тесты

```bash
pytest            # 74 теста: медианы/скидки, matching+тарифы, адаптеры
                  # (fixture HTML/JSON), биллинг, графики, DB-интеграция (SQLite)
ruff check price_alert_bot tests
```

## Структура проекта

```
price_alert_bot/
  config.py            # pydantic-settings (.env)
  domain/              # tiers.py, discount.py — чистая бизнес-логика
  db/                  # models.py (10 таблиц), session.py, seed.py
  adapters/            # base, http_client, parsers, dns, vek21, element5,
                       # onliner, stubs (8 disabled), registry
  services/            # pricing, matching(_service), charts, billing,
                       # referrals, external webhook
  workers/             # tasks.py (ARQ: scan/match/deliver/channel), scheduler.py
  bot/                 # main, handlers/, keyboards, callbacks, states, middlewares
  api/                 # main.py (webhooks, health), admin.py (SQLAdmin)
migrations/            # Alembic (0001_initial)
tests/                 # pytest + fixtures HTML/JSON
docker-compose.yml, Dockerfile, pyproject.toml, .env.example
```

Схема БД: `users`, `stores`, `categories`, `products`
(уникальность `store+external_id`), `price_history`
(индекс `product_id+recorded_at`), `price_alerts`, `filter_subscriptions`,
`detected_discounts`, `notification_queue`, `payments`.
