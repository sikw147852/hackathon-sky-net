"""Mock building coverage lookup service with strict street+house+corpus matching."""
from __future__ import annotations

import json
from pathlib import Path

from contracts.schemas import AddressInfo, BuildingStatus, CoverageRecord
from geo.spb_resolver import resolve_spb_address

_DEFAULT_COVERAGE_PATH = Path(__file__).resolve().parent.parent / "data" / "mock_coverage.json"


def _norm_key(city: str, street: str, house: str, corpus: str) -> tuple[str, str, str, str]:
    return (
        city.strip().casefold().replace("ё", "е"),
        street.strip().casefold().replace("ё", "е"),
        house.strip().casefold().replace(" ", ""),
        corpus.strip().casefold().replace(" ", ""),
    )


class CoverageService:
    """Checks address availability against the educational mock coverage database."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_COVERAGE_PATH
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.is_mock_data: bool = bool(raw.get("is_mock_data", True))
        self._records: dict[tuple[str, str, str, str], CoverageRecord] = {}
        for item in raw.get("records", []):
            rec = CoverageRecord(**item, is_mock_data=self.is_mock_data)
            key = _norm_key(rec.city, rec.street, rec.house, rec.corpus)
            self._records[key] = rec

    def check_address(self, address: str | AddressInfo) -> tuple[AddressInfo, CoverageRecord]:
        info = resolve_spb_address(address) if isinstance(address, str) else address.model_copy(deep=True)
        if not info.street or not info.house:
            unknown = CoverageRecord(
                city=info.city,
                street=info.street,
                house=info.house,
                corpus=info.corpus,
                status=BuildingStatus.UNKNOWN,
                note="Недостаточно данных адреса (нужна улица и номер дома).",
                is_mock_data=self.is_mock_data,
            )
            info.verified = False
            info.status = BuildingStatus.UNKNOWN
            info.home_id = ""
            return info, unknown

        key = _norm_key(info.city, info.street, info.house, info.corpus)
        matched = self._records.get(key)
        if matched is None:
            unknown = CoverageRecord(
                city=info.city,
                street=info.street,
                house=info.house,
                corpus=info.corpus,
                status=BuildingStatus.UNKNOWN,
                note=(
                    f"По адресу {info.normalized_label or info.street} нет сведений в учебной базе покрытия. "
                    "Требуется запрос на проверку технической возможности."
                ),
                is_mock_data=self.is_mock_data,
            )
            info.verified = False
            info.status = BuildingStatus.UNKNOWN
            info.home_id = ""
            return info, unknown

        rec = matched.model_copy(deep=True)
        info.status = rec.status
        info.home_id = rec.home_id
        info.verified = rec.status == BuildingStatus.READY
        return info, rec
