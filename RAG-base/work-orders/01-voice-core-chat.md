# Work Order 01 — Голос, STT/TTS, паузы и живая речь (`voice_core/`)

**Владелец:** Ростик (отдельный чат для настройки голоса и аудиоконвейера).  
**Ветка:** `feat/voice-core-tuning` (создать от `main` после мержа каркаса).

## Разрешённая зона редактирования
- Только файлы в `voice_core/` (`normalizer.py`, `tts_elevenlabs.py`, `stt_local.py`, `turn_bargein.py`, `audio_dsp.py`, `ws_bridge.py`).
- **Не менять** `contracts/`, `skynet_domain/`, `dialog/`, `web_ui/` без согласования.

## Опора из базы знаний
- Голос по умолчанию: **№6 `Jana - Warm, Confident Czech Female` (`bF7C2fCv7Zf30iT84wZ1`)**, модель `eleven_turbo_v2_5`, базовые настройки `stability=0.25`, `similarity_boost=0.70`, `speed=1.10`, `toponyms_only=True`, `apply_text_normalization="off"`, `output_format="pcm_16000"`.
- Контракты: [contracts/interfaces.py](../../contracts/interfaces.py), [contracts/schemas.py](../../contracts/schemas.py).

## Конкретные задачи этого чата
1. **Тюнинг произношения Голоса №6 (`voice_core/normalizer.py`):**
   - Расширить словарь ударений `SPB_TOPONYM_STRESS` и проблемных русских слов/числительных для чешско-русского акцента голоса №6 (*«четыреста», «пятьсот», «восемьсот», «тысяча», «мегабит», «СкайНэт», «абонементу»*).
   - Проверить на 10 контрольных репликах SkyNet естественность пауз (запятые/тире/вопросы), темп и произношение адресов (д. 17 к. 1, д. 18 к. 2, Мурино, Кудрово).
2. **RAM-предкэш статичных 2–3-сек мостиков (`tts_elevenlabs.py`, `ws_bridge.py`):**
   - Прогревать кэш `precache_static_fillers()` на старте сервера (в `app/server.py` через lifespan или в оркестраторе), чтобы при паузах >250 мс мгновенно проигрывался предзаписанный мостик *«Секундочку, проверю ваш дом...»*.
3. **Живой микрофонный поток (`stt_local.py`, `ws_bridge.py`):**
   - Подключить потоковую обработку бинарных PCM16-кадров с микрофона браузера через `LocalOnnxSttStream` (`GigaAM-v3 ONNX` + `Silero VAD`) и `SmartTurnDetector` + `BargeInController`.
4. **Проверка:** `.venv/bin/pytest -v tests/test_voice_and_api.py` + прослушивание живого браузерного звонка.
