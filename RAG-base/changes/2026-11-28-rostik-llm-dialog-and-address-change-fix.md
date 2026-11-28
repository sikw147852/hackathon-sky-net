# Живой LLM-диалог Марины (архитектура AutoBuy Voice 2.0), смена адреса и защита голосового контура

- **Дата:** 28.11.2026
- **Автор:** Ростик
- **Базовая опора из прошлого проекта (`AutoBuy Voice 2.0`):** `AutoBuy/voice/src/voice/{engine/negotiator.py, llm/extractor.py, call_runner.py, stt/local_onnx_stt.py}`, `AutoBuy/RAG-base/04-voice.md`, `AutoBuy/RAG-base/QA_IDEAL_STANDARD.md`, `AutoBuy/RAG-base/changes/2026-11-26-*.md`.

## 1. Выявленные проблемы в живом звонке (`20261128_172944_c74c69c631`)
1. **Заскриптованные ответы вместо LLM:** `_build_current_step_reply()` возвращал `use_llm_polish=False` почти на всех узлах (`ask_address`, `status_unknown`, `NEEDS_DISCOVERY`, `CONFIRM_AND_SLOT`, `STATIC_POLICY_TOPICS`), поэтому `generate_reply()` ни разу не вызывался и Марина повторяла одни и те же шаблонные фразы.
2. **Невозможность поменять адрес:** реплика `"У меня другой адрес."` при статусе `UNKNOWN` оставляла прежний адрес в `ConsultState.address`, и Марина повторяла шаблон про `UNKNOWN`.
3. **Потеря `"Да."` во время филлера:** `BargeInController.classify_mid_speech` при проигрывании филлера возвращал `"ignore_backchannel"`, отбрасывая финальное согласие клиента.
4. **Ложные филлеры на каждом ходу:** `filler_delay_s=0.25` и `_predict_filler_category` запускали `"recommend_tariffs"` до проверки `BuildingStatus.READY` (даже на `UNKNOWN` и `"У меня другой адрес."`).
5. **Лавина `barge_in` и шумовые ложные срабатывания:** во время 240 мс fade-out `_on_speech_activity` повторял `barge_in` по 8 раз за 220 мс; короткие шумовые всплески (`"Дыв."` при `rms=718`) запускали полные ходы.
6. **Session Resume и чекпоинты:** `build_resume_greeting` давал строку `"по адресу вашему адресу"` при пустом адресе, а пустые сессии без адреса/потребностей сохранялись как возобновляемые.
7. **Превентивные баги из опыта AutoBuy Voice 2.0:** отсутствие обработчика `"Алло? / Слышно?"` (`connection_check`), перезапись уже подтверждённого адреса мусором без улицы, точечные точки GigaAM после незавершённых слов (`"корпус."`), риск дубля заявки при дозаполнении контактов после раннего `"оформляйте!"`, блокировка `_stt_consumer` долгим LLM-ответом.

## 2. Что изменено
- **Схема и хранение (`contracts/schemas.py`, `dialog/state.py`, `skynet_domain/storage.py`):**
  - В `ExtractedTurn` добавлены `address_rejected` и `connection_check`.
  - В `DialogRuntimeContext` добавлены `last_reply_source`, `last_reply_fallback_reason`, `heard_check_count`, `declined_non_ready_check`, `last_completed_assistant_text()`.
  - В `SkyNetStorage` добавлены `_has_meaningful_progress()` (пустые чекпоинты не сохраняются и не возобновляются) и `update_ticket()` (дозаполнение полей после создания заявки обновляет ту же запись без дубля).
- **Промпты, NLU и движок диалога (`dialog/prompts.py`, `dialog/flows.py`, `dialog/llm_client.py`, `dialog/engine.py`):**
  - Заскриптованным остаётся **только приветствие (`GREETING_PHRASE`)**; все последующие реплики при наличии `LLM_API_KEY` строятся живым LLM: 1-вызовный быстрый путь (`extractor_fast_path`) на безопасных разговорных ходах (`"У меня другой адрес."`, `"Алло?"`, `"Какой адрес вы записали?"`, отказ от проверки) и 2-й заземлённый вызов (`reply_generator`) при изменении покрытия/подбора/заявки.
  - Исправлен `build_resume_greeting()` при пустом адресе.
  - Валидатор `_check_grounded_reply()` проверяет: запрет `"ты"` (`TY_FORMAL_RE`), запрет кодов моделей и штампов, запрет дословного повтора прошлой реплики, строгий белый список цен каталога, запрет упоминания мастера/подключения на `UNKNOWN`/`PLANNED`/`B2B_ONLY`, динамический `node_hint_override` для неподключённых домов и проверку `post_promo` только на реальных тарифных/ценовых ходах.
  - Реализованы `_reset_address_state()` при смене адреса, защита от перезаписи адреса пустым результатом, обработка `"Нет, не надо"` на `UNKNOWN`, обработка `"Алло?"`, обновление существующей заявки без дублирования.
- **Голосовой конвейер (`voice_core/turn_bargein.py`, `voice_core/stt_local.py`, `voice_core/ws_bridge.py`):**
  - `BargeInController.classify_mid_speech` никогда не сбрасывает реплику клиента во время филлера (`is_filler=True`) и в конце вопроса (`awaiting_short_answer`).
  - В `compute_turn_wait_s` учтены незавершённые адресные слова даже при точке от GigaAM (`"корпус."`).
  - В `LocalOnnxSttStream` поднят `min_speech_ms=220` и добавлен `is_short_noise_artifact` против 1-сложных шумовых щелчков (`"Дыв."` отвергается, `"Да."`/`"Нет."` сохраняются).
  - В `BrowserAudioSession` добавлен флаг `_barge_in_flushed` (1 `barge_in` на реплику вместо 8); в `VoiceSessionOrchestrator` `filler_delay_s` поднят до `1.35 с` с привязкой строго к реальным callback `on_filler` и проверкой `BuildingStatus.READY`; `_stt_consumer` и `_brain_worker` развязаны через `turn_queue` с overlap-проверкой и `rollback_unspoken_reply`.

## 3. Проверки
- `.venv/bin/pytest -v`: **30/30 passed** (включая 4 новых интеграционных и модульных теста на смену адреса, живой LLM на всех постадресных ходах, обновление заявки без дубля, `"Алло?"`, пустые чекпоинты, barge-in и фильтр шума).
- `.venv/bin/python -m tests.arena.run_arena`: **36/36 passed (100.0%)**, `avg_audit=100/100`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`.
- Живой 8-ходовой WebSocket-прогон (`gpt-4.1-mini` + `ElevenLabs TTS` + `CallSessionRecorder`, звонок `20261128_191148_livever_1795893108`): все 8 ходов после приветствия сгенерированы живым LLM (`extractor_fast_path` + `reply_generator`, `0` откатов, `1` заявка `SKY-2026-0008` обновлена на 8-м ходе без дубля, `audit_score=100/100`, `static_suspected=false`, `issues_detected=[]`), аудиозапись `call.mp3` прослушана и подтверждена.
