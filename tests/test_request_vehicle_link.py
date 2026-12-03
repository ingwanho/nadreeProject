"""Requests remember vehicles; only approved reservations consume inventory."""
from datetime import timedelta
from types import SimpleNamespace
import uuid

import pytest
from sqlalchemy import select

from app.errors import Problem
from app.rental_common import local_date
from app.security import now, sign_user_access
from test_external_reservations import external, row
from test_pending_reservation_approval import pending_bookings

BASE = '/api/v1/nadree/rental'


def admin_record(ctx, rid):
    response = ctx['client'].post('/nadreego/booking/select', headers=ctx['admin'],
        json={'bookedNo': 'BO' + rid, 'page': 1, 'pageSize': 10})
    assert response.status_code == 200, response.text
    return response.json()['items'][0]


def action(ctx, rid, value, expected=200):
    response = ctx['client'].post('/nadreego/booking/action', headers=ctx['admin'], json={
        'bookedNo': 'BO' + rid, 'action': value, **({'finalPrice': 95, 'depositAmount': 20} if value == 'APPROVE' else {})})
    assert response.status_code == expected, response.text
    return response


def one_vehicle(ctx):
    ident = next(iter(ctx['qrs']))
    table = ctx['tables']['MSP_RENTAL_VEHICLE']
    with ctx['engine'].begin() as conn:
        conn.execute(table.update().where(table.c.vehicle_id != ident).values(rental_enabled=0))
    return ident


def onsite(ctx, index, ident):
    headers = {'Authorization': 'Bearer ' + sign_user_access(ctx['settings'], 'pending-user-' + str(index))}
    body = {'vehicleId': ident, 'returnDate': str(local_date(SimpleNamespace(app=ctx['app']), now()) + timedelta(days=9))}
    quote = ctx['client'].post(BASE + '/onsite/quote', headers=headers, json=body)
    assert quote.status_code == 200, quote.text
    response = ctx['client'].post(BASE + '/onsite/requests', headers=headers, json={
        **body, 'clientRequestId': str(uuid.uuid4()), 'quoteToken': quote.json()['quoteToken']})
    assert response.status_code == 200, response.text
    return response.json()['item']


def test_pending_and_rejected_general_request_return_vehicle(external):
    ctx = external
    result = ctx['request_booking'](0, legacy=False)
    rid = result['reservationId']
    saved = row(ctx, rid)
    assert saved['assigned_vehicle_id'] is not None
    ident = saved['assigned_vehicle_id']
    assert result['vehicleId'] == ident and result['vehicleNo']
    assert result['vehicle']['vehicleId'] == ident
    for state in ['REQUESTED', 'REJECTED']:
        if state == 'REJECTED':
            action(ctx, rid, 'REJECT')
        admin = admin_record(ctx, rid)
        customer = ctx['client'].get(BASE + '/reservations/' + rid, headers=ctx['headers']).json()['item']
        assert admin['reservationStatus'] == customer['reservationStatus'] == state
        assert admin['vehicle']['vehicleId'] == customer['vehicleId'] == ident
        assert admin['vehicle']['vehicleNo'] == customer['vehicleNo']
        assert customer['vehicle']['vehicleId'] == ident
    history = ctx['tables']['MSP_RESERVATION_HISTORY']
    with ctx['engine'].connect() as conn:
        rejected = conn.execute(select(history).where(history.c.reservation_id == rid,
            history.c.event_type == 'REJECTED')).mappings().one()
        assert rejected['previous_vehicle_id'] == rejected['new_vehicle_id'] == ident


