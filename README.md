# Clodex × SkyNet Signal — Марина, голосовой AI-консультант домашнего интернета

**Команда:** **Clodex** (Ростик, Никита, Макс, Сеня, Тема)  
**Задача SkyNet Signal:** *Подбор домашнего интернета и оформление заявки*  
**Роль агента:** Голосовой консультант **Марина**, который помогает новому клиенту пройти путь от бытового запроса (*«работаем из дома вдвоём, одновременные созвоны»*) до осознанного выбора тарифа с честной ценой **после окончания акции**, проверкой дома/роутера и оформлением готовой заявки (`SKY-...`) или запроса на проверку адреса (`CHK-...`).

---

## Что умеет прототип

- **Оба обязательных сценария ТЗ + защита от узких мест:**
  1. **«А сколько будет потом?»** — сравнивает 1–2 подходящих тарифа, раскрывает цену **во время акции** (100/120 дней), **после акции** (помесячно vs абонементы 90/180/365 дней) и пересчитывает подбор при смене бюджета.
  2. **«Та же улица, другой корпус»** — распознаёт устные поправки (*«Переезжаю во второй корпус!»*), жёстко сбрасывает прежнее подтверждение адреса и переводит диалог в оформление запроса на проверку технической возможности (`CHK-...`).
  3. **Узкое горлышко роутера и проверка тарифа клиента:** честно проверяет запрошенный клиентом тариф на достаточность под нагрузку семьи (например, 100 Мбит/с для 3–4 человек с созвонами) и предупреждает, если старый роутер обрежет скорость 400–1000 Мбит/с.
- **Фонетический резолвер СПб и ЛО (`geo/`):** понимает разговорные формулировки, склонения, пригороды (Мурино, Кудрово, Шушары, Парголово и др.), корпуса, строения, литеры, этажи и квартиры.
- **Детерминированный домен (`skynet_domain/`, `data/`):** все цены, скорости, акции и оборудование берутся строго из каталога [`data/skynet_catalog.json`](data/skynet_catalog.json) (верифицирован по `skynet.ru` на `27.11.2026`), что гарантирует **0 выдуманных цен**.
- **Голосовой конвейер (`voice_core/`):** браузерный WebSocket PCM16 16 кГц (без телефонии и SIP), локальный STT `GigaAM-v3 ONNX` + `Silero VAD` с **ближнепольным микрофонным гейтом** (`gate_abs_floor_rms=500`, адаптивный порог `-14 дБ`, пост-ASR отбраковка `< 0.30` от уровня пользователя, `echo_duck_db=6.0`, отключение браузерного `autoGainControl` и пост-гейт выравнивание `InboundLeveler`), **`Smart Turn v3`** (`smart-turn-v3.2-cpu.onnx` + `heuristic_ru` fallback), транзакционное окно фиксации хода, `BargeInController`, потоковый TTS `ElevenLabs` (`eleven_turbo_v2_5`) + русский телеком-нормализатор и RAM-кэш мостиков.
- **LLM и диалог (`dialog/`):** `gpt-5.4-mini` (`LLM_SERVICE_TIER=priority`, OpenAI / xAI Grok-совместимо + встроенный детерминированный offline NLU fallback), единый путь через `MarinaDialogEngine` и `PostCallAuditor` (0–100).
- **Split-Screen Web UI (`web_ui/`):** слева — звонок и сравнение тарифов «сейчас vs после акции»; справа — Live CRM для специалиста SkyNet (адрес, статус покрытия, потребности, скоринг, очередь заявок SQLite и `PostCallAuditor` 0–100).
- **Session Resume (30 мин), Voice Arena (`tests/arena/`) и Release QA:** восстановление прерванного звонка по `caller_id` из SQLite, автопрогон **36 сценариев Арены** и **20 релизных QA-сценариев** ([`tests/test_release_20_scenarios.py`](tests/test_release_20_scenarios.py)).

---

## Архитектура проекта

