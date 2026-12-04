"""Minimal payment data for withdrawn customers; no payment execution here."""
import hashlib
import json

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app.handover_privacy import ENDED

IDS = ('paypal_order_id', 'paypal_capture_id', 'paypal_refund_id')
PII_KEYS = {'payer', 'payer_info', 'shipping', 'shipping_address', 'billing_address',
            'email_address', 'email', 'phone', 'name', 'address'}


def stamp(value, kind='resource'):
    return 'erased-' + kind + '-' + hashlib.sha256(value.encode()).hexdigest()


def scrub(value):
    if isinstance(value, dict):
        return {key: scrub(item) for key, item in value.items() if key not in PII_KEYS}
    if isinstance(value, list):
        return [scrub(item) for item in value]
    return value


def erased_event(db, environment, event):
    resource = event['resource']
    related = resource.get('supplementary_data', {}).get('related_ids', {})
    values = [resource.get('id'), related.get('order_id'), related.get('capture_id')]
    ids = [stamp(value) for value in values if isinstance(value, str)] + [stamp(event['id'], 'event')]
    table = db.table('MSP_PAYPAL_WEBHOOK_EVENT')
    with db.engine.connect() as conn:
        return bool(conn.scalar(select(table.c.webhook_event_id).where(table.c.payment_environment == environment,
            table.c.paypal_event_id.in_(ids)).limit(1)))


def cleanup(db):
    p, r, c, events = (db.table(n) for n in ('MSP_RENTAL_PAYMENT', 'MSP_RESERVATION',
        'MSP_RENTAL_CONTRACT', 'MSP_PAYPAL_WEBHOOK_EVENT'))
    source = p.outerjoin(r, r.c.reservation_id == p.c.reservation_id).outerjoin(c, c.c.rental_contract_id == p.c.rental_contract_id)
    condition = or_(and_(r.c.reservation_id.is_not(None), r.c.uid_token.is_(None)),
        and_(r.c.reservation_id.is_(None), c.c.rental_contract_id.is_not(None), c.c.uid_token.is_(None)))
    with Session(db.engine) as session, session.begin():
        query = select(p, r.c.reservation_status.label('booking_state'), c.c.contract_status.label('rental_state')).select_from(source)
        for payment in session.execute(query.where(condition, or_(*(p.c[name].is_not(None) for name in IDS))).with_for_update()).mappings():
            closed = (payment['booking_state'] is None or payment['booking_state'] in (*ENDED, 'RETURNED')) and (
                payment['rental_state'] is None or payment['rental_state'] in ('RETURNED', 'CANCELED'))
            done = closed and payment['payment_status'] in ('COMPLETED', 'REFUNDED', 'PARTIALLY_REFUNDED', 'FAILED', 'DENIED', 'VOIDED')
            done = done and payment['refund_status'] in ('NONE', 'NOT_REQUIRED', 'COMPLETED') and not payment.get('refund_attempt_state')
            if payment['payment_status'] == 'FAILED' and payment.get('capture_requested_at'):
                done = False  # A failed/unknown capture must first be reconciled.
            if payment['booking_state'] in ENDED and payment.get('paid_at') and payment['refund_status'] == 'NONE':
                done = False  # Cancellation alone does not prove refund settlement.
            saved = session.execute(select(events).where(events.c.payment_id == payment['payment_id'])).mappings().all()
            done = done and all(event['processing_status'] in ('PROCESSED', 'IGNORED') for event in saved)
            for event in saved:
                body = json.dumps(scrub(json.loads(event['raw_body'])), ensure_ascii=False, separators=(',', ':'))
                values = {'raw_body': body}
                if done:
                    values.update(raw_body='{}', verification_headers={}, last_error=None, payment_id=None,
                        paypal_event_id=stamp(event['paypal_event_id'], 'event'))
                    values.update({key: event[key].replace(hour=0, minute=0, second=0, microsecond=0) if event[key] else None
                        for key in ('received_at', 'processed_at', 'updated_at')})
                if done or body != event['raw_body']:
                    session.execute(update(events).where(events.c.webhook_event_id == event['webhook_event_id']).values(**values))
            if not done:
                continue
            for field in IDS:
                value = payment[field]
                if not value:
                    continue
                marker = stamp(value)
                if not session.scalar(select(events.c.webhook_event_id).where(
                        events.c.payment_environment == payment['payment_environment'], events.c.paypal_event_id == marker)):
                    at = payment['updated_at'].replace(hour=0, minute=0, second=0, microsecond=0)
                    session.execute(events.insert().values(paypal_event_id=marker, payment_environment=payment['payment_environment'],
                        event_type='NADREE.PRIVACY.ERASED', raw_body='{}', verification_headers={}, verification_status='SUCCESS',
                        processing_status='IGNORED', received_at=at, processed_at=at, updated_at=at))
            session.execute(update(p).where(p.c.payment_id == payment['payment_id']).values(
                **{field: None for field in IDS}, refund_reason=None,
                **{key: payment[key].replace(hour=0, minute=0, second=0, microsecond=0) if payment[key] else None
                    for key in ('paid_at', 'refund_requested_at', 'order_requested_at', 'capture_requested_at', 'created_at', 'updated_at')}))
