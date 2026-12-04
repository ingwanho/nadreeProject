"""Disposable customer erasure, orphan upload retries, and rejoining isolation."""
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, update

from account_deletion_helpers import MemoryDeletionStore
from app.customer_privacy import process
from app.security import now
from test_handover_v2 import handover, external, pending_bookings, begin, claim, submit_form, video, command, start_rent


class Media:
    def __init__(self):
        self.calls, self.fail = [], False

    def purge(self, paths):
        self.calls.append(paths)
        if self.fail:
            raise RuntimeError('synthetic partial deletion')

    def close(self):
        pass


@pytest.fixture
def privacy(handover, monkeypatch):
    ctx = handover
    ctx['app'].state.deletions = MemoryDeletionStore()
    ctx['media_deletion'] = Media()
    monkeypatch.setattr('app.customer_privacy.Storage', lambda settings: ctx['media_deletion'])
    begin(ctx); claim(ctx); submit_form(ctx); video(ctx)
    assert command(ctx, '/signature/complete').status_code == 200
    assert command(ctx, '/review', {'action': 'CONFIRM'}, admin=True).status_code == 200
    assert start_rent(ctx).status_code == 200
    h = ctx['db'].table('MSP_RENTAL_HANDOVER')
    with ctx['engine'].begin() as conn:
        row = conn.execute(select(h).where(h.c.handover_id == ctx['hid'])).mappings().one()
        states = dict(row['media_state_json'])
        for slot in states.values():
            slot['expiresAt'] = (now() - timedelta(seconds=1)).isoformat()
        conn.execute(update(h).where(h.c.handover_id == ctx['hid']).values(media_state_json=states))
    return ctx


def erase(ctx):
    return ctx['client'].delete('/api/v1/nadree/user/account', headers=ctx['headers'])


def test_withdrawal_preserves_operations_and_detaches_owner(privacy):
    ctx = privacy
    r, c, h = [ctx['db'].table(n) for n in ('MSP_RESERVATION', 'MSP_RENTAL_CONTRACT', 'MSP_RENTAL_HANDOVER')]
    with ctx['engine'].connect() as conn:
        vehicle = conn.scalar(select(c.c.vehicle_id).where(c.c.reservation_id == ctx['rid']))
    assert ctx['client'].post('/nadreego/vehicle/return', headers=ctx['admin'],
        json={'qrCode': ctx['qrs'][vehicle]}).status_code == 200
    response = erase(ctx)
    assert response.status_code == 200, response.text
    with ctx['engine'].connect() as conn:
        reservation = conn.execute(select(r).where(r.c.reservation_id == ctx['rid'])).mappings().one()
        contract = conn.execute(select(c).where(c.c.reservation_id == ctx['rid'])).mappings().one()
        form = conn.execute(select(h).where(h.c.handover_id == ctx['hid'])).mappings().one()
    assert reservation['uid_token'] is contract['uid_token'] is form['uid_token'] is None
    assert reservation['reservation_status'] == contract['contract_status'] == 'RETURNED'
    assert contract['actual_end_time'].replace(tzinfo=timezone.utc).astimezone(ZoneInfo(ctx['settings'].business_timezone)).time().isoformat() == '00:00:00'
    assert form['passport_number_enc'] is form['sns_snapshot_enc'] is form['video_key'] is None
    assert form['final_price'] == 25 and form['deposit_amount'] == 0
    assert ctx['client'].get('/api/v1/nadree/user/profile', headers=ctx['headers']).status_code == 401
    assert not ctx['app'].state.deletions.rows
    assert len(ctx['media_deletion'].calls) == 1  # Upload authorization already expired.
    detail = ctx['client'].get('/nadreego/handovers/' + ctx['hid'], headers=ctx['admin'])
    assert detail.status_code == 200, detail.text
    assert detail.json()['item']['form'] is None


def test_failed_s3_cleanup_is_durable_and_retried(privacy):
    ctx = privacy
    ctx['media_deletion'].fail = True
    assert erase(ctx).status_code == 200
    store = ctx['app'].state.deletions
    row = next(iter(store.pending()))
    assert row['steps']['sql'] and row['steps']['chat'] and row['steps']['auth']
    assert ctx['client'].get('/api/v1/nadree/user/profile', headers=ctx['headers']).status_code == 401
    ctx['media_deletion'].fail = False
    assert process(ctx['db'], ctx['settings'], store, ctx['app'].state.chat,
        ctx['app'].state.customer_auth, row, media=ctx['media_deletion'])
    assert not store.rows


def test_same_uid_rejoin_never_recovers_old_bookings(privacy, monkeypatch):
    ctx = privacy
    r = ctx['db'].table('MSP_RESERVATION')
    with ctx['engine'].connect() as conn:
        uid = conn.scalar(select(r.c.uid_token).where(r.c.reservation_id == ctx['rid']))
    assert erase(ctx).status_code == 200
    users = ctx['db'].table('MSP_RENTAL_USER')
    with ctx['engine'].connect() as conn:
        deleted_at = conn.scalar(select(users.c.account_deleted_at).where(users.c.uid_token == uid))
    authenticated_at = deleted_at + timedelta(seconds=2)
    monkeypatch.setattr('app.customer_rentals.now', lambda: authenticated_at)
    monkeypatch.setattr(ctx['app'].state.customer_auth, 'verify_uid', lambda uid, token: {
        'uid': uid, 'auth_time': int(authenticated_at.replace(tzinfo=timezone.utc).timestamp())})
    joined = ctx['client'].post('/api/v1/nadree/user/login', json={'UID': uid})
    assert joined.status_code == 200, joined.text
    assert joined.json()['isNewUser'] is True and joined.json()['user']['ongoingRequests'] == []
    assert joined.json()['user']['passportNumber'] is None
    headers = {'Authorization': 'Bearer ' + joined.json()['accessToken']}
    for section in ('ongoing', 'completed'):
        response = ctx['client'].get('/api/v1/nadree/rental/' + section, headers=headers)
        assert response.status_code == 200 and response.json()['items'] == []


