"""Tests for St. Petersburg & LO phonetic street, house, corpus, and floor/flat resolver."""
from __future__ import annotations

from contracts.schemas import BuildingStatus, ConsultState, DialogNode
from geo.spb_resolver import extract_corpus_only_update, resolve_spb_address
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
