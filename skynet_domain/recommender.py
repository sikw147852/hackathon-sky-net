"""Deterministic Hybrid Recommender (Hard Filters + Bandwidth/TCO + Weighted Scoring + Tariff Check)."""
from __future__ import annotations

from contracts.schemas import (
    BuildingStatus,
    CoverageRecord,
    CustomerNeeds,
    EquipmentCategory,
    FitVerdict,
    RecommendationBundle,
    ScoredEquipment,
    ScoredTariff,
    TariffCheckVerdict,
)
from skynet_domain.catalog import SkyNetCatalog


def estimate_required_bandwidth_mbps(needs: CustomerNeeds) -> tuple[int, int]:
    """Estimate peak household bandwidth and recommended speed tier with comfortable headroom."""
    people = max(1, needs.people_count or 1)
    calls = needs.simultaneous_calls if needs.simultaneous_calls is not None else (2 if (needs.work_from_home and people >= 2) else (1 if needs.work_from_home else 0))

    peak = people * 25 + calls * 35
    if needs.gaming_or_4k:
        peak += 120
    if needs.needs_tv:
        peak += 25
    if needs.rooms_count and needs.rooms_count >= 3:
        peak = max(peak, 150)

    if peak >= 400 or people >= 5 or calls >= 3 or (calls >= 2 and needs.gaming_or_4k):
        rec_min = 400 if people < 6 and calls < 3 else 800
    elif calls >= 2 or people >= 3 or needs.gaming_or_4k or (needs.work_from_home and people >= 2):
        rec_min = 400
    else:
        rec_min = 100
    return peak, rec_min


def _effective_post_promo_price(price, stay_months: int | None) -> int:
    if stay_months is not None and stay_months < 6:
        return price.post_promo_monthly_rub
    return price.post_promo_365d_monthly_rub or price.post_promo_180d_monthly_rub or price.post_promo_90d_monthly_rub or price.post_promo_monthly_rub


