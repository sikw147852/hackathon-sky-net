"""Tests for St. Petersburg & LO phonetic street, house, corpus, and floor/flat resolver."""
from __future__ import annotations

from contracts.schemas import BuildingStatus, ConsultState, DialogNode
from geo.spb_resolver import extract_corpus_only_update, normalize_street_ordinals, resolve_spb_address
from skynet_domain.coverage import CoverageService


def test_resolve_spoken_street_and_corpus():
    addr = resolve_spb_address("Санкт-Петербург, на Комендантском проспекте семнадцать корпус один, этаж 5, кв 42")
    assert addr.city == "Санкт-Петербург"
    assert addr.street == "Комендантский проспект"
    assert addr.house == "17"
    assert addr.corpus == "1"
    assert addr.floor == 5
    assert addr.flat == "42"


def test_resolve_suburb_case_inflection():
    addr = resolve_spb_address("Мурино, бульвар Менделеева, дом 24 корпус 3")
    assert addr.city == "Мурино"
    assert addr.street == "Бульвар Менделеева"
    assert addr.house == "24"
    assert addr.corpus == "3"


def test_scenario_2_corpus_switch_resets_state_and_hits_unknown():
    coverage = CoverageService()
    state = ConsultState(session_id="sess-scen2", node=DialogNode.RECOMMEND_COMPARE)

    changed = state.apply_address_update(
        city="Санкт-Петербург",
        street="Парашютная улица",
        house="18",
        corpus="1",
    )
    assert changed is True
    addr1, rec1 = coverage.check_address(state.address)
    assert addr1.verified is True
    assert rec1.status == BuildingStatus.READY
    assert rec1.max_mbps == 1000
    state.address = addr1
    state.coverage = rec1
    state.conditions_confirmed = True
    state.node = DialogNode.CONFIRM_AND_SLOT

    corpus_update = extract_corpus_only_update("Секунду, это я сейчас тут живу. Переезжаю во второй!")
    assert corpus_update == "2"

    changed_2 = state.apply_address_update(corpus=corpus_update)
    assert changed_2 is True
    assert state.address.verified is False
    assert state.coverage is None
    assert state.conditions_confirmed is False
    assert state.node == DialogNode.ADDRESS_CHECK

    addr2, rec2 = coverage.check_address(state.address)
    assert addr2.verified is False
    assert addr2.house == "18"
    assert addr2.corpus == "2"
    assert rec2.status == BuildingStatus.UNKNOWN
    assert rec2.is_mock_data is True


def test_coverage_b2b_planned_and_non_promo():
    coverage = CoverageService()

    _, b2b = coverage.check_address("Комендантский проспект, 2")
    assert b2b.status == BuildingStatus.B2B_ONLY
    assert b2b.is_residential is False

    _, planned = coverage.check_address("Мурино, бульвар Менделеева 24 к 3")
    assert planned.status == BuildingStatus.PLANNED

    _, non_promo = coverage.check_address("Невский проспект 100")
    assert non_promo.status == BuildingStatus.READY
    assert non_promo.promo_eligible is False

    _, capped = coverage.check_address("Лиговский проспект, 50")
    assert capped.status == BuildingStatus.READY
    assert capped.max_mbps == 100


def test_ordinal_street_normalization_and_boundaries():
    assert normalize_street_ordinals("Первый Муринский проспект") == "1 муринский проспект"
    assert normalize_street_ordinals("Вторая Советская улица") == "2 советская улица"
    assert normalize_street_ordinals("Третье переулок") == "3 переулок"
    assert normalize_street_ordinals("На Четвертой Красноармейской улице") == "на 4 красноармейской улице"
    assert normalize_street_ordinals("Пятого проезда") == "5 проезда"
    assert normalize_street_ordinals("Шестой линии") == "6 линии"
    assert normalize_street_ordinals("Седьмую линию") == "7 линию"
    assert normalize_street_ordinals("Восьмом проезде") == "8 проезде"
    assert normalize_street_ordinals("Девятой линии") == "9 линии"
    assert normalize_street_ordinals("Десятая Красноармейская улица") == "10 красноармейская улица"
    assert normalize_street_ordinals("1-й 2-я 3-е 4-ой 5-ая 6-м 7-го 8-ей") == "1 2 3 4 5 6 7 8"
    # Must not corrupt house/corpus/floor words or compound/plural names
    assert normalize_street_ordinals("Второй корпус") == "второй корпус"
    assert normalize_street_ordinals("дом 51 корпус второй") == "дом 51 корпус второй"
    assert normalize_street_ordinals("Первомайская улица") == "первомайская улица"
    assert normalize_street_ordinals("улица Первых") == "улица первых"


