"""Withdrawn-customer payment cleanup retains only unresolved execution IDs."""
import json
from datetime import datetime

from sqlalchemy import select, update

from app.payment_privacy import cleanup, erased_event
from app.rental_schema import metadata


def seed(setup, state):
    metadata.create_all(setup['engine'])
    r, p, e = (setup['db'].table(n) for n in ('MSP_RESERVATION', 'MSP_RENTAL_PAYMENT', 'MSP_PAYPAL_WEBHOOK_EVENT'))
    at = datetime(2026, 12, 1, 12, 34, 56)
    event = {'id': 'EVENT-PRIVATE', 'event_type': 'PAYMENT.CAPTURE.COMPLETED', 'resource': {
        'id': 'CAPTURE-PRIVATE', 'payer': {'email_address': 'synthetic@example.invalid'}, 'amount': {'value': '95', 'currency_code': 'USD'}}}
    with setup['engine'].begin() as conn:
        conn.execute(r.insert().values(reservation_id='privacy-r', uid_token=None, spot_master_id='root', model_id='model',
            start_datetime=at, end_datetime=at, reservation_status=state))
        ident = conn.execute(p.insert().values(reservation_id='privacy-r', payment_environment='sandbox', payment_status='COMPLETED',
            paypal_order_id='ORDER-PRIVATE', paypal_capture_id='CAPTURE-PRIVATE', total_price=95, currency='USD',
            refund_status='NONE', paid_at=at, created_at=at, updated_at=at)).inserted_primary_key[0]
        conn.execute(e.insert().values(paypal_event_id=event['id'], payment_environment='sandbox', payment_id=ident,
            event_type=event['event_type'], raw_body=json.dumps(event), verification_headers={'synthetic': 'test'},
            verification_status='SUCCESS', processing_status='PROCESSED', received_at=at, updated_at=at))
    return r, p, e, event


def test_completed_payment_identifiers_and_raw_body_are_erased(setup):
    r, p, e, event = seed(setup, 'RETURNED')
    cleanup(setup['db'])
    with setup['engine'].connect() as conn:
        payment = conn.execute(select(p)).mappings().one()
        events = conn.execute(select(e)).mappings().all()
    assert payment['paypal_order_id'] is payment['paypal_capture_id'] is payment['paypal_refund_id'] is None
    assert payment['total_price'] == 95 and payment['payment_status'] == 'COMPLETED'
    assert payment['paid_at'].hour == 0
    assert all(value['raw_body'] == '{}' and not value['verification_headers'] for value in events)
    assert all(value['paypal_event_id'].startswith('erased-') for value in events)
    assert all(value['payment_id'] is None for value in events)
    assert erased_event(setup['db'], 'sandbox', event)
    assert erased_event(setup['db'], 'sandbox', {**event, 'id': 'ANOTHER-LATE-EVENT'})
    cleanup(setup['db'])
    with setup['engine'].connect() as conn:
        assert len(conn.execute(select(e)).all()) == len(events)


def test_unfinished_work_keeps_only_needed_ids_until_completion(setup):
    r, p, e, event = seed(setup, 'HANDED_OVER')
    cleanup(setup['db'])
    with setup['engine'].connect() as conn:
        assert conn.scalar(select(p.c.paypal_capture_id)) == 'CAPTURE-PRIVATE'
        raw = conn.scalar(select(e.c.raw_body))
    assert 'payer' not in json.loads(raw)['resource'] and 'synthetic@example.invalid' not in raw
    with setup['engine'].begin() as conn:
        conn.execute(update(r).values(reservation_status='RETURNED'))
        conn.execute(update(p).values(refund_status='PENDING'))
    cleanup(setup['db'])
    with setup['engine'].connect() as conn:
        assert conn.scalar(select(p.c.paypal_capture_id)) == 'CAPTURE-PRIVATE'
    with setup['engine'].begin() as conn:
        conn.execute(update(p).values(refund_status='COMPLETED'))
    cleanup(setup['db'])
    with setup['engine'].connect() as conn:
        assert conn.scalar(select(p.c.paypal_capture_id)) is None


def test_late_verified_webhook_does_not_restore_erased_payload(setup):
    from types import SimpleNamespace
    from datetime import timezone
    from app.paypal import HEADERS, handle_webhook
    r, p, e, event = seed(setup, 'RETURNED')
    cleanup(setup['db'])
    calls = []
    client = SimpleNamespace(settings=SimpleNamespace(paypal_environment='sandbox'),
        verify=lambda value, headers: calls.append('verified') or True)
    headers = {key: 'synthetic' for key in HEADERS}
    headers[HEADERS[1]] = datetime.now(timezone.utc).isoformat()
    with setup['engine'].connect() as conn:
        before = conn.execute(select(e)).mappings().all()
    assert handle_webhook(setup['db'], client, json.dumps(event), event, headers) == 200
    assert calls == ['verified']
    with setup['engine'].connect() as conn:
        assert conn.execute(select(e)).mappings().all() == before