def _score_tariff(
    tariff: dict,
    needs: CustomerNeeds,
    coverage: CoverageRecord | None,
    catalog: SkyNetCatalog,
    rec_min_mbps: int,
) -> ScoredTariff:
    price = catalog.calculate_price_breakdown(tariff["tariff_id"])
    post_base = catalog.post_promo_tariff(tariff["tariff_id"])
    speed = int(tariff["speed_mbps"])
    is_promo = bool(tariff.get("is_promo"))
    reasons: list[str] = []
    score = 62

    max_house_mbps = coverage.max_mbps if (coverage and coverage.status == BuildingStatus.READY) else 1000
    promo_allowed = coverage.promo_eligible if (coverage and coverage.status == BuildingStatus.READY) else True

    if coverage and coverage.status == BuildingStatus.B2B_ONLY:
        return ScoredTariff(
            tariff_id=tariff["tariff_id"],
            name=tariff["name"],
            speed_mbps=speed,
            is_promo=is_promo,
            includes_external_ip=bool(tariff.get("includes_external_ip")),
            score_pct=0,
            fit_verdict=FitVerdict.UNAVAILABLE,
            price=price,
            human_speed_explainer=tariff["human_speed_explainer"],
            human_reasons=["В этом здании SkyNet подключает только юридических лиц."],
            restrictions=list(tariff.get("restrictions", [])),
            included_extras=list(tariff.get("included_extras", [])),
            post_promo_tariff_name=post_base["name"],
            source_url=tariff["source_url"],
            verified_at=tariff["verified_at"],
        )

    if speed > max_house_mbps:
        return ScoredTariff(
            tariff_id=tariff["tariff_id"],
            name=tariff["name"],
            speed_mbps=speed,
            is_promo=is_promo,
            includes_external_ip=bool(tariff.get("includes_external_ip")),
            score_pct=0,
            fit_verdict=FitVerdict.UNAVAILABLE,
            price=price,
            human_speed_explainer=tariff["human_speed_explainer"],
            human_reasons=[f"В этом доме максимальная доступная скорость — {max_house_mbps} Мбит/с."],
            restrictions=list(tariff.get("restrictions", [])),
            included_extras=list(tariff.get("included_extras", [])),
            post_promo_tariff_name=post_base["name"],
            source_url=tariff["source_url"],
            verified_at=tariff["verified_at"],
        )

    if is_promo and not promo_allowed:
        return ScoredTariff(
            tariff_id=tariff["tariff_id"],
            name=tariff["name"],
            speed_mbps=speed,
            is_promo=is_promo,
            includes_external_ip=bool(tariff.get("includes_external_ip")),
            score_pct=0,
            fit_verdict=FitVerdict.UNAVAILABLE,
            price=price,
            human_speed_explainer=tariff["human_speed_explainer"],
            human_reasons=["Этот промо-тариф не действует по данному адресу."],
            restrictions=list(tariff.get("restrictions", [])),
            included_extras=list(tariff.get("included_extras", [])),
            post_promo_tariff_name=post_base["name"],
            source_url=tariff["source_url"],
            verified_at=tariff["verified_at"],
        )

    # Speed fit vs recommended_min_mbps (headroom logic)
    if speed >= rec_min_mbps:
        if speed == rec_min_mbps or (rec_min_mbps == 400 and speed in (400, 500)):
            score += 24
            reasons.append("Закрывает нагрузку семьи с комфортным запасом, чтобы видеозвонки не зависали.")
        else:
            score += 16
            reasons.append("Даёт максимальный запас скорости для одновременной работы, фильмов и загрузок.")
        verdict = FitVerdict.IDEAL if speed == rec_min_mbps else FitVerdict.GOOD_WITH_HEADROOM
    else:
        score -= 26
        verdict = FitVerdict.UNDERPOWERED
        reasons.append(f"Для одновременных задач желательно от {rec_min_mbps} Мбит/с, на {speed} Мбит/с возможны просадки.")

    # External IP requirement
    if needs.needs_external_ip:
        if tariff.get("includes_external_ip"):
            score += 12
            reasons.append("Внешний IP-адрес уже включён в тариф.")
        else:
            score -= 35
            verdict = FitVerdict.UNAVAILABLE

    # Stay duration vs promo / abonement
    stay = needs.stay_months
    if stay is not None and stay <= 5:
        if is_promo:
            score += 14
            reasons.append(f"Отлично подходит для короткого срока: промо действует {price.promo_days} дней со скидкой.")
        else:
            score -= 8
    elif is_promo:
        score += 8
        reasons.append(f"Выгодный старт: {price.promo_monthly_rub} ₽/мес на первые {price.promo_days} дней и подключение 0 ₽.")

    # Post-promo budget check
    eff_post = _effective_post_promo_price(price, stay)
    budget_cap = needs.budget_post_promo_max_rub or needs.budget_monthly_rub
    if budget_cap is not None:
        if eff_post <= budget_cap:
            score += 18
            reasons.append(f"После акции укладывается в бюджет (от {eff_post} ₽/мес по абонементу).")
        else:
            score -= 45
            verdict = FitVerdict.OVER_BUDGET
            reasons.append(
                f"После акции выходит от {eff_post} ₽/мес (выше указанного бюджета {budget_cap} ₽/мес)."
            )

    # Own old router warning penalty for high speeds when customer cannot upgrade
    if speed >= 400 and needs.has_own_router and needs.router_gigabit is False:
        reasons.append("Понадобится современный гигабитный роутер, иначе старый урежет скорость до 100 Мбит/с.")

    clamped = max(5, min(99, score))
    return ScoredTariff(
        tariff_id=tariff["tariff_id"],
        name=tariff["name"],
        speed_mbps=speed,
        is_promo=is_promo,
        includes_external_ip=bool(tariff.get("includes_external_ip")),
        score_pct=clamped,
        fit_verdict=verdict,
        price=price,
        human_speed_explainer=tariff["human_speed_explainer"],
        human_reasons=reasons[:3],
        restrictions=list(tariff.get("restrictions", [])),
        included_extras=list(tariff.get("included_extras", [])),
        post_promo_tariff_name=post_base["name"],
        source_url=tariff["source_url"],
        verified_at=tariff["verified_at"],
    )


