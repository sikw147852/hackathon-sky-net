# 2026-11-29 — Ближнепольный адаптивный гейт микрофона, отключение AGC, echo-duck и пост-гейт выравнивание

- **Исполнитель:** Ростик.
- **Целевая ветка:** `fix/mic-far-field-gate` (создана от `97fce80`).
- **Затронутые / добавленные файлы:**
  - `web_ui/static/voice-audio.js`
  - `voice_core/audio_dsp.py`
  - `voice_core/__init__.py`
  - `voice_core/stt_local.py`
  - `tests/test_mic_gate.py` (новый)
  - `scripts/replay_call_audio.py` (новый)
- **Не изменялись (граница параллельной работы):** `voice_core/ws_bridge.py`, `dialog/*`, промпты, `.env`, `data/runtime/*`.

---

## Диагностированные причины по звонку `20261128_192819_6bd864d2d6`

1. **`autoGainControl: true` в `getUserMedia` (`web_ui/static/voice-audio.js`):** браузерный AGC задирал тихие дальние голоса и фоновые всплески в комнате.
2. **Отсутствие энергетического гейта на onset и release (`voice_core/stt_local.py`):** решение о начале и удержании реплики принималось только по вероятности Silero VAD (`0.50 / 0.35`). Из-за этого:
   - на `802 мс` срабатывал ложный `barge_in` (`vad_speech_activity`, `heard_ratio=0.0`);
   - на `1892 мс` прошёл ложный `stt_final` `"лопты."` при `rms=192.6` (при голосе пользователя `4000–6500`);
   - в районе `12.5–27.4 с` реплика держалась ~15 с (`speech_ms=6208` / ~17 с тишины агента), потому что слабые звуки удерживали Silero VAD выше `0.35`.
3. **Узкий пост-фильтр:** `is_short_noise_artifact` отсекал только 1-сложные токены длиной `<= 3` букв и не защищал от многосложных дальних реплик.

## Проверка гипотезы эха Марины (#4) по `call.mp3` (L=микрофон, R=Марина)

Проведён поканальный и корреляционный анализ записи `data/runtime/call_logs/20261128_192819_6bd864d2d6/call.mp3` (`137.33 с`, 16 кГц стерео; `L_rms=1617.6`, `R_rms=2410.2`):

- **Стационарное подавление AEC+NS:** канал агента активен (`R_rms > 500`) в `2217` кадрах по 20 мс (`44.34 с`). На **91.9%** этого времени (`31–39 с`, `50–59.5 с`, `95–121 с`) канал `L` находится в цифровой тишине (`L_rms = 0.0`, `L_max = 0`). Лишь `180` кадров (`3.60 с`, `8.1%`) содержат `L_rms > 10` (`77` кадров `> 100`, `39` кадров `> 500`).
- **Причинная кросс-корреляция (`+15..+500 мс`, без артефакта coding crosstalk на `0 мс` от `24 kbps` MP3 joint-stereo):**
  - По всему звонку: `GCC-PHAT peak = -0.0012` (`4.34×` RMS на лаге `+91.3 мс`), волновая корреляция `r = +0.0045` (`+25.6 мс`), огибающая 10 мс `r = -0.1761` (`+270 мс`, отрицательная из-за поочерёдности реплик). Доминирующего линейного эха на всём звонке нет.
  - В окнах перекрытия: на `60.5–62.5 с` `GCC-PHAT = +0.0230` (`5.68×` RMS на `+95.9 мс`), волна `r = -0.0663` (`+261.6 мс`, плюс 0-мс артефакт MP3 `+0.2276`); на `134.0–136.2 с` `GCC-PHAT = +0.0283` (`4.95×` RMS на `+122.8 мс`), волна `r = -0.0307` (`+107.1 мс`); на `134.2–135.0 с` `GCC-PHAT = +0.0390` (`4.87×` RMS на `+102.0 мс`).
- **Вывод:** инциденты `0–2 с` (`"лопты."`) и `12.5–27.4 с` произошли при `R_rms ≈ 0.0` (Марина молчала) — их причина чисто **дальняя речь в комнате + AGC**. В конце звонка (`134.3–135.4 с`) при старте реплики Марины (`134.3 с`) в `L` прошёл кратковременный остаточный всплеск сходимости AEC + тихая фоновая речь (`~100 мс` лаг, `550–1223 RMS`), вызвавший `barge_in` на `135.36 с` — этот класс утечек подавляется механизмом `echo-duck` (`set_agent_speaking(True)`).

---

## Что реализовано

1. **`web_ui/static/voice-audio.js`:**
   - В `getUserMedia` выставлено `autoGainControl: false` при сохранении `echoCancellation: true` и `noiseSuppression: true`.
