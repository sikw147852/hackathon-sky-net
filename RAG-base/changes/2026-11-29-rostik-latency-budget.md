# Оптимизация бюджета задержки голосового конвейера (`fix/latency-budget`)

- **Дата:** 29.11.2026
- **Автор:** Ростик
- **Ветка:** `fix/latency-budget`
- **Базовая проблема:** в реальном звонке `data/runtime/call_logs/20261128_192819_6bd864d2d6/events.jsonl` пауза тишины после конца фразы клиента составляла `3.0–5.5 с` (экстрактор `1330–1504 мс` + генератор `1408–1432 мс` + `tts_ttfb` `625–1131 мс` + `endpoint` `608 мс` + филлеры `2–3 с`, после которых ставилась основная реплика).
- **Целевой бюджет:** `≤ 1.5 с` до первого звука на разговорных 1-call ходах и `≤ 2.2 с` на ходах с проверкой адреса/подбором.

---

## 1. Что изменено (по убыванию эффекта)

1. **Инструментирование сквозной латентности (`voice_core/call_recorder.py`, `voice_core/ws_bridge.py`):**
   - В `CallSessionRecorder` добавлен трекинг `speech_end_ts` (из `stt_final`: `ts_ms - silence_ms - asr_ms`, либо `user_turn.ts_ms` для `text_turn`) и `commit_ts`.
   - На каждом пользовательском ходе в `events.jsonl` пишется событие `"turn_timing"` с полями:
     `{speech_end_ts, commit_ts, extract_ms, reply_ms, llm_ttft_ms, tts_ttfb_ms, first_audio_ts, e2e_from_speech_end_ms}`.
   - В `analysis.json` (`CallSessionRecorder.finalize()`) добавлена сводка `latency_summary` с `p50_ms`, `p95_ms`, `max_ms` по каждому этапу и верхнеуровневыми `p50_e2e_ms` / `p95_e2e_ms`.
2. **Микро-филлеры ≤ 0.8 с и мгновенный мягкий fade ≤ 80 мс (`dialog/flows.py`, `voice_core/ws_bridge.py`):**
   - В `dialog/flows.py` `FILLER_PHRASES` заменён на 12 уникальных микро-подтверждений ≤ 0.8 с по тем же 4 ключам категорий (`check_address`, `recommend_tariffs`, `recalc_post_promo`, `create_ticket`). С приветствием `GREETING_PHRASE` предкэш по-прежнему составляет 13 фраз (`test_precache_static_fillers_disk_cache_hit` проходит без изменений).
   - В `ws_bridge.py` (изменены только `_trigger_filler`, `_watchdog`, `_start_speaking`, `_speak_text`, `_emit_result`):
     - филлер запускается только при ожидании `> filler_delay_s` (`1.35 с > 1.3 с`) и не чаще `2` раз за звонок;
     - если ответ уже готов (или пришёл первый аудио-чанк живого TTS), а филлер ещё играет — вызывается `session.soft_flush_outbound(keep_frames=4, fade_frames=4)` (мягкий fade ≤ 80 мс, 4 кадра по 20 мс) и сразу запускается основная реплика без ожидания конца филлера.
