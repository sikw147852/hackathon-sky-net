# 2026-11-28 — Тюнинг Голоса №6, RAM-предкэш мостиков и потоковый STT (`voice_core/`)

- **Исполнитель:** Ростик (Work Order 01 — `voice_core/` + прогрев в `app/server.py`).
- **Изменённые файлы:**
  - `voice_core/normalizer.py`
  - `voice_core/audio_dsp.py`
  - `voice_core/tts_elevenlabs.py`
  - `voice_core/turn_bargein.py`
  - `voice_core/stt_local.py`
  - `voice_core/ws_bridge.py`
  - `voice_core/__init__.py`
  - `app/server.py`

## Что сделано
1. **Произношение, адреса и паузы под Голос №6 (`bF7C2fCv7Zf30iT84wZ1`, `normalizer.py`):**
   - Расширен словарь ударений `SPB_TOPONYM_STRESS` (улицы, проспекты, районы и пригороды СПб/ЛО в падежах).
   - Добавлен словарь `VOICE6_STRESS` для проблемных русских числительных и телеком-лексики (*четы́реста, пятьсо́т, восемьсо́т, ты́сяча, мегаби́т, СкайНэ́т, абонеме́нту* и др.), включаемый через `voice6_tuning=True` в `ElevenLabsTTS` без поломки базового режима `toponyms_only=True`.
   - Исправлены edge-cases адресного парсинга (пробелы в тысячах `1 700 ₽/мес`, безопасная обработка предлогов `с 10 до 12` и `к 18 часам`), добавлена расстановка естественных пауз в адресах (`дом 17, корпус 1`) и вводных оборотах, а также 10 контрольных реплик `CONTROL_SKYNET_UTTERANCES`.
2. **RAM-предкэш статичных 2–3-сек мостиков и прогрев (`audio_dsp.py`, `tts_elevenlabs.py`, `app/server.py`):**
   - `precache_static_fillers()` переведён на конкурентный и идемпотентный предсинтез приветствия и 12 статичных мостиков (`AudioPhraseCache` хранит PCM16 и активный RMS для бесшовного стыка с потоком через `seed_rms_env`).
   - В `app/server.py` добавлен FastAPI `lifespan`, прогревающий ElevenLabs TLS, RAM-кэш мостиков и фоновую инициализацию локального STT (`LocalOnnxSttEngine`); в `/health` добавлены поля `stt_local_available` и `cached_phrases`.
   - В `VoiceSessionOrchestrator` подключено мгновенное воспроизведение приветствия из RAM и автоматический запуск кэшированного 2–3-сек мостика при задержке ответа движка > 250 мс (`filler_delay_s=0.25`).
3. **Потоковый микрофон браузера и Barge-in (`stt_local.py`, `turn_bargein.py`, `ws_bridge.py`):**
   - Реализован `LocalOnnxSttStream` (16 кГц PCM16, DC-шумодав `InboundDenoiser`, 350 мс pre-roll, `Silero VAD` с адаптивным fallback `AdaptiveEnergyVad`, инкрементальные partial-события и удержание незавершённых фраз через `SmartTurnDetector`).
   - В `VoiceSessionOrchestrator.handle_websocket` бинарные кадры микрофона подключены к `LocalOnnxSttStream`, добавлен фоновый outbound-loop `BrowserAudioSession` и неблокирующая озвучка с мягким `BargeInController` (игнорирование поддакиваний *«угу»* и немедленный soft-flush при содержательном перебивании).

## Проверка
- `.venv/bin/pytest -v tests/test_voice_and_api.py` — 3/3 passed.
- Проверены 10 контрольных реплик `CONTROL_SKYNET_UTTERANCES`, идемпотентный `precache_static_fillers` (13 фраз), потоковый `LocalOnnxSttStream` со Smart Turn hold, сквозной full-duplex WebSocket с бинарным микрофонным потоком и RAM-мостиками, а также живой синтез ElevenLabs Voice #6 (`bF7C2fCv7Zf30iT84wZ1`, 16 кГц PCM16).
