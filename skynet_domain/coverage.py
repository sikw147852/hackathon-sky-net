"""Hybrid building coverage lookup: public SkyNet registry (addresses.json) + mock overrides."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
from typing import Any

from contracts.schemas import AddressInfo, BuildingStatus, CoverageRecord
from geo.spb_resolver import normalize_street_ordinals, register_extra_streets, resolve_spb_address

_log = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_RELATIVE_DEFAULT_PUBLIC_ADDRESSES_PATH = Path("data/runtime/skynet_addresses.json")
_DEFAULT_COVERAGE_PATH = _REPO_ROOT / "data" / "mock_coverage.json"
_DEFAULT_PUBLIC_ADDRESSES_PATH = _REPO_ROOT / _RELATIVE_DEFAULT_PUBLIC_ADDRESSES_PATH

_STREET_TYPE_ALIASES: dict[str, str] = {
    "ул": "улица",
    "улица": "улица",
    "пр": "проспект",
    "пр-кт": "проспект",
    "пр-т": "проспект",
    "проспект": "проспект",
    "б-р": "бульвар",
    "бул": "бульвар",
    "бульвар": "бульвар",
    "пер": "переулок",
    "переулок": "переулок",
    "наб": "набережная",
    "набережная": "набережная",
    "ш": "шоссе",
    "шоссе": "шоссе",
    "пл": "площадь",
    "площадь": "площадь",
    "ал": "аллея",
    "аллея": "аллея",
    "линия": "линия",
    "лин": "линия",
    "проезд": "проезд",
    "пр-д": "проезд",
    "дор": "дорога",
    "дорога": "дорога",
    "снт": "снт",
    "тер": "территория",
    "территория": "территория",
}

_PUBLIC_CITY_ALIASES: dict[str, str] = {
    "спб": "Санкт-Петербург",
    "санкт-петербург": "Санкт-Петербург",
    "петербург": "Санкт-Петербург",
    "янино": "Янино-1",
    "янино-1": "Янино-1",
    "мурино": "Мурино",
    "кудрово": "Кудрово",
    "шушары": "Шушары",
    "парголово": "Парголово",
    "бугры": "Бугры",
    "новогорелово": "Новогорелово",
    "девяткино": "Девяткино",
    "новое девяткино": "Новое Девяткино",
    "пушкин": "Пушкин",
    "колпино": "Колпино",
    "всеволожск": "Всеволожск",
    "петергоф": "Петергоф",
    "гатчина": "Гатчина",
    "сестрорецк": "Сестрорецк",
    "кронштадт": "Кронштадт",
    "ломоносов": "Ломоносов",
    "сертолово": "Сертолово",
    "красное село": "Красное Село",
    "металлострой": "Металлострой",
    "понтонный": "Понтонный",
    "стрельна": "Стрельна",
    "павловск": "Павловск",
    "выборг": "Выборг",
    "славянка": "Славянка",
    "горелово": "Горелово",
    "левашово": "Левашово",
    "песочный": "Песочный",
    "лисий нос": "Лисий Нос",
    "тосно": "Тосно",
    "никольское": "Никольское",
    "отрадное": "Отрадное",
    "коммунар": "Коммунар",
    "шлиссельбург": "Шлиссельбург",
    "кировск": "Кировск",
    "рощино": "Рощино",
    "зеленогорск": "Зеленогорск",
}


def _norm_city(city: str) -> str:
    low = " ".join(str(city or "").strip().casefold().replace("ё", "е").split())
    low = re.sub(r"^(?:г\.?|пос\.?|посёлок|поселок|дер\.?|д\.?|с\.?)\s+", "", low).strip()
    if low in _PUBLIC_CITY_ALIASES:
        return _PUBLIC_CITY_ALIASES[low].casefold().replace("ё", "е")
    return low or "санкт-петербург"


def _canonical_city_label(city: str) -> str:
    low = " ".join(str(city or "").strip().casefold().replace("ё", "е").split())
    low = re.sub(r"^(?:г\.?|пос\.?|посёлок|поселок|дер\.?|д\.?|с\.?)\s+", "", low).strip()
    if low in _PUBLIC_CITY_ALIASES:
        return _PUBLIC_CITY_ALIASES[low]
    return city.strip() or "Санкт-Петербург"


def _extract_street_components(street: str) -> tuple[str, str, str, str]:
    """Return (street_type, number, base_name, display_street) in canonical fixed order."""
    raw = " ".join(str(street or "").strip().split())
    if not raw:
        return "", "", "", ""
    low = normalize_street_ordinals(raw)
    low = re.sub(r"\bвасильевск\w*\s+остров\w*", "во", low)
    low = re.sub(r"\bв\.\s*о\.?(?!\w)", "во", low)
    low = re.sub(r"\bпетроградск\w*\s+сторон\w*", "пс", low)
    low = re.sub(r"\bп\.\s*с\.?(?!\w)", "пс", low)
    low = low.replace(".", " ")
    tokens = [t for t in re.split(r"[\s,]+", low) if t]

    street_type = ""
    rest_tokens: list[str] = []
    for tok in tokens:
        if not street_type and tok in _STREET_TYPE_ALIASES:
            street_type = _STREET_TYPE_ALIASES[tok]
            continue
        rest_tokens.append(tok)

    num_tokens = [t for t in rest_tokens if t.isdigit()]
    base_tokens = [t for t in rest_tokens if not t.isdigit()]
    if not num_tokens and not base_tokens and street_type:
        base_tokens = [street_type]

    number = " ".join(num_tokens)
    base_name = " ".join(base_tokens)

    # Build readable display name when short suffix is used (e.g. "Менделеева б-р" -> "Бульвар Менделеева")
    display_tokens: list[str] = []
    for tok in raw.split():
        cleaned_tok = tok.strip(".,").casefold().replace("ё", "е")
        if cleaned_tok in _STREET_TYPE_ALIASES and cleaned_tok not in ("линия", "лин", "снт"):
            continue
        if cleaned_tok in ("во", "в.о", "в.о."):
            display_tokens.append("В.О.")
        elif cleaned_tok in ("пс", "п.с", "п.с."):
            display_tokens.append("П.С.")
        else:
            display_tokens.append(tok)
    if street_type in ("линия", "снт"):
        display = raw
    elif street_type and display_tokens:
        display = f"{street_type.capitalize()} {' '.join(display_tokens)}"
    else:
        display = raw
    return street_type, number, base_name, display


def canonical_street_key(street: str) -> str:
    """Canonical fixed-order street key: '<street_type>|<number>|<base_name>' without ordinal suffixes."""
    street_type, number, base_name, _ = _extract_street_components(street)
    if not (street_type or number or base_name):
        return ""
    return f"{street_type}|{number}|{base_name}"


def normalize_street_parts(street: str) -> tuple[str, str, str]:
    """Return (street_core, street_type, display_street) for robust matching across short/full forms."""
    street_type, number, base_name, display = _extract_street_components(street)
    if not (street_type or number or base_name):
        return "", "", ""
    core = " ".join(p for p in (number, base_name) if p)
    return core, street_type, display


def parse_skynet_street_name(raw_street: str) -> tuple[str, str, str, str, bool]:
    """Parse SkyNet street entry like 'Менделеева б-р (Мурино)' -> (city, core, stype, display, is_reserve)."""
    text = " ".join(str(raw_street or "").strip().split())
    is_reserve = False
    if text.casefold().startswith("(резерв)"):
        is_reserve = True
        text = text[len("(резерв)") :].strip()

    city = "Санкт-Петербург"
    if m := re.search(r"\(([^()]+)\)\s*$", text):
        city = _canonical_city_label(m.group(1))
        text = text[: m.start()].strip()

    core, stype, display = normalize_street_parts(text)
    return city, core, stype, display, is_reserve


def parse_skynet_house_token(raw_t: str) -> tuple[str, str, str, str]:
    """Parse SkyNet home 't' token ('2 к 1', '18 к 2', '10 лит А', 'все дома') -> (house, corpus, building, literal)."""
    t = " ".join(str(raw_t or "").strip().split())
    low = t.casefold().replace("ё", "е")
    if low == "все дома":
        return "*", "", "", ""

    corpus = building = literal = ""
    if m := re.search(r"\b(?:корпус|корп\.?|к\.?)\s*(\d+[а-яa-z]?)\b", low):
        corpus = m.group(1)
        low = (low[: m.start()] + " " + low[m.end() :]).strip()
    if m := re.search(r"\b(?:строение|стр\.?|с\.?)\s*(\d+[а-яa-z]?)\b", low):
        building = m.group(1)
        low = (low[: m.start()] + " " + low[m.end() :]).strip()
    if m := re.search(r"\b(?:литера|лит\.?|л\.?)\s*([а-яa-z])\b", low):
        literal = m.group(1).upper()
        low = (low[: m.start()] + " " + low[m.end() :]).strip()

    house = re.sub(r"\s+", "", low).strip(" ,.-")
    return house, corpus, building, literal


def _norm_house_val(val: str) -> str:
    return str(val or "").strip().casefold().replace("ё", "е").replace(" ", "")


def _exact_key(city: str, street: str, house: str, corpus: str, building: str = "", literal: str = "") -> tuple[str, ...]:
    return (
        _norm_city(city),
        canonical_street_key(street),
        _norm_house_val(house),
        _norm_house_val(corpus),
        _norm_house_val(building),
        _norm_house_val(literal),
    )


def _core_key(city: str, street: str, house: str, corpus: str) -> tuple[str, str, str, str]:
    core, _, _ = normalize_street_parts(street)
    return (
        _norm_city(city),
        core,
        _norm_house_val(house),
        _norm_house_val(corpus),
    )


def _is_default_public_addresses_path(candidate: Path) -> bool:
    """Return True only when caller left the default public registry path (never override custom test/env paths)."""
    if candidate == _DEFAULT_PUBLIC_ADDRESSES_PATH:
        return True
    if not candidate.is_absolute() and candidate == _RELATIVE_DEFAULT_PUBLIC_ADDRESSES_PATH:
        return True
    try:
        return candidate.resolve() == _DEFAULT_PUBLIC_ADDRESSES_PATH.resolve()
    except OSError:
        return False


def _find_worktree_main_repo_root(repo_root: Path) -> Path | None:
    """Resolve the main repository root if `repo_root` is a linked git worktree."""
    dot_git = repo_root / ".git"
    if not dot_git.is_file():
        return None
    try:
        first_line = dot_git.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
    except OSError:
        return None
    if not first_line.startswith("gitdir:"):
        return None
    gitdir_raw = first_line[len("gitdir:") :].strip()
    if not gitdir_raw:
        return None
    gitdir = Path(gitdir_raw)
    gitdir = (repo_root / gitdir).resolve() if not gitdir.is_absolute() else gitdir.resolve()

    commondir_file = gitdir / "commondir"
    if commondir_file.is_file():
        try:
            common_raw = commondir_file.read_text(encoding="utf-8", errors="ignore").strip()
            if common_raw:
                common_dir = Path(common_raw)
                common_dir = (gitdir / common_dir).resolve() if not common_dir.is_absolute() else common_dir.resolve()
                if common_dir.name == ".git":
                    return common_dir.parent
        except OSError:
            pass

    if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
        return gitdir.parent.parent.parent
    return None


def _resolve_default_public_addresses_fallback(repo_root: Path | None = None) -> Path | None:
    """Locate `data/runtime/skynet_addresses.json` in repo root or linked worktree's main repository."""
    root = repo_root or _REPO_ROOT
    candidates = [root / _RELATIVE_DEFAULT_PUBLIC_ADDRESSES_PATH]
    main_root = _find_worktree_main_repo_root(root)
    if main_root is not None:
        candidates.append(main_root / _RELATIVE_DEFAULT_PUBLIC_ADDRESSES_PATH)
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


