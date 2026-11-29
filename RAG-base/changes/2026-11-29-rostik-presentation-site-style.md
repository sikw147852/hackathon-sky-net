# 2026-11-29 — Финальная 2K-презентация SkyNet Signal (дизайн-аудит, Claudex, SkyNet Оператор)

- **Дата:** 29.11.2026
- **Автор:** Ростик (`feat/night-integration`)
- **Затронутые файлы:**
  - [`scripts/build_presentation.py`](../../scripts/build_presentation.py)
  - [`docs/Claudex-SkyNet-Signal-presentation.pptx`](../../docs/Claudex-SkyNet-Signal-presentation.pptx)
  - [`docs/skynet-live-demo-qr.png`](../../docs/skynet-live-demo-qr.png)
  - [`README.md`](../../README.md)
  - [`docs/pitch/submission-form-draft.md`](../../docs/pitch/submission-form-draft.md)
  - [`docs/pitch/jury-qa-cheatsheet.md`](../../docs/pitch/jury-qa-cheatsheet.md)
  - [`docs/pitch/pitch-script-2min.md`](../../docs/pitch/pitch-script-2min.md)

## Что сделано
1. **Редизайн генератора 2K-презентации по правилам `taste.md` и палитре [`tokens.css`](../../web_ui/static/tokens.css) ([`scripts/build_presentation.py`](../../scripts/build_presentation.py)):**
   - **Команда и агент:** везде в слайдах и заметках зафиксированы команда **Claudex** и агент **SkyNet Оператор** (синхронизировано также в `docs/pitch/submission-form-draft.md` и `docs/pitch/pitch-script-2min.md`).
   - **Прозрачный логотип `SkyNet telecom`:** извлекается из [`docs/SkyNet-Signal-presentation-template.pptx`](../../docs/SkyNet-Signal-presentation-template.pptx) со строгим 4-связным BFS-удалением внешней белой рамки (белые буквы `telecom` внутри зелёной плашки сохранены) и плотной обрезкой.
   - **Чистая палитра и ноль лишних украшений:** удалены чужеродные текстовые градиенты и ~14 дублирующих декоративных пилюль-бейджей в углах карточек; оставлены чистые плоские цвета из `tokens.css` (`#141c2c`, `#0369a1`, `#15803d`, `#1e293b`), стеклянные поверхности *Airy Soft Porcelain* и живой JS-рендер `Glass Silk-Wave Voice Orb` из [`web_ui/static/live-app.js`](../../web_ui/static/live-app.js).
   - **Выравнивание осей, иерархия и грамматика:** на Слайдах 2, 3, 5, 6 заголовки смежных карточек выровнены по единой горизонтальной линии, убраны пустоты в «Исходные данные» (Слайд 2) и «Сложный случай» (Слайд 5), на Слайде 4 орб и кнопка ▶ объединены в единый центр композиции, на Слайде 5 исправлена грамматика («Адрес обновлён…») и выровнен кегль (`56px`) на всех 3 карточках проверки, на Слайде 6 сама метрика со стрелкой стала главным заголовком каждой KPI-карточки.
   - **Встроенное видео (автозапуск) и QR-код на живой сайт (Слайд 4):** [`docs/clodex-skynet-demo.mp4`](../../docs/clodex-skynet-demo.mp4) перекодируется при сборке в универсальный `H.264 Main@4.1 yuv420p` (`1280×720`, 30 fps, `+faststart`, `AAC 48 кГц`) с чётким кадром-постером и OOXML-автозапуском (`mainSeq`, `afterEffect`, `playFrom(0.0)`, `vol="100000"`); рядом добавлен высококонтрастный QR-код на `https://skynet.89-125-81-58.sslip.io` (также сохранён отдельно в [`docs/skynet-live-demo-qr.png`](../../docs/skynet-live-demo-qr.png)).
2. **Синхронизация фактов и контактов:**
   - В [`README.md`](../../README.md) и [`docs/pitch/*`](../../docs/pitch/) зафиксированы единые факты (`27 580` уникальных адресов из `27 590` записей реестра по `4 200` улицам + `14` оверрайдов, `144` pytest, Voice Arena `36/36`, `avg_audit=100/100`, контакты `Курский Ростислав Евгеньевич`, `@sikw812`, `rostkurskiy@gmail.com`).

