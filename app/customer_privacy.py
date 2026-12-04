"""Durable customer erasure using the existing private Firestore job store."""
import logging
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.account_deletion_store import digest, utc
from app.errors import Problem
from app.handover import SLOTS
from app.handover_privacy import PRIVATE_COLUMNS, date_only, minimize_dates, scrub_booking
from app.handover_retention import Storage, validate_references
from app.rental_common import lock_key

logger = logging.getLogger(__name__)


def capture(db, session, uid, at, business_timezone):
    r, c, h = (db.table(n) for n in ('MSP_RESERVATION', 'MSP_RENTAL_CONTRACT', 'MSP_RENTAL_HANDOVER'))
    if any(not t.c.uid_token.nullable for t in (r, c, h)):
        raise Problem(503, 'CUSTOMER_DELETION_SCHEMA_UPDATE_REQUIRED')
    if 'account_deleted_at' not in db.table('MSP_RENTAL_USER').c:
        raise Problem(503, 'CUSTOMER_DELETION_SCHEMA_UPDATE_REQUIRED')
    bookings = list(session.execute(select(r.c.reservation_id, r.c.spot_master_id)
        .where(r.c.uid_token == uid).with_for_update()).mappings())
    booking_ids = {booking['reservation_id'] for booking in bookings}
    for contract in session.execute(select(c.c.reservation_id).where(c.c.uid_token == uid)).mappings():
        if contract['reservation_id'] is not None and contract['reservation_id'] not in booking_ids:
            raise Problem(409, 'CUSTOMER_DELETION_IDENTITY_CHANGED')
    media, upload_deadlines = [], []
    for row in session.execute(select(h).where(h.c.uid_token == uid).with_for_update()).mappings():
        if row['reservation_id'] not in booking_ids:
            raise Problem(409, 'CUSTOMER_DELETION_IDENTITY_CHANGED')
        states = row.get('media_state_json') or {}
        if any(row.get(column) for _, column in SLOTS.values()) or any(
                states.get(kind, {}).get(key) for kind in SLOTS for key in ('key', 'temporaryKey', 'uploadId')):
            media.extend(validate_references(row))
        upload_deadlines.extend(slot['expiresAt'] for kind, slot in states.items()
            if kind in SLOTS and slot.get('expiresAt'))
    return {'requestId': 'cdr_' + digest(uid), 'recordType': 'customer_request', 'ownerId': uid,
        'requestState': 'QUEUED', 'createdAt': utc(at), 'processingDueAt': utc(at) + timedelta(days=7),
        'bookings': [dict(value) for value in bookings], 'mediaPaths': media,
        'uploadExpiresAt': max(upload_deadlines) if upload_deadlines else None, 'steps': {}, 'businessTimezone': business_timezone}


def detach(db, session, row, at):
    uid = row['ownerId']
    users, refresh, r, c, h = (db.table(n) for n in ('MSP_RENTAL_USER', 'MSP_RENTAL_USER_REFRESH_TOKEN',
        'MSP_RESERVATION', 'MSP_RENTAL_CONTRACT', 'MSP_RENTAL_HANDOVER'))
    session.execute(update(users).where(users.c.uid_token == uid).values(name=None, age=None, gender=None,
        nationality=None, passport_number_enc=None, driver_license_number_enc=None, sns_info=None,
        privacy_policy_agreed_at=None, terms_agreed_at=None, fcm_token=None, fcm_token_updated_at=at,
        user_access_revoked_at=at, account_deleted_at=at, updated_at=at))
    session.execute(update(refresh).where(refresh.c.uid_token == uid).values(revoked_at=at))
    session.execute(delete(db.table('MSP_RENTAL_ONSITE_REQUEST')).where(
        db.table('MSP_RENTAL_ONSITE_REQUEST').c.uid_token == uid))
    for booking in row['bookings']:
        scrub_booking(db, session, booking['reservation_id'], uid=uid)
    states = {kind: {'status': 'DELETED'} for kind in SLOTS}
    states['_retention'] = {'personalDataDeletedAt': at.isoformat(), 'reason': 'ACCOUNT_DELETION'}
    session.execute(update(h).where(h.c.uid_token == uid).values(uid_token=None, client_request_id=None,
        customer_started_at=None, submitted_at=None, signature_completed_at=None,
        media_state_json=states, **{column: None for _, column in SLOTS.values()},
        **{column: None for column in PRIVATE_COLUMNS}))
    session.execute(update(r).where(r.c.uid_token == uid).values(uid_token=None, client_request_id=None))
    session.execute(update(c).where(c.c.uid_token == uid).values(uid_token=None, pickup_location_snapshot=None, return_location_snapshot=None))
    payments = db.table('MSP_RENTAL_PAYMENT')
    session.execute(update(payments).where(payments.c.cancellation_requested_by_id == uid,
        payments.c.cancellation_requested_by_type.in_(('CUSTOMER', 'USER'))).values(cancellation_requested_by_id=None))
    ch = db.table('MSP_RENTAL_CONTRACT_HISTORY')
    ids = select(c.c.rental_contract_id).where(c.c.reservation_id.in_([b['reservation_id'] for b in row['bookings']]))
    session.execute(update(ch).where(ch.c.rental_contract_id.in_(ids)).values(reason=None))
    session.execute(update(ch).where(ch.c.rental_contract_id.in_(ids), ch.c.changed_by == uid).values(changed_by=None))
    session.execute(update(payments).where(payments.c.reservation_id.in_([b['reservation_id'] for b in row['bookings']])).values(refund_reason=None))
    for booking in row['bookings']:
        value = session.execute(select(r).where(r.c.reservation_id == booking['reservation_id'])).mappings().one()
        minimize_dates(db, session, value, row['businessTimezone'])


