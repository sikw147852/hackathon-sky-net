# 2026-11-28 — Сборка и запуск первого голосового прототипа Clodex (SkyNet Signal)

- **Исполнитель:** Ростик.
- **Ветка:** `feat/arena-qa-and-pitch`.
- **Затронутые файлы:**
  - `voice_core/stt_local.py`
  - `voice_core/tts_elevenlabs.py`
  - `voice_core/ws_bridge.py`
  - `app/server.py`
  - `web_ui/static/index.html`
  - `web_ui/static/styles.css`
  - `web_ui/static/app.js`
  - `tests/test_voice_and_api.py`

## Что сделано при сборке
1. **Включён локальный офлайн-STT (`onnx-asr` + `huggingface-hub`):**
   - В `.venv` установлены `onnx-asr==0.12.0` и `huggingface-hub==2.5.0`, скачана модель `gigaam-v3-e2e-ctc` (`int8`) и `silero` VAD.
   - В `LocalOnnxSttEngine.vad_has_speech()` исправлен вызов `self._vad.segment_batch(..., sr)` с передачей `sample_rate` (ранее падал с `TypeError` на `onnx-asr 0.12.0` и возвращал `None`).
   - Подтверждено распознавание живой русской PCM16-речи и отсечение тишины (`vad_has_speech(real)=True`, `vad_has_speech(silence)=False`).
2. **Дисковый кэш статичных фраз ElevenLabs (`data/runtime/tts_cache/`):**
   - В `ElevenLabsTTS.precache_static_fillers(..., cache_dir=...)` добавлен детерминированный кэш `.pcm` по хэшу настроек голоса и текста фразы: при повторных перезапусках все 13 фраз (приветствие + 12 мостиков) загружаются с диска за миллисекунды без повторного расхода символов ElevenLabs.
3. **Изоляция DSP по сессиям и немедленный Barge-in сброс в браузере:**
   - В `VoiceSessionOrchestrator.handle_websocket()` выделен отдельный `BrowserOutboundDSP` на каждого клиента.
   - При перебивании сервер отправляет `WsServerEvent(type="ready", payload={"barge_in_flush": True})`, а `web_ui/static/app.js` сразу сбрасывает аудиобуфер `AudioWorklet`.
   - Исправлено дублирование пузыря пользователя при удержании фразы `SmartTurn` (`speech_final === false` трактуется как interim).
4. **Живая телеметрия в `/health` и Split-Screen UI:**
   - В `/health` добавлены `stt_error`, `llm_model`, `smart_turn_mode`; в шапку UI выведены живые бейджи TTS, STT, NLU/LLM и базы покрытия с авто-опросом на время прогрева STT.

## Проверка
- `.venv/bin/pytest -v` — **24/24 passed**.
- `.venv/bin/python -m tests.arena.run_arena` — **36/36 passed (100.0%)**, `avg_audit=100/100`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`.
- Живой сервер на `http://127.0.0.1:8000`: `/health` (`stt_local_available=true`, `tts_configured=true`, `cached_phrases=13`, `coverage_public_records=27580`), WebSocket `/ws/voice/smoke-live-check` отдал `ready`, `agent_reply`, `state_update` и `152 960` байт PCM16 приветствия.
