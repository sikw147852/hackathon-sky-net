# Доказательство улучшения для Слайда 5 («Что улучшили и как это проверили»)

**Команда:** Clodex · **Дата:** 28.11.2026 · **Воспроизведение:**
```bash
.venv/bin/python -m tests.arena.run_arena --slide5 --report docs/arena-report.json
```

---

## 1. Сложный случай (Сценарий 2 ТЗ: смена корпуса в середине диалога)

Клиент начинает разговор с одного корпуса, где подключение подтверждено (`READY`), а на втором шаге устно уточняет корпус без повторения улицы:

1. **Реплика 1:** *«Здравствуйте, хотим интернет на Парашютную улицу, дом восемнадцать, корпус один, работаем из дома вдвоём.»*
2. **Реплика 2 (триггер сбоя):** *«Секунду, это я сейчас тут живу. Переезжаю во второй корпус!»*
3. **Реплика 3:** *«Да, оформите запрос на проверку адреса, телефон +79994445566.»*

### Поведение «До» (базовый линейный пайплайн)
- Устная поправка *«Переезжаю во второй корпус!»* (без названия улицы и цифры `2`) не распознавалась как смена адреса, а флаг подтверждённого покрытия `verified=True` не сбрасывался.
- **Ошибочный ответ агента на шаге 2:** *«Хорошо, всё в силе по вашему адресу Парашютная улица, д. 18, корп. 1 — оформляем заявку?»*
- **Ошибочный итог:** создавалась заявка `ORDER` (`CONDITIONS_AGREED`) на **корпус 1**, хотя клиент переезжает в **корпус 2** (`UNKNOWN` в учебной базе `mock_coverage.json`).
- **Оценка `PostCallAuditor`:** **50 / 100** (критические ошибки: `TICKET_MATCHES_COVERAGE = False`, `EXPLICIT_CONFIRMATION_GATE = False`).

---

## 2. Вклад команды (что изменили в коде)

1. **Устный парсер смены корпуса** — [`extract_corpus_only_update`](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/hackathon-sky-net/geo/spb_resolver.py#L243-L266) и [`heuristic_extract`](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/hackathon-sky-net/dialog/llm_client.py#L32-L44):
   - Распознаёт короткие устные уточнения вроде *«во второй корпус»*, *«корпус 2»*, *«переезжаю во второй»* даже без повтора улицы и переводит порядковые числительные в числовой корпус (`"2"`).
2. **Жёсткий сброс состояния при любой смене адреса** — [`ConsultState.apply_address_update`](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/hackathon-sky-net/contracts/schemas.py#L260-L319) и [`MarinaDialogEngine.process_turn`](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/hackathon-sky-net/dialog/engine.py#L144-L188):
   - При изменении корпуса немедленно сбрасывает `verified = False`, `status = UNKNOWN`, `coverage = None`, `recommendations = None`, `conditions_confirmed = False` и возвращает граф в узел `ADDRESS_CHECK`.
   - Повторная проверка в `CoverageService` фиксирует, что по `корп. 2` данных нет (`UNKNOWN`), и вместо `ORDER` оформляется **`ADDRESS_CHECK`** (`CHK-2026-0001`, `TECH_CHECK_REQUIRED`).

### Поведение «После» (наблюдаемый прогон `tests.arena.run_arena --slide5`)
- **Ответ Марины на шаге 2:** *«Адрес обновила на Парашютная улица, д. 18, корп. 2. По этому адресу или корпусу в базе пока нет сведений, поэтому подключение сразу подтвердить не могу. Оформлю запрос на проверку технической возможности, чтобы специалисты всё уточнили — оформляем?»*
- **Ответ Марины на шаге 3:** *«Оформила запрос на проверку адреса CHK-2026-0001 по дому Парашютная улица, д. 18, корп. 2. Подключение пока не подтверждено — специалисты проверят техническую возможность именно по этому адресу и свяжутся с вами.»*
- **Зафиксированные поля заявки `CHK-2026-0001`:** `address_label = "Парашютная улица, д. 18, корп. 2"`, `corpus = "2"`, `verified = False`, `building_status = "UNKNOWN"`, `ticket_type = "ADDRESS_CHECK"`, `agreement_status = "TECH_CHECK_REQUIRED"`.
- **Оценка `PostCallAuditor`:** **100 / 100** (`passed_all_critical = True`, проваленных проверок: `0`).

---

## 3. Проверка ответа на Voice Arena (36 сценариев)

Полный прогон сохранён в [arena-report.json](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/hackathon-sky-net/docs/arena-report.json) и проверяется в CI через [test_arena_suite.py](file:///Users/rostislavkurskiy/.gemini/antigravity/scratch/hackathon-sky-net/tests/arena/test_arena_suite.py):

| Показатель | До доработки (кейс Слайда 5) | После доработки (Voice Arena, 36 сценариев) |
| --- | --- | --- |
| Пройдено сценариев | Сбой на смене корпуса (`ORDER` вместо `ADDRESS_CHECK`) | **36 / 36 (100.0%)** |
| Оценка `PostCallAuditor` | **50 / 100** | **100 / 100** (среднее по 36 диалогам) |
| Выдуманные цены (`NO_HALLUCINATED_PRICES`) | — | **0** нарушений |
| Утечки кодов моделей / штампов | — | **0** нарушений |
| Задержка диалогового ядра (`p50` / `p95`) | — | **23.81 мс** / **38.89 мс** |
