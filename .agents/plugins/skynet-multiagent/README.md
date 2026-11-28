# Clodex SkyNet Multi-Agent «С первого раза» (Gemini 4 Neon + Claude 5.5)

Локальный плагин ускоренной разработки для `hackathon-sky-net`, перенесённый из AutoBuy Voice 2.0.

## Стек ролей

1. **Оркестратор и основной кодер (`Gemini 4 Neon Medium/High`)** — задачи в 1–3 файлах делает сам напрямую за 1–3 минуты; крупные задачи делит на параллельных субагентов по непересекающимся файлам.
2. **`explorer` (`Gemini 3.8 Flash Medium`, read-only)** — быстрый поиск затронутых файлов, вызовов и логов.
3. **`implementer` (`Gemini 4 Neon Medium/High`)** — параллельный кодер в выделенной зоне файлов с мгновенной самопроверкой целевым тестом.
4. **`verifier` (`Gemini 3.8 Flash Medium`)** — скоростной прогон `pytest`, `tests.arena.run_arena`, чистого клона и проверки секретов.
5. **`reviewer` (`Claude Sonnet 5.5 Medium`, read-only)** — однократное кросс-ревью сложных стыков (правим только `BLOCKING`).
6. **`architect` (`Claude Sonnet 5.5 High`, read-only)** — диагностика тупиков 4-го уровня при повторном сбое.

## Изоляция

- Между крупными параллельными треками используется **`git worktree`** (`../sky-human-ui`, `../sky-pitch-deck`, `../sky-qa-release`), чтобы никто не перетирал чужие изменения.
- Профили агентов лежат в `.agents/plugins/skynet-multiagent/agents/` и автоматически подхватываются Antigravity.
