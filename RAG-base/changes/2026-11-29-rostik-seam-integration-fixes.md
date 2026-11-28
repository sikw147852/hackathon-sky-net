# Интеграционные стыки Чатов 1–5, локальный `.env` и обновление цифр презентации (`feat/night-integration`)

- **Дата:** 29.11.2026
- **Автор:** Ростик
- **Ветка:** `feat/night-integration`

---

## 1. Найденные и устранённые P0/P1 стыки

1. **P0 — `mark_reply_delivered` при нормальном доигрывании аудио (`voice_core/ws_bridge.py`):**
   - В `BrowserAudioSession` добавлен отслеживаемый цикл завершения реплики (`on_utterance_complete`, `_maybe_complete_utterance`, `_completion_fired`), срабатывающий ровно один раз при полном опустошении `_out_queue` после `mark_utterance_enqueued_complete()` (если не было `soft_flush_outbound`), а также при fallback без TTS (`got_audio=False`, кроме отменённой задачи при `CancelledError`) и при ответе пользователя в хвосте реплики (`heard_ratio >= 0.80`).
   - В `VoiceSessionOrchestrator` вызов `engine.mark_reply_delivered(session_id, reply_text, ratio)` разблокирует `_can_confirm_current_offer` в голосовом режиме (филлеры не засчитываются).
   - При прерывании речи в момент ожидания первого чанка TTS за фейдом филлера (`was_filler` + `active_reply_for_delivery`) отмененная задача больше не помечает оффер доставленным и вызывает `mark_interrupted(session_id, 0.0)`.
2. **P0 — Echo-duck `set_agent_speaking(True/False)` (`voice_core/ws_bridge.py`):**
   - `BrowserAudioSession` через `on_speaking_change` дергает `stt_stream.set_agent_speaking(True/False)` при старте реплики, естественном завершении очереди, `soft_flush_outbound()` и `close()`/`finally`.
3. **P0 — Синхронизация локального `.env`:**
   - В локальном `.env` (gitignored) обновлены несекретные параметры под итог бенчмарка Чата 5: `LLM_MODEL=gpt-5.4-mini`, `LLM_SERVICE_TIER=priority`, `SMART_TURN_ENABLED=true`, `ELEVENLABS_STABILITY=0.25`, `ELEVENLABS_SIMILARITY=0.70`, `ELEVENLABS_SPEED=1.10`, `SKYNET_ADDRESSES_PATH=data/runtime/skynet_addresses.json`.
4. **P1 — Чистый `previous_text` без филлера (`voice_core/ws_bridge.py`):**
   - Передача `previous_text=last_agent_reply` вместо `played_filler_text or last_agent_reply` исключает подстановку фразы-филлера и межсессионного текста в `ElevenLabsTTS`.
5. **P1 — Актуальные цифры в презентации и материалах защиты:**
   - В `docs/Clodex-SkyNet-Signal-presentation.pptx` (Слайды 3 и 5 + заметки спикера), `docs/pitch/jury-qa-cheatsheet.md` и `docs/pitch/submission-form-draft.md` обновлены `gpt-4.1-mini` → `gpt-5.4-mini (priority)`, `94/94` → `100/100 pytest`, `TTS TTFB 893 → 384–478 мс (HTTP/2)`, живые 1-call ходы `E2E p50 1.26 с`.

---

## 2. Проверка

- Новый интеграционный тест `tests/test_voice_and_api.py::test_ws_bridge_wires_echo_duck_offer_delivery_and_previous_text` проверяет echo-duck `set_agent_speaking(True/False)`, отсечение филлера из `previous_text`, доставку `pending_offer.delivered=True` после доигрывания и разблокировку голосового подтверждения.
- Полный прогон `.venv/bin/pytest -v && .venv/bin/python -m tests.arena.run_arena`: **100/100 pytest**, **36/36 Arena (avg_audit=100/100, price_hallucinations=0, model_code_leaks=0, jargon_leaks=0)**.
