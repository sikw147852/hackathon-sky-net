"""Tests for two-layer hybrid CoverageService (public SkyNet addresses.json + mock overrides)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from contracts.schemas import BuildingStatus
from skynet_domain.coverage import (
    CoverageService,
    _DEFAULT_PUBLIC_ADDRESSES_PATH,
    canonical_street_key,
    parse_skynet_house_token,
    parse_skynet_street_name,
)


def _build_skynet_fixture(entries: list[tuple[str, list[dict]]]) -> dict:
    step = 179
    streets_blob = "".join(name.ljust(step) for name, _ in entries)
    homes_blob = [homes for _, homes in entries]
    return {
        "streets": streets_blob,
        "streets_max_length": step,
        "homes": homes_blob,
    }


def test_parse_skynet_street_and_house_helpers():
    city, core, stype, display, is_res = parse_skynet_street_name("Менделеева б-р (Мурино)")
    assert city == "Мурино"
    assert core == "менделеева"
    assert stype == "бульвар"
    assert "Менделеева" in display
    assert is_res is False

    city2, core2, stype2, display2, is_res2 = parse_skynet_street_name("(резерв) Кискелово-1 СНТ (Кискелово)")
    assert is_res2 is True
    assert city2 == "Кискелово"
    assert stype2 == "снт"
    assert "Кискелово" in display2

    assert parse_skynet_house_token("17 к 1") == ("17", "1", "", "")
    assert parse_skynet_house_token("10 лит А") == ("10", "", "", "А")
    assert parse_skynet_house_token("все дома") == ("*", "", "", "")


def test_hybrid_parses_compact_skynet_format_and_statuses(tmp_path: Path):
    fixture = _build_skynet_fixture(
        [
            (
                "1 линия В.О.",
                [
                    {"id": 8616, "t": "4", "s": 3, "ir": True, "mf": 4, "ipa": False, "iro": True},
                    {"id": 25249, "t": "2 к 1", "s": 2, "ir": True, "mf": 0, "ipa": False, "iro": True},
                    {"id": 90001, "t": "6", "s": 1, "ir": True, "mf": 0, "ipa": False, "iro": True},
                ],
            ),
            (
                "Большой пр П.С.",
                [
                    {"id": 77701, "t": "10", "s": 2, "ir": False, "mf": 0, "ipa": False, "iro": False},
                ],
            ),
            (
                "Менделеева б-р (Мурино)",
                [
                    {"id": 88801, "t": "12 к 1", "s": 3, "ir": True, "mf": 18, "ipa": False, "iro": True},
                ],
            ),
            (
                "Кискелово-1 СНТ (Кискелово)",
                [
                    {"id": 29865, "t": "все дома", "s": 3, "ir": True, "mf": 0, "ipa": True, "iro": False},
                ],
            ),
        ]
    )
    pub_path = tmp_path / "skynet_addresses.json"
    pub_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")

    cov = CoverageService(public_addresses_path=pub_path)
    assert cov.public_loaded is True
    assert cov.public_record_count == 6
    assert cov.source_summary == "hybrid:skynet_addresses.json+mock_overrides"

    addr1, rec1 = cov.check_address("Санкт-Петербург, 1 линия В.О., дом 4")
    assert addr1.verified is True
    assert rec1.status == BuildingStatus.READY
    assert rec1.home_id == "skynet-8616"
    assert rec1.is_mock_data is False
    assert "skynet.ru/data/addresses.json" in rec1.note

    _, rec_planned = cov.check_address("1 линия В.О., дом 2 корпус 1")
    assert rec_planned.status == BuildingStatus.PLANNED
    assert rec_planned.is_mock_data is False

    _, rec_new = cov.check_address("1 линия В.О., дом 6")
    assert rec_new.status == BuildingStatus.UNKNOWN

    _, rec_b2b = cov.check_address("Большой проспект П.С., дом 10")
    assert rec_b2b.status == BuildingStatus.B2B_ONLY
    assert rec_b2b.is_residential is False

    _, rec_murino = cov.check_address("Мурино, бульвар Менделеева, дом 12 корпус 1")
    assert rec_murino.status == BuildingStatus.READY
    assert rec_murino.home_id == "skynet-88801"


def test_override_and_force_unknown_take_precedence_over_public(tmp_path: Path):
    fixture = _build_skynet_fixture(
        [
            (
                "Невский проспект",
                [
                    {"id": 99901, "t": "100", "s": 3, "ir": True, "mf": 5, "ipa": False, "iro": True},
                ],
            ),
            (
                "Парашютная улица",
                [
                    {"id": 99902, "t": "18 к 2", "s": 3, "ir": True, "mf": 12, "ipa": False, "iro": True},
                ],
            ),
        ]
    )
    pub_path = tmp_path / "skynet_addresses.json"
    pub_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")

    cov = CoverageService(public_addresses_path=pub_path)

    _, rec_nev = cov.check_address("Невский проспект, 100")
    assert rec_nev.status == BuildingStatus.READY
    assert rec_nev.promo_eligible is False
    assert rec_nev.home_id == "mock-nev-100"

    addr_unk, rec_unk = cov.check_address("Парашютная улица, дом 18 корпус 2")
    assert addr_unk.verified is False
    assert rec_unk.status == BuildingStatus.UNKNOWN
    assert rec_unk.is_mock_data is True


def test_graceful_fallback_when_public_file_missing(tmp_path: Path):
    cov = CoverageService(public_addresses_path=tmp_path / "does_not_exist.json")
    assert cov.public_loaded is False
    assert cov.public_record_count == 0
    assert cov.source_summary == "mock_coverage.json"

    _, rec = cov.check_address("Комендантский проспект, 17 корпус 1")
    assert rec.status == BuildingStatus.READY


def test_parashutnaya_17_k1_real_call_override(tmp_path: Path):
    cov = CoverageService(public_addresses_path=tmp_path / "missing.json")
    addr, rec = cov.check_address("Парашютная улица, дом 17 корпус 1")
    assert addr.verified is True
    assert rec.status == BuildingStatus.READY
    assert rec.max_mbps == 800
    assert rec.promo_eligible is True


def test_canonical_street_key_equivalence():
    assert (
        canonical_street_key("2-й Муринский проспект")
        == canonical_street_key("Проспект 2 Муринский")
        == canonical_street_key("2 Муринский проспект")
        == canonical_street_key("Второй Муринский проспект")
        == "проспект|2|муринский"
    )
    assert (
        canonical_street_key("Муринская дорога")
        == canonical_street_key("Дорога Муринская")
        == "дорога||муринская"
    )
    assert (
        canonical_street_key("1 линия В.О.")
        == canonical_street_key("1-я линия В.О.")
        == canonical_street_key("Первая линия Васильевского острова")
        == "линия|1|во"
    )
    assert (
        canonical_street_key("1-я Красноармейская улица")
        == canonical_street_key("Улица 1-я Красноармейская")
        == canonical_street_key("Первая Красноармейская улица")
        == "улица|1|красноармейская"
    )
    assert (
        canonical_street_key("2-я Советская улица")
        == canonical_street_key("Улица 2 Советская")
        == canonical_street_key("Вторая Советская улица")
        == "улица|2|советская"
    )


def test_ordinal_and_murinskaya_cases_fixture(tmp_path: Path):
    fixture = _build_skynet_fixture(
        [
            ("2 Муринский проспект", [{"id": 6936, "t": "51", "s": 3, "ir": True, "mf": 16, "ipa": False, "iro": True}]),
            ("Муринская дорога", [{"id": 24205, "t": "51 к 1", "s": 3, "ir": True, "mf": 25, "ipa": False, "iro": True}]),
            ("1-я Красноармейская улица", [{"id": 23064, "t": "13", "s": 3, "ir": True, "mf": 5, "ipa": False, "iro": True}]),
            ("2-я Советская улица", [{"id": 99102, "t": "10", "s": 3, "ir": True, "mf": 5, "ipa": False, "iro": True}]),
            ("1 линия В.О.", [{"id": 8616, "t": "4", "s": 3, "ir": True, "mf": 4, "ipa": False, "iro": True}]),
            ("6 линия", [{"id": 8735, "t": "5", "s": 3, "ir": True, "mf": 5, "ipa": False, "iro": True}]),
        ]
    )
    pub_path = tmp_path / "skynet_addresses.json"
    pub_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
    cov = CoverageService(public_addresses_path=pub_path)

    for q in ("2-й Муринский проспект 51", "Второй Муринский 51", "Второй Муринский проспект 51"):
        addr, rec = cov.check_address(q)
        assert addr.street == "2-й Муринский проспект", q
        assert addr.city == "Санкт-Петербург", q
        assert rec.status == BuildingStatus.READY, q
        assert rec.home_id == "skynet-6936", q

    addr_mur, rec_mur = cov.check_address("Муринская дорога 51 корпус 1")
    assert addr_mur.city == "Санкт-Петербург"
    assert addr_mur.street == "Муринская дорога"
    assert rec_mur.status == BuildingStatus.READY
    assert rec_mur.home_id == "skynet-24205"

    addr_unk, rec_unk = cov.check_address("Второй Муринский 51 корпус 1")
    assert addr_unk.verified is False
    assert addr_unk.city == "Санкт-Петербург"
    assert addr_unk.street == "2-й Муринский проспект"
    assert addr_unk.house == "51"
    assert addr_unk.corpus == "1"
    assert rec_unk.status == BuildingStatus.UNKNOWN

    for q in ("Первая линия В.О., дом 4", "1-я линия Васильевского острова, дом 4"):
        _, rec_vo = cov.check_address(q)
        assert rec_vo.status == BuildingStatus.READY, q
        assert rec_vo.home_id == "skynet-8616", q

    _, rec_6 = cov.check_address("Шестая линия В.О., дом 5")
    assert rec_6.status == BuildingStatus.READY
    assert rec_6.home_id == "skynet-8735"

    _, rec_kr = cov.check_address("Первая Красноармейская 13")
    assert rec_kr.status == BuildingStatus.READY
    assert rec_kr.home_id == "skynet-23064"

    addr_sov, rec_sov = cov.check_address("Вторая Советская 10")
    assert addr_sov.city == "Санкт-Петербург"
    assert rec_sov.status == BuildingStatus.READY
    assert rec_sov.home_id == "skynet-99102"


@pytest.mark.skipif(not _DEFAULT_PUBLIC_ADDRESSES_PATH.is_file(), reason="skynet_addresses.json not present")
def test_real_public_registry_murinsky_and_murinskaya():
    cov = CoverageService()
    assert cov.public_loaded is True

    for q in ("2-й Муринский проспект 51", "Второй Муринский 51", "Второй Муринский проспект 51"):
        addr, rec = cov.check_address(q)
        assert addr.street == "2-й Муринский проспект", q
        assert rec.status == BuildingStatus.READY, q
        assert rec.home_id == "skynet-6936", q

    addr_mur, rec_mur = cov.check_address("Муринская дорога 51 корпус 1")
    assert addr_mur.city == "Санкт-Петербург"
    assert addr_mur.street == "Муринская дорога"
    assert rec_mur.status == BuildingStatus.READY
    assert rec_mur.home_id == "skynet-24205"

    addr_unk, rec_unk = cov.check_address("Второй Муринский 51 корпус 1")
    assert addr_unk.verified is False
    assert addr_unk.street == "2-й Муринский проспект"
    assert addr_unk.house == "51"
    assert addr_unk.corpus == "1"
    assert rec_unk.status == BuildingStatus.UNKNOWN

    _, rec_kr = cov.check_address("Первая Красноармейская 13")
    assert rec_kr.home_id == "skynet-23064"
    assert rec_kr.status == BuildingStatus.B2B_ONLY

    _, rec_6 = cov.check_address("Шестая линия В.О., дом 11")
    assert rec_6.home_id == "skynet-8718"
    assert rec_6.status == BuildingStatus.PLANNED


def test_worktree_fallback_loads_main_repo_public_addresses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import skynet_domain.coverage as coverage_mod

    main_repo = tmp_path / "main_repo"
    pub_dir = main_repo / "data" / "runtime"
    pub_dir.mkdir(parents=True)
    fixture = _build_skynet_fixture(
        [
            (
                "Комендантский проспект",
                [
                    {"id": 4550, "t": "11", "s": 3, "ir": True, "mf": 9, "ipa": False, "iro": True},
                ],
            ),
        ]
    )
    (pub_dir / "skynet_addresses.json").write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")

    git_wt_meta = main_repo / ".git" / "worktrees" / "ui-wt"
    git_wt_meta.mkdir(parents=True)
    (git_wt_meta / "commondir").write_text("../..\n", encoding="utf-8")

    wt_dir = tmp_path / "ui-wt"
    wt_dir.mkdir()
    (wt_dir / ".git").write_text(f"gitdir: {git_wt_meta}\n", encoding="utf-8")

    monkeypatch.setattr(coverage_mod, "_REPO_ROOT", wt_dir)
    monkeypatch.setattr(coverage_mod, "_DEFAULT_PUBLIC_ADDRESSES_PATH", wt_dir / "data" / "runtime" / "skynet_addresses.json")
    monkeypatch.delenv("SKYNET_ADDRESSES_PATH", raising=False)
    monkeypatch.chdir(wt_dir)

    # Launching with the default relative path (as app/server.py does) must auto-find main_repo/data/runtime/skynet_addresses.json
    cov = CoverageService(public_addresses_path=Path("data/runtime/skynet_addresses.json"))
    assert cov.public_loaded is True
    assert cov.public_record_count == 1
    addr, rec = cov.check_address("Комендантский проспект, дом 11")
    assert addr.verified is True
    assert rec.status == BuildingStatus.READY
    assert rec.home_id == "skynet-4550"

    # Explicit custom missing path must NOT fall back to main_repo
    cov_custom_missing = CoverageService(public_addresses_path=tmp_path / "missing.json")
    assert cov_custom_missing.public_loaded is False
    assert cov_custom_missing.public_record_count == 0