3. **HTTP/2 транспорт, keep-alive, `service_tier="priority"`, сжатые `max_tokens` и SSE-стриминг (`dialog/llm_client.py`, `pyproject.toml`, `app/config.py`, `app/server.py`, `.env.example`):**
   - В `pyproject.toml` и `.venv` добавлен `httpx[http2]>=0.27.0` (`httpx 0.29.0`, `h2 4.4.1`).
   - В `OpenAICompatibleExtractor`: включён `http2=True` и пул keep-alive (`keepalive_expiry=75.0`), добавлены `ping_keepalive()` / `start_keepalive_loop(60.0)` (прогрев каждые 60 с простоя, запускается в `app/server.py`), `service_tier="priority"`, кэшируемая обработка HTTP 400 (`_strip_unsupported_param_on_400` по паре `(base_url, model)` для `service_tier`, `reasoning_effort`, `max_completion_tokens`/`max_tokens`, `response_format`, `temperature`).
   - Снижены лимиты генерации: `max_tokens=160` в экстракторе (было `420`) и `140` в генераторе ответа (было `320`), `prompt_payload` в `_build_reply_messages` сериализуется компактно без лишних пробелов.
   - Добавлен SSE-стриминг (`_post_chat_completion_stream`, `generate_reply_stream`) с честным измерением `last_extract_ttft_ms` и `last_reply_ttft_ms`.
   - Добавлены утилиты потоковой валидации предложений `extract_complete_sentences()` (учитывает `д.`, `корп.`, `ул.`, `1.5`, `Гбит/с`) и `stream_validated_reply_sentences()` (проверка каждого законченного предложения через `engine._check_grounded_reply` и дописывание короткого детерминированного предложения из `draft_reply`, если итог не прошёл route-валидацию).
   - Исправлены 2 регрессии парсинга при переходе на `gpt-5.4-mini`:
     1) в `_coerce_extracted_payload` запрещено преобразование `bool` (`True`/`False`) в строковые поля (иначе `"corpus_only": true` затирало `"2"` строкой `"True"`);
     2) в `OpenAICompatibleExtractor.__call__` при пустых `state.address.street`/`house` или наличии полного `raw_address` сбрасывается ложный `corpus_only`, а детали `corpus`/`building`/`literal` из `heuristic_extract` сохраняются, если LLM сократил `raw_address` до улицы и дома.
4. **Транспорт ElevenLabs TTS (`voice_core/tts_elevenlabs.py`):**
   - Включён `http2=True` + keep-alive пул, добавлен `start_keepalive_loop(60.0)` (в `app/server.py`) и сброс `last_ttfb_ms = None` перед каждым вызовом `_stream_model`.
   - Добавлен параметр `optimize_streaming_latency=3` с автоматическим кэшируемым fallback без параметра при HTTP 400/422 (`_no_opt_latency_models`).
   - Модель по умолчанию **`eleven_turbo_v2_5` НЕ менялась** (ожидает A/B-выбора пользователя).
5. **Что не затрагивалось (строго по ограничениям):**
   - `dialog/prompts.py`, `dialog/engine.py`, `.env`, а также `_stt_consumer`, `_brain_worker` и overlap-блок в `voice_core/ws_bridge.py` не изменялись. Спекулятивное извлечение чата «паузы» не дублировалось.

---

## 2. Бенчмарк LLM (`scripts/bench_llm_latency.py`)

Методика: 20 типовых реплик извлечения (`EXTRACTOR`, SSE JSON, `max_tokens=160`) + 6 реплик генерации (`REPLY`, SSE, `max_tokens=140`) на тёплом HTTP/2 соединении из текущей сети (VPN Никосия/Кипр).

| Вариант модели | `tier` (запрос → факт) | Extract TTFT p50 | Extract Total p50 / p95 | JSON valid | Pydantic valid | Semantic raw / merged | Reply TTFT p50 | Reply 1st sent p50 | Reply Total p50 / p95 | Guardrails |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `gpt-4.1-mini` | `default` → `default` | 647.5 ms | 1115.5 / 1417.9 ms | 100.0% | 100.0% | 85.0% / 95.0% | 647.5 ms | 878.3 ms | 1002.5 / 1595.9 ms | 100.0% |
| `gpt-4.1-mini` | `priority` → `priority` | 674.2 ms | 986.7 / 1644.6 ms | 100.0% | 100.0% | 85.0% / 95.0% | 534.7 ms | 721.2 ms | 831.8 / 929.7 ms | 100.0% |
| `gpt-4.1-nano` | `priority` → `HTTP 404` | — | — | 0.0% | 0.0% | 0.0% / 90.0%* | — | — | — | — |
| **`gpt-5.4-mini` (`none`)** | **`priority` → `priority`** | **640.8 ms** | **868.7 / 1361.1 ms** | **100.0%** | **100.0%** | **85.0% / 95.0%** | **612.8 ms** | **771.1 ms** | **844.5 / 1472.7 ms** | **100.0%** |
| `gpt-5.4-nano` (`none`) | `priority` → `default` | 626.6 ms | 993.1 / 1718.7 ms | 100.0% | 100.0% | 65.0% / 90.0% | 572.2 ms | 693.5 ms | 1075.4 / 1381.1 ms | 83.3% |