def _score_equipment(
    needs: CustomerNeeds,
    coverage: CoverageRecord | None,
    top_speed_mbps: int,
    catalog: SkyNetCatalog,
) -> tuple[list[ScoredEquipment], str | None]:
    scored: list[ScoredEquipment] = []
    router_warning: str | None = None

    rooms = needs.rooms_count or 1
    needs_mesh = rooms >= 3
    old_or_non_gigabit = (
        (needs.router_gigabit is False)
        or (needs.router_age_years is not None and needs.router_age_years >= 4)
    )
    if top_speed_mbps >= 400 and needs.has_own_router and old_or_non_gigabit:
        router_warning = (
            "Старый роутер часто пропускает не больше ста мегабит в секунду. Мастер бесплатно настроит "
            "ваш роутер, но для скорости выше ста мегабит нужен современный гигабитный роутер."
        )

    for dev in catalog.list_equipment():
        did = dev["device_id"]
        cat = EquipmentCategory(dev["category"])
        score = 20
        needed = "OPTIONAL"
        reason = "Дополнительное оборудование по желанию (монтажник привезёт и настроит)."

        if did == "cudy_wr3000":
            if not needs_mesh and (needs.has_own_router is False or (top_speed_mbps >= 400 and old_or_non_gigabit)):
                score = 92
                needed = "RECOMMENDED"
                reason = "Оптимален для скорости 400–1000 Мбит/с в квартире до 2 комнат."
            elif top_speed_mbps >= 400 and not needs_mesh:
                score = 65
                needed = "OPTIONAL"
                reason = "Подойдёт, если понадобится гигабитный Wi-Fi 6 роутер вместо старого."
            else:
                needed = "NOT_NEEDED"
        elif did in ("cudy_m3000", "deco_m4_2pack", "deco_m4_3pack"):
            if needs_mesh:
                if (rooms >= 4 or needs.property_type == "house") and did == "deco_m4_3pack":
                    score = 94
                    needed = "RECOMMENDED"
                    reason = "Для 4+ комнат или двух этажей: убирает мёртвые зоны Wi-Fi."
                elif rooms == 3 and did == "deco_m4_2pack":
                    score = 90
                    needed = "RECOMMENDED"
                    reason = "Для 3-комнатной квартиры: стабильный сигнал во всех комнатах."
                elif did == "cudy_m3000":
                    score = 84
                    needed = "RECOMMENDED" if rooms == 3 else "OPTIONAL"
                    reason = "Компактное решение для уверенного покрытия квартиры."
            else:
                needed = "NOT_NEEDED"
        elif did in ("tvip_s705", "tvip_s710"):
            if needs.needs_tv and needs.tv_is_smart is False:
                score = 88 if did == "tvip_s705" else 80
                needed = "RECOMMENDED" if did == "tvip_s705" else "OPTIONAL"
                reason = (
                    "Для обычного телевизора без Smart TV: работает по Wi-Fi без прокладки кабеля."
                    if did == "tvip_s705"
                    else "Для обычного телевизора рядом с роутером (подключается кабелем, есть рассрочка)."
                )
            else:
                needed = "NOT_NEEDED"
        elif did == "eltex_ntu1l":
            if coverage and coverage.tech == "pon" and needs.property_type == "house":
                score = 95
                needed = "RECOMMENDED"
                reason = "Обязательный оптический терминал при подключении частного дома по оптоволокну."
            else:
                needed = "NOT_NEEDED"
        elif did == "cudy_gs105":
            needed = "OPTIONAL"

        if needed != "NOT_NEEDED":
            scored.append(
                ScoredEquipment(
                    device_id=did,
                    category=cat,
                    model_name=dev["model_name"],
                    spoken_description=dev["spoken_description"],
                    price_rub=int(dev["price_rub"]),
                    installment_monthly_rub=dev.get("installment_monthly_rub"),
                    score_pct=score,
                    needed=needed,  # type: ignore[arg-type]
                    human_reason=reason,
                    source_url=dev["source_url"],
                    verified_at=dev["verified_at"],
                )
            )

    scored.sort(key=lambda x: x.score_pct, reverse=True)
    return scored, router_warning


