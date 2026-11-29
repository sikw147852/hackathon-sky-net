"""Frozen Pydantic v2 snake_case contracts shared across voice_core, dialog, geo, skynet_domain, and web_ui."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class BuildingStatus(str, Enum):
    READY = "READY"
    PLANNED = "PLANNED"
    UNKNOWN = "UNKNOWN"
    B2B_ONLY = "B2B_ONLY"


class IntentType(str, Enum):
    NEW_CONNECTION = "NEW_CONNECTION"
    TECH_SUPPORT = "TECH_SUPPORT"
    BILLING = "BILLING"
    B2B = "B2B"
    UNKNOWN = "UNKNOWN"


class DialogNode(str, Enum):
    GREETING_ROUTER = "GREETING_ROUTER"
    ADDRESS_CHECK = "ADDRESS_CHECK"
    NEEDS_DISCOVERY = "NEEDS_DISCOVERY"
    RECOMMEND_COMPARE = "RECOMMEND_COMPARE"
    REFINE_AND_OBJECTIONS = "REFINE_AND_OBJECTIONS"
    CONFIRM_AND_SLOT = "CONFIRM_AND_SLOT"
    EXIT = "EXIT"


class TicketType(str, Enum):
    ORDER = "ORDER"
    ADDRESS_CHECK = "ADDRESS_CHECK"
    PLANNED_LEAD = "PLANNED_LEAD"
    TECH_SUPPORT = "TECH_SUPPORT"
    BILLING = "BILLING"
    B2B = "B2B"


class AgreementStatus(str, Enum):
    CONDITIONS_AGREED = "CONDITIONS_AGREED"
    TECH_CHECK_REQUIRED = "TECH_CHECK_REQUIRED"
    ROUTED_TO_DEPARTMENT = "ROUTED_TO_DEPARTMENT"


class FitVerdict(str, Enum):
    IDEAL = "IDEAL"
    GOOD_WITH_HEADROOM = "GOOD_WITH_HEADROOM"
    TIGHT_FIT = "TIGHT_FIT"
    UNDERPOWERED = "UNDERPOWERED"
    OVER_BUDGET = "OVER_BUDGET"
    UNAVAILABLE = "UNAVAILABLE"


class EquipmentCategory(str, Enum):
    WIFI = "wifi"
    WIFI_LARGE_FLAT = "wifi_large_flat"
    TV = "tv"
    WIRED = "wired"


class AddressInfo(BaseModel):
    city: str = "Санкт-Петербург"
    street: str = ""
    house: str = ""
    corpus: str = ""
    building: str = ""
    literal: str = ""
    floor: int | None = None
    flat: str = ""
    raw_input: str = ""
    normalized_label: str = ""
    verified: bool = False
    status: BuildingStatus = BuildingStatus.UNKNOWN
    home_id: str = ""


class CoverageRecord(BaseModel):
    home_id: str = ""
    city: str = "Санкт-Петербург"
    street: str = ""
    house: str = ""
    corpus: str = ""
    status: BuildingStatus = BuildingStatus.UNKNOWN
    is_residential: bool = True
    tech: str = "ethernet"
    max_mbps: int = 0
    promo_eligible: bool = False
    free_ports: bool = True
    note: str = ""
    is_mock_data: bool = True


class CustomerNeeds(BaseModel):
    property_type: Literal["flat", "house"] = "flat"
    people_count: int | None = None
    rooms_count: int | None = None
    simultaneous_calls: int | None = None
    work_from_home: bool = False
    gaming_or_4k: bool = False
    needs_tv: bool = False
    tv_is_smart: bool | None = None
    needs_external_ip: bool = False
    stay_months: int | None = None
    budget_monthly_rub: int | None = None
    budget_post_promo_max_rub: int | None = None
    has_own_router: bool | None = None
    router_age_years: int | None = None
    router_gigabit: bool | None = None
    requested_tariff_id: str | None = None
    notes: str = ""


class PriceBreakdown(BaseModel):
    promo_monthly_rub: int | None = None
    promo_days: int | None = None
    activation_deposit_rub: int | None = None
    connection_fee_30d_rub: int = 0
    connection_fee_90d_plus_rub: int = 0
    post_promo_monthly_rub: int
    post_promo_90d_monthly_rub: int | None = None
    post_promo_180d_monthly_rub: int | None = None
    post_promo_365d_monthly_rub: int | None = None
    post_promo_365d_total_rub: int | None = None
    first_year_total_monthly_post_rub: int
    first_year_total_abonement_post_rub: int
    annual_savings_with_abonement_rub: int


class ScoredTariff(BaseModel):
    tariff_id: str
    name: str
    speed_mbps: int
    is_promo: bool
    includes_external_ip: bool
    score_pct: int = Field(ge=0, le=100)
    fit_verdict: FitVerdict
    price: PriceBreakdown
    human_speed_explainer: str
    human_reasons: list[str] = Field(default_factory=list)
    restrictions: list[str] = Field(default_factory=list)
    included_extras: list[str] = Field(default_factory=list)
    post_promo_tariff_name: str
    source_url: str
    verified_at: str


class ScoredEquipment(BaseModel):
    device_id: str
    category: EquipmentCategory
    model_name: str
    spoken_description: str
    price_rub: int
    installment_monthly_rub: int | None = None
    score_pct: int = Field(ge=0, le=100)
    needed: Literal["RECOMMENDED", "OPTIONAL", "NOT_NEEDED"]
    human_reason: str
    source_url: str
    verified_at: str


class TariffCheckVerdict(BaseModel):
    requested_tariff_id: str
    requested_tariff_name: str
    fits_tasks: bool
    has_headroom: bool
    verdict_code: Literal[
        "FITS_WITH_HEADROOM",
        "TIGHT_FIT",
        "UNDERPOWERED",
        "UNAVAILABLE_AT_ADDRESS",
    ]
    spoken_explanation: str
    better_alternative: ScoredTariff | None = None


class RecommendationBundle(BaseModel):
    estimated_bandwidth_mbps: int
    recommended_min_mbps: int
    top_tariffs: list[ScoredTariff] = Field(default_factory=list)
    all_scored_tariffs: list[ScoredTariff] = Field(default_factory=list)
    equipment: list[ScoredEquipment] = Field(default_factory=list)
    router_warning: str | None = None
    requested_tariff_check: TariffCheckVerdict | None = None


class OrderFormFields(BaseModel):
    first_name: str = ""
    last_name: str = ""
    phone: str = ""
    floor: int | None = None
    flat: str = ""
    work_date: str = ""
    work_time: str = ""
    comment_for_installer: str = ""
    promo_code: str = ""
    selected_tariff_id: str = ""
    selected_payment_period: Literal["promo", "30d", "90d", "180d", "365d"] = "promo"
    selected_device_ids: list[str] = Field(default_factory=list)
    total_due_on_connect_rub: int | None = None
    post_promo_summary: str = ""


class TicketRecord(BaseModel):
    ticket_id: str
    ticket_type: TicketType
    agreement_status: AgreementStatus
    session_id: str
    caller_id: str = ""
    created_at: str
    address: AddressInfo
    needs_summary: str
    order_fields: OrderFormFields
    tariff_snapshot: dict[str, Any] = Field(default_factory=dict)
    equipment_snapshot: list[dict[str, Any]] = Field(default_factory=list)
    source_citations: list[dict[str, str]] = Field(default_factory=list)
    payment_reminder: str = (
        "При подключении понадобятся ваше личное присутствие, паспорт и сумма для пополнения "
        "личного кабинета (монтажник не принимает наличные). Накануне придёт СМС с напоминанием."
    )
    is_mock_data: bool = True


class AuditCheckItem(BaseModel):
    code: str
    title: str
    passed: bool
    critical: bool
    detail: str


class AuditReport(BaseModel):
    call_id: str
    score: int = Field(ge=0, le=100)
    passed_all_critical: bool
    checks: list[AuditCheckItem] = Field(default_factory=list)
    suggested_fixes: list[str] = Field(default_factory=list)
    summary_ru: str


class ConsultState(BaseModel):
    session_id: str
    caller_id: str = ""
    intent: IntentType = IntentType.UNKNOWN
    node: DialogNode = DialogNode.GREETING_ROUTER
    address: AddressInfo = Field(default_factory=AddressInfo)
    coverage: CoverageRecord | None = None
    needs: CustomerNeeds = Field(default_factory=CustomerNeeds)
    recommendations: RecommendationBundle | None = None
    order_fields: OrderFormFields = Field(default_factory=OrderFormFields)
    post_promo_explained: bool = False
    conditions_confirmed: bool = False
    ticket_id: str | None = None
    updated_at: str = ""

    def apply_address_update(
        self,
        *,
        city: str | None = None,
        street: str | None = None,
        house: str | None = None,
        corpus: str | None = None,
        building: str | None = None,
        literal: str | None = None,
        raw_input: str | None = None,
        normalized_label: str | None = None,
        floor: int | None = None,
        flat: str | None = None,
    ) -> bool:
        """Update address fields; reset verification & tariff agreement whenever location changes."""
        cur = self.address
        new_city = (city if city is not None else cur.city).strip() or "Санкт-Петербург"
        new_street = (street if street is not None else cur.street).strip()
        new_house = (house if house is not None else cur.house).strip()
        new_corpus = (corpus if corpus is not None else cur.corpus).strip()
        new_building = (building if building is not None else cur.building).strip()
        new_literal = (literal if literal is not None else cur.literal).strip()

        location_changed = (
            new_city.casefold() != cur.city.casefold()
            or new_street.casefold() != cur.street.casefold()
            or new_house.casefold() != cur.house.casefold()
            or new_corpus.casefold() != cur.corpus.casefold()
            or new_building.casefold() != cur.building.casefold()
            or new_literal.casefold() != cur.literal.casefold()
        )

        if floor is not None:
            cur.floor = floor
        if flat is not None:
            cur.flat = flat.strip()
        if raw_input is not None:
            cur.raw_input = raw_input.strip()

        if not location_changed:
            if normalized_label:
                cur.normalized_label = normalized_label.strip()
            return False

        cur.city = new_city
        cur.street = new_street
        cur.house = new_house
        cur.corpus = new_corpus
        cur.building = new_building
        cur.literal = new_literal
        cur.normalized_label = (normalized_label or "").strip()
        cur.verified = False
        cur.status = BuildingStatus.UNKNOWN
        cur.home_id = ""
        self.coverage = None
        self.recommendations = None
        self.post_promo_explained = False
        self.conditions_confirmed = False
        self.order_fields.post_promo_summary = ""
        self.order_fields.total_due_on_connect_rub = None
        if self.node not in (DialogNode.GREETING_ROUTER, DialogNode.EXIT):
            self.node = DialogNode.ADDRESS_CHECK
        return True


class ExtractedTurn(BaseModel):
    intent: IntentType | None = None
    raw_address: str = ""
    corpus_only: str = ""
    address_rejected: bool = False
    connection_check: bool = False
    floor: int | None = None
    flat: str = ""
    people_count: int | None = None
    rooms_count: int | None = None
    simultaneous_calls: int | None = None
    work_from_home: bool | None = None
    gaming_or_4k: bool | None = None
    needs_tv: bool | None = None
    tv_is_smart: bool | None = None
    needs_external_ip: bool | None = None
    stay_months: int | None = None
    budget_post_promo_max_rub: int | None = None
    has_own_router: bool | None = None
    router_age_years: int | None = None
    router_gigabit: bool | None = None
    requested_tariff_id: str | None = None
    asks_post_promo: bool = False
    confirm_order: bool = False
    reject_offer: bool = False
    first_name: str = ""
    last_name: str = ""
    phone: str = ""
    work_date: str = ""
    work_time: str = ""
    comment_for_installer: str = ""
    reply: str = ""


class DialogTurnResult(BaseModel):
    session_id: str
    reply_text: str
    filler_category: str | None = None
    state: ConsultState
    ticket: TicketRecord | None = None
    audit: AuditReport | None = None
    should_end_call: bool = False
    resumed_from_checkpoint: bool = False


class WsServerEvent(BaseModel):
    type: Literal[
        "ready",
        "session_resumed",
        "transcript",
        "filler_start",
        "agent_reply",
        "state_update",
        "ticket_created",
        "audit_report",
        "call_outcome",
        "error",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)
