# Гарантия маршрута продаж, квитанция доставки оффера и фиксация согласия/Resume

- **Дата:** 29.11.2026
- **Автор:** Ростик
- **Ветка:** `fix/sales-route-offer-consent`
- **Разбор инцидента:** звонок `20261128_192819_6bd864d2d6` (`SKY-2026-0012`, `audit=65/100`), создавший заявку без озвученного тарифа, без цены после акции, без имени и без телефона.

## 1. Причины инцидента (подтверждены по логам и коду)
1. **Преждевременная фиксация доставки оффера:** `_build_current_step_reply` выставлял `ctx.presented_tariffs = True`, `state.post_promo_explained = True` и др. флаги до отправки TTS; `rollback_unspoken_reply` (при `suppressed_overlap`) не откатывал эти флаги.
2. **Ложный триггер `explicit_submit` и обход полей контактов:** `_EXPLICIT_SUBMIT_RE` включал `"да, всё верно"`, а ветка `explicit_submit and ready_to_confirm` в `dialog/engine.py` создавала заявку без проверки обязательных контактов (`first_name` и `phone`). Дополнительно `OpenAICompatibleExtractor.__call__` принудительно выставлял `confirm_order=True`.
3. **Отсутствие привязки согласия к доставленному офферу:** согласие клиента не сверялось с конкретным доставленным предложением (`offer_id`, `tariff_id`, `address_key`, `heard_ratio >= 0.8`).
4. **Небезопасный fast path на ключевых узлах маршрута:** `extractor_fast_path` пропускал пересказ потребностей клиента (например, `"У вас двое… Это поможет подобрать подходящий тариф."`) на `RECOMMEND_COMPARE`/`REFINE_AND_OBJECTIONS` без названия тарифа и условий после акции.
5. **Session Resume и ложный парсинг фамилий как улиц:** дефолтный `value="+79991234567"` в `web_ui/static/index.html` и `classic.html` приводил к подхвату чужого чекпоинта; нераспознанная реплика на этапе resume (`"лопты."`) сбрасывала `awaiting_resume_confirmation`; `"давай сначала"` вне resume не сбрасывало состояние; кроме того, фамилии вроде `Новикова`/`Захаров`/`Жукова` с телефоном `+7999...` могли ошибочно перебивать адрес в `heuristic_extract`.

## 2. Что изменено
- **Модель оффера и сброс контекста (`dialog/state.py`):**
  - Добавлен `PendingOffer` (`offer_id`, `kind`: `tariff|address_check|planned_lead`, `tariff_id`, `offered_tariff_ids`, `address_key`, `text`, `delivered`, `has_post_promo`, `asked_router`).
  - В `DialogRuntimeContext` добавлены `pending_offer`, `last_delivered_offer`, `resumed_source_session_id`, `get_delivered_offer()`, `reset_for_full_restart()`, а `reset_for_address_change()` теперь обнуляет активные и доставленные офферы.
- **Хранение чекпоинтов (`skynet_domain/storage.py`):**
  - Добавлен метод `mark_caller_checkpoints_completed(caller_id)` для чистого закрытия всех открытых чекпоинтов абонента при полном рестарте.
- **Контракт следующего действия (`dialog/flows.py`):**
  - Добавлены `address_key(state)`, `has_required_contact_fields(state)` (`first_name` + `phone`) и `required_action(state, ctx) -> {ask_address, ask_house, present_check_offer, ask_needs, present_tariff, ask_router, confirm_offer, ask_contacts, close}`.