@pytest.mark.parametrize('kind', ['ADVANCE', 'WALK_IN'])
def test_pending_requests_do_not_block_search_or_another_request(external, kind):
    ctx = external
    ident = one_vehicle(ctx)
    users = ctx['tables']['MSP_RENTAL_USER']
    with ctx['engine'].begin() as conn:
        conn.execute(users.update().where(users.c.uid_token == 'pending-user-1').values(fcm_token='isolated-device-1'))
    if kind == 'ADVANCE':
        first = ctx['request_booking'](0, legacy=False)
        second = ctx['request_booking'](1, legacy=False)
    else:
        first = onsite(ctx, 0, ident)
        second = onsite(ctx, 1, ident)
    assert row(ctx, first['reservationId'])['assigned_vehicle_id'] == ident
    assert row(ctx, second['reservationId'])['assigned_vehicle_id'] == ident
    # The opposite request type remains possible over the same period.
    if kind == 'ADVANCE':
        assert onsite(ctx, 2, ident)['vehicleId'] == ident
    else:
        assert ctx['request_booking'](2, legacy=False)['vehicleId'] == ident
    action(ctx, first['reservationId'], 'APPROVE')
    assert action(ctx, first['reservationId'], 'APPROVE').json()['data']['vehicleId'] == ident
    h = ctx['db'].table('MSP_RENTAL_HANDOVER')
    with ctx['engine'].connect() as conn:
        prepared = conn.execute(select(h).where(h.c.reservation_id == first['reservationId'])).mappings().one()
        assert prepared['handover_status'] == 'NOT_STARTED' and prepared['customer_started_at'] is None
    assert ctx['request_booking'](4, expected=409, legacy=False)['errorCode'] == 'RENTAL_UNAVAILABLE'
    unavailable = ctx['client'].post(BASE + '/onsite/quote', headers=ctx['headers'], json={
        'vehicleId': ident, 'returnDate': str(local_date(SimpleNamespace(app=ctx['app']), now()) + timedelta(days=9))})
    assert unavailable.status_code == 409 and unavailable.json()['errorCode'] == 'VEHICLE_UNAVAILABLE'
    blocked = action(ctx, second['reservationId'], 'APPROVE')
    assert blocked.json()['currentState'] == blocked.json()['data']['reservationStatus'] == 'REJECTED'
    assert blocked.json()['data']['rejectionReasonCode'] == 'VEHICLE_UNAVAILABLE'
    assert row(ctx, second['reservationId'])['reservation_status'] == 'REJECTED'
    assert admin_record(ctx, second['reservationId'])['vehicle']['vehicleId'] == ident
    assert any(n['event'] == 'RESERVATION_REJECTED' for n in ctx['fcm'].notifications)


def test_rejected_request_does_not_block_onsite(external):
    ctx = external
    ident = one_vehicle(ctx)
    rid = ctx['request_booking'](0, legacy=False)['reservationId']
    action(ctx, rid, 'REJECT')
    assert onsite(ctx, 1, ident)['vehicleId'] == ident
    assert admin_record(ctx, rid)['vehicle']['vehicleId'] == ident


def test_approval_conflict_rejects_instead_of_switching_to_unused_vehicle(external):
    ctx = external
    first = ctx['request_booking'](0, legacy=False)
    second = ctx['request_booking'](1, legacy=False)
    ident = row(ctx, first['reservationId'])['assigned_vehicle_id']
    assert row(ctx, second['reservationId'])['assigned_vehicle_id'] == ident
    action(ctx, first['reservationId'], 'APPROVE')
    rejected = action(ctx, second['reservationId'], 'APPROVE')
    assert rejected.json()['currentState'] == 'REJECTED'
    assert row(ctx, second['reservationId'])['assigned_vehicle_id'] == ident
    h = ctx['db'].table('MSP_RENTAL_HANDOVER')
    with ctx['engine'].connect() as conn:
        assert conn.execute(select(h).where(h.c.reservation_id == second['reservationId'])).first() is None


def test_pending_vehicle_link_does_not_block_untracked_rent(external):
    ctx = external
    ident = one_vehicle(ctx)
    onsite(ctx, 0, ident)
    table = ctx['tables']['MSP_RENTAL_VEHICLE']
    with ctx['engine'].connect() as conn:
        plate = conn.scalar(select(table.c.plate_number_full).where(table.c.vehicle_id == ident))
    response = ctx['client'].post('/nadreego/vehicle/untracked-rent', headers=ctx['admin'], json={
        'vehicleNumber': plate, 'action': 'START', 'endDate': str(local_date(SimpleNamespace(app=ctx['app']), now()) + timedelta(days=2)),
        'qrCode': ctx['qrs'][ident], 'clientRequestId': str(uuid.uuid4()), 'expectedStateVersion': 0})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize('status,code', [(503, 'AVAILABILITY_CHECK_TIMEOUT'), (409, 'RENTAL_STATE_INCONSISTENT')])
def test_transient_or_inconsistent_approval_error_does_not_reject_request(external, monkeypatch, status, code):
    ctx = external
    rid = ctx['request_booking'](0, legacy=False)['reservationId']
    def fail(*args, **kwargs):
        raise Problem(status, code)
    monkeypatch.setattr('app.rentals.compute_assignment', fail)
    response = action(ctx, rid, 'APPROVE', expected=status)
    assert response.json()['errorCode'] == code
    assert row(ctx, rid)['reservation_status'] == 'REQUESTED'
    assert not any(n['event'] == 'RESERVATION_REJECTED' for n in ctx['fcm'].notifications)


def test_same_vehicle_remains_bookable_for_non_overlapping_period(external):
    ctx = external
    ident = one_vehicle(ctx)
    first = ctx['request_booking'](0, legacy=False)
    action(ctx, first['reservationId'], 'APPROVE')
    later = ctx['request_booking'](1, offset=4, legacy=False)
    assert later['vehicleId'] == ident
    assert action(ctx, later['reservationId'], 'APPROVE').json()['currentState'] == 'APPROVED'
