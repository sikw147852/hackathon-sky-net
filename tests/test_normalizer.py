"""Comprehensive unit tests (25+ cases) for Russian TTS normalizer, prosody punctuation, and TTS settings."""
from __future__ import annotations

import re

import pytest

from app.config import AppSettings
from dialog.flows import FILLER_PHRASES, GREETING_PHRASE
from voice_core.normalizer import (
    CONTROL_SKYNET_UTTERANCES,
    SPB_TOPONYM_STRESS,
    VOICE6_STRESS,
    format_address_colloquial,
    format_russian_prosody_punctuation,
    int_to_ru_words,
    normalize_for_tts,
)
from voice_core.tts_elevenlabs import ElevenLabsTTS


def test_int_to_ru_words_nominative_and_genitive():
    assert int_to_ru_words(0) == "ноль"
    assert int_to_ru_words(1, feminine=True) == "одна"
    assert int_to_ru_words(2, feminine=True) == "две"
    assert int_to_ru_words(575) == "пятьсот семьдесят пять"
    assert int_to_ru_words(1700) == "тысяча семьсот"
    assert int_to_ru_words(2300) == "две тысячи триста"
    assert int_to_ru_words(3500) == "три тысячи пятьсот"
    assert int_to_ru_words(11000) == "одиннадцать тысяч"
    assert int_to_ru_words(850, case="gen") == "восьмисот пятидесяти"
    assert int_to_ru_words(400, case="gen") == "четырёхсот"
    assert int_to_ru_words(1000, case="gen") == "тысячи"
    assert int_to_ru_words(2000, case="gen") == "двух тысяч"


@pytest.mark.parametrize(
    ("raw", "expected_substr"),
    [
        ("По 575 рублей в месяц", "по пятьсот семьдесят пять рублей в месяц"),
        ("Роутер за 3500 рублей", "за три тысячи пятьсот рублей"),
        ("Подключение 1 рубль", "один рубль"),
        ("Скидка 2 рубля", "два рубля"),
        ("От 850 рублей по абонементу", "от восьмисот пятидесяти рублей"),
        ("До 800 рублей в месяц", "до восьмисот рублей"),
        ("Вместо 1700 рублей помесячно", "вместо тысячи семисот рублей"),
        ("К пополнению 2300 рублей", "две тысячи триста рублей"),
        ("Комплект за 11000 рублей", "за одиннадцать тысяч рублей"),
        ("Первые 120 дней по акции", "сто двадцать дней"),
        ("Подключим за 1–2 дня", "один-два дня"),
        ("От 90 дней бесплатно", "от девяноста дней"),
        ("Абонемент на 3 месяца", "три месяца"),
        ("От 3 месяцев", "от трёх месяцев"),
        ("Срок от 6 месяцев", "от шести месяцев"),
        ("Скорость 400 Мбит/с", "четыреста мегабит в секунду"),
        ("Скорость от 400 до 1000 Мбит/с", "от четырёхсот до тысячи мегабит в секунду"),
        ("Комплект из 2 точек", "из двух точек"),
        ("Нужно 2 точки", "две точки"),
        ("22 бесплатных канала", "двадцать два бесплатных канала"),
        ("Нужен 8-жильный кабель", "восьмижильный кабель"),
        ("Старый роутер старше 4 лет", "старше четырёх лет"),
        ("Мастер приедет с 10 до 12", "с десяти до двенадцати"),
        ("Мастер к 18 часам", "к восемнадцати часам"),
        ("Визит 13:00–17:00 завтра", "с тринадцати до семнадцати завтра"),
        ("Около 16:30 приедет", "шестнадцати тридцати"),
        ("Запись на 29.11", "двадцать девятого ноября"),
    ],
)
def test_normalizer_numbers_units_and_cases(raw: str, expected_substr: str):
    spoken = normalize_for_tts(raw, add_stress=False, tune_pauses=True)
    assert expected_substr in spoken.casefold()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Заявка SKY-2026-0012 оформлена.", "Заявка оформлена, номер заявки: ноль-ноль-один-два."),
        ("Номер вашей заявки SKY-2026-0012.", "Номер заявки: ноль-ноль-один-два."),
        ("Запрос CHK-2026-0005 оформлен.", "Запрос, номер заявки: ноль-ноль-ноль-пять, оформлен."),
        ("SKY-2026-1042", "номер заявки: один-ноль-четыре-два"),
    ],
)
def test_normalizer_ticket_ids_no_prefix_or_year(raw: str, expected: str):
    spoken = normalize_for_tts(raw, add_stress=False, tune_pauses=True)
    assert "эс-кей-вай" not in spoken.casefold()
    assert "си-эйч-кей" not in spoken.casefold()
    assert "две тысячи двадцать шесть" not in spoken.casefold()
    assert spoken == expected


