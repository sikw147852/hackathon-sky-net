# 2026-11-28 — Фикс шипения/треска PCM16, антиалиасинг микрофона, запись MP3 и автоанализ звонков

- **Исполнитель:** Ростик.
- **Ветка:** `feat/arena-qa-and-pitch`.
- **Затронутые файлы:**
  - `voice_core/tts_elevenlabs.py`
  - `voice_core/audio_dsp.py`
  - `voice_core/stt_local.py`
  - `voice_core/call_recorder.py` (новый)
  - `voice_core/ws_bridge.py`
  - `app/server.py`
  - `web_ui/static/voice-audio.js`
  - `web_ui/static/audio-worklet-processor.js`
  - `web_ui/static/snapshot-adapter.js`
  - `web_ui/static/live-app.js`
  - `tests/test_voice_and_api.py`

## Диагностированные причины шипения и сбоев STT
1. **Нечётные чанки ElevenLabs PCM16 (главная причина «вилки по стеклу»):** потоковый ответ ElevenLabs отдаёт чанки с нечётной длиной байт (в живом замере — 28 из 103 чанков, начиная с первого чанка `1213` байт). Старый `BrowserOutboundDSP.process_pcm16()` отбрасывал последний нечётный байт, сдвигая границу всех последующих 16-битных сэмплов и меняя местами младший/старший байт (`mean_abs_sample_diff` взлетал в **12.8×**: с `731` до `9335`).
2. **Дрейф темпа отправки WebSocket и маленький prebuffer браузера:** фиксированный `asyncio.sleep(0.020)` после каждого кадра и `PREBUFFER_SAMPLES = 640` (40 мс) вызывали опустошение кольцевого буфера в `AudioWorklet`.
3. **Общий `_lock` на ASR и VAD + принудительный `sampleRate: 16000` в Web Audio API:** блокирующее распознавание `GigaAM-v3` задерживало `score_vad_frame`, а децимация в `Pcm16CaptureProcessor` шла без сглаживающего фильтра.

## Что сделано
1. **Выравнивание PCM16 до чётной границы на всех 3 уровнях:**
   - В `ElevenLabsTTS._stream_model()` и `BrowserOutboundDSP.process_pcm16()` переносится 1 хвост-байт (`pending` / `_pending_byte`) между чанками; дополнительная защита добавлена в `Pcm16PlaybackProcessor._pushPcm16()` (`_hasPendingByte`).
2. **Плавный звук и развязанный STT/VAD:**
   - В `BrowserAudioSession.run_outbound_loop()` добавлен wall-clock deadline pacing (`burst_frames=8`).
   - В `voice-audio.js` используется нативный `sampleRate` устройства; в `audio-worklet-processor.js` увеличено пребуферирование до `1600` сэмплов (100 мс) и добавлено усреднение при децимации микрофона (`decimateSpan`).
   - В `LocalOnnxSttEngine` разделены `_asr_lock` и `_vad_lock`, а каждый `LocalOnnxSttStream` получил собственный изолированный `_vad_state_holder` и отладочные события `stt_partial` / `stt_final`.
3. **Лёгкая стереозапись (`24 kbps MP3`), логи и автоанализ звонка (`voice_core/call_recorder.py`):**
   - Каждый звонок автоматически сохраняется в `data/runtime/call_logs/<call_id>/`: `call.mp3` (стерео: L=микрофон, R=агент, ~180 КБ/мин), `events.jsonl` (таймлайн STT/TTS/barge-in/задержек) и `analysis.json` (метрики `rms_dbfs`, `clipping_pct`, `diff_ratio`, `static_suspected`, `verdict_ru` и итог аудитора).
   - В `app/server.py` добавлены `GET /api/calls`, `GET /api/calls/{call_id}`, `GET /api/calls/{call_id}/audio`, а `live-app.js` после завершения звонка подтягивает результат автоанализа в ленту и карточку менеджера.

## Проверка
- `.venv/bin/pytest -v` — **26/26 passed**.
- `.venv/bin/python -m tests.arena.run_arena` — **36/36 passed (100.0%)**, `avg_audit=100/100`.
- Живой WebSocket-звонок со стримингом русской речи -> распознавание `GigaAM-v3` -> живой ответ `ElevenLabs` -> запись `call.mp3` (`85 КБ` за `29.66 с`): `static_suspected=false` по обоим каналам (`diff_ratio=0.091` и `0.170`), речь в `call.mp3` прослушана и подтверждена как чистая.
- Headless Google Chrome E2E: темы `dark` и `light`, живой прогон Сценария 1, завершение звонка с появлением автоанализа в UI, 0 ошибок консоли и 0 `404`.
