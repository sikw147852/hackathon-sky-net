# 2026-11-28 — Двухслойная гибридная база адресов SkyNet (`addresses.json` + оверрайды)

- **Исполнитель:** команда **Clodex**.
- **Задача:** подключить реальный публичный реестр домов SkyNet (`https://skynet.ru/data/addresses.json`) для проверки реальных адресов СПб и ЛО без поломки сценариев ТЗ/Арены и без раздувания Public-репозитория.

## Что сделано
1. **Скрипт синхронизации [`scripts/sync_skynet_addresses.py`](../../scripts/sync_skynet_addresses.py):**
   - Скачивает `https://skynet.ru/data/addresses.json` (с `httpx` + fallback на `curl --compressed`), валидирует компактный формат (`streets` с шагом `streets_max_length=179` + массив `homes`) и сохраняет в `data/runtime/skynet_addresses.json` (игнорируется Git через `data/runtime/` в `.gitignore`).
   - Верифицированы реальные данные: **4 200 улиц**, **27 590 домов** СПб и ЛО. По JS-бандлу формы `/order/` подтверждён точный enum статусов SkyNet: `s=3` (`Ready`), `s=2` (`Planned`), `s=1` (`New` → не подтверждено / `UNKNOWN`), `s=0` (`None`), `ir=False` (`B2B_ONLY`).
2. **Двухслойный `CoverageService` ([`skynet_domain/coverage.py`](../../skynet_domain/coverage.py)):**
   - **Слой 1 (приоритетный):** `force_unknown` и оверрайды из [`data/mock_coverage.json`](../../data/mock_coverage.json) (сохранены все тестовые кейсы ТЗ: лимит 100 Мбит/с, дом без промо, переезд в неизвестный корпус, плюс добавлена подтверждённая реальным звонком `Парашютная улица, 17 к. 1` со скоростью `800 Мбит/с`).
   - **Слой 2 (публичный реестр):** `data/runtime/skynet_addresses.json` (`is_mock_data=False`, `home_id="skynet-<id>"`, этажность `mf`, честный `note` о предварительности скорости и акций до биллинга). При отсутствии локального кэша сервис автоматически работает на `mock_coverage.json`.
   - Уникальные улицы и пригороды публичного реестра регистрируются в [`geo/spb_resolver.py`](../../geo/spb_resolver.py) (`register_extra_streets`, поддержка линий `В.О.` / `П.С.` и пригородов ЛО), а в [`dialog/llm_client.py`](../../dialog/llm_client.py) добавлены соответствующие триггеры улиц без пересечения с предлогами.
3. **Конфигурация и телеметрия ([`app/config.py`](../../app/config.py), [`app/server.py`](../../app/server.py), [`.env.example`](../../.env.example)):**
   - Добавлена переменная `SKYNET_ADDRESSES_PATH`, поля `coverage_source`, `coverage_public_records`, `coverage_override_records` в `/health`.
4. **Тесты ([`tests/test_hybrid_coverage.py`](../../tests/test_hybrid_coverage.py)):**
   - Проверены парсинг компактного формата SkyNet, все 4 статуса, приоритет оверрайдов и `force_unknown`, graceful fallback при отсутствии файла и `Парашютная 17 к.1`.
5. **Обновлены [`README.md`](../../README.md) и Obsidian-схемы (`docs/obsidian/` + vault).**
