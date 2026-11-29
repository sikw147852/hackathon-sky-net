# Отчёт об изменениях: финальный предсдаточный аудит, фикс чистого клона и публикация в GitHub (2026-11-29)

- **Автор:** Ростик (`feat/night-integration`)
- **Задача:** проверить весь проект по актуальному ТЗ и форме сдачи `SkyNet Signal`, устранить расхождения на чистом клоне, обновить презентацию и документацию, влить изменения через PR в `main` и открыть репозиторий в Public без авторизации.

## Что доработано
1. **Чистый клон и воспроизведение сценария видео (`data/mock_coverage.json`):**
   - Добавлен учебный оверрайд `mock-kom-32-1` (`Комендантский проспект, 32, корпус 1`, `READY`, до `1000 Мбит/с`, `promo_eligible=true`), который используется на слайдах 1–2, в 1-м акте демо-видео и в двух регрессионных тестах. Теперь на чистом `git clone` без `data/runtime/skynet_addresses.json` все офлайн-тесты и сценарий видео работают с первого запуска.
2. **Синхронизация фактов и питч-материалов (`scripts/build_presentation.py`, `README.md`, `docs/pitch/*`):**
   - Обновлено число автотестов `144 → 145` на Слайде 5 и в заметках презентации ([`docs/Claudex-SkyNet-Signal-presentation.pptx`](../../docs/Claudex-SkyNet-Signal-presentation.pptx), [`docs/Claudex-SkyNet-Signal-presentation.odp`](../../docs/Claudex-SkyNet-Signal-presentation.odp)), в шпаргалке жюри и черновике формы сдачи.
   - В [`README.md`](../../README.md) добавлены ссылка на живое HTTPS-демо (`https://skynet.89-125-81-58.sslip.io`), пошаговая инструкция воспроизведения сценария из видео, обновлённая сводка тестов на чистом клоне и явный раздел **«Ограничения прототипа и готовность к пилоту»**.
   - В [`docs/pitch/pitch-script-2min.md`](../../docs/pitch/pitch-script-2min.md) текст блока Слайда 5 выровнен со Слайдом 5 презентации (смена корпуса `Парашютная, 18, к. 1 → к. 2`, `36/36` Арены, `145` тестов).
   - В [`docs/pitch/submission-form-draft.md`](../../docs/pitch/submission-form-draft.md) зафиксированы точные 5 обязательных полей Яндекс-формы (`Название команды`, задача, загрузка `.pptx` `< 20 МБ`, загрузка `.mp4` `< 20 МБ`, ссылка на открытый репозиторий).

## Финальные проверки перед релизом
- **Презентация:** `docs/Claudex-SkyNet-Signal-presentation.pptx` — `7` нативных векторных слайдов, встроенное видео `ppt/media/media1.mp4`, размер **`15.38 МБ`** (`14.67 МиБ` `< 20 МБ`); парный `.odp` — **`15.37 МБ`**.
- **Видеодемонстрация:** `docs/clodex-skynet-demo.mp4` — `1920×1080` H.264, AAC 48 кГц, длительность **`58.67 с`** (`≤ 60 с`), размер **`14.39 МБ`** (`13.72 МиБ` `< 20 МБ`), `mean_rms=-26.4 dBFS`, `peak=-4.1 dBFS`.
- **Voice Arena:** `.venv/bin/python -m tests.arena.run_arena --slide5 --report docs/arena-report.json` — **`36/36 passed (100.0%)`**, `avg_audit=100/100`, `avg_reply_words=22.99 (max=37)`, `price_hallucinations=0`, `model_code_leaks=0`, `jargon_leaks=0`, `p50=67.62ms`, `p95=204.0ms`.
- **Тесты (`pytest`):** `.venv/bin/pytest -v` — **`145 passed in 54.41s`**; имитация чистого клона без `skynet_addresses.json` — **`144 passed, 1 deselected in 30.30s`**.
- **Аудит секретов и приватности:** `0` ключей API, токенов, `.env`, `models/`, `data/runtime/*` или локальных путей `/Users/...` в рабочем дереве и истории Git.
