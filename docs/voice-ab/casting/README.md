# Кастинг нативных русских голосов для Марины (16 kHz)

Выберите понравившийся вариант на слух и зафиксируйте `ELEVENLABS_VOICE_ID`, `ELEVENLABS_MODEL_ID`,
`ELEVENLABS_STABILITY`, `ELEVENLABS_SIMILARITY`, `ELEVENLABS_SPEED`, `ELEVENLABS_STRESS_MODE` в `.env`.

## Варианты

| Файл | Голос (`voice_id`) | Модель | Stress | Stability | Similarity | Speed | Длит. | Avg TTFB | Комментарий |
|---|---|---|---|---:|---:|---:|---:|---:|---|
| `01_marusya_customer_care.mp3` | Marusya G – Trusted Customer Care (`sNQyZH8Wfcnv7zh3rHxR`) | `eleven_turbo_v2_5` | `off` | 0.40 | 0.75 | 1.02 | 37.43s | 544.1 ms | Библиотека: Marusya G – Trusted Customer Care (создана для поддержки) |
| `02_polina_ivr_friendly.mp3` | Polina - Confident and Friendly (`wUndevsXFk0ArF7vJ61U`) | `eleven_turbo_v2_5` | `off` | 0.40 | 0.75 | 1.02 | 35.9s | 3029.2 ms | Библиотека: Polina - Confident and Friendly (IVR / колл-центр) |
| `03_alisa_natural_ru.mp3` | Alisa - Natural Russian Female (`t6lBrEl93uCiLR1Lgm8v`) | `eleven_turbo_v2_5` | `off` | 0.40 | 0.75 | 1.02 | 35.48s | 4107.9 ms | Библиотека: Alisa - Natural Russian Female (23–30 лет, чистый нейтральный русский) |
| `04_nastya_conversational.mp3` | Nastya (`YjESejviApN7SHrbfnA2`) | `eleven_turbo_v2_5` | `off` | 0.40 | 0.75 | 1.02 | 40.22s | 3738.6 ms | Библиотека: Nastya (#1 популярный разговорный женский RU) |
| `05_alina_account.mp3` | Alina - Calm and Natural (`USJ5Rjf2LwNEcibI3sN4`) | `eleven_turbo_v2_5` | `off` | 0.40 | 0.75 | 1.02 | 38.22s | 700.6 ms | Твой аккаунт: Alina - Calm and Natural (для виртуальных ассистентов) |
| `06_dasha_account.mp3` | Dasha - Podcast Host (`sk83Bye6Z8drwXh0KBFz`) | `eleven_turbo_v2_5` | `off` | 0.40 | 0.75 | 1.02 | 34.18s | 487.4 ms | Твой аккаунт: Dasha - Podcast Host (21 год, мягкий живой русский) |
| `07_nataly_account.mp3` | Nataly Vershinina - Calm & Friendly (`BE01v3e9mZOvL75SsISY`) | `eleven_turbo_v2_5` | `off` | 0.40 | 0.75 | 1.02 | 41.52s | 1016.4 ms | Твой аккаунт: Nataly Vershinina - Calm & Friendly |
| `08_irina_account.mp3` | Irina - Soft, Warm and Gentle (`tHvkdDYIKRZSsD8v6JWR`) | `eleven_turbo_v2_5` | `off` | 0.40 | 0.75 | 1.02 | 28.84s | 541.2 ms | Твой аккаунт: Irina - Soft, Warm and Gentle |
| `09_marusya_v4_turbo_nostress.mp3` | Marusya G (eleven_v4_turbo) (`sNQyZH8Wfcnv7zh3rHxR`) | `eleven_v4_turbo` | `off` | 0.50 | 0.75 | 1.02 | 38.26s | 397.9 ms | Сравнение модели: Marusya G на eleven_v4_turbo (без U+0301) |
| `10_marusya_multiv2_toponyms.mp3` | Marusya G (eleven_multilingual_v2 + топонимы) (`sNQyZH8Wfcnv7zh3rHxR`) | `eleven_multilingual_v2` | `toponyms` | 0.40 | 0.75 | 1.02 | 40.4s | 1042.4 ms | Сравнение модели: Marusya G на eleven_multilingual_v2 (ударения только на топонимах) |

## Эталонные фразы (текст в TTS без U+0301 и с `toponyms`)

- **Проверка адреса и потребностей** (`1_address_needs`)
  - Текст: `Комендантский проспект, д. 31, корп. 1 подключён. Сколько человек и устройств обычно в сети?`
  - `stress=off`: `Комендантский проспект тридцать один, корпус один подключён. Сколько человек и устройств обычно в сети?`
  - `stress=toponyms`: `Коменда́нтский проспект тридцать один, корпус один подключён. Сколько человек и устройств обычно в сети?`
- **Подбор тарифа и роутер** (`2_tariff_pitch`)
  - Текст: `Подойдёт Хочу СкайНэт 400, 400 мегабит, хватит для созвонов и фильмов. Первые 120 дней по 575 рублей в месяц. После акции 1700 помесячно или от 850 по абонементу. Роутер свой или нужен наш?`
  - `stress=off`: `Подойдёт Хочу СкайНэт четыреста, четыреста мегабит, хватит для созвонов и фильмов. Первые сто двадцать дней по пятьсот семьдесят пять рублей в месяц. После акции тысяча семьсот помесячно или от восьмисот пятидесяти по абонементу. Роутер свой или нужен наш?`
  - `stress=toponyms`: `Подойдёт Хочу СкайНэт четыреста, четыреста мегабит, хватит для созвонов и фильмов. Первые сто двадцать дней по пятьсот семьдесят пять рублей в месяц. После акции тысяча семьсот помесячно или от восьмисот пятидесяти по абонементу. Роутер свой или нужен наш?`
- **Закрытие заявки** (`3_order_closing`)
  - Текст: `Заявка SKY-2026-0012 оформлена, мастер завтра 13:00–17:00. Понадобится паспорт, наличные не нужны.`
  - `stress=off`: `Заявка оформлена, номер заявки: ноль-ноль-один-два, мастер завтра с тринадцати до семнадцати. Понадобится паспорт, наличные не нужны.`
  - `stress=toponyms`: `Заявка оформлена, номер заявки: ноль-ноль-один-два, мастер завтра с тринадцати до семнадцати. Понадобится паспорт, наличные не нужны.`
