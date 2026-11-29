# Минималистичный светлый Web UI, анимации орба/чата/сценария и откат `/prev`

- **Ветка / worktree:** `feat/ui-minimal-animations` (`/Users/rostislavkurskiy/.gemini/antigravity/scratch/sky-ui-minimal`)
- **Дата:** 2026-11-29

## Что сделано
1. **Светлая палитра и гармонизированные статусы ([tokens.css](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/sky-ui-minimal/web_ui/static/tokens.css)):**
   - Оставлена только светлая тема *Airy Soft Porcelain* (`#f3f6fb` / `rgba(255, 255, 255, 0.88)`), убраны переключение в тёмную тему и фиолетовый `--warn`.
   - Выполнено (`--success`), уточняется (`--warn`, янтарный), недоступно/отказ (`--danger`, коралловый), активно (`--accent-*`, небесный) и кнопки звонка (`--call-green`, `--hangup-red`) выровнены по яркости и прозрачности.
2. **Минимализм и живой орб ([index.html](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/sky-ui-minimal/web_ui/static/index.html), [live-app.js](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/sky-ui-minimal/web_ui/static/live-app.js)):**
   - Убраны `.top-nav` (вместе с переключателем темы), `#scenarioBar`, `.call-header` (`#callHeadline`, `#callMeta` со служебным стеком), а также `#liveCallerInput`, `#btnLiveDrop`, `#btnAutoTz1`, `#btnAutoTz2`.
   - Сохранена нижняя полоса «Сводка смены» с кнопкой `#btnOpenAnalytics` («Открыть аналитику →»), возвратом `#btnAnReturnSingle` («← К звонку») и добавлена ссылка `<a href="/prev">↩ Старая версия</a>`.
   - Реализованы 3 состояния `.voice-card` (`is-idle`, `is-active`, `is-ended`): большой орб по центру с отдельной зелёной круглой кнопкой трубки `#btnLiveCall` в простое → плавное уменьшение и уезд орба наверх с раскрытием `#transcriptFeed` и двумя кнопками (`#btnLiveMute`, `#btnLiveHangup`) во время звонка.
   - Поле `#liveTurnForm` («Говорите в микрофон или напишите реплику клиента…» + «Отправить») остаётся внизу и автоматически подключает звонок, если сообщение отправлено до нажатия кнопки вызова.
3. **Анимации чата, сценария и честный real-time статус тарифов ([snapshot-adapter.js](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/sky-ui-minimal/web_ui/static/snapshot-adapter.js)):**
   - В `#transcriptFeed` добавлены мягкое направленное появление реплик (слева Марина, справа клиент), плавное раскрытие текста и плавный автоскролл без перебивания ручной прокрутки.
   - В `#flagsList` добавлены плавная прокрутка, SVG-анимации галочки (`done`), жёлтого индикатора (`warn`), крестика (`failed`/`stopped`), подсветка изменений `.is-updating` и автофокус только при смене активного шага.
   - `computeFlags` и `computeTariffs` честно отражают в реальном времени `UNKNOWN`/`PLANNED` (`warn`), `B2B_ONLY`/`UNAVAILABLE` (`failed`), `OVER_BUDGET`/`UNDERPOWERED` и предупреждения по гигабитному роутеру (`warn` в шаге 4 и не-зелёные бары лидера).
4. **Надёжный откат `/prev` и исправление открытия Аналитики ([server.py](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/sky-ui-minimal/app/server.py), [test_voice_and_api.py](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/sky-ui-minimal/tests/test_voice_and_api.py)):**
   - Добавлен маршрут `GET /prev` (снимок прежнего интерфейса `web_ui/static/prev.html`).
   - Выставлены `Cache-Control: no-store` для `/`, `/classic`, `/prev` и `Cache-Control: no-cache` для `/static/*` + query-версионирование `?v=20261129a`.

## Проверки
- `node --check web_ui/static/live-app.js web_ui/static/snapshot-adapter.js web_ui/static/analytics-view.js` — `OK`
- `.venv/bin/pytest tests/test_voice_and_api.py tests/test_analytics.py tests/test_mic_gate.py -v` — `18 passed`
- `.venv/bin/pytest -v` — `131 passed, 1 skipped`
- `.venv/bin/python -m tests.arena.run_arena` — `36/36 passed (100.0%)`, `avg_audit=100/100`
- Браузерный smoke-test превью `http://127.0.0.1:8010/`: проверены `.is-idle`, переходы `#btnOpenAnalytics` ↔ `#btnAnReturnSingle`, живой текстовый сценарий с переходом в `.is-active` / `.is-ended`, анимация шагов (`done` / `warn`), 0 ошибок консоли и `GET /prev` (`200`).
