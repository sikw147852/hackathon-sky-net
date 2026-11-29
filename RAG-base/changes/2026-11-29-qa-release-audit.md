# 2026-11-29 — Релизный QA-набор (20 сценариев), аудит безопасности, README и план демо-видео

- **Ветка:** `feat/qa-stress-and-release` (изолированный worktree, без правок в `app/` / `dialog/` / `voice_core/` / `geo/`).
- **Добавленные и обновлённые файлы:**
  - `tests/test_release_20_scenarios.py` (новый)
  - `docs/qa/release_audit.md` (новый)
  - `docs/qa/demo-video-shotlist.md` (новый)
  - `README.md` (обновлён)
  - `RAG-base/changes/2026-11-29-qa-release-audit.md` (новый)

---

## 1. Что выполнено

1. **Автоматизированы 20 релизных QA-сценариев (`tests/test_release_20_scenarios.py`):**
   - Офлайн-покрытие без внешних сетевых вызовов через `MarinaDialogEngine`, FastAPI `TestClient`, `LocalOnnxSttStream`, `InboundLeveler`, `BargeInController` и `VoiceSessionOrchestrator`:
     - Сценарии ТЗ 1 (`SKY-...` через `/api/chat/*`) и 2 (`CHK-...` после смены корпуса),
     - пауза 1 с посередине фразы, дальние голоса в комнате, тихая речь (`600 RMS`) и 15-секундный монолог,
     - `«Алло, слышно?»`, `«У меня другой адрес»`, `«Нет, не надо»` на `UNKNOWN`, `«Да, всё верно»` до озвучки тарифа, прерывание `BargeIn` (`heard_ratio < 0.8`),
     - `«А сколько после акции?»`, `«Дорого»`, `«Подумаю»`, старый роутер 5 лет (`>= 400 Мбит/с`),
     - `«Второй Муринский 51»` / `«Муринская дорога 51 корпус 1»`, Мурино / Кудрово, техподдержка / офис B2B, Session Resume + `«Давай сначала»` и сквозные guardrails (0 штампов, 0 кодов моделей, 0 выдуманных цен).
   - Итог прогона: **`20 passed, 3 xfailed`** (`test_02b`, `test_13b`, `test_20b` — строгие репродьюсеры выявленных багов).
2. **Офлайн-реплей реального звонка `20261128_192819_6bd864d2d6` и voice/latency-тесты:**
   - `scripts/replay_call_audio.py`:
     - default (`echo_duck=False`): `finals=11`, `early_speech_activity_0_2s=0`, `max_utterance_ms=6880`, `final_user_level_rms=2301.7` (`"лопты."` отсеяно, `"Вот."` → `stt_noise_ignored`);
     - `--echo-duck`: `finals=10`, `early_speech_activity_0_2s=0`, `max_utterance_ms=6880`, `final_user_level_rms=2425.9` (дополнительно подавлен overlap `"Да."` на `135.30s`).
   - `.venv/bin/pytest tests/test_mic_gate.py tests/test_turn_commit_window.py tests/test_latency_budget.py tests/test_normalizer.py -v`: **`57 passed in 12.86s`**.
3. **Аудит и обновление `README.md`:**
   - Зафиксирован актуальный стек (`gpt-5.4-mini` + `priority`, `Smart Turn v3` + `heuristic_ru`, ближнепольный микрофонный гейт + `InboundLeveler`, `20` релизных QA-тестов), добавлен быстрый старт за 3 команды без `.env` и явная заметка о `scripts/sync_skynet_addresses.py` для полного `pytest` в чистом клоне.
4. **Аудит секретов и приватности для Public GitHub (подробно в `docs/qa/release_audit.md`):**
   - `.env` / `data/runtime/*` / `models/*` / `*.mp3` / `*.wav` / реальные API-ключи в `git ls-files` отсутствуют (`CLEAN`).
   - В `docs/slide5-before-after-evidence.md:28,30,44` обнаружены персональные ссылки `file:///Users/...` — зафиксировано в `docs/qa/release_audit.md` для очистки до открытия Public.
5. **Подготовлен посекундный шот-лист демо-видео (`docs/qa/demo-video-shotlist.md`):**
   - Тайминг `00:00–00:55` (Сценарий 1 + проверка роутера + Live CRM + `SKY-...`), рекомендации OBS/QuickTime и команда `ffmpeg` (`H.264 720p`, `< 20 МБ`).

## 2. Выявленные `[BUG]` (зафиксированы без правки кода ядра)

- `[BUG-01]` `dialog/llm_client.py:427-441` & `dialog/flows.py:342` (`engine.py:1672`): офлайн-NLU не извлекает возраст роутера из `«Свой роутер, ему 5 лет»` (`test_13b` XFAIL).
- `[BUG-02]` `geo/spb_resolver.py:448-461, 563-615`: ведущий номер дома до улицы (`«Дом 18 корпус 1 на Парашютной улице»`) матчится в `18-я Западная улица` с `house=""` (`test_02b` XFAIL).
- `[BUG-03]` `dialog/llm_client.py:290-291` & `geo/spb_resolver.py:371-388, 434-461`: непочищенная вводная `«мы переехали на»` + цепочка запятых после вырезания `квартира`/`этаж` ломают разбор длинного монолога (`test_20b` XFAIL).
- `[BUG-04]` `tests/test_dialog_and_auditor.py:366-367`: тест `test_regression_call_undelivered_tariff_and_da_vse_verno` зависит от некоммиченного `data/runtime/skynet_addresses.json` и падает в чистом клоне без `scripts/sync_skynet_addresses.py`.

## 3. Финальные проверки

- `.venv/bin/pytest -v`: **`119 passed, 3 xfailed`**.
- `.venv/bin/python -m tests.arena.run_arena`: **`36/36 passed (100.0%)`**, `avg_audit=100/100`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`.
