"""Tests for SkyNet catalog calculator, hybrid recommender (3+4), router checks, and requested-tariff check."""
from __future__ import annotations

import re

from contracts.schemas import BuildingStatus, CustomerNeeds, FitVerdict
from skynet_domain.catalog import SkyNetCatalog
from skynet_domain.coverage import CoverageService
from skynet_domain.recommender import recommend


def test_scenario_1_promo_and_post_promo_comparison():
    catalog = SkyNetCatalog()
    coverage = CoverageService()
    _, cov = coverage.check_address("Комендантский проспект, 17 корпус 1")
    assert cov.status == BuildingStatus.READY

    # Anya & Ilya work from home with simultaneous video calls -> 400 Mbps promo recommended first
    needs = CustomerNeeds(people_count=2, rooms_count=2, simultaneous_calls=2, work_from_home=True)
    bundle = recommend(needs, cov, catalog)
    assert bundle.recommended_min_mbps >= 400
    assert len(bundle.top_tariffs) == 2
    assert bundle.top_tariffs[0].tariff_id == "hochu_400"
    assert bundle.top_tariffs[0].price.promo_monthly_rub == 575
    assert bundle.top_tariffs[0].price.post_promo_monthly_rub == 1700
    assert bundle.top_tariffs[0].price.post_promo_365d_monthly_rub == 850
    assert bundle.top_tariffs[0].price.annual_savings_with_abonement_rub > 0

    # Ilya asks "What will we pay after the promo?" and sets a strict 800 RUB/mo post-promo budget
    needs_budget = CustomerNeeds(
        people_count=2,
        rooms_count=2,
        simultaneous_calls=2,
        work_from_home=True,
        budget_post_promo_max_rub=800,
    )
    bundle_budget = recommend(needs_budget, cov, catalog)
    assert bundle_budget.top_tariffs[0].tariff_id == "hochu_100"
    assert bundle_budget.top_tariffs[0].price.post_promo_365d_monthly_rub == 700


def test_requested_tariff_suitability_checks():
    catalog = SkyNetCatalog()
    coverage = CoverageService()
    _, cov = coverage.check_address("Садовая улица, 129")

    # Underpowered check: customer asks for 100 Mbps with 3 simultaneous WFH calls
    needs_weak = CustomerNeeds(
        people_count=4,
        simultaneous_calls=3,
        work_from_home=True,
        requested_tariff_id="hochu_100",
    )
    bundle_weak = recommend(needs_weak, cov, catalog)
    check = bundle_weak.requested_tariff_check
    assert check is not None
    assert check.fits_tasks is False
    assert check.verdict_code == "UNDERPOWERED"
    assert check.better_alternative is not None
    assert check.better_alternative.speed_mbps >= 400

    # Fits with headroom: customer asks for 400 Mbps with 2 WFH calls
    needs_ok = CustomerNeeds(
        people_count=2,
        simultaneous_calls=2,
        work_from_home=True,
        requested_tariff_id="hochu_400",
    )
    bundle_ok = recommend(needs_ok, cov, catalog)
    assert bundle_ok.requested_tariff_check is not None
    assert bundle_ok.requested_tariff_check.fits_tasks is True
    assert bundle_ok.requested_tariff_check.has_headroom is True
    assert bundle_ok.requested_tariff_check.verdict_code == "FITS_WITH_HEADROOM"


def test_four_rooms_mesh_old_router_warning_and_no_jargon_in_spoken_text():
    catalog = SkyNetCatalog()
    coverage = CoverageService()
    _, cov = coverage.check_address("Ленинский проспект, 95 корпус 1")

    needs = CustomerNeeds(
        people_count=8,
        rooms_count=4,
        simultaneous_calls=3,
        work_from_home=True,
        has_own_router=True,
        router_age_years=6,
        router_gigabit=False,
        needs_tv=True,
        tv_is_smart=False,
    )
    bundle = recommend(needs, cov, catalog)
    assert bundle.recommended_min_mbps >= 400
    assert bundle.router_warning is not None
    assert any(d.category.value == "wifi_large_flat" and d.needed == "RECOMMENDED" for d in bundle.equipment)
    assert any(d.category.value == "tv" and d.needed == "RECOMMENDED" for d in bundle.equipment)

    raw_model_code_re = re.compile(r"\b(WR3000|AX3000|M3000|S-705|S-710|GS105|NTU-1L|Deco)\b", re.I)
    for dev in bundle.equipment:
        assert not raw_model_code_re.search(dev.spoken_description), dev.spoken_description


def test_non_promo_and_100mbps_capped_buildings_enforce_hard_filters():
    catalog = SkyNetCatalog()
    coverage = CoverageService()

    _, non_promo = coverage.check_address("Невский проспект, 100")
    bundle_np = recommend(CustomerNeeds(people_count=2, work_from_home=True), non_promo, catalog)
    assert all(not t.is_promo for t in bundle_np.top_tariffs)
    hochu = next(t for t in bundle_np.all_scored_tariffs if t.tariff_id == "hochu_400")
    assert hochu.fit_verdict == FitVerdict.UNAVAILABLE

    _, capped = coverage.check_address("Лиговский проспект, 50")
    bundle_cap = recommend(CustomerNeeds(people_count=3, simultaneous_calls=2, work_from_home=True), capped, catalog)
    assert all(t.speed_mbps <= 100 for t in bundle_cap.top_tariffs)
