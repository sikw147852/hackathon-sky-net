# Сокращение и очеловечивание речи Марины + A/B-набор ElevenLabs

- **Дата:** 29.11.2026
- **Автор:** Ростик
- **Ветка:** `fix/concise-human-speech`
- **Разбор доказательств:** лог реального звонка `data/runtime/call_logs/20261128_192819_6bd864d2d6/events.jsonl` и прогон Voice Arena (до правок средняя реплика Марины составляла `92.25` слов / `598.8` символов, медиана `51.0`, макс `260`).

## 1. Выявленные причины
1. **Отсутствие жёсткого бюджета слов:** `_check_grounded_reply` в `dialog/engine.py` допускал до `750` символов без по-типового ограничения длины в словах.
2. **Смешение всех фактов в одном ходе:** презентация тарифа, цены после акции, всех абонементов (3/6/12 мес.), роутера и закрытия заявки выдавалась длинными абзацами в одном ответе, хотя `PostCallAuditor` оценивает транскрипт звонка целиком.
3. **Сырые цифры и буквенные префиксы в TTS:** при `apply_text_normalization="off"` в `voice_core/tts_elevenlabs.py` числа (`575`, `1700`, `13:00–17:00`), адреса (`д. 31, корп. 1`) и номера заявок (`SKY-2026-0012`) уходили в синтез без нормализации.
4. **Книжная пунктуация и пересказы:** промпты не ограничивали пересказ слов клиента и пропускали `—`, `«»`, скобки и `!`, а нормализатор не включал 6 правил пунктуации просодии и полный словарь ударений Voice #6 (`bF7C2fCv7Zf30iT84wZ1`).
5. **`previous_text` из филлера:** в `ElevenLabsTTS` в качестве `previous_text` могла передаваться строка филлера вместо предыдущей содержательной реплики Марины.
6. **Параметры голоса были захардкожены:** значения `stability=0.25`, `similarity_boost=0.70`, `speed=1.10` (подобранные ранее в AutoBuy) не читались из конфигурации/`.env` и не имели A/B-сэмплов для оценки на слух.

## 2. Что изменено
- **Промпты и бюджеты слов (`dialog/prompts.py`, `dialog/llm_client.py`):**
  - Добавлены `SPOKEN_WORD_BUDGETS` (`default: 22`, `tariff_pitch: 40`, `closing: 30`, `side: 18`) и функция `spoken_budget_ok(text, kind) -> tuple[bool, str]`.
  - Переписан `REPLY_GENERATOR_SYSTEM_PROMPT` (`3329` симв.): формат AutoBuy («одна мысль на ход», реакция 1–3 слова без пересказа клиента, чередование вводных и ходы без них, запрет `!`, `…`, `—`, `«»`, скобок и сокращений, разговорные адреса, 8 коротких примеров по узлам), обновлены `sanitize_spoken_reply` и `_CLICHE_REPLACEMENTS`.
  - Сжаты `EXTRACTOR_SYSTEM_PROMPT` (`1290` симв.) и `NODE_SYSTEM_HINTS`; добавлены node-scoped схемы `NODE_SCHEMA_HINTS` и `build_extractor_system_prompt(node)` (`1683–2318` симв. в зависимости от узла). `OpenAICompatibleExtractor.__call__` в `dialog/llm_client.py` переведён на `build_extractor_system_prompt(state.node)` без изменения HTTP-транспорта.
- **«Один ход — один шаг» в текстах диалога (`dialog/flows.py`, `dialog/engine.py`):**
  - Сокращены черновики `STATIC_QUESTIONS`, `build_resume_greeting`, `format_spoken_tariff_summary` (1 тариф, скорость понятными словами, цена сейчас и после акции помесячно и «от … по абонементу», вопрос; детали 3/6/12 мес. по флагу `detailed_abonements=True`), `format_spoken_equipment_hint`, `build_objection_reply`, `format_missing_order_prompt` и `format_order_closing_reply` (номер заявки + день/время мастера + «понадобятся паспорт, наличные не нужны», `<= 30` слов).
  - В `dialog/engine.py` сокращены текстовые заготовки `draft_bye`, `draft_check`, `_handle_non_connection_branch` и тексты в `_build_current_step_reply` без изменения логики маршрута и флагов доставки. В `_check_grounded_reply` проверка `len > 750` заменена на `spoken_budget_ok(reply, reply_kind)` с определением `kind` по `required_action` / `ticket` / `node`.
