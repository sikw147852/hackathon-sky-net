# Окно фиксации хода, Smart Turn v3, спекулятивное извлечение и транзакционный ход

- **Дата:** 29.11.2026
- **Автор:** Ростик
- **Ветка:** `fix/turn-commit-window` (создана от `97fce80`)
- **Разбор доказательств:** лог реального звонка `data/runtime/call_logs/20261128_192819_6bd864d2d6/events.jsonl`:
  - все `stt_final` закрывались по порогу тишины `600 мс` (`silence_ms=608`);
  - `74021` `stt_final` `"…я айтишник там."` уходил в `turn_queue` и в LLM мгновенно, без окна ожидания продолжения;
  - `74880` `"Вот."` → `76812` `"Вот. Ну, фильмы иногда смотрим."` → `76988` `suppressed_overlap` выбросил готовый ответ с тарифом `«Хочу СкайНэт 400»` и оставил состояние сессии мутированным;
  - `/health` возвращал захардкоженный `"smart_turn_mode": "heuristic_ru"`.

## 1. Что изменено (только свои файлы и зоны владения)

- **Портирован Smart Turn v3 (`voice_core/smart_turn.py`, экспорт в `voice_core/__init__.py`):**
  - Перенесены из AutoBuy Voice 2.0 `RollingPcmBuffer` (кольцевой буфер входящего 16 кГц PCM16, 8 с с сохранением 2-байтового выравнивания), `compute_whisper_log_mel_features` (форма `(80, 800)` `float32`), `resample_to_16k_float32`, `SmartTurnResult` и `SmartTurnV3Detector`.
  - При отсутствии ONNX-файла, отключении или ошибке загрузки выполняется graceful fallback на `heuristic_ru` (`available=False`, `used_model=False`).
- **Расширена эвристика пауз и унифицирован детектор (`voice_core/turn_bargein.py`):**
  - В `_DANGLING_RU_TAIL` и `_HARD_DANGLING_WORDS` добавлены висячие русские хвосты (`там, вот, ну, типа, короче, значит, это`) — срабатывает длинное ожидание `1.35 с` даже при точке от GigaAM.
  - Для `compute_turn_wait_s(..., speech_final=True)`: `0.38–0.45 с` для коротких `«да/нет/ага/ок/понял/...»` и явных вопросов (`?` или вопросительные слова), `0.95–1.35 с` для повествования и висячих хвостов. При `speech_final=False` сохранена совместимость с до-финальным удержанием в `LocalOnnxSttStream`.
  - `SmartTurnDetector` делегирует ONNX-инференс в `SmartTurnV3Detector` (свойство `mode`, `warmup()`, `predict_pcm16(...)`, обратная совместимость `predict(...)`).
- **Конфигурация, скрипт загрузки модели и `/health` (`app/config.py`, `app/server.py`, `.env.example`, `scripts/download_smart_turn.py`):**
  - В `AppSettings` добавлены `smart_turn_model_path` (`SMART_TURN_MODEL_PATH`, по умолчанию `./models/smart-turn/smart-turn-v3.2-cpu.onnx`) и `smart_turn_enabled` (`SMART_TURN_ENABLED`, по умолчанию `true`).
  - Добавлен скрипт `scripts/download_smart_turn.py` для скачивания публичной модели из `pipecat-ai/smart-turn-v3` (Hugging Face, без токенов и ключей) с атомарной записью и `--verify`.
  - Эндпоинт `/health` отдаёт `"smart_turn_mode": "onnx" | "heuristic_ru"` по фактическому состоянию `orchestrator.smart_turn.available`.