def erase_media(settings, store, row, steps, at, media):
    from datetime import datetime
    deadline = datetime.fromisoformat(row['uploadExpiresAt'].removesuffix('Z')) if row.get('uploadExpiresAt') else None
    waiting = bool(deadline and at <= deadline)
    if not steps.get('media') or not waiting and not steps.get('uploadsSettled'):
        owned = media is None
        media = media or Storage(settings)
        try:
            if row['mediaPaths']:
                media.purge(row['mediaPaths'])
        finally:
            if owned:
                media.close()
        steps['media'] = True
        steps['uploadsSettled'] = not waiting
        store.update(row['requestId'], {'steps': dict(steps)})
    if waiting:
        store.update(row['requestId'], {'requestState': 'RETRYING', 'nextAttemptAt': utc(deadline)})
    return not waiting


def process(db, settings, store, chat, auth, row, *, media=None):
    from app.security import now
    uid = row['ownerId']
    steps = dict(row.get('steps') or {})
    if not steps.get('sql'):
        with db.engine.connect() as connection, Session(connection) as session:
            try:
                with session.begin():
                    lock_key(session, 'nadri-user', uid)
                    detach(db, session, row, now())
            finally:
                from sqlalchemy import text
                for name in session.info.get('named_locks', []):
                    connection.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': name})
        steps['sql'] = True
        store.update(row['requestId'], {'steps': dict(steps)})
    errors = []
    if not steps.get('chat'):
        try:
            erasure = not settings.fcm_chat_enabled and chat.identity.configured
            chat.revoke(uid, erasure=True) if erasure else chat.revoke(uid)
            if settings.fcm_chat_enabled or erasure:
                chat_store = chat.store(erasure=True) if erasure else chat.store()
                if 'chatRooms' not in row:
                    row['chatRooms'] = chat_store.customer_rooms(uid)
                    store.update(row['requestId'], {'chatRooms': row['chatRooms']})
                chat_store.purge_customer(uid, row['chatRooms'])
            steps['chat'] = True
            store.update(row['requestId'], {'steps': dict(steps)})
        except Exception as error:
            errors.append(error)
    if not steps.get('auth'):
        try:
            auth.delete_uid(uid)
            steps['auth'] = True
            store.update(row['requestId'], {'steps': dict(steps)})
        except Exception as error:
            errors.append(error)
    complete = False
    try:
        complete = erase_media(settings, store, row, steps, now(), media)
    except Exception as error:
        errors.append(error)
    if errors:
        raise errors[0]
    if not complete:
        return False
    store.finish_customer(row)
    return True


def execute(db, settings, store, chat, auth, ident):
    from app.account_deletion_scope import request_execution
    with request_execution(db, ident) as acquired:
        if not acquired:
            return
        row = store.get(ident)
        if not row:
            return
        try:
            process(db, settings, store, chat, auth, row)
        except Exception as error:
            logger.warning('Customer erasure deferred: %s', type(error).__name__)


def minimize_completed(db, business_timezone):
    r = db.table('MSP_RESERVATION')
    from app.handover_privacy import ENDED
    with Session(db.engine) as session, session.begin():
        rows = session.execute(select(r).where(r.c.uid_token.is_(None),
            r.c.reservation_status.in_((*ENDED, 'RETURNED')),
            r.c.required_criteria_json['privacyDateOnly'].as_boolean().is_not(True)).with_for_update()).mappings().all()
        for row in rows:
            minimize_dates(db, session, row, business_timezone)
        c = db.table('MSP_RENTAL_CONTRACT')
        for row in session.execute(select(c).where(c.c.uid_token.is_(None), c.c.reservation_id.is_(None),
                c.c.contract_status.in_(('RETURNED', 'CANCELED')))).mappings():
            values = {key: date_only(row[key], business_timezone)
                for key in ('actual_start_time', 'actual_end_time', 'created_at', 'updated_at')}
            if any(row[key] != value for key, value in values.items()):
                session.execute(update(c).where(c.c.rental_contract_id == row['rental_contract_id']).values(**values))
    from app.payment_privacy import cleanup as cleanup_payments
    cleanup_payments(db)