- **Речевой нормализатор (`voice_core/normalizer.py`, `voice_core/__init__.py`):**
  - Реализованы `int_to_ru_words` (`0..999_999`, `nom`/`gen` и женский род) и предложное согласование единиц (`рубли`, `мегабиты`, `дни`, `месяцы`, `точки`, время, даты, диапазоны).
  - Номера заявок (`SKY-2026-0012`, `CHK-2026-0005` и т.п.) преобразуются к формату `номер заявки: ноль-ноль-один-два` без озвучивания префикса `SKY` и года.
  - Портированы `format_russian_prosody_punctuation` (6 правил, удаление `—`/`«»`/скобок, сохранение `, да?` и `, всё верно?`) и `format_address_colloquial` (разговорный адрес без `д.`, `корп.` и лишнего слова `улица`).
  - Расширены словари ударений `SPB_TOPONYM_STRESS` и `VOICE6_STRESS` (`U+0301`, без знаков ударения на `ё`). Экспорты добавлены в `voice_core/__init__.py`.
- **ElevenLabs TTS, конфигурация и A/B-набор (`voice_core/tts_elevenlabs.py`, `app/config.py`, `app/server.py`, `.env.example`, `.gitignore`, `scripts/voice_ab_bench.py`, `docs/voice-ab/`):**
  - В `ElevenLabsTTS` добавлены `_is_filler_text`, `resolve_previous_text` и трекинг `_last_non_filler_text` (филлеры и `precache_static_fillers` не перетирают `previous_text`).
  - В `AppSettings`, `create_app` и `.env.example` добавлены `ELEVENLABS_STABILITY`, `ELEVENLABS_SIMILARITY` (`ELEVENLABS_SIMILARITY_BOOST`) и `ELEVENLABS_SPEED`; значения по умолчанию (`0.25 / 0.70 / 1.10`, `eleven_turbo_v2_5`) сохранены до выбора пользователя на слух.
  - Создан и запущен `scripts/voice_ab_bench.py`: сгенерированы 6 MP3-файлов в `docs/voice-ab/` (добавлены в `.gitignore`), `docs/voice-ab/manifest.json` и `docs/voice-ab/README.md`:
    - `v1_turbo_stab025_spd110.mp3` (`eleven_turbo_v2_5`, `0.25 / 0.70 / 1.10`, `36.5s`, avg TTFB `530.9 ms`)
    - `v2_turbo_stab035_spd105.mp3` (`eleven_turbo_v2_5`, `0.35 / 0.70 / 1.05`, `39.06s`, avg TTFB `550.3 ms`)
    - `v3_turbo_stab035_spd100.mp3` (`eleven_turbo_v2_5`, `0.35 / 0.70 / 1.00`, `40.91s`, avg TTFB `710.4 ms`)
    - `v4_turbo_stab045_spd100.mp3` (`eleven_turbo_v2_5`, `0.45 / 0.70 / 1.00`, `40.5s`, avg TTFB `682.6 ms`)
    - `v5_flash_stab035_spd105.mp3` (`eleven_flash_v2_5`, `0.35 / 0.70 / 1.05`, `39.43s`, avg TTFB `475.3 ms`)
    - `v6_flash_stab025_spd110.mp3` (`eleven_flash_v2_5`, `0.25 / 0.70 / 1.10`, `36.08s`, avg TTFB `618.8 ms`)
- **Тесты (`tests/test_normalizer.py`, `tests/test_dialog_and_auditor.py`, `tests/test_voice_and_api.py`, `tests/arena/run_arena.py`):**
  - Добавлены юнит-тесты нормализатора (числа/падежи, номера заявок, 6 правил пунктуации, разговорные адреса, ударения, `previous_text` и чтение env-настроек), тесты бюджетов слов и node-scoped промпта, а также подсчёт `avg_reply_words` и `max_reply_words` в `tests/arena/run_arena.py`.

## 3. Что не затрагивалось
- Логика маршрута и подтверждений в `dialog/engine.py`, `voice_core/ws_bridge.py`, HTTP-транспорт LLM и TTS.

## 4. Результаты проверок (после финальных правок)
- `.venv/bin/pytest -v`: **86 passed in 15.41s**.
- `.venv/bin/python -m tests.arena.run_arena`: **36/36 passed (100.0%)**, `avg_audit=100/100`, `avg_reply_words=20.01 (max=39)`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`, `p50=44.78ms`, `p95=100.65ms`.
- Проверка нормализации и длины по всем 80 репликам Марины в Арене:
  - Длина: `avg_words=20.01` (было `92.25`), `median_words=13.0` (было `51.0`), `max_words=39` (было `260`), `avg_chars=130.6` (было `598.8`), `max_chars=230`.
  - `normalize_for_tts` + пересказы: `bad_digits=0`, `bad_punct=0`, `recaps=0`.
- Проверка безопасности git: `.env`, `data/runtime/*` и `docs/voice-ab/*.mp3` не отслеживаются (`SENSITIVE_TRACKED: []`, `docs/voice-ab/*.mp3` под `.gitignore`).