- **NLU и очистка `_EXPLICIT_SUBMIT_RE` (`dialog/llm_client.py`):**
  - Удалена фраза `да,\s+вс[её]\s+верно` из `_EXPLICIT_SUBMIT_RE`.
  - В `OpenAICompatibleExtractor.__call__` добавлена защита от `confirm_order=True` при вопросах и фразах сомнения (`"подумаю"`, `"посоветуюсь"`, `"сравню"`, `"пока не оформляйте"`).
  - В `heuristic_extract`: перед поиском улиц вырезаются фрагменты `"меня зовут ..."` и номера телефонов (исключено ложное распознавание фамилий `Новикова`/`Захаров`/`Жукова` + хвоста телефона как нового адреса), добавлены паттерны `"два человека"` / `"дома работаю"`, уточнено срабатывание `asks_post_promo` на подтверждениях с `"по абонементу"`, расширен `_NON_NAME_WORDS` и добавлен безопасный fallback для одиночного имени в контексте контактов.
- **Движок диалога (`dialog/engine.py`):**
  - Реализованы обязательные API: `snapshot_session(session_id) -> object`, `restore_session(session_id, snap) -> None`, `process_turn(..., pre_extracted: ExtractedTurn | None = None, deliver_immediately: bool = False)`, `mark_reply_delivered(session_id, reply_text, heard_ratio: float) -> None`.
  - Убраны преждевременные мутации флагов (`presented_tariffs`, `post_promo_explained`, `asked_router_question`, `asked_order_fields`, `asked_cable_question`) из `_build_current_step_reply` и конца `process_turn`; флаги проставляются только в `mark_reply_delivered` при `heard_ratio >= 0.8` (или в текстовом режиме сразу) и откатываются в `rollback_unspoken_reply` / `mark_interrupted(..., < 0.8)`.
  - Внедрён строгий гейт согласия `_can_confirm_current_offer` + `has_required_contact_fields`: заявка (`ORDER`, `ADDRESS_CHECK`, `PLANNED_LEAD`, `B2B_ONLY`) создаётся только при наличии доставленного оффера, совпадении `tariff_id`/`address_key`, согласии клиента без вопроса/сомнений и заполненных `first_name` + `phone`; иначе фиксируется `conditions_confirmed=True` и запрашиваются недостающие контакты.
  - `required_action` передаётся в `grounded_context` и проверяется в `_check_grounded_reply` (в т.ч. для `present_tariff`: тариф + цена после акции/абонемент + `?`; для `ask_contacts`: запрос имени/телефона и т.д.). `safe_fast_path` разрешён только на побочных ходах (`address_reset`, `asked_recorded_address`, `declined_non_ready_check`, `connection_check`, off-route вопрос).
  - Исправлен Session Resume: при неясном ответе на `"продолжим?"` флаг `awaiting_resume_confirmation` сохраняется и вопрос задаётся повторно; команда `"(давай|давайте) (сначала|заново)"` на любом шаге сбрасывает сессию и помечает чекпоинты завершёнными.
- **API и Web UI (`app/server.py`, `web_ui/static/index.html`, `web_ui/static/classic.html`):**
  - В `/api/chat/turn` включён `deliver_immediately=True` для текстового API.
  - Поля `liveCallerInput` и `callerIdInput` очищены по умолчанию (`value=""`).
- **Тесты и Арена (`tests/arena/*`, `tests/test_dialog_and_auditor.py`, `tests/test_voice_and_api.py`):**
  - `tests/arena/run_arena.py` отмечает реплики доставленными (`heard_ratio=1.0`), а `scenarios.json` дополнен именем/телефоном в закрывающих репликах.
  - Добавлены регрессионные и модульные тесты: воспроизведение звонка `20261128_192819_6bd864d2d6`, проверка `explicit_submit` без телефона и порога `heard_ratio=0.8`, шумовой ответ на resume + `"давай сначала"`, а также `snapshot_session`/`restore_session`/`pre_extracted`.

## 3. Ограничения (не затронуто)
- Не изменялись `dialog/prompts.py`, тексты черновиков в `_build_current_step_reply` и лимиты длины, а также файлы в `voice_core/*`.

## 4. Проверки
- `.venv/bin/pytest -v --ignore=tests/test_mic_gate.py` и `.venv/bin/python -m tests.arena.run_arena` (ожидаемо: все тесты пройдены, Arena `36/36`, `avg_audit=100/100`).
