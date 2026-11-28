# Правила проекта Hackathon Sky Net для Antigravity

Этот файл автоматически загружается в Antigravity у всех участников команды.

## Стек и архитектура
- **Стек UI-прототипа:** автономный статический фронтенд на HTML5 / CSS3 custom properties ([`tokens.css`](tokens.css)) / Vanilla JS + 2D `<canvas>` ([`index.html`](index.html)), без сборщиков и внешних зависимостей (локальный запуск: `python3 -m http.server 8765`).
- **Архитектура файлов:**
  - `index.html` — весь интерфейс оператора/супервизора: экраны `singleView` и `boardView`, 2D-сфера `orbEngine`, массив сценариев `SCENARIOS` и рендер-функции.
  - `tokens.css` — канонические дизайн-токены (`--type-alpha: 0.80`, тёмная тема **Midnight Slate** и светлая **Soft Porcelain**).
  - `README.md` — полная документация блоков UI, 7 сценариев, 5 флагов и TypeScript-схема `CallSnapshot` для интеграции с бэкендом.
  - `DESIGN.md`, `ACCEPTANCE_REPORT.md`, `docs/` — дизайн-система, отчёт WCAG AA и финальные скриншоты.

## Контекст UI-прототипа (SkyNet AI)
- **Блоки главного экрана (`singleView`):**
  - `orb-and-transcript` (`#orbCanvas`, `#transcriptFeed`) — сфера в стиле React Bits Sound Lab (режимы `voice`, `success`, `calm_warn`, `danger`, `idle`) над вертикально прокручиваемым диалогом (`agent`, `client` + `isTense`, `system`).
  - `scenario-flags` (`#flagsList`, `#flagsCounter`) — 5 фиксированных этапов `FLAG_TITLES` (`Приветствие и цель`, `Проверка адреса`, `Нагрузка и устройства`, `Тариф и роутер`, `Время визита мастера`) со статусами `done` (`✓`), `active` (`●`), `pending` (`1..5`), `stopped` (`×`), `escalated` (`!`) и краткой заметкой `note`.
  - `tariff-match` (`#tariffBody`) — режимы `ranked` и `notice`; рейтинг `bars: 1..5` задаёт ширину фоновой заливки (`92% / 78% / 54% / 34% / 20%`) и словесный статус (`Идеально`, `Подходит`, `Средне`, `Слабее`, `Лишнее`).
  - `manager-card` (`#managerTable`, `#aiDiagnosisText`, `#primaryActionBtn`, `#copySummaryBtn`) — 6-строчная таблица (`Адрес`, `Услуга`, `Тариф`, `Роутер`, `Контакт`, `Комментарий`), итог звонка и CTA.
  - `states-board` (`#boardView`) — обзорная сетка всех 7 состояний (`active`, `success`, `dropped`, `escalation`, `no_coverage`, `tech_error`, `idle`).
- **Контракт интеграции (`CallSnapshot`):** при подключении реального голосового пайплайна (STT / LLM / CRM) передавайте объект `CallSnapshot` (подробная схема — в `README.md`) в `renderHeader`, `renderOrbAndTranscript`, `renderFlags`, `renderTariffs` и `renderManager`.
- **Дизайн-инварианты (не менять без согласования):**
  - Сохранять `--type-alpha: 0.80` и токены из `tokens.css` (WCAG AA проверен).
  - Карточка **Сценарий** — без рамок и разделителей между пунктами.
  - Карточка **Тариф** — только пропорциональная семантическая заливка `.tariff-fill-bg` (изумрудный/янтарный/кораллово-красный), **без прогресс-баров**.
  - Сохранять кнопку чистого полноэкранного режима `#cleanModeBtn` (`H` / `?clean=1`).

## Правила командной работы в Git
- **Не пушить напрямую в `main`.** Всегда работайте через отдельные ветки (`feat/...`, `fix/...`) и Pull Request.
- Перед созданием новой ветки обновляйте `main` (`git checkout main && git pull`).
- Делайте небольшие и понятные коммиты с осмысленными сообщениями.
- Не коммитьте секреты, токены и файлы `.env` (используйте `.env.example` для шаблонов).

## Стандарты кода
- Пишите чистый и читаемый код, не дублируйте логику.
- Проверяйте работоспособность и тесты перед созданием Pull Request.
