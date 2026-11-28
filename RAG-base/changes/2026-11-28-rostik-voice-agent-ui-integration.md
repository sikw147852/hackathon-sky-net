# 2026-11-28 — Интеграция нового Pitch UI (`feat/voice-agent-ui`) с живым агентом Мариной

- **Исполнитель:** Ростик.
- **Источник UI:** ветка сокомандника `origin/feat/voice-agent-ui` (`6f62342`).
- **Целевая ветка:** `feat/arena-qa-and-pitch`.
- **Изменённые и добавленные файлы:**
  - `web_ui/static/tokens.css` (импортирован из `feat/voice-agent-ui`)
  - `web_ui/static/snapshot-adapter.js` (новый: маппинг `ConsultState`/`TicketRecord`/`AuditReport` → `CallSnapshot` + 7 актуализированных сценариев)
  - `web_ui/static/index.html` (новый главный Pitch UI с сохранением всех `data-od-id` и `#id` и живым `.live-dock`)
  - `web_ui/static/live-app.js` (новый: `orbEngine` с реакцией на аудио RMS + WebSocket `/ws/voice/...` + 5 флагов + Тарифы + Карточка менеджера + Session Resume 30м + Clean Mode)
  - `web_ui/static/classic.html`, `web_ui/static/classic-app.js`, `web_ui/static/classic.css` (сохранён прежний отладочный интерфейс на `/classic`)
  - `app/server.py` (добавлен маршрут `GET /classic`)
  - `docs/ui-design/` (`DESIGN.md`, `ACCEPTANCE_REPORT.md`, `README.md`) и `docs/preview-{dark,light}.png`
  - `tests/test_voice_and_api.py` (добавлены проверки `/`, `/classic` и статических модулей)

## Что сделано
1. **Полностью сохранён визуальный дизайн и инварианты из `feat/voice-agent-ui`:**
   - Темы **Midnight Slate (`dark`)** и **Soft Porcelain (`light`)** из `tokens.css` (`--type-alpha: 0.80`), стеклянная 2D-сфера `244×244px` (`#orbCanvas`, расширена `pulse()` и `setAudioLevel(rms)`), лента транскрипта `232px`, 5 флагов без разделителей, пропорциональная семантическая заливка тарифов `.tariff-fill-bg` без прогресс-баров, 6-строчная «Карточка менеджера», обзор «Состояния · 7» и чистый полноэкранный режим (`H` / `?clean=1` / `#cleanModeBtn`).
2. **Подключены 5 флагов, тарифы и карточка менеджера к живому бэкенду:**
   - В `snapshot-adapter.js` реализована функция `buildLiveSnapshot()`, переводящая живые события WebSocket (`ready`, `session_resumed`, `transcript`, `filler_start`, `agent_reply`, `state_update`, `ticket_created`, `audit_report`) в 5 статусных флагов (`Приветствие и цель`, `Проверка адреса`, `Нагрузка и устройства`, `Тариф и роутер`, `Время визита мастера`), рейтинг тарифов (`bars: 1..5`) и 6-строчную карточку менеджера с памяткой и оценкой аудитора (`0–100`).
3. **Актуализированы все 7 эталонных сценариев (`SCENARIOS`) под реальные данные SkyNet:**
   - Персона **Марина** (женский род, без штампов колл-центра и без произнесения кодов моделей в репликах `messages`).
   - Исправлена фактура тарифов и оборудования: добавлены цены после акции (`Т-400`, `Т-100`, `Т-1000`), полугодовой абонемент `Т-400 / Т-500` в сценарии `success` (`SKY-2026-0042`), убран миф про рассрочку/аренду роутера в сценарии `dropped` (вместо этого — чекпоинт 30 мин, бесплатная настройка своего роутера или старт со 100 Мбит/с за `325 ₽`), реальные номера тикетов (`SKY-2026-0042`, `SUP-2026-0018`, `CHK-2026-0009`), CTA ожидания — прямой запуск живого звонка Марине.

## Проверка
- `.venv/bin/pytest -v` — **24/24 passed**.
- `.venv/bin/python -m tests.arena.run_arena` — **36/36 passed (100.0%)**, `avg_audit=100/100`.
- Headless Google Chrome (Playwright) по `http://127.0.0.1:8000`: проверены темы `dark` и `light`, живой прогон Сценария 1 (все 5 флагов `done`, `SKY-...`, аудит `100/100`), живой прогон Сценария 2 (`flag-row stopped`, `CHK-...`, `.tariff-notice`), все 7 статических сценариев (0 утечек кодов моделей в репликах), экран «Состояния · 7», чистый режим и `/classic`.
