"""Tests for SQLite ticket creation (ORDER / ADDRESS_CHECK) and 30-minute Session Resume."""
from __future__ import annotations

from contracts.schemas import (
    AddressInfo,
    AgreementStatus,
    BuildingStatus,
    ConsultState,
    DialogNode,
    IntentType,
    OrderFormFields,
    TicketType,
)
from skynet_domain.storage import SkyNetStorage


def test_create_order_and_address_check_tickets(tmp_path):
    storage = SkyNetStorage(tmp_path / "test.sqlite3")
    try:
        order = storage.create_ticket(
            ticket_type=TicketType.ORDER,
            agreement_status=AgreementStatus.CONDITIONS_AGREED,
            session_id="s-1",
            caller_id="caller-1",
            address=AddressInfo(
                city="Санкт-Петербург",
                street="Комендантский проспект",
                house="17",
                corpus="1",
                floor=5,
                flat="42",
                verified=True,
                status=BuildingStatus.READY,
                normalized_label="Комендантский проспект, д. 17, корп. 1",
            ),
            needs_summary="2 человека, удалёнка, одновременные созвоны",
            order_fields=OrderFormFields(
                first_name="Анна",
                last_name="Иванова",
                phone="+79991112233",
                floor=5,
                flat="42",
                work_date="2026-11-29",
                work_time="13:00–17:00",
                selected_tariff_id="hochu_100",
                selected_payment_period="promo",
                total_due_on_connect_rub=1300,
                post_promo_summary="Далее Т-100: 850 ₽/мес или 700 ₽/мес по годовому абонементу",
            ),
            source_citations=[{"url": "https://skynet.ru/internet/tarify/hochu-skynet-100/", "verified_at": "2026-11-27"}],
        )
        assert order.ticket_id == "SKY-2026-0001"
        assert order.agreement_status == AgreementStatus.CONDITIONS_AGREED
        assert "не принимает наличные" in order.payment_reminder

        chk = storage.create_ticket(
            ticket_type=TicketType.ADDRESS_CHECK,
            agreement_status=AgreementStatus.TECH_CHECK_REQUIRED,
            session_id="s-2",
            caller_id="caller-2",
            address=AddressInfo(
                city="Санкт-Петербург",
                street="Парашютная улица",
                house="18",
                corpus="2",
                verified=False,
                status=BuildingStatus.UNKNOWN,
                normalized_label="Парашютная улица, д. 18, корп. 2",
            ),
            needs_summary="Тариф предварительно выбран, переезд в корпус 2 без данных покрытия",
            order_fields=OrderFormFields(phone="+79994445566", selected_tariff_id="hochu_400"),
        )
        assert chk.ticket_id == "CHK-2026-0001"
        assert chk.agreement_status == AgreementStatus.TECH_CHECK_REQUIRED
        assert len(storage.list_tickets()) == 2
        assert storage.get_ticket("SKY-2026-0001") is not None
    finally:
        storage.close()


def test_session_resume_30_minute_ttl_and_completion(tmp_path):
    storage = SkyNetStorage(tmp_path / "resume.sqlite3")
    try:
        state = ConsultState(
            session_id="sess-abc",
            caller_id="user-777",
            intent=IntentType.NEW_CONNECTION,
            node=DialogNode.RECOMMEND_COMPARE,
            address=AddressInfo(street="Комендантский проспект", house="17", corpus="1", verified=True, status=BuildingStatus.READY),
        )
        t0 = 1_700_000_000.0
        storage.save_session_checkpoint(state, now_epoch=t0, completed=False)

        restored = storage.load_resumable_session("user-777", ttl_minutes=30, now_epoch=t0 + 29 * 60)
        assert restored is not None
        assert restored.session_id == "sess-abc"
        assert restored.node == DialogNode.RECOMMEND_COMPARE
        assert restored.address.corpus == "1"

        expired = storage.load_resumable_session("user-777", ttl_minutes=30, now_epoch=t0 + 31 * 60)
        assert expired is None

        storage.mark_session_completed("sess-abc")
        after_complete = storage.load_resumable_session("user-777", ttl_minutes=30, now_epoch=t0 + 60)
        assert after_complete is None
    finally:
        storage.close()
