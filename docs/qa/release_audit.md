# Релизный QA-аудит, аудит безопасности и воспроизводимости (`SkyNet Signal`)

**Ветка:** `feat/qa-stress-and-release` · **Дата:** 29.11.2026 · **Режим проверок:** полностью офлайн (без внешних сетевых вызовов OpenAI / ElevenLabs / HF)

---

## 1. Сводка проверок релизного контура

| Проверка | Команда | Результат |
| --- | --- | --- |
| 20 релизных QA-сценариев | `.venv/bin/pytest tests/test_release_20_scenarios.py -v` | **`20 passed, 3 xfailed in 12.25s`** (`20 passed, 3 xfailed in 4.98s` при отсутствии `skynet_addresses.json`) |
| Голос, паузы, латентность, нормализатор | `.venv/bin/pytest tests/test_mic_gate.py tests/test_turn_commit_window.py tests/test_latency_budget.py tests/test_normalizer.py -v` | **`57 passed in 12.86s`** |
| Полный набор тестов | `.venv/bin/pytest -v` | **`119 passed, 3 xfailed in 40.04s`** |
| Voice Arena (36 сценариев) | `.venv/bin/python -m tests.arena.run_arena` | **`36/36 passed (100.0%)`**, `avg_audit=100/100`, `avg_reply_words=20.01 (max=39)`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`, `p50=44.85ms`, `p95=106.5ms` |
| Офлайн-реплей реального звонка (`default`) | `.venv/bin/python scripts/replay_call_audio.py --mp3 data/runtime/call_logs/20261128_192819_6bd864d2d6/call.mp3` | `finals=11`, `early_speech_activity_0_2s=0`, `max_utterance_ms=6880`, `final_user_level_rms=2301.7` |
| Офлайн-реплей реального звонка (`--echo-duck`) | `.venv/bin/python scripts/replay_call_audio.py --mp3 data/runtime/call_logs/20261128_192819_6bd864d2d6/call.mp3 --echo-duck` | `finals=10`, `early_speech_activity_0_2s=0`, `max_utterance_ms=6880`, `final_user_level_rms=2425.9` |
| Чистый клон (без `.env`, `models/`, `data/runtime/`) | `git clone ... /tmp/skynet-clean-clone` + импорт `app.server` + `pytest` + `run_arena` | Импорты и `create_app()` OK; `run_arena` **`36/36`**; в `pytest` на базовом коммите `97 passed, 1 skipped, 1 failed` из-за `[BUG-04]` (после фиксации релиза — см. раздел 4) |

---

## 2. Матрица 20 релизных QA-сценариев (`tests/test_release_20_scenarios.py`)

| № | Сценарий / кейс | Тест-функция | Статус | Что проверено |
| --- | --- | --- | --- | --- |
| 1 | Сценарий 1 ТЗ целиком (через FastAPI `TestClient`) | `test_01_tz_scenario_1_full_flow_via_fastapi_and_engine` | PASS | `Комендантский 17 к.1` → `hochu_400` → вопрос про цену после акции и бюджет `≤800 ₽` → `hochu_100` (`325` промо, `850`/`700` после) → заявка `SKY-...` (`ORDER`, `CONDITIONS_AGREED`, `audit >= 90`) |
| 2 | Сценарий 2 ТЗ (`дом 18 к1… переезжаю во второй`) | `test_02_tz_scenario_2_corpus_switch_resets_address_to_chk` (+ `test_02b` XFAIL) | PASS (`02b` XFAIL `[BUG-02]`) | Смена корпуса сбрасывает `verified`, `coverage`, `recommendations`, `conditions_confirmed` и оформляет `CHK-...` (`ADDRESS_CHECK`, `TECH_CHECK_REQUIRED`, `audit.passed_all_critical=True`) |
| 3 | Пауза ~1 с посередине фразы (`«Нас двое… ну, жена фильмы смотрит.»`) | `test_03_mid_phrase_1s_pause_merges_into_single_turn` | PASS | `compute_turn_wait_s("Нас двое…") >= 1.2с`, склейка через окно `VoiceSessionOrchestrator` в 1 ход `process_turn` |
| 4 | Посторонний разговор в комнате во время звонка | `test_04_far_field_background_speech_rejected_by_mic_gate` | PASS | Ближняя речь `6000 RMS` калибрует `user_level_rms`; `700 RMS` отсекается frame-гейтом; `1450 RMS` отбрасывается пост-ASR (`stt_rejected_far_field`) |
| 5 | `«Алло, слышно?»` в середине звонка | `test_05_mid_call_connection_check_allo_does_not_corrupt_offer` | PASS | Не мутирует адрес, не сбрасывает оффер `hochu_400` и не запускает согласие/заявку |
| 6 | `«У меня другой адрес»` при подтверждённом доме | `test_06_other_address_resets_confirmed_house` | PASS | Полный сброс адреса, `verified=False`, `recommendations=None`, `conditions_confirmed=False`, `selected_tariff_id=""`, переход в `ADDRESS_CHECK` |
| 7 | Неизвестный адрес + `«Нет, не надо»` | `test_07_unknown_address_explicit_decline_creates_no_ticket` | PASS | На `UNKNOWN` при явном отказе заявка не создаётся (`storage.list_tickets() == []`) |
| 8 | `«Да, всё верно»` до озвучки тарифа | `test_08_da_vse_verno_before_tariff_pitch_blocks_ticket` | PASS | Блокирует заявку как на этапе `NEEDS_DISCOVERY`, так и при `heard_ratio < 0.8` до доставки тарифа |
| 9 | Перебивание Марины посреди фразы (`BargeInController` + `mark_interrupted`) | `test_09_barge_in_mid_phrase_interrupts_and_blocks_premature_consent` | PASS | Прерывание `"Подождите, другой корпус"` и `"Да."` поверх филлера -> `interrupt`; `"угу"` -> `ignore_backchannel`; `heard_ratio=0.45` откатывает доставку оффера |
| 10 | `«А сколько после акции?»` | `test_10_post_promo_question_discloses_monthly_and_abonements` | PASS | Раскрывает `1700` помесячно и абонементы `950 / 900 / 850` (3/6/12 мес.) |
| 11 | `«Дорого»` (промо и без промо) | `test_11_expensive_objection_offers_cheaper_or_abonement` | PASS | Предлагает годовой абонемент `850 ₽` вместо `1700 ₽` (или мягкий старт `Т-100` за `1100 ₽` при `promo_eligible=False`) без заявки |
| 12 | `«Подумаю»` после предварительного согласия | `test_12_hesitation_podumayu_releases_tentative_booking` | PASS | Снимает бронь (`conditions_confirmed=False`, очищает `work_date`/`work_time`), заявку не создаёт |
| 13 | Старый роутер 5 лет на `>= 400 Мбит/с` | `test_13_old_router_5_years_warns_100mbps_bottleneck` (+ `test_13b` XFAIL) | PASS (`13b` XFAIL `[BUG-01]`) | На `"Старый роутер 5 лет"` выставляет `router_warning` и предупреждает об ограничении до `100 Мбит/с` и цене `3500 ₽` / бесплатной настройке |
| 14 | `«Второй Муринский 51»` и `«Муринская дорога 51 корпус 1»` | `test_14_vtoroy_murinsky_51_and_murinskaya_doroga_51_k1` | PASS | Различает `2-й Муринский проспект` д. `51` и `Муринская дорога` д. `51` корп. `1` (`Санкт-Петербург`) |
| 15 | Пригороды Мурино (`PLANNED`) и Кудрово (`READY`) | `test_15_murino_and_kudrovo_suburbs_and_statuses` | PASS | `В Мурине, бульвар Менделеева, 24 к.3` → `PLN-...`; `Кудрово, Европейский проспект, 8` → `hochu_100` → `SKY-...` |
| 16 | Техподдержка (`«Интернет не работает»`) | `test_16_tech_support_routing_no_internet` | PASS | `IntentType.TECH_SUPPORT`, заявка `SUP-...` (`ROUTED_TO_DEPARTMENT`), `audit=100` |
| 17 | Офис / юрлицо (`B2B`) и `B2B_ONLY` здание | `test_17_office_b2b_routing_and_b2b_only_building` | PASS | Прямой запрос офиса → `B2B-...`; `Комендантский проспект, 2` → `B2B_ONLY` → передача бизнес-менеджеру |
| 18 | Обрыв + `Session Resume` (30 мин) + `«Давай сначала»` | `test_18_disconnect_session_resume_30min_and_davay_snachala_reset` | PASS | Восстанавливает адрес после `simulate_drop`; команда `«Давай сначала»` сбрасывает адрес, подбор и чекпоинты |
| 19 | Очень тихая ближняя речь (`600 RMS`) + `InboundLeveler` | `test_19_very_quiet_near_field_speech_passes_and_levels_cleanly` | PASS | Речь `600 RMS` проходит гейт (`500 RMS`) и выравнивается до `[-23.5, -17.5] dBFS` без клиппинга; шум `350 RMS` отсечён |
| 20 | Долгий монолог 15 с + сквозные guardrails | `test_20_long_15s_monologue_and_end_to_end_guardrails` (+ `test_20b` XFAIL) | PASS (`20b` XFAIL `[BUG-03]`) | 15 000 мс речи (`< max_utterance_ms=18000`) финализируются одним сегментом; во всех 20 диалогах `0` штампов, `0` кодов моделей, `0` выдуманных цен, `0` «ты» |

---

## 3. Детальный разбор реплея звонка `20261128_192819_6bd864d2d6`

Запуск выполнен в режиме **read-only** по аудиозаписи `call.mp3` (`137.33 с`, стерео: `L` — микрофон, `R` — Марина):

1. **Без `--echo-duck` (`echo_duck=False, abs_floor=500.0, rel_db=-14.0, post_ratio=0.3`):**
   - `finals=11`, `early_speech_activity_0_2s=0`, `max_utterance_ms=6880`, `final_user_level_rms=2301.7`.
   - Ранний артефакт `"лопты."` (`0–2 с`) полностью отсеян энергетическим гейтом.
   - Короткая оговорка `"Вот."` (`t=74.72s`, `rms=847.8`, `speech_ms=928`) отфильтрована как `stt_noise_ignored`.
   - Фраза `"Хочу подключить домашний интернет."` (`t=13.28s`) закрыта чисто за `speech_ms=2176` без 15-секундного зависания.
2. **С `--echo-duck` (`R_rms > 300.0` поднимает порог на `+6 дБ` во время речи Марины):**
   - `finals=10`, `early_speech_activity_0_2s=0`, `max_utterance_ms=6880`, `final_user_level_rms=2425.9`.
   - Дополнительно подавлено остаточное перекрытие `"Да."` на `t=135.30s` (`rms=523.5`, `mean_rms=857.1`), пока говорила Марина.

---

## 4. Обнаруженные `[BUG]` (без вмешательства в код ядра)

- **`[BUG-01]` Офлайн-экстрактор и детектор возражений пропускают формулировку `«Свой роутер, ему 5 лет»`:**
  - **Где:** `dialog/llm_client.py:427-441` (`heuristic_extract`) и `dialog/flows.py:342` (`_OBJECTION_PATTERNS["old_router"]`), а также вторичный эффект в `dialog/engine.py:1672` (`or not non_post_topics`).
  - **Причина:** регулярное выражение в `dialog/llm_client.py:427` (`\bроутер\w*(?:\s+(?:уже\s+)?(?:около|примерно|лет|года))?\s*(\d{1,2})\s*(?:лет|года|год)\b`) не допускает местоимения/запятой между `"роутер"` и `"5 лет"`. Из-за этого строка `"Свой роутер, ему 5 лет"` проваливается в ветку `elif` на строке `438` (`has_own_router=True`, `router_age_years=None`, `router_gigabit=None`). Паттерн `"old_router"` в `dialog/flows.py:342` также не ловит `"роутер, ему 5 лет"` и `"роутеру 5 лет"`.
  - **Воспроизведение:** `tests/test_release_20_scenarios.py::test_13b_old_router_svoy_router_emu_5_let_regression_bug` (`XFAIL(strict=True)`). В живом режиме с `gpt-5.4-mini` компенсируется LLM-экстракцией; в офлайн-режиме предупреждение появляется при формулировках `"Старый роутер 5 лет"` / `"Свой роутер 5 лет"`.

- **`[BUG-02]` Резолвер адреса не выделяет номер дома, если дом назван до улицы (`«Дом 18 корпус 1 на Парашютной улице»`):**
  - **Где:** `geo/spb_resolver.py:448-461` (`extract_address_parts`) и `geo/spb_resolver.py:563-615` (`resolve_spb_address`).
  - **Причина:** поиск дома ищет цифру только в конце строки (или перед одиночным знаком препинания `[.,;!]`), не проверяя ведущую конструкцию `^\s*(?:дом|д\.?)\s+(\d+)`. После отсечения `"корпус 1"` и хвоста `", работаем..."` остаётся `"Дом 18 на Парашютной улице"`, где число `"18"` попадает в `street_raw` и матчится с `"18-я Западная улица"` (`house=""`) вместо `"Парашютная улица, д. 18, корп. 1"`.
  - **Воспроизведение:** `tests/test_release_20_scenarios.py::test_02b_house_before_street_corpus_bug` (`XFAIL(strict=True)`).

- **`[BUG-03]` Длинный монолог с непочищенной вводной (`«мы переехали на»`) и цепочкой запятых после вырезания `квартира`/`этаж` ломает парсинг адреса:**
  - **Где:** `dialog/llm_client.py:290-291` и `geo/spb_resolver.py:371-388, 434-461`.
  - **Причина:** `heuristic_extract` передаёт всю реплику в `raw_address`; `_CONVERSATIONAL_LEAD_RE` (`geo/spb_resolver.py:371`) не удаляет `"мы переехали на"`; хвостовой фильтр (`geo/spb_resolver.py:435`) не содержит глагол `"живём"`/`"живем"`, а удаление `"корпус 1, квартира 42, этаж 5"` оставляет несколько запятых подряд (`"дом 17  ,  ,  , живем"`), из-за чего `geo/spb_resolver.py:456` (`\s*[.,;!]\s*[а-яё]`) не извлекает номер дома.
  - **Воспроизведение:** `tests/test_release_20_scenarios.py::test_20b_long_monologue_with_unstripped_lead_and_flat_commas_bug` (`XFAIL(strict=True)`).

- **`[BUG-04]` Зависимость одного регрессионного теста в чистом клоне от некоммиченного файла `data/runtime/skynet_addresses.json`:**
  - **Где:** `tests/test_dialog_and_auditor.py:366-367` (`test_regression_call_undelivered_tariff_and_da_vse_verno`).
  - **Причина:** тест проверяет `"Комендантский проспект, 31, корпус 1, квартира 56."` и ожидает `BuildingStatus.READY`, но этот дом отсутствует в `data/mock_coverage.json` (есть только в `data/runtime/skynet_addresses.json`, который загружается отдельно скриптом `scripts/sync_skynet_addresses.py`).
  - **Влияние:** в чистом клоне без `scripts/sync_skynet_addresses.py` падает именно этот 1 тест (`FAILED` на `assert r_addr.state.address.status == BuildingStatus.READY`), а `test_real_public_registry_murinsky_and_murinskaya` корректно пропускается (`SKIPPED`). Все 20 релизных сценариев (`tests/test_release_20_scenarios.py`) и все 36 сценариев Арены проходят полностью без `skynet_addresses.json`. Отражено в примечании `README.md`.

- **Калибровочная заметка (не баг):** в `voice_core/stt_local.py:293-294` пороги `gate_abs_floor_rms=500.0` и `gate_rel_db=-14.0` намеренно отсекают шёпот/речь ниже `500 RMS` (или ниже `-14 дБ` после громкой калибровки), чтобы не пропускать дальние разговоры в комнате.

---

## 5. Аудит безопасности и приватности для Public GitHub

Проверки выполнены по индексу tracked-файлов (`git ls-files` и `git grep`):

1. **Файлы окружения (`git ls-files | grep -iE 'env'`):**
   - Найдено: только `.env.example` (без реальных ключей). Файл `.env` исключён через `.gitignore` и не отслеживается.
2. **Runtime, модели, аудио (`git ls-files | grep -iE 'data/runtime|models/|\.(mp3|wav|sqlite|onnx|bin|pt|key|pem)$'`):**
   - Найдено: **`0` файлов**. Все артефакты (`data/runtime/*`, `models/*`, `docs/voice-ab/*.mp3`, `docs/voice-ab/*.wav`, `*.sqlite3*`) исключены через `.gitignore`.
3. **Поиск токенов и ключей (`git grep -nE "sk-[A-Za-z0-9]{20,}|xai-[A-Za-z0-9]{10,}|ghp_[A-Za-z0-9]{10,}|AIza[A-Za-z0-9_-]{20,}|Bearer\s+[A-Za-z0-9._-]{20,}|xi-api-key|ELEVENLABS_API_KEY=.+[A-Za-z0-9]{10}|OPENAI_API_KEY=.+[A-Za-z0-9]{10}|LLM_API_KEY=.+[A-Za-z0-9]{10}"`):**
   - Реальных секретов/ключей **`0`**.
   - Единственные совпадения — программное имя заголовка `"xi-api-key": self.api_key` в `voice_core/tts_elevenlabs.py:94` и документационные инструкции проверки в `RAG-base/10-final-night-roadmap.md:194`, `docs/handoff/parallel-super-prompts.md:151`, `docs/handoff/tema-presentation-and-qa.md:156`.
4. **Персональные пути (`/Users/`, `/home/`, `file:///Users/`) в tracked-файлах (`git grep -nE "/Users/|/home/"`):**
   - **`[PRIVACY RISK]` найдены абсолютные пути локальной машины автора** в файле `docs/slide5-before-after-evidence.md`:
     - `docs/slide5-before-after-evidence.md:28` (`file:///Users/.../geo/spb_resolver.py`, `dialog/llm_client.py`)
     - `docs/slide5-before-after-evidence.md:30` (`file:///Users/.../contracts/schemas.py`, `dialog/engine.py`)
     - `docs/slide5-before-after-evidence.md:44` (`file:///Users/.../docs/arena-report.json`, `tests/arena/test_arena_suite.py`)
   - *(Строка `docs/handoff/parallel-super-prompts.md:151` содержит только шаблонную строку `/Users/...` в чек-листе аудита.)*
   - Релизные файлы этой ветки (`README.md`, `tests/test_release_20_scenarios.py`, `docs/qa/*`, `RAG-base/changes/2026-11-29-qa-release-audit.md`) проверены: персональных путей нет (`CLEAN_NO_USERS_PATHS`). Перед открытием репозитория в Public рекомендуется заменить три `file:///Users/...` ссылки в `docs/slide5-before-after-evidence.md` на относительные пути.
