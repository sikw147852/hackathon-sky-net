"""Deterministic SkyNet catalog loader and exact RUB pricing calculator."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from contracts.schemas import PriceBreakdown

_DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "skynet_catalog.json"


class SkyNetCatalog:
    """Loads verified SkyNet tariffs, equipment, TV packages, and computes exact price breakdowns."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_CATALOG_PATH
        self._raw: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        self.verified_at: str = str(self._raw.get("verified_at") or "2026-11-27")
        self.policies: dict[str, Any] = dict(self._raw.get("policies") or {})
        self._tariffs: dict[str, dict[str, Any]] = {
            t["tariff_id"]: t for t in self._raw.get("tariffs", [])
        }
        self._equipment: dict[str, dict[str, Any]] = {
            d["device_id"]: d for d in self._raw.get("equipment", [])
        }
        self._tv_packages: dict[str, dict[str, Any]] = {
            p["package_id"]: p for p in self._raw.get("tv_packages", [])
        }

    def list_tariffs(self, *, property_type: str | None = None) -> list[dict[str, Any]]:
        items = list(self._tariffs.values())
        if property_type:
            items = [t for t in items if t.get("property_type") == property_type]
        return items

    def get_tariff(self, tariff_id: str) -> dict[str, Any] | None:
        return self._tariffs.get(tariff_id)

    def list_equipment(self) -> list[dict[str, Any]]:
        return list(self._equipment.values())

    def get_device(self, device_id: str) -> dict[str, Any] | None:
        return self._equipment.get(device_id)

    def get_tv_package(self, package_id: str) -> dict[str, Any] | None:
        return self._tv_packages.get(package_id)

    def post_promo_tariff(self, tariff_id: str) -> dict[str, Any]:
        tariff = self._tariffs[tariff_id]
        if tariff.get("is_promo"):
            target_id = str(tariff.get("post_promo_tariff_id") or "")
            if target_id in self._tariffs:
                return self._tariffs[target_id]
        return tariff

    def calculate_price_breakdown(self, tariff_id: str) -> PriceBreakdown:
        tariff = self._tariffs[tariff_id]
        base = self.post_promo_tariff(tariff_id)

        post_monthly = int(base["monthly_30d_rub"])
        post_90 = int(base["abonement_90d_monthly_rub"]) if base.get("abonement_90d_monthly_rub") else None
        post_180 = int(base["abonement_180d_monthly_rub"]) if base.get("abonement_180d_monthly_rub") else None
        post_365 = int(base["abonement_365d_monthly_rub"]) if base.get("abonement_365d_monthly_rub") else None
        post_365_total = (post_365 * 12) if post_365 is not None else None

        best_abon_monthly = post_365 or post_180 or post_90 or post_monthly
        conn_30d = int(tariff.get("connection_fee_30d_rub") or 0)
        conn_90d_plus = int(tariff.get("connection_fee_90d_plus_rub") or 0)

        if tariff.get("is_promo"):
            promo_days = int(tariff["promo_days"])
            promo_monthly = int(tariff["promo_monthly_rub"])
            activation_deposit = int(tariff["activation_deposit_rub"])
            remaining_months = max(1, round((365 - promo_days) / 30))
            year_monthly_total = activation_deposit + remaining_months * post_monthly
            year_abon_total = activation_deposit + remaining_months * best_abon_monthly
            return PriceBreakdown(
                promo_monthly_rub=promo_monthly,
                promo_days=promo_days,
                activation_deposit_rub=activation_deposit,
                connection_fee_30d_rub=conn_30d,
                connection_fee_90d_plus_rub=conn_90d_plus,
                post_promo_monthly_rub=post_monthly,
                post_promo_90d_monthly_rub=post_90,
                post_promo_180d_monthly_rub=post_180,
                post_promo_365d_monthly_rub=post_365,
                post_promo_365d_total_rub=post_365_total,
                first_year_total_monthly_post_rub=year_monthly_total,
                first_year_total_abonement_post_rub=year_abon_total,
                annual_savings_with_abonement_rub=max(0, year_monthly_total - year_abon_total),
            )

        # T-400 / T-800 connect fee drops to 0 at 180/365d abonement even if 90d has a connect fee
        effective_365_conn = 0 if (tariff.get("property_type") == "flat" and post_365 is not None) else conn_90d_plus
        year_monthly_total = 12 * post_monthly + conn_30d
        year_abon_total = 12 * best_abon_monthly + effective_365_conn
        return PriceBreakdown(
            promo_monthly_rub=None,
            promo_days=None,
            activation_deposit_rub=None,
            connection_fee_30d_rub=conn_30d,
            connection_fee_90d_plus_rub=conn_90d_plus,
            post_promo_monthly_rub=post_monthly,
            post_promo_90d_monthly_rub=post_90,
            post_promo_180d_monthly_rub=post_180,
            post_promo_365d_monthly_rub=post_365,
            post_promo_365d_total_rub=post_365_total,
            first_year_total_monthly_post_rub=year_monthly_total,
            first_year_total_abonement_post_rub=year_abon_total,
            annual_savings_with_abonement_rub=max(0, year_monthly_total - year_abon_total),
        )
