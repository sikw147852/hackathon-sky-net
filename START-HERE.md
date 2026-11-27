# START HERE — Онбординг команды Clodex и AI-агентов

Добро пожаловать в репозиторий команды **Clodex** на хакатоне **SkyNet Signal** (Ростик, Никита, Макс, Сеня, Тема).

## 1. Порядок чтения контекста (обязательно перед задачей)
1. [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) — краткая сводка проекта, дедлайны, задача, стек.
2. [RAG-base/01-current-state.md](RAG-base/01-current-state.md) — текущий статус, принятые решения и блокеры.
3. [RAG-base/00-index.md](RAG-base/00-index.md) — карта всех документов базы знаний.
4. Ключевые документы по направлениям:
   - Требования, критерии жюри и 7 слайдов: [RAG-base/02-hackathon-tz-and-jury.md](RAG-base/02-hackathon-tz-and-jury.md)
   - Тарифы, акции и оборудование SkyNet: [RAG-base/03-skynet-catalog-and-rules.md](RAG-base/03-skynet-catalog-and-rules.md)
   - Процесс подключения и колл-центр: [RAG-base/04-skynet-operations-and-funnel.md](RAG-base/04-skynet-operations-and-funnel.md)
   - Архитектура голосового консультанта Clodex: [RAG-base/05-system-architecture.md](RAG-base/05-system-architecture.md)
   - Вопросы организаторам и команде: [RAG-base/06-questions-for-organizers-and-team.md](RAG-base/06-questions-for-organizers-and-team.md)
   - GitHub и работа команды + 24/7 агентов: [RAG-base/07-team-git-and-agents-workflow.md](RAG-base/07-team-git-and-agents-workflow.md)
   - **Задание на ресёрч SkyNet и подготовку презентации:** [RAG-base/08-research-brief-for-team.md](RAG-base/08-research-brief-for-team.md)
   - **Общий план реализации от А до Я:** [RAG-base/09-master-implementation-plan.md](RAG-base/09-master-implementation-plan.md)
5. Свежие записи изменений: [RAG-base/changes/](RAG-base/changes/).

## 2. Железные правила работы
- **Не пушить напрямую в `main`.** Всегда: `git checkout main && git pull` → `git checkout -b feat/<зона>-<задача>` → Pull Request.
- **Не коммитить секреты, ключи API и `.env`.** К воскресенью **29.11.2026 10:00 МСК** репозиторий нужно сделать **публичным (открытым без входа в аккаунт)** по правилам хакатона!
- **Обновлять контекст без конфликтов:** после значимого шага добавляйте **новый** файл `RAG-base/changes/YYYY-MM-DD-<автор>-<тема>.md`, не переписывая чужие файлы.
- **Официальный шаблон презентации:** [docs/SkyNet-Signal-presentation-template.pptx](docs/SkyNet-Signal-presentation-template.pptx) (7 слайдов, структуру сохраняем).