- **Окно фиксации хода, спекулятивное извлечение и транзакционный откат (`voice_core/ws_bridge.py`):**
  - При передаче аудио в `handle_websocket` заполняется `inbound_ring = RollingPcmBuffer(max_seconds=8.0, sample_rate=16000)`.
  - При создании `LocalOnnxSttStream` передаётся `endpoint_silence_ms=460` при доступном ONNX и `520` в режиме `heuristic_ru`.
  - В `_stt_consumer` и `_on_speech_activity`: `speech_final` складывает фрагменты в `pending_utterance_parts` и взводит таймер фиксации (`_arm_commit_timer`). Любой новый `on_speech_activity` или partial в окне отменяет таймер (`_pause_commit_for_active_speech` со страхующим `activity_guard_task`), а следующий `speech_final` дописывается к тому же ходу. `text_turn` (`source="text"`) выполняется сразу, без окна.
  - Интеграция Smart Turn v3 в `_resolve_turn_wait_s`: при `complete=True` ожидание сокращается до `0.25–0.35 с` (если нет жёсткого висячего хвоста `< 1.30`); при `complete=False` добавляется `+0.65 с`, не более 1 дополнительного продления на ход.
  - Спекулятивное извлечение: на первом `speech_final` в окне запускается чистый `asyncio.create_task` к `engine.extractor(text, state_copy, recent, ...)` (на глубокой копии состояния); при `turn_commit`, если текст не изменился и `engine.process_turn` принимает `pre_extracted` (проверка через `inspect.signature`), результат передаётся напрямую, иначе задача отменяется.
  - Транзакционный ход: в `_handle_user_turn` при наличии `snapshot_session`/`restore_session` перед `process_turn` снимается снимок; при вытеснении до озвучки (`turn_superseded`) состояние откатывается `restore_session(session_id, snap)` (либо через `hasattr`-fallback `rollback_unspoken_reply`), а `_brain_worker` склеивает вытесненный текст со следующим ходом и обрабатывает объединённый запрос повторно.
  - Логирование событий в `CallSessionRecorder`: `"turn_commit"` (`{text, wait_s, smart_turn_prob, merged_parts}`), `"smart_turn"`, `"turn_superseded"` (`{text, suppressed_reply, reason, restored_snapshot}`).
  - **Зоны владения соблюдены:** `_trigger_filler`, `_watchdog`, `_start_speaking`, `_speak_text`, `_emit_result`, `dialog/*` и внутренности `voice_core/stt_local.py` не изменялись.
- **Тесты (`tests/test_turn_commit_window.py`):**
  - 8 тестов: эвристики пауз, фичи/кольцевой буфер/fallback на `heuristic_ru` и `/health`, склейка двух `speech_final` с паузой `0.85 с` в один ход без `suppressed_overlap`, быстрый commit `"Да."` `<= 0.5 с` со спекулятивным извлечением без мутаций, мгновенный `text_turn`, транзакционный `snapshot_session`/`restore_session` + legacy `rollback_unspoken_reply`, ONNX Smart Turn (сокращение и однократное продление) и тест `download_smart_turn.py` через `httpx.MockTransport`.

## 2. Проверки

- `.venv/bin/pytest -v`: **94 passed in 24.45s** (включая `8/8` в `tests/test_turn_commit_window.py`, `tests/test_mic_gate.py`, `tests/test_voice_and_api.py`, `tests/test_dialog_and_auditor.py`, `tests/test_normalizer.py`, `tests/arena/test_arena_suite.py`).
- `.venv/bin/python -m tests.arena.run_arena`: **36/36 passed (100.0%)**, `avg_audit=100/100`, `avg_reply_words=20.01 (max=39)`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`, `p50=43.52ms`, `p95=101.88ms`.
- `.venv/bin/python scripts/download_smart_turn.py --verify`: скачана публичная модель `models/smart-turn/smart-turn-v3.2-cpu.onnx` (`8.28 MB`, не отслеживается Git), `Smart Turn mode=onnx, warmup_ms=25.83`.
- Офлайн-прогон фрагмента `62.5–78.0 с` реального звонка `20261128_192819_6bd864d2d6/call.mp3` через `LocalOnnxSttStream` + `VoiceSessionOrchestrator`:
  - в режиме `heuristic_ru`: 3 фрагмента (`"Ну, у меня обычно два человека: я и девушка. Ну, девушка там обычно фильмы смотрит."` + `"Я дома работаю, там я айтишник."` + `"Ну, фильмы иногда смотрим."`) объединились в 1 `turn_commit` (`merged_parts=3`, `wait_s=1.15`), озвучен тариф `«Хочу СкайНэт 400»`, `turn_superseded=0`, `suppressed_overlap=0`;
  - в режиме `onnx` (`prob=0.980–0.984`, инференс `28.8–31.2 мс`): первые 2 фрагмента объединились (`merged_parts=2`, `wait_s=0.35`), озвучен `«Хочу СкайНэт 400»`, `turn_superseded=0`, `suppressed_overlap=0`.
- Проверка безопасности Git: активная ветка `fix/turn-commit-window`, `.env`, `data/runtime/*` и `models/` в индекс/трекинг не добавлены (`CLEAN_SENSITIVE`).