```text
[Браузер: Split-Screen Web UI] ──(WebSocket PCM16 / JSON)──> [FastAPI app/server.py]
                                                                    │
       ┌────────────────────────────────────────────────────────────┤
       ▼                                                            ▼
[voice_core/]                                              [dialog/MarinaDialogEngine]
 • Silero VAD + GigaAM-v3 ONNX + Smart Turn v3              • Роутер (подключение / ТП / оплата / B2B)
 • Far-Field Mic Gate + InboundLeveler + BargeIn            • gpt-5.4-mini (OpenAI/Grok) + offline NLU fallback
 • ElevenLabs Streaming TTS + RAM Filler Cache              • PostCallAuditor (0–100 баллов)
                                                                    │
                              ┌─────────────────────────────────────┴────────────────────────┐
                              ▼                                                              ▼
                    [geo/spb_resolver.py]                                        [skynet_domain/]
                     • Фонетический поиск СПб/ЛО                                  • Каталог skynet.ru (27.11.2026)
                     • Корпуса, этажи, квартиры                                   • Гибридное покрытие (addresses.json + overrides)
                                                                                  • Гибридный скоринг + SQLite (SKY/CHK)
```

### Структура репозитория

| Директория / файл | Назначение |
| --- | --- |
| [`app/`](app/) | Точка входа FastAPI (`server.py`), конфигурация `.env` (`config.py`) |
| [`contracts/`](contracts/) | Единые Pydantic v2 схемы (`ConsultState`, `TicketRecord`, `AuditReport`) и протоколы |
| [`dialog/`](dialog/) | Диалоговый движок Марины, промпты, OpenAI/Grok экстрактор + fallback, `PostCallAuditor` |
| [`geo/`](geo/) | Фонетический резолвер улиц, пригородов, корпусов и числительных СПб/ЛО |
| [`skynet_domain/`](skynet_domain/) | Каталог, калькулятор промо/пост-промо/абонементов, покрытие, гибридный скоринг, SQLite |
| [`voice_core/`](voice_core/) | Локальный STT (`GigaAM-v3`), потоковый TTS (`ElevenLabs`), DSP, нормализатор, `BargeIn` |
| [`web_ui/`](web_ui/) | Статический Split-Screen интерфейс (клиент + Live CRM специалиста) |
| [`tests/arena/`](tests/arena/) | Voice Arena (36 сценариев), симулятор клиента и кейс до/после для Слайда 5 |
| [`tests/test_release_20_scenarios.py`](tests/test_release_20_scenarios.py) | Автоматизированный QA-набор на 20 релизных сценариев (офлайн, без внешних API) |
| [`docs/`](docs/) | Презентация, демо-видео, шаблон SkyNet Signal, отчёт Арены, QA-аудит и материалы Слайда 5 |

---

## Быстрый старт и воспроизведение

Прототип работает **сразу после клонирования даже без API-ключей** (встроенный детерминированный NLU fallback и текстовый WebSocket-режим в браузере). При указании ключей OpenAI/Grok и ElevenLabs включаются LLM-экстракция и живой голос Марины.

### 1. Требования
- Python **3.11+** (проверено на Python 3.12 и 3.13)
- `git`

### 2. Быстрый старт за 3 команды (без `.env` и API-ключей)

```bash
git clone https://github.com/sikw147852/hackathon-sky-net.git && cd hackathon-sky-net
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/uvicorn app.server:app --host 127.0.0.1 --port 8000
```

Откройте в браузере `http://127.0.0.1:8000/` и используйте текстовые/сценарные чипы или API.

#### Опционально: локальный голос (`GigaAM-v3` + `Smart Turn v3`) и публичная база адресов
```bash
.venv/bin/pip install -e ".[dev,voice]"
.venv/bin/python scripts/download_smart_turn.py --verify
.venv/bin/python scripts/sync_skynet_addresses.py
```
- `scripts/download_smart_turn.py --verify` скачивает открытую CPU ONNX-модель `smart-turn-v3.2-cpu.onnx` (`~8.3 МБ`) в `models/smart-turn/` без ключей; без неё работает `heuristic_ru` fallback.
- `scripts/sync_skynet_addresses.py` кэширует 27 590 реальных домов из `skynet.ru/data/addresses.json` в `data/runtime/skynet_addresses.json` (игнорируется Git); без него система автоматически работает на встроенном [`data/mock_coverage.json`](data/mock_coverage.json).

