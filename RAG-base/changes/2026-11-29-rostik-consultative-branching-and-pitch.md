# Консультативные ответвления, отработка «дорого» и понятный голосовой питч тарифов

- **Дата:** 29.11.2026
- **Автор:** Ростик
- **Ветка:** `feat/night-integration`
- **Разбор звонка:** `20261129_000501_4a2796a371` (`events.jsonl`, ходы 3–5).

## 1. Причины проблемы (подтверждены по логам и коду)
1. **Дубликат `required_action` в `dialog/flows.py`:** вторая копия функции перезаписывала первую и теряла проверку `not getattr(ctx, "asked_router_question", False)`. После вопроса про роутер на 3-м ходу каждый уточняющий вопрос в `REFINE_AND_OBJECTIONS` всё ещё требовал `ask_router`, резал ответ LLM с `fallback_reason="missing_router_question"` и включал `deterministic_fallback`.
2. **Одинаковый fallback и перехват `asks_post_promo`:** ветка `if ext.asks_post_promo:` в `dialog/engine.py` перебивала консультативные вопросы («что такое абонемент?», «1700 довольно дорого») и повторяла дословный список цен 3/6/12 месяцев.
3. **Недоступность дешёвого альтернативного тарифа в `grounded_context`:** для сценария удалёнки двоих `recommender.recommend` возвращал в `top_tariffs` только `hochu_400` и `hochu_1000`, поэтому LLM не имел заземлённых цен на `hochu_100` при возражении «дорого».
4. **Недостаточно понятное объяснение пользы и перегруз чисел:** `grounded_context` не передавал `human_speed_explainer`, `human_reasons`, `speed_guide` и `abonement_guide`; для консультативных ходов действовал потолок `22` слова (`default`), а в `heuristic_extract` запрос про «подешевле» ставил `reject_offer=True` даже при явном согласии на оформление, а вопрос «100 мегабит нам не хватит?» ложно ставил `requested_tariff_id`.

## 2. Что изменено
- **`dialog/state.py`:** в `DialogRuntimeContext` добавлено поле `offered_cheaper_tariff_id: str | None = None` со сбросом в `reset_for_address_change()` и `reset_for_full_restart()`.
- **`dialog/flows.py`:**
  - Убраны дубли `address_key`, `has_required_contact_fields` и `required_action`; исправлена проверка `asked_router_question` в `required_action`.
  - Добавлены справочные ориентиры `ABONEMENT_GUIDE_RU` и `SPEED_GUIDE_RU` (до 8 устройств для 100 Мбит/с; запас под одновременные созвоны и загрузки для 400 Мбит/с; смена скорости и срока оплаты в личном кабинете), поиск смежных тарифов `find_cheaper_alternative` / `find_faster_alternative`, консультативные ветки `CONSULTATIVE_TOPICS` (`abonement_explain`, `tariff_why_fit`, `can_switch_tariff`) и генераторы `build_abonement_explanation`, `build_price_objection_reply`, `build_tariff_fit_reply`.
  - Улучшен `_short_speed_explainer(..., needs)` и ритм `format_spoken_tariff_summary(..., needs)` (разделение подробных абонементов на две фразы через точку без лишнего повтора «в месяц»).
- **`dialog/engine.py`:**
  - Добавлены консультативные ветки в `_build_current_step_reply` (объяснение абонемента без «попугая» при повторе, «дорого» с опорой на абонемент и `cheaper_alternative`, сравнение скоростей `tariff_why_fit`, смена скорости `can_switch_tariff`).
  - Внедрено отслеживание предложенной дешёвой альтернативы через `PendingOffer.offered_tariff_ids` и `ctx.offered_cheaper_tariff_id` + принятие «давайте вариант подешевле» / «Хочу СкайНэт 100» без повторного спора «слабоват».
  - Обогащён `grounded_context` полями `cheaper_alternative`, `faster_alternative`, `abonement_guide`, `speed_guide`, `human_speed_explainer`, `human_reasons`, `router_already_asked`, `already_explained_topics`, `is_consultative_branch`, `selected_tariff_name`.
  - В `_check_grounded_reply` добавлен тип `consult` (45 слов), ослаблен ложный `missing_router_question` при `router_already_asked=True` / консультативных ветках, добавлен антиповтор fallback `_avoid_verbatim_fallback_repeat` (активен только после доставленного оффера на консультативном ответвлении, не мешая передоставке недослушанного питча).
- **`dialog/prompts.py`:** добавлен бюджет `"consult": 45` в `SPOKEN_WORD_BUDGETS`, уточнена подсказка `asks_post_promo`, обновлены правила 1 и 8 и добавлены 3 few-shot примера консультативных веток.
- **`dialog/llm_client.py`:** в `heuristic_extract` добавлена защита `is_speed_comparison_q` и учтён `is_explicit_submit` при фразах «давайте вариант подешевле, оформляем!».
- **`tests/test_dialog_and_auditor.py`:** добавлены 4 регрессионных теста (`test_required_action_does_not_repeat_ask_router_after_asked`, `test_regression_call_abonement_and_expensive_objection_no_repeat`, `test_accepting_offered_cheaper_tariff_switches_without_pushback`, `test_consultative_why_fit_and_can_switch_branches`).

## 3. Проверки (выполнены после финальной правки)
- `.venv/bin/pytest -v` -> **129 passed in 45.89s** (0 failures, 0 skipped).
- `.venv/bin/python -m tests.arena.run_arena` -> **36/36 passed (100.0%) | avg_audit=100/100 | avg_reply_words=19.71 (max=37) | price_hallucinations=0 | model_code_leaks=0 | jargon_leaks=0 | p50=46.73ms | p95=106.61ms**.
- Live LLM replay на `.env` (`gpt-5.4-mini`) до финальной правки текста альтернативы подтвердил прохождение 7-ходового диалога (ход 4 объяснил абонемент и предложил `Хочу СкайНэт 100`, ход 5 дал неповторяющееся пояснение абонемента, ход 6 сравнил `100` и `400`, ход 7 создал заявку `SKY-2026-0001` на `hochu_100` с `audit=100`).
