# Финальное слияние веток `human-dialog-and-ui` + `qa-stress-and-release` и закрытие `[BUG-01..04]`

- **Дата:** 29.11.2026
- **Автор:** Ростик
- **Ветка:** `feat/night-integration`

---

## 1. Влитые ветки
- **`feat/qa-stress-and-release` (`8329a78`):** `tests/test_release_20_scenarios.py`, `docs/qa/release_audit.md`, `docs/qa/demo-video-shotlist.md`, обновлённый `README.md` и аудит секретов/чистого клона.
- **`feat/human-dialog-and-ui` (`0a3c312`):** эталоны AutoBuy Voice 2.0 (`docs/human-dialog/*`), полировка `dialog/prompts.py` и `dialog/flows.py` (5 реальных «было → стало» реплик) и доработка `web_ui/static/*` (пустой стартовый `caller_id`, безложный text `barge_in`, подсказка роутера, цена сейчас/после).

---

## 2. Исправленные баги из QA-аудита и отчёта Никиты

1. **`[BUG-01]` Возраст роутера в формулировке «Свой роутер, ему 5 лет»:**
   - В `dialog/llm_client.py` (`heuristic_extract`) и `dialog/flows.py` (`_OBJECTION_PATTERNS["old_router"]`) разрешены вводные/местоимения между `"роутер"` и количеством лет (`"ему"`, `"ей"`, `"уже"`, `"около"`), а также обратный порядок `"5 лет роутер"`.
2. **`[BUG P1]` Ложный сброс адреса из «этаж 5, квартира 42» → `corpus_only='5'`:**
   - В `geo/spb_resolver.py` (`extract_corpus_only_update`) перед резервным поиском числа вырезаются этаж, квартира, телефон, длительности, цены и скорости, а сама ветка больше не срабатывает от слова `"давайте"` без контекста переезда/корпуса.
3. **`[BUG-02]` Дом назван до улицы («Дом 18 корпус 1 на Парашютной улице»):**
   - В `geo/spb_resolver.py` (`extract_address_parts`) добавлено явное выделение ведущего `^(?:дом|д\.) <номер>` перед предлогами `на/по/у` без риска задеть порядковые названия улиц (`18-я линия`, `2-й Муринский`).
4. **`[BUG-03]` Длинный монолог с «мы переехали на…» и цепочкой запятых:**
   - В `_CONVERSATIONAL_LEAD_RE` добавлены `мы/я переехали/живём на...`, в хвостовой фильтр — `живём/живу`, а после снятия этажа/квартиры/корпуса схлопываются повторяющиеся запятые.
5. **`[BUG P2]` Сброс `post_promo_summary` при смене корпуса (`contracts/schemas.py`):**
   - `ConsultState.apply_address_update` теперь очищает `post_promo_explained`, `order_fields.post_promo_summary` и `order_fields.total_due_on_connect_rub` при любом изменении адреса/корпуса.
6. **`[BUG-04]` Воспроизводимость всех тестов в чистом клоне и приватность (`data/mock_coverage.json`, `docs/slide5-before-after-evidence.md`):**
   - В `data/mock_coverage.json` добавлен `mock-kom-31-1` (`Комендантский проспект, 31 к.1`, использовался в регрессии звонка `20261128_192819`), чтобы полный `pytest` на 100% проходил сразу после `git clone` без опциональной синхронизации `skynet_addresses.json`.
   - Три ссылки `file:///Users/...` в `docs/slide5-before-after-evidence.md` заменены на относительные пути репозитория.
   - Сняты все 3 `@pytest.mark.xfail` в `tests/test_release_20_scenarios.py` и добавлен тест `test_floor_and_flat_not_parsed_as_corpus_and_post_promo_clears_on_switch`.

---

## 3. Проверка после финальных правок

- `.venv/bin/pytest -v`: **124 passed** (`0 failed, 0 xfailed`, включая все 23 теста `test_release_20_scenarios.py`). *(Цифра обновлена также в `docs/Clodex-SkyNet-Signal-presentation.pptx`, `docs/pitch/jury-qa-cheatsheet.md`, `docs/pitch/submission-form-draft.md`.)*
- `.venv/bin/python -m tests.arena.run_arena`: **36/36 passed (100.0%)**, `avg_audit=100/100`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`.
- Перепроверка чистого клона `/tmp/skynet-clean-clone` (без `.env`, `models/`, `data/runtime/*`), `node --check web_ui/static/*.js` и аудит секретов/путей пройдены без ошибок.