def check_requested_tariff(
    requested_tariff_id: str,
    scored_tariffs: list[ScoredTariff],
    rec_min_mbps: int,
) -> TariffCheckVerdict | None:
    """Evaluate a customer-named tariff against household load & building limits."""
    match = next((t for t in scored_tariffs if t.tariff_id == requested_tariff_id), None)
    if match is None:
        return None

    best_alt = next(
        (
            t
            for t in scored_tariffs
            if t.fit_verdict in (FitVerdict.IDEAL, FitVerdict.GOOD_WITH_HEADROOM)
            and t.tariff_id != requested_tariff_id
        ),
        None,
    )

    if match.fit_verdict == FitVerdict.UNAVAILABLE:
        return TariffCheckVerdict(
            requested_tariff_id=match.tariff_id,
            requested_tariff_name=match.name,
            fits_tasks=False,
            has_headroom=False,
            verdict_code="UNAVAILABLE_AT_ADDRESS",
            spoken_explanation=(
                f"Проверила тариф «{match.name}» — к сожалению, по вашему адресу он сейчас недоступен. "
                + (match.human_reasons[0] if match.human_reasons else "")
            ).strip(),
            better_alternative=best_alt,
        )

    if match.speed_mbps < rec_min_mbps:
        return TariffCheckVerdict(
            requested_tariff_id=match.tariff_id,
            requested_tariff_name=match.name,
            fits_tasks=False,
            has_headroom=False,
            verdict_code="UNDERPOWERED",
            spoken_explanation=(
                f"Проверила «{match.name}» под ваши задачи: при одновременной нагрузке скорости "
                f"{match.speed_mbps} мегабит в секунду может не хватить — возможны подвисания. "
                f"Лучше взять вариант от {rec_min_mbps} мегабит с запасом."
            ),
            better_alternative=best_alt,
        )

    if match.fit_verdict == FitVerdict.OVER_BUDGET:
        return TariffCheckVerdict(
            requested_tariff_id=match.tariff_id,
            requested_tariff_name=match.name,
            fits_tasks=True,
            has_headroom=True,
            verdict_code="TIGHT_FIT",
            spoken_explanation=(
                f"По скорости «{match.name}» спокойно потянет ваши задачи с запасом, но после акции "
                f"он выйдет дороже вашего бюджета."
            ),
            better_alternative=best_alt,
        )

    return TariffCheckVerdict(
        requested_tariff_id=match.tariff_id,
        requested_tariff_name=match.name,
        fits_tasks=True,
        has_headroom=True,
        verdict_code="FITS_WITH_HEADROOM",
        spoken_explanation=(
            f"Проверила «{match.name}» под ваши задачи — да, он отлично подойдёт и даже будет с хорошим запасом."
        ),
        better_alternative=None,
    )


def recommend(
    needs: CustomerNeeds,
    coverage: CoverageRecord | None,
    catalog: SkyNetCatalog,
) -> RecommendationBundle:
    """Run hard filters + bandwidth/TCO calculator + weighted scoring to propose 1-2 tariffs."""
    peak_mbps, rec_min_mbps = estimate_required_bandwidth_mbps(needs)
    tariffs = catalog.list_tariffs(property_type=needs.property_type)
    scored = [_score_tariff(t, needs, coverage, catalog, rec_min_mbps) for t in tariffs]
    scored.sort(
        key=lambda item: (
            item.fit_verdict not in (FitVerdict.UNAVAILABLE, FitVerdict.OVER_BUDGET),
            item.fit_verdict != FitVerdict.UNAVAILABLE,
            item.score_pct,
            item.speed_mbps,
        ),
        reverse=True,
    )

    available = [t for t in scored if t.fit_verdict != FitVerdict.UNAVAILABLE]
    top_tariffs: list[ScoredTariff] = []
    seen_speeds: set[int] = set()
    for cand in available:
        if cand.speed_mbps not in seen_speeds or len(top_tariffs) == 0:
            top_tariffs.append(cand)
            seen_speeds.add(cand.speed_mbps)
        if len(top_tariffs) >= 2:
            break
    if len(top_tariffs) < 2 and len(available) >= 2:
        for cand in available:
            if cand not in top_tariffs:
                top_tariffs.append(cand)
            if len(top_tariffs) >= 2:
                break

    top_speed = top_tariffs[0].speed_mbps if top_tariffs else rec_min_mbps
    equipment, router_warning = _score_equipment(needs, coverage, top_speed, catalog)
    requested_check = (
        check_requested_tariff(needs.requested_tariff_id, scored, rec_min_mbps)
        if needs.requested_tariff_id
        else None
    )

    return RecommendationBundle(
        estimated_bandwidth_mbps=peak_mbps,
        recommended_min_mbps=rec_min_mbps,
        top_tariffs=top_tariffs,
        all_scored_tariffs=scored,
        equipment=equipment,
        router_warning=router_warning,
        requested_tariff_check=requested_check,
    )
