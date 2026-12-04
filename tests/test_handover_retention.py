"""Disposable SQL and storage doubles; never delete real customer data."""
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from app.handover import SLOTS
from app.handover_retention import prefixes, run
from app.rental_schema import metadata
from test_handover_v2 import handover, external, pending_bookings, begin, claim, submit_form, video, command, start_rent


class Store:
    def __init__(self):
        self.calls = []
        self.fail = False

    def purge(self, paths):
        self.calls.append(paths)
        if self.fail:
            raise RuntimeError('partial object failure')


@pytest.fixture
def retention(setup):
    metadata.create_all(setup['engine'])
    at = datetime(2026, 12, 4, 4, 30)
    r, c, h = [setup['db'].table(n) for n in ('MSP_RESERVATION', 'MSP_RENTAL_CONTRACT', 'MSP_RENTAL_HANDOVER')]
    store = Store()

    def add(age=90, *, state='RETURNED', reservation_state='RETURNED', actual=True):
        rid, hid = str(uuid4()), str(uuid4())
        end = at - timedelta(days=age) if actual else None
        before = at - timedelta(days=180)
        row = dict(handover_id=hid, reservation_id=rid, uid_token='customer', spot_master_id='root',
            vehicle_id='bike', final_price=95, deposit_amount=20, start_date=before.date(), return_date=before.date(),
            handover_status='STARTED', created_at=before, updated_at=before)
        final, temp = prefixes(row)
        states = {}
        for index, (kind, (_, column)) in enumerate(SLOTS.items()):
            key = final + str(index) + '/file'
            row[column] = key
            states[kind] = {'status': 'READY', 'key': key, 'temporaryKey': temp + str(index) + '/file',
                'uploadId': str(index), 'contentType': 'video/mp4' if index == 0 else 'image/jpeg', 'sizeBytes': 4}
        row['media_state_json'] = states
        with setup['engine'].begin() as conn:
            conn.execute(r.insert().values(reservation_id=rid, uid_token='customer', spot_master_id='root', model_id='model',
                start_datetime=before, end_datetime=before + timedelta(days=2), reservation_status=reservation_state))
            conn.execute(c.insert().values(rental_contract_id='c-' + rid, reservation_id=rid, uid_token='customer', vehicle_id='bike',
                pickup_spot_master_id='root', actual_start_time=before, actual_end_time=end, planned_end_date=before.date(), contract_status=state, handover_id=hid))
            conn.execute(h.insert().values(**row))
        return hid
    return {**setup, 'at': at, 'storage': store, 'add': add, 'h': h, 'r': r, 'c': c}


def saved(ctx, hid):
    with ctx['engine'].connect() as conn:
        return dict(conn.execute(select(ctx['h']).where(ctx['h'].c.handover_id == hid)).mappings().one())


def apply(ctx, at=None):
    return run(ctx['db'], ctx['storage'], apply=True, at=at or ctx['at'])


def test_plan_is_sql_only_and_preserves_everything(retention):
    ctx = retention
    hid = ctx['add']()
    before = saved(ctx, hid)
    ctx['storage'].fail = True
    assert run(ctx['db'], ctx['storage'], at=ctx['at'])['eligibleHandovers'] == 1
    assert saved(ctx, hid) == before and not ctx['storage'].calls


@pytest.mark.parametrize('age,state,reservation_state,actual,expected', [
    (90, 'RETURNED', 'RETURNED', True, 1), (90 - 1 / 86400000000, 'RETURNED', 'RETURNED', True, 0),
    (91, 'RETURNED', 'RETURNED', True, 1), (100, 'RETURNED', 'RETURNED', False, 0),
    (100, 'ON_RENT', 'HANDED_OVER', True, 0), (100, 'OVERDUE', 'HANDED_OVER', False, 0),
    (100, 'CANCELED', 'CANCELED', True, 0), (100, 'RETURNED', 'EXPIRED', True, 0),
])
def test_same_actual_return_policy_as_chat(retention, age, state, reservation_state, actual, expected):
    ctx = retention
    ctx['add'](age, state=state, reservation_state=reservation_state, actual=actual)
    result = apply(ctx)
    assert result.get('deleted', 0) == expected
    assert len(ctx['storage'].calls) == expected


def test_90_day_removal_preserves_business_data_and_is_repeatable(retention):
    ctx = retention
    hid = ctx['add']()
    original = saved(ctx, hid)
    with ctx['engine'].connect() as conn:
        business = {t.name: conn.execute(select(t)).mappings().all() for t in (ctx['r'], ctx['c'])}
    result = apply(ctx)
    row = saved(ctx, hid)
    assert result['deleted'] == 1
    assert all(row[column] is None for _, column in SLOTS.values())
    assert all(row['media_state_json'][kind] == {'status': 'DELETED'} for kind in SLOTS)
    assert not any(word in str(row['media_state_json']) for word in ('temporaryKey', 'uploadId', 'handover-media/'))
    for key in original:
        if key != 'media_state_json' and key not in {c for _, c in SLOTS.values()}:
            assert row[key] == original[key]
    with ctx['engine'].connect() as conn:
        assert business == {t.name: conn.execute(select(t)).mappings().all() for t in (ctx['r'], ctx['c'])}
    assert apply(ctx)['eligibleHandovers'] == 0
    assert len(ctx['storage'].calls) == 1


