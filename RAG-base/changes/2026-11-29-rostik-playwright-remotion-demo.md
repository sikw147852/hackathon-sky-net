# Демо-ролик (Playwright + Remotion + ElevenLabs) для слайда 4 презентации

- **Дата / автор:** 2026-11-29 · Ростик
- **Итоговые артефакты:**
  - `docs/clodex-skynet-demo.mp4` (`1920x1080`, `h264`, `yuv420p`, `aac 48000Hz`, `60 fps`, `3519` кадров, `58.67s`, `13.72 MB`, `mean_rms=-26.4 dBFS`, `peak=-4.1 dBFS`)
  - `docs/Claudex-SkyNet-Signal-presentation.pptx` (`7` слайдов, `17.11 MB` < лимита `20 MB`, видео встроено в слайд 4)

## Что сделано
1. **Захват живого интерфейса (`demo_studio/capture.py`):**
   - Сняты 2x HiDPI-скриншоты реального Split-Screen UI в Chrome (`1440x900` → `2880x1800`):
     - Акт 1: 5-шаговая консультация с конкретным временем визита (`завтра в 16:00`), подбор «Хочу СкайНэт 400», пост-промо и роутер `Cudy WR3000`, заявка **`SKY-2026-0048`** (`100/100`).
     - Акт 2: смена корпуса на неизвестный (`Парашютная улица, д. 18, корп. 2 [UNKNOWN]`), жёсткий сброс тарифов и заявка на проверку **`CHK-2026-0013`** (`100/100`).
     - Акт 3: аналитика смены (`102` обращения, `51,6%` конверсия, аудит `100/100`).
2. **Озвучка и таймлайн (`demo_studio/synth_audio.py`):**
   - Синтез ElevenLabs (оператор `tHvkdDYIKRZSsD8v6JWR` через `voice_core.normalizer.normalize_for_tts` + голос клиента `AutoBuy Chief PVC` `gBPAjyiqPFnfxuPoQE0p`), сжатие пауз, расчёт 60 fps RMS-огибающих для сферы и процедурный фоновый bed/SFX в `demo_studio/src/generated/timeline.json`.
   - Приветствие `s1_a1` обновлено на «Здравствуйте! Это оператор СкайНэт...» (без «Марина»), в `s3_analytics` убраны упоминания «семь из семи» / `7/7` (заменено на «контроль качества»).
3. **Remotion-композиция и брендинг (`demo_studio/src/`):**
   - Компоненты `SkyNetDemo.tsx`, `PorcelainBackdrop.tsx`, `LiveSilkOrb.tsx`, `AnimatedCursor.tsx`, `VirtualCamera.tsx`, `BrowserFrame.tsx`, `Overlays.tsx` в светлой палитре *Airy Soft Porcelain*.
   - Обновлён брендинг на `Claudex × SkyNet Signal` / `SkyNet Оператор` (`skynet-ai.claudex.ru · SkyNet Оператор` в шапке браузера, плашка спикера `SkyNet Оператор`), интро (`CLAUDEX × SKYNET SIGNAL` / `SkyNet Оператор`) и чистый финальный кадр без метрик-чипов (`Claudex × SkyNet Оператор` / `Голосовой ИИ-консультант`).
4. **Оптимизация и интеграция (`demo_studio/verify_video.py`, `scripts/build_presentation.py`):**
   - Сжатие `H.264 CRF=26 +faststart` в `13.72 MB`, визуальная проверка контрольных кадров (`demo_studio/out/qa_frames/`) и встраивание в слайд 4 презентации.
   - В `.gitignore` добавлены `demo_studio/node_modules/`, `demo_studio/public/captures/`, `demo_studio/out/`.

## Проверки
- `cd demo_studio && npx tsc --noEmit` — pass (`exit 0`).
- `.venv/bin/python demo_studio/verify_video.py` — `1920x1080`, `58.67s`, `13.72 MB`, `mean_rms=-26.4 dBFS`, `peak=-4.1 dBFS`; `01_intro.png`, `02_call_start.png`, `03_flags.png`, `07_analytics.png`, `08_outro.png` проверены визуально.
- `.venv/bin/python scripts/build_presentation.py --video docs/clodex-skynet-demo.mp4` — `7` слайдов, `17.11 MB`.
- `git status --short` — секреты, `node_modules/`, `captures/` и `out/` не отслеживаются.