def test_late_upload_window_keeps_job_until_final_sweep(privacy, monkeypatch):
    ctx = privacy
    h = ctx['db'].table('MSP_RENTAL_HANDOVER')
    deadline = now() + timedelta(minutes=10)
    with ctx['engine'].begin() as conn:
        row = conn.execute(select(h).where(h.c.handover_id == ctx['hid'])).mappings().one()
        states = dict(row['media_state_json'])
        states['VEHICLE_VIDEO']['expiresAt'] = deadline.isoformat()
        conn.execute(update(h).where(h.c.handover_id == ctx['hid']).values(media_state_json=states))
    assert erase(ctx).status_code == 200
    store = ctx['app'].state.deletions
    row = next(iter(store.pending()))
    assert row['steps']['media'] and len(ctx['media_deletion'].calls) == 1
    monkeypatch.setattr('app.security.now', lambda: deadline + timedelta(seconds=1))
    assert process(ctx['db'], ctx['settings'], store, ctx['app'].state.chat,
        ctx['app'].state.customer_auth, row, media=ctx['media_deletion'])
    assert len(ctx['media_deletion'].calls) == 2 and not store.rows


def test_auth_failure_does_not_block_media_erasure(privacy, monkeypatch):
    ctx = privacy
    def fail(uid):
        raise RuntimeError('synthetic Auth outage')
    monkeypatch.setattr(ctx['app'].state.customer_auth, 'delete_uid', fail)
    assert erase(ctx).status_code == 200
    store = ctx['app'].state.deletions
    row = next(iter(store.pending()))
    assert row['steps']['chat'] and row['steps']['media'] and not row['steps'].get('auth')
    assert len(ctx['media_deletion'].calls) == 1
    monkeypatch.setattr(ctx['app'].state.customer_auth, 'delete_uid', lambda uid: True)
    assert process(ctx['db'], ctx['settings'], store, ctx['app'].state.chat, ctx['app'].state.customer_auth, row, media=ctx['media_deletion'])
    assert len(ctx['media_deletion'].calls) == 1 and not store.rows


def test_ongoing_work_keeps_time_until_return_then_minimizes_dates(privacy, monkeypatch):
    from app.customer_privacy import minimize_completed
    ctx = privacy
    c = ctx['db'].table('MSP_RENTAL_CONTRACT')
    with ctx['engine'].connect() as conn:
        before = conn.execute(select(c).where(c.c.reservation_id == ctx['rid'])).mappings().one()
    assert erase(ctx).status_code == 200
    with ctx['engine'].connect() as conn:
        active = conn.execute(select(c).where(c.c.reservation_id == ctx['rid'])).mappings().one()
    assert active['contract_status'] == 'ON_RENT' and active['actual_start_time'] == before['actual_start_time']
    return_at = (before['actual_start_time'] + timedelta(days=1)).replace(hour=17, minute=30)
    monkeypatch.setattr('app.rentals.now', lambda: return_at)
    response = ctx['client'].post('/nadreego/vehicle/return', headers=ctx['admin'], json={'qrCode': ctx['qrs'][before['vehicle_id']]})
    assert response.status_code == 200, response.text
    minimize_completed(ctx['db'], ctx['settings'].business_timezone)
    with ctx['engine'].connect() as conn:
        ended = conn.execute(select(c).where(c.c.reservation_id == ctx['rid'])).mappings().one()
    local = ended['actual_end_time'].replace(tzinfo=timezone.utc).astimezone(ZoneInfo(ctx['settings'].business_timezone))
    original = return_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(ctx['settings'].business_timezone))
    assert ended['contract_status'] == 'RETURNED' and local.time().isoformat() == '00:00:00'
    assert local.date() == original.date()


def test_disabling_chat_does_not_skip_existing_customer_chat_erasure(privacy, monkeypatch):
    from pydantic import SecretStr
    from test_chat_retention import PurgeStore
    ctx = privacy
    r = ctx['db'].table('MSP_RESERVATION')
    with ctx['engine'].connect() as conn:
        uid = conn.scalar(select(r.c.uid_token).where(r.c.reservation_id == ctx['rid']))
    chat_store = PurgeStore()
    chat_store.ref('chatRoomAccess/old-room').set({'customerUid': uid, 'shopId': 'root', 'bookingId': ctx['rid']})
    ctx['settings'].fcm_project_id = 'synthetic-project'
    ctx['settings'].fcm_client_email = 'synthetic@example.invalid'
    ctx['settings'].fcm_private_key = SecretStr('synthetic-placeholder-not-a-real-key')
    assert ctx['settings'].fcm_chat_enabled is False
    calls = []
    monkeypatch.setattr(ctx['app'].state.chat, 'revoke', lambda uid, **kw: calls.append(kw.get('erasure')))
    monkeypatch.setattr(ctx['app'].state.chat, 'store', lambda **kw: chat_store)
    monkeypatch.setattr(ctx['app'].state.customer_auth, 'delete_uid', lambda uid: True)
    assert erase(ctx).status_code == 200
    assert calls == [True] and 'chatRoomAccess/old-room' not in chat_store.data
    assert not ctx['app'].state.deletions.rows
