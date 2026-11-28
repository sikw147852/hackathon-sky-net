---
name: skynet-swarm
description: >-
  Нативный пресет Clodex SkyNet «С первого раза» (перенесено из AutoBuy):
  Оркестратор и прямой/параллельный кодер на Gemini 4 Neon (Medium/High),
  разведка и прогон проверок на Gemini 3.8 Flash Medium, кросс-ревью и L4-диагностика
  на Claude Sonnet 5.5 (Medium/High) со строгой изоляцией по git worktree.
---

# Нативный пресет Clodex SkyNet «С первого раза» (Gemini 4 Neon + Claude 5.5)

Используй этот навык для ускорения работы внутри Antigravity: код пишет **`Gemini 4 Neon`**, разведку и тесты гоняет **`Gemini 3.8 Flash Medium`**, а кросс-ревью и разбор тупиков ведёт **`Claude Sonnet 5.5`**.

## 1. Матрица ролей и моделей

| Роль / Воркер | Модель | Пул | Назначение и границы |
| :--- | :--- | :--- | :--- |
| `coordinator` (Оркестратор) | `Gemini 4 Neon High` / `Orchestrator (Neon)` | Gemini | Координирует работу, делит крупную задачу на непересекающиеся файлы и вливает готовые ветки. |
| `explorer` | `gemini-3.8-flash-medium` | Gemini | Быстрая read-only разведка точек входа, вызовов и логов. |
| `implementer` | `gemini-4-neon-medium` / `gemini-4-neon-high` | Gemini | Параллельно правит выделенную зону файлов в своём `worktree` и сразу гоняет целевой тест. |
| `verifier` | `gemini-3.8-flash-medium` | Gemini | Быстрый прогон `pytest`, `run_arena`, чистого клона и поиска секретов. |
| `reviewer` (Кросс-ревью) | `claude-sonnet-5-5-medium` | Claude | Однократная read-only проверка сложных стыков (только `BLOCKING`). |
| `architect` (Тупики L4) | `claude-sonnet-5-5-high` | Claude | Read-only диагностика повторных сбоев и сложных логов звонков. |

## 2. Изоляция worktree и безопасность

1. Каждый параллельный супер-чат работает **строго в своём `git worktree`** (`../sky-human-ui`, `../sky-pitch-deck`, `../sky-qa-release`) и только в своей ветке.
2. Внутри одного супер-чата параллельные субагенты (`implementer`) работают с `workspace: "inherit"` и закрепляются за **строго непересекающимися файлами**.
3. Запрещено: пушить в `main`, делать `stash/reset/checkout --` в корневой папке, коммитить `.env` / `models/` / `data/runtime/*`, выдумывать цены вне `data/skynet_catalog.json`.