def test_partial_failure_is_retried_without_false_completion(retention):
    ctx = retention
    hid = ctx['add'](121)
    before = saved(ctx, hid)
    ctx['storage'].fail = True
    result = apply(ctx)
    assert result['failed'] == 1 and result['deleted'] == 0
    assert saved(ctx, hid) == before
    ctx['storage'].fail = False
    assert apply(ctx)['deleted'] == 1


@pytest.mark.parametrize('field,value', [('uid_token', 'other'), ('spot_master_id', 'other')])
def test_cross_customer_or_shop_handover_is_never_deleted(retention, field, value):
    ctx = retention
    hid = ctx['add']()
    with ctx['engine'].begin() as conn:
        conn.execute(update(ctx['h']).where(ctx['h'].c.handover_id == hid).values(**{field: value}))
    assert apply(ctx)['eligibleHandovers'] == 0
    assert not ctx['storage'].calls


def test_expired_contract_does_not_make_other_rentals_eligible(retention):
    ctx = retention
    expired = ctx['add'](91)
    fresh = ctx['add'](1)
    ongoing = ctx['add'](100, state='ON_RENT', reservation_state='HANDED_OVER')
    unrelated = {hid: saved(ctx, hid) for hid in (fresh, ongoing)}
    result = apply(ctx)
    assert result['eligibleHandovers'] == result['deleted'] == 1
    assert ctx['storage'].calls == [prefixes(saved(ctx, expired))]
    assert all(saved(ctx, hid) == before for hid, before in unrelated.items())


@pytest.mark.parametrize('field,value', [('uid_token', 'other'), ('pickup_spot_master_id', 'other')])
def test_contract_identity_must_match_reservation(retention, field, value):
    ctx = retention
    hid = ctx['add']()
    before = saved(ctx, hid)
    with ctx['engine'].begin() as conn:
        conn.execute(update(ctx['c']).values(**{field: value}))
    assert apply(ctx)['eligibleHandovers'] == 0
    assert saved(ctx, hid) == before and not ctx['storage'].calls


def test_old_canceled_preparations_are_deleted_with_the_returned_reservation(retention):
    ctx = retention
    hid = ctx['add']()
    row = saved(ctx, hid)
    old = {**row, 'handover_id': str(uuid4()), 'handover_status': 'CANCELED'}
    old.pop('active_reservation_id')
    final, temporary = prefixes(old)
    old.update(media_state_json={}, **{column: final + 'old-file' for _, column in SLOTS.values()})
    with ctx['engine'].begin() as conn:
        conn.execute(ctx['h'].insert().values(**old))
    assert apply(ctx)['deleted'] == 2


@pytest.mark.parametrize('bad_key', ['models/keep.jpg', 'handover-media/other/h/file.jpg', 'handover-upload-tmp/../escape'])
def test_out_of_scope_reference_stops_deletion(retention, bad_key):
    ctx = retention
    hid = ctx['add']()
    with ctx['engine'].begin() as conn:
        conn.execute(update(ctx['h']).where(ctx['h'].c.handover_id == hid).values(extra_photo_key=bad_key))
    assert apply(ctx)['failed'] == 1 and not ctx['storage'].calls


def test_candidate_is_rechecked_under_lock(retention, monkeypatch):
    from app import handover_retention
    ctx = retention
    ctx['add']()
    real_session = handover_retention.Session
    def session(engine):
        with engine.begin() as conn:
            conn.execute(update(ctx['c']).values(actual_end_time=ctx['at'] - timedelta(days=1)))
        return real_session(engine)
    monkeypatch.setattr(handover_retention, 'Session', session)
    assert apply(ctx)['changed'] == 1
    assert not ctx['storage'].calls


def test_expired_media_api_returns_no_urls_and_preserves_form(handover):
    ctx = handover
    begin(ctx); claim(ctx); submit_form(ctx); video(ctx)
    assert command(ctx, '/signature/complete').status_code == 200
    assert command(ctx, '/review', {'action': 'CONFIRM'}, admin=True).status_code == 200
    assert start_rent(ctx).status_code == 200
    reservation = ctx['tables']['MSP_RESERVATION']
    with ctx['engine'].connect() as conn:
        vehicle = conn.scalar(select(reservation.c.assigned_vehicle_id).where(reservation.c.reservation_id == ctx['rid']))
    response = ctx['client'].post('/nadreego/vehicle/return', headers=ctx['admin'], json={'qrCode': ctx['qrs'][vehicle]})
    assert response.status_code == 200, response.text
    c = ctx['tables']['MSP_RENTAL_CONTRACT']
    with ctx['engine'].connect() as conn:
        ended = conn.scalar(select(c.c.actual_end_time).where(c.c.reservation_id == ctx['rid']))
    result = run(ctx['db'], Store(), apply=True, at=ended + timedelta(days=90))
    assert result['deleted'] == 1
    for path, headers in [('/api/v1/nadree/rental/handovers/', ctx['headers']), ('/nadreego/handovers/', ctx['admin'])]:
        media = ctx['client'].get(path + ctx['hid'] + '/media', headers=headers)
        assert media.status_code == 200 and media.json()['items'] == []
        detail = ctx['client'].get(path + ctx['hid'], headers=headers).json()['item']
        assert detail['finalPrice'] == 25
        assert all(slot['status'] == 'DELETED' for slot in detail['media'].values())