2. **`voice_core/stt_local.py` (`LocalOnnxSttStream`):**
   - Добавлен адаптивный ближнепольный гейт с параметрами конструктора (с дефолтами):
     `gate_abs_floor_rms=500.0`, `gate_rel_db=-14.0`, `user_level_init_rms=1000.0`, `user_level_min_rms=800.0`, `user_level_max_rms=12000.0`, `user_level_ema_alpha=0.015`, `post_asr_min_ratio=0.30`, `echo_duck_db=6.0`, `agent_speaking=False`, `leveler=InboundLeveler(...)`.
   - Кадр считается речью (и на onset, и на release), только если `vad_prob >= порога` **И** `frame_rms >= gate_rms`, где `gate_rms = max(abs_floor, ref * 10^(-14/20))` (при `is_release=True` опорный уровень учитывает `max(user_level_rms, current_utterance_mean_rms)`, чтобы даже на самой первой реплике фон `-20 дБ` не удерживал фразу после паузы).
   - `user_level_rms` обновляется несмещённым взвешенным по длительности EMA только по кадрам подтверждённых финальных реплик (клэмп `[800, 12000]`).
   - **Пост-ASR отбраковка:** если `user_level_known` и `mean_rms < 0.30 * user_level_rms`, реплика отбрасывается до отправки пользователю с debug-событием `"stt_rejected_far_field"`, без искажения `user_level_rms` и без блокировки коротких `"Да."` / `"Нет."`.
   - **`on_speech_activity`:** вызывается только для кадров, прошедших энергетический гейт.
   - **Echo-duck:** добавлены `set_agent_speaking(bool)` и свойства `agent_speaking`, `user_level_rms`, `user_level_known`, `current_gate_rms(...)`; пока `agent_speaking=True`, порог гейта поднимается на `+echo_duck_db` (`+6 дБ`).
3. **`voice_core/audio_dsp.py` (`InboundLeveler`, экспорт в `voice_core/__init__.py`):**
   - Новый класс `InboundLeveler` на чистом Python + `numpy` (с fallback на чистый Python): оценка активного RMS (по 20 мс кадрам выше `-42 dBFS`), нормализация к `-20 dBFS`, мягкий блочный компрессор (`-16 dBFS`, `3:1`, attack `10 мс`, release `80 мс`) и soft-knee `tanh` лимитер (`ceiling=0.92`, `0%` клиппинга).
   - Выравнивание подключено строго **ПОСЛЕ** гейта (`_level_and_transcribe` перед `engine.transcribe_pcm16`), поэтому дальние голоса никогда не усиливаются перед гейтом.
4. **Тесты и локальный replay:**
   - [tests/test_mic_gate.py](../../tests/test_mic_gate.py): 7 синтетических тестов (ближняя речь открывает, `-26 дБ` / `-23 дБ` не открывают, `-20 дБ` фон не держит реплику дольше `endpoint_silence_ms`, пост-ASR `stt_rejected_far_field`, сохранение коротких `"Да."` / `"Нет."`, `set_agent_speaking` echo-duck, `InboundLeveler` без клиппинга и строго после гейта, проверка `autoGainControl: false`).
   - [scripts/replay_call_audio.py](../../scripts/replay_call_audio.py): офлайн-прогон левого канала `call.mp3` через `ffmpeg` (`16 кГц PCM`) и `LocalOnnxSttStream` (и опциональный `--echo-duck` по правому каналу).

## Подключение `set_agent_speaking` в `ws_bridge.py` (для другого чата)

- В `voice_core/ws_bridge.py` (`VoiceSessionOrchestrator.handle_websocket`, строка 693, прямо перед `await stt_stream.send_pcm16(msg["bytes"])`) добавить: `stt_stream.set_agent_speaking(session.is_speaking)`.

---

## Результаты проверок

- **`scripts/replay_call_audio.py` (`data/runtime/call_logs/20261128_192819_6bd864d2d6/call.mp3`):**
  - Без echo-duck (только L): `11` финалов, `early_speech_activity_0_2s=0`, `"лопты."` полностью отсеяно, `"Хочу подключить домашний интернет."` закрывается на `13.28 с` (`speech_ms=2176`, без 15-секундного удержания; `max_utterance_ms=6880`), `final_user_level_rms=2301.7`.
  - С `--echo-duck` (`R_rms > 300`): `10` финалов, `early_speech_activity_0_2s=0`, дополнительно отсеян overlap `"Да."` на `135.30 с`, `max_utterance_ms=6880`, `final_user_level_rms=2425.9`.
- **`.venv/bin/pytest -v`:** **47/48 passed** (все тесты голосового контура и гейта — `tests/test_mic_gate.py` `7/7`, `tests/test_voice_and_api.py` `7/7`, включая `test_odd_byte_chunk_alignment_prevents_static` и `test_barge_in_single_fire_and_filler_never_swallows_yes`, а также `tests/arena/test_arena_suite.py` `2/2` — **PASSED**). Единственный не относящийся к этой задаче сбой: `tests/test_dialog_and_auditor.py::test_explicit_submit_without_phone_asks_contacts_and_heard_ratio_gate` (из-за параллельной правки `dialog/*` в соседнем чате на ветке `fix/concise-human-speech`).
- **`.venv/bin/python -m tests.arena.run_arena`:** **36/36 passed (100.0%)**, `avg_audit=100/100`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`, `p50=43.59ms`, `p95=103.3ms`.