### 3. Конфигурация `.env` (для LLM `gpt-5.4-mini` и голоса `ElevenLabs`)

```bash
cp .env.example .env
```

Заполните в `.env` свои ключи (`LLM_API_KEY`, при необходимости `LLM_MODEL=gpt-5.4-mini`, `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`). **Файл `.env` исключён из Git через `.gitignore` — никогда не коммитьте ключи в репозиторий.**

### 4. Проверка в демо UI и `health`

- Нажмите **«Позвонить Марине»**, выберите готовый чип (**Сценарий 1** или **Сценарий 2**) или введите реплики вручную.
- Для проверки **Session Resume (30 мин)** нажмите **«Обрыв → Перезвонить (30 мин)»** в шапке.
- Проверка здоровья сервиса и активных режимов (`llm_model`, `smart_turn_mode`, `stt_local_available`): `GET http://127.0.0.1:8000/health`

---

## Тестирование и Voice Arena (36 сценариев)

1. **Полный набор unit-, voice- и релизных QA-тестов (`pytest`):**
   ```bash
   .venv/bin/pytest -v
   ```
   *(Примечание: для прохождения регрессионного теста по реальному дому `Комендантский проспект, 31, к. 1` в `tests/test_dialog_and_auditor.py` на чистом клоне предварительно выполните `.venv/bin/python scripts/sync_skynet_addresses.py`; релизный набор `tests/test_release_20_scenarios.py` и Voice Arena работают полностью офлайн и без публичного реестра.)*
2. **Прогон Voice Arena (36 сценариев + кейс до/после для Слайда 5):**
   ```bash
   .venv/bin/python -m tests.arena.run_arena --slide5 --report docs/arena-report.json
   ```
   Ожидаемый результат: **`36/36 passed (100.0%)`**, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`, `avg_audit=100/100`.
3. **Офлайн-реплей записанного аудио звонка через ближнепольный гейт:**
   ```bash
   .venv/bin/python scripts/replay_call_audio.py --mp3 data/runtime/call_logs/<call_id>/call.mp3 --echo-duck
   ```

---

## Материалы защиты (SkyNet Signal)

- **Презентация (7 слайдов по официальному шаблону со встроенным видео):** [`docs/Clodex-SkyNet-Signal-presentation.pptx`](docs/Clodex-SkyNet-Signal-presentation.pptx)
- **Демонстрационное видео (< 60 сек):** [`docs/clodex-skynet-demo.mp4`](docs/clodex-skynet-demo.mp4)
- **Доказательство улучшения для Слайда 5 (до/после + таблица метрик):** [`docs/slide5-before-after-evidence.md`](docs/slide5-before-after-evidence.md)
- **JSON-отчёт прогона 36 сценариев:** [`docs/arena-report.json`](docs/arena-report.json)
- **Релизный QA-аудит, метрики и чек-лист секретов:** [`docs/qa/release_audit.md`](docs/qa/release_audit.md)
- **Посекундный план съёмки демо-видео (55 с):** [`docs/qa/demo-video-shotlist.md`](docs/qa/demo-video-shotlist.md)

---

## Важное примечание о данных (для жюри)

- **Тарифы, акции, абонементы и оборудование** в [`data/skynet_catalog.json`](data/skynet_catalog.json) собраны с официального сайта `skynet.ru` с указанием URL источников и даты проверки `2026-11-27`.
- **Гибридная база покрытия адресов:** основной слой может подгружать публичный реестр `https://skynet.ru/data/addresses.json` (через `scripts/sync_skynet_addresses.py` в `data/runtime/skynet_addresses.json` — 4 200 улиц, 27 590 домов СПб и ЛО с реальными статусами `Ready`, `Planned`, `B2B_ONLY`), а приоритетный слой [`data/mock_coverage.json`](data/mock_coverage.json) задаёт точные оверрайды и учебные кейсы ТЗ (лимит `100 Мбит/с`, дом без промо, переезд в неизвестный корпус). В пилотном внедрении предварительные поля (`max_mbps`, `promo_eligible`, история квартиры) и SQLite-очередь заменяются на API биллинга и CRM SkyNet.