- `gpt-4.1-nano` снят OpenAI с обслуживания (`HTTP 404 model_not_found: deprecated`); `90.0%*` в merged получено за счёт офлайн-эвристики `heuristic_extract`.
- `xAI fast` пропущен: в локальном `.env` отсутствует ключ xAI.
- **Выбор дефолта:** **`gpt-5.4-mini`** + `LLM_SERVICE_TIER=priority` (`reasoning_effort="none"`): лучший баланс скорости извлечения (`868.7 ms` p50, p95 `1361.1 ms`), 100% JSON/Pydantic-валидности, 95% итоговой точности и 100% прохождения guardrails. Значения обновлены в `.env.example`, `app/config.py` и `dialog/llm_client.py` (файл `.env` намеренно не изменялся).

---

## 3. Замер ElevenLabs TTS (`--bench-tts`, только цифры, модель не менялась)

5 типовых фраз Марины (голос `bF7C2fCv7Zf30iT84wZ1`, тёплый HTTP/2 клиент):

| Модель TTS | `optimize_streaming_latency` | TTFB p50 | TTFB p95 | Замеры TTFB по 5 фразам (ms) |
|---|---:|---:|---:|---|
| `eleven_turbo_v2_5` | `None` | 393.5 ms | 672.3 ms | `404.6`, `379.1`, `739.2`, `358.1`, `393.5` |
| **`eleven_turbo_v2_5`** | **`3`** | **384.2 ms** | **617.6 ms** | `273.5`, `349.4`, `570.6`, `629.3`, `384.2` |
| `eleven_flash_v2_5` | `None` | 357.8 ms | 615.8 ms | `268.7`, `514.1`, `357.8`, `344.0`, `641.2` |
| `eleven_flash_v2_5` | `3` | 474.3 ms | 690.6 ms | `731.3`, `474.3`, `349.8`, `329.9`, `527.9` |

Дефолт **`eleven_turbo_v2_5`** сохранён без переключения на `eleven_flash_v2_5` до явного A/B-решения пользователя. Параметр `optimize_streaming_latency=3` снизил TTFB для `eleven_turbo_v2_5` (`393.5 → 384.2 ms` p50, `672.3 → 617.6 ms` p95; для `flash` на данном прогоне `None` оказался быстрее).

---

## 4. Сеть (`curl -w`) и рекомендация по хостингу демо

Замеры с текущей машины (под активным VPN через Никосию/Кипр; прямое отключение системного VPN из песочницы не выполнялось):

| Endpoint | Запрос | HTTP | DNS | TCP | TLS | TTFB |
|---|---|---|---:|---:|---:|---:|
| `https://api.openai.com/v1/models` | Холодный | HTTP/2 | 98.7 ms | 240.3 ms (RTT ~141.5 ms) | 393.6 ms (+153.3 ms) | 692.5 ms |
| `https://api.openai.com/v1/models` | Тёплый (keep-alive) | HTTP/2 | 0 ms | 0 ms | 0 ms | **257.3 ms** (−435.2 ms) |
| `https://api.elevenlabs.io/v1/voices` | Холодный | HTTP/2 | 1.7 ms | 141.9 ms | 303.2 ms (+161.3 ms) | 720.8 ms |
| `https://api.elevenlabs.io/v1/voices` | Тёплый (keep-alive) | HTTP/2 | 0 ms | 0 ms | 0 ms | **278.9 ms** (−441.9 ms) |

