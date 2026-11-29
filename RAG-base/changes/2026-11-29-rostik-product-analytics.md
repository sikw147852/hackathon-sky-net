# 2026-11-29 — Продуктовая аналитика (6 блоков), гео-спрос СПб/ЛО и телеметрия пилота (`feat/product-analytics`)

- **Дата:** 29.11.2026
- **Автор:** Ростик
- **Ветка:** `feat/product-analytics` (создана в отдельном worktree от `feat/night-integration`, объединена с UI-коммитом `3a8e1a8`)

---

## 1. Что реализовано

1. **Хранилище PII-free телеметрии (`skynet_domain/storage.py`):**
   - Добавлена таблица `session_analytics` и индекс `idx_session_analytics_source_time` без изменения таблиц `tickets` и `session_checkpoints` (без хранения `phone`, `first_name`, `last_name`, `caller_id`, `flat`, `needs.notes`).
   - Добавлены методы `upsert_session_analytics`, `update_session_voice_metrics`, `list_session_analytics`, `list_session_checkpoints_raw`, `delete_demo_analytics`; нумератор `_next_ticket_id` переведён на `MAX` суффикса, чтобы идемпотентное пересоздание демо-пакета не вызывало коллизий `ticket_id`.

2. **Детерминированный движок 6-блочной аналитики и гео-районов (`skynet_domain/analytics.py`):**
   - **`resolve_district_and_metro(city, street)`:** строит индекс по 73 станциям метро и 4 838 улицам из `data/spb_streets_data.json` + пригородам ЛО (`Мурино`, `Кудрово`, `Шушары`, `Парголово`, `Колпино`, `Пушкин`, `Янино`, `Бугры`, `Всеволожск`, `Новогорелово`).
   - **Честная изоляция выручки и legacy-данных:** `build_analytics_summary` объединяет `session_analytics` с уже существующими `tickets`/`session_checkpoints` без дублей и **строго** считает выручку, средний чек, пост-промо ARPU, 12-мес. потенциал и тарифный микс только по подтверждённым заказам `ORDER` (исключая `CHK`/`PLN`/`B2B`/`TECH_SUPPORT`).
   - **6 аналитических блоков + KPI-обзор:**
     1) Воронка обращений (8 шагов с `%` от старта и от шага), итоги и точки отвала + спасённые через `Session Resume 30 мин`.
     2) Популярность тарифов `ORDER`, средний чек, периоды оплаты, допродажа роутеров/Mesh (`Attach Rate`) и влияние ИИ-консультанта (смена тарифа, перехват слабого/недоступного тарифа).
     3) Неудовлетворённый спрос и районы СПб/ЛО: разбивка по статусам домов, районам и ближайшему метро, топ непокрытых адресов (`CHK`/`PLN`) и счётчик предотвращённых холостых выездов.
     4) Профиль клиентов (средняя семья, расчётная нагрузка, 7 сегментов) и топ из 18 возражений `dialog/flows.py`.
     5) Комплаенс `PostCallAuditor`: средний балл и прохождение каждого из 7 правил, контроль `0` галлюцинаций цен.
     6) Голосовая телеметрия и SLA (Voice Ops по `call_logs/*/analysis.json`): AHT, E2E `p50/p95`, `GigaAM-v3` (`0 ₽/мин`), TTS TTFB, `%` попаданий в RAM-кэш мостиков, перебивания, чистота звука.
   - **Экспорт и чистый клон:** `export_analytics_csv` (UTF-8 BOM, без ПДн) и идемпотентный `seed_demo_analytics` (реальный прогон 36 сценариев `tests/arena/scenarios.json` + 4 реалистичных отвала под тегом `arena_demo`).

3. **Телеметрия диалога, голоса и FastAPI (`dialog/state.py`, `dialog/engine.py`, `voice_core/ws_bridge.py`, `app/server.py`):**
   - В `DialogRuntimeContext` и `MarinaDialogEngine` добавлен неблокирующий сбор стартов (точный знаменатель воронки), смен адреса/тарифа, всех возражений (`all_objections_seen`) и итогов аудита.
   - `VoiceSessionOrchestrator` передаёт `channel="voice"` и в `finally` дописывает `duration_s`, `latency_p50_ms`, `barge_in_count` и `AuditReport`.
   - В `app/server.py` добавлены `GET /api/analytics/summary`, `GET /api/analytics/export.csv`, `POST /api/analytics/seed-demo`, `DELETE /api/analytics/demo`.

4. **Минималистичный Apple Pro UI (`web_ui/static/analytics-view.js`, `index.html`, `live-app.js`):**
   - Вкладка `Аналитика` с фильтром `Все / Живые / Демо`, кнопками `Обновить`, `Прогнать демо (36)`, `Очистить демо` и `CSV`, строго на токенах `tokens.css` (Midnight Slate & Soft Porcelain).
   - Сводка смены `#analyticsPulseStrip` под карточкой менеджера на вкладке `Звонок`; в `Clean Mode` (`?clean=1` / `H`) полностью скрыта, сохраняя кадр `1440×900` (`bodyHeight = 814.17 px <= 900 px`).

---

## 2. Проверки

- `node --check web_ui/static/live-app.js web_ui/static/snapshot-adapter.js web_ui/static/analytics-view.js`: **exit 0**.
- `.venv/bin/pytest -v`: **128 passed in 53.30s** (`0 failed`, включая 3 новых сквозных теста `tests/test_analytics.py` и все 125 существующих тестов после слияния с `3a8e1a8`).
- `.venv/bin/python -m tests.arena.run_arena`: **36/36 passed (100.0%)**, `avg_audit=100/100`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`.
- **Headless Chrome (`1440×900`) против локального Uvicorn:** `0` ошибок консоли, `0` HTTP `>=400`, проверены тёмная и светлая темы на вкладке `Аналитика` (`41` сессия, 5 KPI, 6 блоков), полоса `#analyticsPulseStrip` на `Звонок` и `Clean Mode` (`bodyHeight=814.17 px <= 900 px`).
- **Кросс-ревью (`reviewer`):** `VERDICT: APPROVE` (`0 BLOCKING`), аудит секретов и приватности (отсутствие `/Users/`, ключей и `data/runtime/*` в Git) пройден.