def test_format_russian_prosody_punctuation_6_rules():
    # Rule A: remove !, —, «», (), ...
    assert format_russian_prosody_punctuation("Отлично! Тариф «Хочу» — лучший…") == "Отлично, тариф Хочу, лучший."
    # Rule B: opener gets comma, lowercase next ordinary word
    assert format_russian_prosody_punctuation("Хорошо. Назовите улицу и дом.") == "Хорошо, назовите улицу и дом."
    # Rule C: no comma before house number
    assert format_russian_prosody_punctuation("Комендантский проспект, 31") == "Комендантский проспект 31"
    # Rules D & E: statement before question split with period
    assert (
        format_russian_prosody_punctuation("Смогу завтра в пять, подойдёт?")
        == "Смогу завтра в пять. Подойдёт?"
    )
    assert format_russian_prosody_punctuation("Адрес записан, всё верно?") == "Адрес записан, всё верно?"
    # Rule F: comma before пожалуйста, period before farewell
    assert format_russian_prosody_punctuation("Подождите пожалуйста, до свидания") == "Подождите, пожалуйста. До свидания."


def test_colloquial_address_normalization_keeps_question_noun():
    assert (
        normalize_for_tts("Комендантский проспект, д. 31, корп. 1 подключён.", add_stress=False)
        == "Комендантский проспект тридцать один, корпус один подключён."
    )
    assert (
        normalize_for_tts("На Парашютной ул. д. 18 к. 2 пока нет сведений.", add_stress=False)
        == "На Парашютной восемнадцать, корпус два пока нет сведений."
    )
    assert format_address_colloquial("Улица Маршала Говорова, 15") == "Маршала Говорова 15"
    assert normalize_for_tts("Назовите улицу и номер дома.", add_stress=False) == "Назовите улицу и номер дома."


def test_spb_toponym_and_voice6_stress_marks_no_yo_accent():
    for src in (SPB_TOPONYM_STRESS, VOICE6_STRESS):
        for k, v in src.items():
            assert "\u0451\u0301" not in v and "\u0401\u0301" not in v, f"Stress mark on ё in {k}: {v}"

    phrase = (
        "В Девяткино, Мурино, Кудрово, Шушарах, Парголово, на Комендантском, Парашютной, "
        "Ленинском, Ветеранов, Просвещения и Гражданском подключение, тариф, абонемент, акция, "
        "мастер, роутер, договор, позвонит от восьмисот пятидесяти рублей."
    )
    spoken = normalize_for_tts(phrase, add_stress=True, toponyms_only=False, voice6_tuning=True)
    for expected in (
        "Девя\u0301ткино",
        "Му\u0301рино",
        "Ку\u0301дрово",
        "Шуша\u0301рах",
        "Па\u0301рголово",
        "Коменда\u0301нтском",
        "Парашю\u0301тной",
        "Ле\u0301нинском",
        "Ветера\u0301нов",
        "Просвеще\u0301ния",
        "Гражда\u0301нском",
        "подключе\u0301ние",
        "тари\u0301ф",
        "абонеме\u0301нт",
        "а\u0301кция",
        "ма\u0301стер",
        "ро\u0301утер",
        "догово\u0301р",
        "позвони\u0301т",
        "восьмисо\u0301т",
        "пяти\u0301десяти",
    ):
        assert expected in spoken


def test_control_skynet_utterances_leave_no_digits_or_harsh_punctuation():
    for raw in CONTROL_SKYNET_UTTERANCES:
        spoken = normalize_for_tts(raw, add_stress=True, toponyms_only=True, voice6_tuning=True)
        assert not re.search(r"\d", spoken), f"Digits left in: {spoken}"
        for bad in ("—", "«", "»", "(", ")", "!", "…"):
            assert bad not in spoken, f"Forbidden punctuation {bad!r} left in: {spoken}"