class CoverageService:
    """Two-layer hybrid coverage service: SkyNet public addresses.json + curated mock overrides."""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        public_addresses_path: Path | str | None = None,
        enable_public_addresses: bool = True,
    ) -> None:
        self.path = Path(path) if path else _DEFAULT_COVERAGE_PATH
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.is_mock_data: bool = bool(raw.get("is_mock_data", True))

        self._override_exact: dict[tuple[str, ...], CoverageRecord] = {}
        self._override_core: dict[tuple[str, str, str, str], CoverageRecord] = {}
        self._force_unknown_core: set[tuple[str, str, str, str]] = set()

        for item in raw.get("records", []):
            rec = CoverageRecord(**item, is_mock_data=self.is_mock_data)
            ek = _exact_key(rec.city, rec.street, rec.house, rec.corpus)
            ck = _core_key(rec.city, rec.street, rec.house, rec.corpus)
            self._override_exact[ek] = rec
            self._override_core.setdefault(ck, rec)

        for item in raw.get("force_unknown", []):
            ck = _core_key(
                str(item.get("city") or "Санкт-Петербург"),
                str(item.get("street") or ""),
                str(item.get("house") or ""),
                str(item.get("corpus") or ""),
            )
            if ck[1] and ck[2]:
                self._force_unknown_core.add(ck)

        # Public SkyNet registry layer (disabled if caller passed a custom mock path without explicit public_addresses_path)
        if public_addresses_path is not None:
            resolved_pub: Path | None = Path(public_addresses_path)
        elif path is not None:
            resolved_pub = None
        else:
            env_pub = os.environ.get("SKYNET_ADDRESSES_PATH", "").strip()
            resolved_pub = Path(env_pub) if env_pub else _DEFAULT_PUBLIC_ADDRESSES_PATH

        self.public_addresses_path = resolved_pub
        self._public_exact: dict[tuple[str, ...], CoverageRecord] = {}
        self._public_core: dict[tuple[str, str, str, str], CoverageRecord] = {}
        self._public_wildcard: dict[tuple[str, str], CoverageRecord] = {}
        self._public_streets: list[tuple[str, str]] = []
        self.public_loaded: bool = False
        self.public_record_count: int = 0

        if enable_public_addresses and resolved_pub is not None:
            if not resolved_pub.is_file() and _is_default_public_addresses_path(resolved_pub):
                fallback_pub = _resolve_default_public_addresses_fallback()
                if fallback_pub is not None:
                    resolved_pub = fallback_pub
                    self.public_addresses_path = resolved_pub
            if resolved_pub.is_file():
                self._load_public_registry(resolved_pub)
            else:
                _log.warning(
                    "Public SkyNet addresses file not found at %s; falling back to %s only (%d override records).",
                    resolved_pub,
                    self.path.name,
                    len(self._override_exact),
                )

    def _load_public_registry(self, pub_path: Path) -> None:
        raw = json.loads(pub_path.read_text(encoding="utf-8"))
        raw_streets = raw.get("streets")
        step = raw.get("streets_max_length")
        homes_lists = raw.get("homes")
        if not isinstance(raw_streets, str) or not isinstance(step, int) or step <= 0 or not isinstance(homes_lists, list):
            raise ValueError(f"Invalid SkyNet public addresses format in {pub_path}")

        seen_streets: set[tuple[str, str]] = set()
        street_list: list[tuple[str, str]] = []
        total_loaded = 0

        for idx, hlist in enumerate(homes_lists):
            raw_street = raw_streets[idx * step : (idx + 1) * step].strip()
            if not raw_street:
                continue
            city, core, stype, display, is_reserve = parse_skynet_street_name(raw_street)
            if not core:
                continue
            skey = canonical_street_key(display)
            sk = (display.casefold(), city.casefold())
            if sk not in seen_streets:
                seen_streets.add(sk)
                street_list.append((display, city))

            for h in hlist:
                if not isinstance(h, dict):
                    continue
                hid = h.get("id")
                t_val = str(h.get("t") or "").strip()
                if not t_val:
                    continue
                house, corpus, building, literal = parse_skynet_house_token(t_val)
                if not house:
                    continue
                s_val = int(h.get("s") or 0)
                is_res = bool(h.get("ir", True))
                max_floor = int(h.get("mf") or 0)
                is_private = bool(h.get("ipa", False))

                if not is_res:
                    status = BuildingStatus.B2B_ONLY
                    max_mbps = 1000
                    promo_eligible = False
                    note = (
                        f"По публичному реестру skynet.ru/data/addresses.json (home_id={hid}) "
                        "в этом здании подключаются только юридические лица."
                    )
                elif s_val == 3:
                    # SkyNet enum: 0=None, 1=New, 2=Planned, 3=Ready
                    status = BuildingStatus.READY
                    max_mbps = 1000
                    promo_eligible = not is_private
                    floor_note = f" Этажность по реестру: до {max_floor} эт." if max_floor > 0 else ""
                    reserve_note = " Резервная/частная зона." if (is_reserve or is_private) else ""
                    note = (
                        f"Статус дома подтверждён по публичному реестру skynet.ru/data/addresses.json "
                        f"(home_id={hid}).{floor_note}{reserve_note} Потолок скорости и доступность промо-акций "
                        "указаны предварительно (в пилоте уточняются через биллинг SkyNet)."
                    )
                elif s_val == 2:
                    status = BuildingStatus.PLANNED
                    max_mbps = 0
                    promo_eligible = False
                    note = (
                        f"По публичному реестру skynet.ru/data/addresses.json (home_id={hid}) "
                        "дом ожидает подключения и согласования с УК."
                    )
                elif s_val == 1:
                    status = BuildingStatus.UNKNOWN
                    max_mbps = 0
                    promo_eligible = False
                    note = (
                        f"По публичному реестру skynet.ru/data/addresses.json (home_id={hid}) "
                        "адрес помечен как новый (подключение ещё не подтверждено, требуется проверка)."
                    )
                else:
                    continue

                rec = CoverageRecord(
                    home_id=f"skynet-{hid}",
                    city=city,
                    street=display,
                    house="" if house == "*" else house,
                    corpus=corpus,
                    status=status,
                    is_residential=is_res,
                    tech="ethernet",
                    max_mbps=max_mbps,
                    promo_eligible=promo_eligible,
                    free_ports=(status == BuildingStatus.READY),
                    note=note,
                    is_mock_data=False,
                )
                total_loaded += 1
                if house == "*":
                    self._public_wildcard[(_norm_city(city), core)] = rec
                else:
                    ek = (
                        _norm_city(city),
                        skey,
                        _norm_house_val(house),
                        _norm_house_val(corpus),
                        _norm_house_val(building),
                        _norm_house_val(literal),
                    )
                    ck = (_norm_city(city), core, _norm_house_val(house), _norm_house_val(corpus))
                    self._public_exact[ek] = rec
                    self._public_core.setdefault(ck, rec)

        self._public_streets = street_list
        self.public_loaded = total_loaded > 0
        self.public_record_count = total_loaded
        if street_list:
            register_extra_streets(street_list)

    @property
    def override_record_count(self) -> int:
        return len(self._override_exact)

    @property
    def source_summary(self) -> str:
        if self.public_loaded:
            return "hybrid:skynet_addresses.json+mock_overrides"
        return "mock_coverage.json"

    def list_public_streets(self) -> list[tuple[str, str]]:
        return list(self._public_streets)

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

        ek = _exact_key(info.city, info.street, info.house, info.corpus, info.building, info.literal)
        ck = _core_key(info.city, info.street, info.house, info.corpus)

        # 1. Explicit test/demo force_unknown guard (preserves Scenario 2 even with real registry loaded)
        if ck in self._force_unknown_core:
            unknown = CoverageRecord(
                city=info.city,
                street=info.street,
                house=info.house,
                corpus=info.corpus,
                status=BuildingStatus.UNKNOWN,
                note=(
                    f"По адресу {info.normalized_label or info.street} нет сведений в базе покрытия. "
                    "Требуется запрос на проверку технической возможности."
                ),
                is_mock_data=True,
            )
            info.verified = False
            info.status = BuildingStatus.UNKNOWN
            info.home_id = ""
            return info, unknown

        # 2. Priority Layer: Curated overrides (mock_coverage.json)
        matched = self._override_exact.get(ek) or self._override_core.get(ck)

        # 3. Secondary Layer: Public SkyNet registry (skynet_addresses.json)
        if matched is None and self.public_loaded:
            matched = (
                self._public_exact.get(ek)
                or self._public_core.get(ck)
                or self._public_wildcard.get((_norm_city(info.city), ck[1]))
            )
            if matched is None:
                stype, number, base, _ = _extract_street_components(info.street)
                if _norm_city(info.city) == "санкт-петербург" and stype == "линия" and number and base in ("во", ""):
                    alt_base = "" if base == "во" else "во"
                    alt_skey = f"{stype}|{number}|{alt_base}"
                    alt_core = " ".join(p for p in (number, alt_base) if p)
                    alt_ek = (
                        _norm_city(info.city),
                        alt_skey,
                        _norm_house_val(info.house),
                        _norm_house_val(info.corpus),
                        _norm_house_val(info.building),
                        _norm_house_val(info.literal),
                    )
                    alt_ck = (_norm_city(info.city), alt_core, _norm_house_val(info.house), _norm_house_val(info.corpus))
                    matched = (
                        self._public_exact.get(alt_ek)
                        or self._public_core.get(alt_ck)
                        or self._public_wildcard.get((_norm_city(info.city), alt_core))
                    )

        if matched is None:
            unknown = CoverageRecord(
                city=info.city,
                street=info.street,
                house=info.house,
                corpus=info.corpus,
                status=BuildingStatus.UNKNOWN,
                note=(
                    f"По адресу {info.normalized_label or info.street} нет сведений в базе покрытия. "
                    "Требуется запрос на проверку технической возможности."
                ),
                is_mock_data=not self.public_loaded,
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