def test_resolve_ordinal_streets_and_corpus_distinction():
    addr = resolve_spb_address("Второй Муринский 51 корпус 1")
    assert addr.city == "Санкт-Петербург"
    assert addr.street == "2-й Муринский проспект"
    assert addr.house == "51"
    assert addr.corpus == "1"

    addr_case = resolve_spb_address("На Втором Муринском проспекте 51")
    assert addr_case.city == "Санкт-Петербург"
    assert addr_case.street == "2-й Муринский проспект"
    assert addr_case.house == "51"
    assert addr_case.corpus == ""

    addr_spoken = resolve_spb_address("Второй Муринский проспект дом пятьдесят один корпус второй")
    assert addr_spoken.city == "Санкт-Петербург"
    assert addr_spoken.street == "2-й Муринский проспект"
    assert addr_spoken.house == "51"
    assert addr_spoken.corpus == "2"

    addr_tail = resolve_spb_address("2-й Муринский проспект пятьдесят один")
    assert addr_tail.city == "Санкт-Петербург"
    assert addr_tail.street == "2-й Муринский проспект"
    assert addr_tail.house == "51"

    assert resolve_spb_address("Первая Красноармейская 13").street == "1-я Красноармейская улица"
    assert resolve_spb_address("Вторая Советская 10").street == "2-я Советская улица"
    assert resolve_spb_address("Вторая Советская 10").city == "Санкт-Петербург"
    assert resolve_spb_address("Первая линия В.О., дом 4").street == "1-я линия В.О."
    assert resolve_spb_address("Десятая Красноармейская улица 5").street == "10-я Красноармейская улица"


def test_murino_toponym_vs_adjective_prefix():
    for raw in (
        "Мурино, бульвар Менделеева 24 к 3",
        "в Мурине, бульвар Менделеева 24 к 3",
        "в Мурино, бульвар Менделеева 24 к 3",
        "Мурина, бульвар Менделеева 24 к 3",
    ):
        addr = resolve_spb_address(raw)
        assert addr.city == "Мурино", raw
        assert addr.street == "Бульвар Менделеева", raw
        assert addr.house == "24", raw
        assert addr.corpus == "3", raw

    murinskaya = resolve_spb_address("Муринская дорога 51 корпус 1")
    assert murinskaya.city == "Санкт-Петербург"
    assert murinskaya.street == "Муринская дорога"
    assert murinskaya.house == "51"
    assert murinskaya.corpus == "1"

    murinsky = resolve_spb_address("2-й Муринский проспект 51")
    assert murinsky.city == "Санкт-Петербург"
    assert murinsky.street == "2-й Муринский проспект"
    assert murinsky.house == "51"


def test_existing_addresses_regression_statuses():
    coverage = CoverageService()
    expected = [
        ("Комендантский проспект, 17 корпус 1", "Санкт-Петербург", "Комендантский проспект", BuildingStatus.READY),
        ("Комендантский проспект, 2", "Санкт-Петербург", "Комендантский проспект", BuildingStatus.B2B_ONLY),
        ("Парашютная улица, 18 корпус 1", "Санкт-Петербург", "Парашютная улица", BuildingStatus.READY),
        ("Парашютная улица, 18 корпус 2", "Санкт-Петербург", "Парашютная улица", BuildingStatus.UNKNOWN),
        ("Парашютная улица, 17 корпус 1", "Санкт-Петербург", "Парашютная улица", BuildingStatus.READY),
        ("Кудрово, Европейский проспект, дом 8", "Кудрово", "Европейский проспект", BuildingStatus.READY),
        ("Мурино, бульвар Менделеева, 24 корпус 3", "Мурино", "Бульвар Менделеева", BuildingStatus.PLANNED),
        ("Невский проспект, 100", "Санкт-Петербург", "Невский проспект", BuildingStatus.READY),
        ("Лиговский проспект, 50", "Санкт-Петербург", "Лиговский проспект", BuildingStatus.READY),
        ("Садовая улица, 129", "Санкт-Петербург", "Садовая улица", BuildingStatus.READY),
        ("Ленинский проспект, 95 корпус 1", "Санкт-Петербург", "Ленинский проспект", BuildingStatus.READY),
        ("Улица Маршала Говорова, 18 корпус 1", "Санкт-Петербург", "Улица Маршала Говорова", BuildingStatus.READY),
        ("Шушары, Первомайская улица, 15 корпус 1", "Шушары", "Первомайская улица", BuildingStatus.READY),
        ("Парголово, Заречная улица, 25", "Парголово", "Заречная улица", BuildingStatus.UNKNOWN),
    ]
    for raw, exp_city, exp_street, exp_status in expected:
        addr, rec = coverage.check_address(raw)
        assert addr.city == exp_city, raw
        assert addr.street == exp_street, raw
        assert rec.status == exp_status, raw
