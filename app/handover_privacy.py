"""Shared expiry clock and private-field map for handover reads and cleanup."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, select, update

RETENTION = timedelta(days=90)
ENDED = ('CANCELED', 'EXPIRED', 'REJECTED', 'NO_RESPONSE')
PRIVATE_COLUMNS = ('passport_number_enc', 'driver_license_number_enc', 'sns_snapshot_enc',
                   'accommodation_location_enc', 'pending_changes_enc')


def terminal_times(db, session, ids):
    if not ids:
        return {}
    history = db.table('MSP_RESERVATION_HISTORY')
    return dict(session.execute(select(history.c.reservation_id, func.min(history.c.created_at))
        .where(history.c.reservation_id.in_(ids), history.c.new_reservation_status.in_(ENDED))
        .group_by(history.c.reservation_id)).all())


def closure(db, reservation, contract):
    history = db.table('MSP_RESERVATION_HISTORY')
    ended = select(func.min(history.c.created_at)).where(
        history.c.reservation_id == reservation.c.reservation_id,
        history.c.new_reservation_status.in_(ENDED)).correlate(reservation).scalar_subquery()
    return case((and_(reservation.c.reservation_status == 'RETURNED',
                     contract.c.contract_status == 'RETURNED'), contract.c.actual_end_time),
                (reservation.c.reservation_status.in_(ENDED), ended), else_=None)


def policy(db, session, row, reservation, contract, at, *, ended_at=...):
    receipt = (row.get('media_state_json') or {}).get('_retention') or {}
    if row.get('uid_token') is None or receipt.get('personalDataDeletedAt'):
        return {'personalDataStatus': 'DELETED', 'personalDataExpiresAt': receipt.get('expiresAt')}
    expires = None
    state = (reservation or {}).get('reservation_status')
    if reservation is None and contract:
        state = contract.get('contract_status')
    if state == 'RETURNED' and contract and contract.get('contract_status') == 'RETURNED':
        ended_at = contract.get('actual_end_time')
    elif state in ENDED:
        if ended_at is ...:
            ended_at = terminal_times(db, session, [row['reservation_id']]).get(row['reservation_id'])
    else:
        ended_at = None
    if ended_at:
        expires = ended_at + RETENTION
    unavailable = state in (*ENDED, 'RETURNED') and expires is None
    return {'personalDataStatus': 'UNAVAILABLE' if unavailable else 'EXPIRED' if expires and at >= expires else 'AVAILABLE',
            'personalDataExpiresAt': expires.isoformat() + 'Z' if expires else None}


def hidden(value):
    return value['personalDataStatus'] != 'AVAILABLE'


ADDRESS_KEYS = {'accommodationLocation', 'pickupLocation', 'returnLocation', 'pickupLocationSnapshot',
    'returnLocationSnapshot', 'deliveryStartAddress', 'deliveryReturnAddress',
    'passportNumber', 'driverLicenseNumber', 'snsInfo', 'customerName'}


def scrub_json(value, *, uid=None):
    if isinstance(value, dict):
        return {key: scrub_json(item, uid=uid) for key, item in value.items()
            if key not in ADDRESS_KEYS and (uid is None or key not in {'clientRequestId', 'reason', 'text', 'message'})}
    if isinstance(value, list):
        return [scrub_json(item, uid=uid) for item in value]
    return None if uid is not None and value == uid else value


def scrub_booking(db, session, ident, *, uid=None):
    r, c, history = (db.table(n) for n in ('MSP_RESERVATION', 'MSP_RENTAL_CONTRACT', 'MSP_RESERVATION_HISTORY'))
    row = session.execute(select(r).where(r.c.reservation_id == ident)).mappings().one()
    session.execute(update(r).where(r.c.reservation_id == ident).values(delivery_start_address=None,
        delivery_return_address=None, required_criteria_json=scrub_json(row.get('required_criteria_json'), uid=uid)))
    session.execute(update(c).where(c.c.reservation_id == ident).values(pickup_location_snapshot=None, return_location_snapshot=None))
    for event in session.execute(select(history).where(history.c.reservation_id == ident)).mappings():
        values = {'details': scrub_json(event.get('details'), uid=uid)}
        if uid is not None:
            values['reason'] = None
            if event.get('changed_by') == uid:
                values['changed_by'] = None
        session.execute(update(history).where(history.c.history_id == event['history_id']).values(**values))


def date_only(value, business_timezone):
    if value is None:
        return None
    zone = ZoneInfo(business_timezone)
    day = value.replace(tzinfo=timezone.utc).astimezone(zone).date()
    return datetime.combine(day, time.min, zone).astimezone(timezone.utc).replace(tzinfo=None)


def minimize_dates(db, session, reservation, business_timezone):
    if reservation.get('uid_token') is not None or reservation['reservation_status'] not in (*ENDED, 'RETURNED'):
        return
    r, c, h, rh, ch = (db.table(n) for n in ('MSP_RESERVATION', 'MSP_RENTAL_CONTRACT',
        'MSP_RENTAL_HANDOVER', 'MSP_RESERVATION_HISTORY', 'MSP_RENTAL_CONTRACT_HISTORY'))
    midnight = lambda value: date_only(value, business_timezone)
    criteria = {**(reservation.get('required_criteria_json') or {}), 'privacyDateOnly': True}
    session.execute(update(r).where(r.c.reservation_id == reservation['reservation_id']).values(
        required_criteria_json=criteria, **{key: midnight(reservation.get(key)) for key in
        ('start_datetime', 'end_datetime', 'created_at', 'updated_at', 'handed_over_at', 'receipt_deadline_at', 'vehicle_assigned_at', 'hold_expires_at')}))
    for table, column, ident, fields in [
        (c, c.c.reservation_id, reservation['reservation_id'], ('actual_start_time', 'actual_end_time', 'created_at', 'updated_at')),
        (h, h.c.reservation_id, reservation['reservation_id'], ('created_at', 'updated_at', 'started_at', 'canceled_at')),
        (rh, rh.c.reservation_id, reservation['reservation_id'], ('created_at',))]:
        pk = list(table.primary_key.columns)[0]
        for row in session.execute(select(table).where(column == ident)).mappings():
            session.execute(update(table).where(pk == row[pk.name]).values(**{key: midnight(row.get(key)) for key in fields}))
    contract_ids = select(c.c.rental_contract_id).where(c.c.reservation_id == reservation['reservation_id'])
    for row in session.execute(select(ch).where(ch.c.rental_contract_id.in_(contract_ids))).mappings():
        session.execute(update(ch).where(ch.c.history_id == row['history_id']).values(created_at=midnight(row['created_at'])))