## Проверки
- Рендер 7 слайдов с нативной векторной графикой и типографикой, LibreOffice ODP/PDF/PNG проверка (все 7 слайдов просмотрены визуально) и проверка QR-кода:
  - Итоговый [`docs/Claudex-SkyNet-Signal-presentation.pptx`](../../docs/Claudex-SkyNet-Signal-presentation.pptx): **`14.67 МиБ`** (`15.38 МБ`, `15 377 900` байт `< 20 МБ`), `7` нативных векторных слайдов, заметки спикера `7/7`, порядок дочерних элементов `<p:spPr>` валиден на всех слайдах.
  - Встроенное `media1.mp4`: Full HD `1920×1080`, `H.264 Main@4.1 yuv420p bt709`, 30 fps (`+faststart`, `AAC 48 кГц`), `13.27 МБ`, `58.70 с` (`AVURLAsset.isPlayable=true`), постер `1920×1080` (`783.8 КБ`); при импорте в LibreOffice ODP подтверждены целевые анимации `smil:targetElement="id1"` для `play` и `toggle-pause`.
  - QR-код на [`docs/skynet-live-demo-qr.png`](../../docs/skynet-live-demo-qr.png) и на рендере Слайда 4 декодируется в `https://skynet.89-125-81-58.sslip.io`.
- Тесты и Арена проверялись ранее на этой ветке (код приложения и тесты с тех пор не изменялись): `.venv/bin/pytest -v` (**`144 passed`**) и `.venv/bin/python -m tests.arena.run_arena --report docs/arena-report.json` (**`36/36 passed`**, `avg_audit=100/100`).

### Апдейт 29.11.2026: переход на Hybrid Native Vector PPTX и починка видео
- **Почему падало качество (кроме QR):** раньше слайды вставлялись как полноэкранные растровые PNG (`2560×1440`), которые Google Презентации и офисные просмотрщики сжимают/размывают (чётко оставались видны только крупные чёрно-белые квадраты QR), а видео/постер жались в `720p`. Генератор [`scripts/build_presentation.py`](../../scripts/build_presentation.py) переведён на **100% нативные векторные фигуры, градиенты, тени (`effectRef idx="0"` у плоских плиток) и редактируемый текст `Arial`**, с единым чистым фоном и растровыми только логотипом SkyNet, сферами `Glass Silk-Wave Orb` и QR.
- **Почему не запускалось видео:** внутри `<p:cmd>` в OOXML отсутствовала обязательная обёртка `<p:cBhvr>`, из-за чего LibreOffice импортировал команду без цели (`targetElement` пустой), а клик-триггер `togglePause` отсутствовал. Добавлена валидная ECMA-376 `<p:timing>` (`mainSeq` `playFrom(0.0)` + `interactiveSeq` `onClick` `togglePause`), видео обновлено до Full HD `1080p`.
- **Важное ограничение Google Slides:** при загрузке локального `.pptx` Google Презентации отбрасывают встроенный бинарный `.mp4` и оставляют статичный постер; для показа из Google Презентаций ролик [`docs/clodex-skynet-demo.mp4`](../../docs/clodex-skynet-demo.mp4) нужно вставить через `Вставка → Видео → Google Диск` (подсказка добавлена в заметку к Слайду 4).

### Апдейт 29.11.2026 (macOS LibreOffice ODP): нативный запуск встроенного MP4
- **Корневая причина по исходникам LibreOffice (`svx/source/svdraw/svdomedia.cxx`):** при открытии любого `.pptx` с встроенным видео LibreOffice вызывает `SdrMediaObj::SetInputStream()` → `CreateMediaTempFile(..., u"")` с **пустым расширением**, создавая временный файл без `.mp4`, который macOS `AVFoundation` (`avmedia/source/macavf/player.mm`) отказывается воспроизводить (`AVURLAsset.isPlayable == false`). В отличие от этого, формат `.odp` загружает медиа через `lcl_HandlePackageURL()` с сохранением расширения `.mp4` (`AVURLAsset.isPlayable == true`).
- **Что сделано:**
  - В [`scripts/build_presentation.py`](../../scripts/build_presentation.py) добавлен экспорт парной презентации [`docs/Claudex-SkyNet-Signal-presentation.odp`](../../docs/Claudex-SkyNet-Signal-presentation.odp) (`14.66 МиБ`, `ppt/media/media1.mp4` Full HD `1080p`, анимации `play` и `click toggle-pause` на `id1`) специально для показа в **LibreOffice Impress на macOS** (`Слайд-шоу` / `F5`), а со Слайда 4 убрана служебная сноска под видео.
  - Для отправки в форму хакатона (`< 20 МБ`) и показа в PowerPoint / Keynote по-прежнему используется [`docs/Claudex-SkyNet-Signal-presentation.pptx`](../../docs/Claudex-SkyNet-Signal-presentation.pptx) (`14.67 МиБ`).
