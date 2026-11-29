# Отчёт об изменениях: живые KB-ответы ИИ и детализация тарифов (2026-11-29)

- **Автор:** Ростик (`feat/night-integration`)
- **Задача:** исправить повтор шаблонного питча и выдуманные короткие ответы при свободных вопросах по тарифу и условиям SkyNet («подробнее про тариф», «какая скорость?», «что входит?», «можно заморозить?», «как происходит подключение?»).

## Причина сбоя
1. Свободные вопросы после рекомендации перехватывались в `extractor_fast_path` (1-й LLM-вызов без доступа к каталогу и базе знаний SkyNet), из-за чего экстрактор отвечал заученной фразой или догадкой вроде «В тариф входит только интернет».
2. Когда ответы шли через `reply_generator`, проверка `missing_confirm_prompt` на шаге `confirm_offer` отклоняла информативные ответы без слова «оформляем/подходит» или знака `?`, сбрасывая реплику в детерминированный fallback; а `_avoid_verbatim_fallback_repeat` при повторном вопросе про детали уходил в ценовой ответ.
3. Дополнительно зафиксировано, что сервер на порту `8000` работал со старым процессом с `03:03`, из-за чего живой звонок `20261129_021643_506daf4169` воспроизводил прежнее поведение до перезапуска.

## Что изменено
- `dialog/flows.py`:
  - Добавлена карта ёмкости тарифов по устройствам `TARIFF_DEVICE_CAPACITY` / `tariff_device_capacity()` (`6–8`, `10–15`, `20+`, `15–20` устройств) и расширены `TARIFF_PLAIN_GUIDES`.
  - Добавлена база проверенных фактов `SKYNET_KB_ENTRIES` (9 тематических разделов по каталогу и правилам SkyNet: монтаж/кабель/УК, оплата/абонементы, заморозка/отложенный платёж, ТВ/Иви/приставки, роутеры/Wi-Fi, внешний IP, акции/бонусы, ремонт, поддержка) и функция поиска `retrieve_skynet_kb_facts()`.
  - Добавлен топик `tariff_details` в `_OBJECTION_PATTERNS`, `CONSULTATIVE_TOPICS` и `build_tariff_details_reply()`.
- `dialog/engine.py`:
  - Введён `_KB_OR_TARIFF_QUESTION_RE`; для вопросов о тарифах и базе знаний отключён `extractor_fast_path`, чтобы ответы всегда строились через `reply_generator`.
  - В `_build_reply_grounded_context()` передаются `selected_tariff_dossier` (скорость, `devices_capacity`, `plain_guide`, цены, `included_extras`, `restrictions`), расширенные поля `available_tariffs` и релевантные `kb_facts`.
  - В `_check_grounded_reply()` ветка `is_consultative_branch` освобождена от ложного срабатывания `missing_confirm_prompt` на `confirm_offer`; в `_avoid_verbatim_fallback_repeat()` добавлена отдельная ветка для `tariff_details`; `user_asks_explanation` отделён от общих Q&A-токенов, чтобы не блокировать явное согласие («по абонементу, оформляйте!»).
- `dialog/prompts.py` и `dialog/llm_client.py`:
  - Бюджет `SPOKEN_WORD_BUDGETS["consult"]` расширен до `85` слов (`reply_max_tokens = 300` на консультативных ходах), правила и few-shot `REPLY_GENERATOR_SYSTEM_PROMPT` дополнены опорой на `selected_tariff_dossier` и `kb_facts`.
- `tests/test_dialog_and_auditor.py`:
  - Добавлен регрессионный тест `test_regression_tariff_details_and_kb_qa_never_uses_fast_path`.

## Проверки (после финальных правок)
- `.venv/bin/pytest -v`: **143 passed** (`97.02s`).
- `.venv/bin/python -m tests.arena.run_arena`: **36/36 passed (100.0%)**, `avg_audit=100/100`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`, `p50=67.93ms`, `p95=205.3ms`.
- Live-сценарий (8 реплик на `gpt-5.4-mini`, `tts_digits=[]`): все 8 ходов прошли через `reply_generator` (`fallback=''`) с опорой на `kb_facts` и каталог, аудит `100/100`.