def test_tts_previous_text_skips_fillers_and_config_reads_env(monkeypatch):
    tts = ElevenLabsTTS(api_key="")
    filler = FILLER_PHRASES["check_address"][0]
    assert tts.resolve_previous_text(filler) == GREETING_PHRASE

    tts._last_non_filler_text = "Комендантский проспект 31, корпус 1 подключён."
    assert tts.resolve_previous_text(filler) == "Комендантский проспект 31, корпус 1 подключён."
    assert tts.resolve_previous_text("Сколько человек в сети?") == "Сколько человек в сети?"
    assert tts.resolve_previous_text("") == ""

    monkeypatch.setenv("ELEVENLABS_STABILITY", "0.35")
    monkeypatch.setenv("ELEVENLABS_SIMILARITY", "0.75")
    monkeypatch.setenv("ELEVENLABS_SPEED", "1.05")
    monkeypatch.setenv("ELEVENLABS_STRESS_MODE", "off")
    monkeypatch.setenv("ELEVENLABS_FALLBACK_MODEL_ID", "eleven_flash_v2_5")
    cfg = AppSettings.from_env(env_file=None)
    assert cfg.elevenlabs_stability == 0.35
    assert cfg.elevenlabs_similarity_boost == 0.75
    assert cfg.elevenlabs_speed == 1.05
    assert cfg.elevenlabs_stress_mode == "off"
    assert cfg.elevenlabs_fallback_model_id == "eleven_flash_v2_5"


def test_elevenlabs_tts_defaults_stress_modes_and_v3_snapping():
    import asyncio
    import json
    import httpx

    default_tts = ElevenLabsTTS(api_key="")
    assert default_tts.voice_id == "tHvkdDYIKRZSsD8v6JWR"
    assert default_tts.model_id == "eleven_v4_turbo"
    assert default_tts.fallback_model_id == "eleven_turbo_v2_5"
    assert default_tts.stability == 0.45
    assert default_tts.similarity_boost == 0.85
    assert default_tts.speed == 0.95
    assert default_tts.voice6_tuning is False
    assert default_tts.stress_mode == "toponyms"
    assert default_tts.optimize_streaming_latency is None
    assert "Скайнэт" in normalize_for_tts("SkyNet и СкайНэт", add_stress=False)

    captured_payloads: list[dict] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, content=b"\x01\x00" * 160)

    sample = "Комендантский проспект 17, тариф за 575 рублей, 400 Мбит/с."

    async def _run() -> None:
        # 1) stress_mode="off" -> zero U+0301 in payload
        tts_off = ElevenLabsTTS(api_key="k", stress_mode="off")
        tts_off._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler), trust_env=False)
        try:
            await tts_off.synthesize_pcm16(sample)
        finally:
            await tts_off.aclose()

        # 2) stress_mode="toponyms" -> U+0301 only on SPb toponym, not common words
        tts_topo = ElevenLabsTTS(api_key="k", stress_mode="toponyms")
        tts_topo._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler), trust_env=False)
        try:
            await tts_topo.synthesize_pcm16(sample)
        finally:
            await tts_topo.aclose()

        # 3) eleven_v3 -> snaps stability=0.35 -> 0.5 and omits previous_text
        tts_v3 = ElevenLabsTTS(api_key="k", model_id="eleven_v3", stability=0.35, stress_mode="off")
        tts_v3._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler), trust_env=False)
        try:
            await tts_v3.synthesize_pcm16("Добрый день.", previous_text="Предыдущая реплика.")
        finally:
            await tts_v3.aclose()

    asyncio.run(_run())
    assert len(captured_payloads) == 3

    p_off, p_topo, p_v3 = captured_payloads
    assert "\u0301" not in p_off["text"]
    assert "Коменда\u0301нтский" in p_topo["text"]
    for plain in ("тариф", "рублей", "четыреста"):
        assert plain in p_topo["text"].casefold()
    assert "\u0301" not in p_topo["text"].replace("Коменда\u0301нтский", "")
    assert p_v3["voice_settings"]["stability"] == 0.5
    assert "previous_text" not in p_v3
