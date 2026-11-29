# Отчёт об изменениях: вопрос выбора вариантов, роутер на этапе оформления и чистый комментарий (2026-11-29)

- **Автор:** Ростик (`feat/night-integration`)
- **Задача:** разобрать звонок `20261129_023029_06a4f19f16` и исправить: вопрос при перечислении нескольких вариантов («Какой вариант подойдёт?»), дозапрос/учёт роутера на этапе оформления (`CONFIRM_AND_SLOT`) и очистку комментария монтажнику от автошаблонов.

## Что изменено
- **Выбор при нескольких вариантах (`dialog/engine.py`, `dialog/prompts.py`):**
  - При подробном перечислении вариантов (абонементы 3/6/12 месяцев, сравнение тарифов, выбор роутера) финальный вопрос переключён с «Подойдёт такой вариант?» на «Какой вариант подойдёт?» (`_short_tail(..., multi_option=True)`, ветки `abonement_explain`/`tariff_why_fit`/`asks_post_promo`, правило и few-shot в `REPLY_GENERATOR_SYSTEM_PROMPT`).
- **Роутер на этапе подтверждения и разговорное «нету» (`dialog/llm_client.py`, `dialog/flows.py`, `dialog/engine.py`, `dialog/prompts.py`, `skynet_domain/recommender.py`):**
  - В `heuristic_extract` добавлено распознавание фраз вроде «у меня просто нету» / «нету роутера» (`has_own_router=False`), в `NODE_SCHEMA_HINTS[CONFIRM_AND_SLOT]` добавлены поля `has_own_router` и `router_gigabit`, в `skynet_domain/recommender.py` рекомендация `cudy_wr3000` расширена на `has_own_router is False` независимо от скорости.
  - В `format_missing_order_prompt(..., ask_router=...)` и `_build_reply_grounded_context` (`ask_router_before_contacts=True`): если клиент подтвердил оформление, но раньше не ответил про роутер, Марина сразу при переходе к контактам уточняет «Роутер свой или добавить наш за 3500 рублей».
  - Вопросы и ответы про роутер внутри `CONFIRM_AND_SLOT` (`is_confirm_followup_qa` в `process_turn`, `_build_current_step_reply`, `router_rent_or_buy` и исключение `is_consultative_branch` в `missing_contacts_prompt`) больше не сбрасываются в заглушку *«Договорились, назовите имя…»*, а отвечают по сути, добавляют роутер и обновляют общую сумму (`5800` ₽).
- **Чистый комментарий монтажнику (`dialog/engine.py`, `dialog/llm_client.py`, `dialog/prompts.py`, `web_ui/static/snapshot-adapter.js`, `web_ui/static/index.html`, `web_ui/static/live-app.js`):**
  - Из `_create_ticket_for_state` убрано автоматическое заполнение `comment_for_installer` техническими заметками; в `comment_for_installer` попадают только явные просьбы клиента вроде «не звонить в дверь, спит ребёнок», «не звонить в домофон», «код домофона …», «в квартире собака», «позвонить за …».
  - В карточке менеджера `web_ui/static/snapshot-adapter.js` строка «Комментарий» показывает только `of.comment_for_installer` (или `—` без автоподстановки «Собирается по ходу диалога…» и цены после акции), обновлён параметр кеша `?v=20261129c`.
- **Тесты (`tests/test_dialog_and_auditor.py`):**
  - Добавлен регрессионный тест `test_regression_call_06a4f19f16_multi_option_router_in_confirm_and_clean_comment`.

## Проверки (после финальных правок)
- `.venv/bin/pytest -v`: **144 passed** (`56.87s`).
- `.venv/bin/python -m tests.arena.run_arena`: **36/36 passed (100.0%)**, `avg_audit=100/100`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`, `p50=72.12ms`, `p95=219.53ms`.
- Live-сценарий звонка `06a4f19f16` (8 реплик на `gpt-5.4-mini`): все 8 ходов через `reply_generator` (`fb=''`), на шаге подтверждения уточнён роутер, вопрос «роутер входит в стоимость? у меня просто нету» обновил сумму до `5800` ₽, в заявке комментарий `'не звонить в дверь, спит ребёнок'`, аудит **100/100**.