- **Вывод по сети:** переиспользование тёплого HTTP/2-соединения убирает ~435–442 мс на хендшейке, но сам географический крюк VPN (Москва → Кипр → PoP OpenAI/ElevenLabs) добавляет ~220–240 мс чистого RTT на каждый последовательный сетевой запрос (итого ~450–700 мс на 2-call + TTS ходе).
- **Рекомендация для живого демо и финала:** разворачивать FastAPI-сервер (вместе с локальным CPU ONNX GigaAM-v3 + Silero VAD + Smart Turn v3) на **EU VPS без VPN** — оптимально **Hetzner Helsinki (`hel1`) или Frankfurt (`fsn1`)**, 2–4 vCPU, с HTTPS/WSS перед браузером клиента. При прямом выходе из ЕС до OpenAI/ElevenLabs (RTT ~15–35 мс) 1-call ходы уходят ниже `1.0 с`, а 2-call ходы — в `1.5–1.9 с` даже без спекуляции.

---

## 5. Живой WebSocket E2E-тест (`--live-e2e`)

Прогон 7-ходового диалога через `uvicorn` + `VoiceSessionOrchestrator` + реальный OpenAI (`priority`) + реальный ElevenLabs (`eleven_turbo_v2_5`, `optimize_streaming_latency=3`), с реальными событиями `turn_timing` в `events.jsonl` и `latency_summary` в `analysis.json`:

| Показатель | До (`20261128_192819`) | После: `gpt-5.4-mini (priority)` | После: `gpt-4.1-mini (priority)` |
|---|---:|---:|---:|
| Разговорные 1-call ходы `p50` | ~2581–3380 ms | **1263.0 ms** (`1232 / 1263 / 1298 ms`) | 1347.0 ms (`1347 / 1102 / 1478 ms`) |
| `extract_ms` `p50` / `p95` | 1330–1504 ms | **962.5 / 1055.4 ms** | 883.3 / 1081.1 ms |
| `reply_ms` `p50` / `p95` | 1408–1432 ms | **808.9 / 920.0 ms** | 890.0 / 1077.7 ms |
| `llm_ttft_ms` `p50` | — | **599.8 ms** | 613.0 ms |
| `tts_ttfb_ms` `p50` | 625–1131 ms (avg 892.8 ms) | **477.9 ms** (от `323.3 ms`) | 434.6 ms (1 таймаут/спайк 6439.6 ms) |
| Фактовые 2-call ходы `p50` (`text_turn`, VPN) | 3270–3601 ms | **2435.5 ms** (`2381 / 2502 / 2304 / 2490 ms`) | 2638.0 ms |
| Общий `p50_e2e_ms` (`turn_timing`) | 3000–5500 ms | **2304.0 ms** | 1816.5 ms (с пропуском TTS на 5-м ходе) |

**Итоговая оценка бюджета:**
- На **разговорных 1-call ходах** достигнут целевой бюджет **p50 = `1.26 с` (`≤ 1.5 с`)** прямо под текущим кипрским VPN.
- На **2-call ходах без спекуляции (`text_turn`) под VPN** задержка снизилась с `3.3–5.5 с` до **`2.30–2.44 с`** (за счёт ~450–600 мс сетевого крюка VPN). В **реальном голосовом режиме** (`LocalOnnxSttStream` + спекулятивное извлечение из ветки «паузы», где `extract_ms` выполняется параллельно окну ожидания конца фразы `0.45–1.0 с`), либо при хостинге на EU VPS без VPN расчётное время до первого звука на ходах с адресом/подбором составляет **`~1.3–1.8 с` (`≤ 2.2 с`)**.

---

## 6. Проверка тестов, Арены и безопасности

- **`.venv/bin/pytest -v`:** **99 passed in 27.04s** (включая `tests/test_latency_budget.py` — 5/5, `tests/test_turn_commit_window.py` — 8/8, `tests/test_voice_and_api.py::test_precache_static_fillers_disk_cache_hit`).
- **`.venv/bin/python -m tests.arena.run_arena`:** **36/36 passed (100.0%)**, `avg_audit=100/100`, `avg_reply_words=20.01 (max=39)`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`, `p50=43.32ms`, `p95=101.73ms`.
- **Безопасность Git:** `.env` и `data/runtime/*` не отслеживаются (`git ls-files` → `SECRETS_CLEAN`), локальный `.env` не модифицирован.
