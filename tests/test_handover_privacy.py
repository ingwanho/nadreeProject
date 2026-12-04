"""Policy clocks, expired reads, private copies, and bounded media URLs."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update

from app.handover_privacy import PRIVATE_COLUMNS
from app.handover_retention import run
from test_handover_retention import retention, saved
from test_customer_privacy import privacy, handover, external, pending_bookings


def test_private_form_and_copies_are_erased_without_touching_profile(retention):
    ctx = retention
    hid = ctx['add']()
    users = ctx['db'].table('MSP_RENTAL_USER')
    with ctx['engine'].begin() as conn:
        conn.execute(users.insert().values(uid_token='customer', passport_number_enc='profile-original', sns_info='{}'))
        conn.execute(update(ctx['h']).where(ctx['h'].c.handover_id == hid).values(
            **{field: 'synthetic-ciphertext' for field in PRIVATE_COLUMNS}))
        conn.execute(update(ctx['r']).values(delivery_start_address='old hotel',
            required_criteria_json={'quote': {'totalPrice': 95}, 'pickupLocation': 'old hotel'}))
        before_profile = dict(conn.execute(select(users).where(users.c.uid_token == 'customer')).mappings().one())
    result = run(ctx['db'], ctx['storage'], apply=True, at=ctx['at'])
    assert result['deleted'] == 1
    assert all(saved(ctx, hid)[field] is None for field in PRIVATE_COLUMNS)
    with ctx['engine'].connect() as conn:
        row = conn.execute(select(ctx['r'])).mappings().one()
        assert dict(conn.execute(select(users).where(users.c.uid_token == 'customer')).mappings().one()) == before_profile
    assert row['delivery_start_address'] is None and row['required_criteria_json'] == {'quote': {'totalPrice': 95}}


def test_cancellation_without_contract_uses_first_terminal_event(retention):
    ctx = retention
    hid = ctx['add'](reservation_state='CANCELED', actual=False)
    row = saved(ctx, hid)
    history = ctx['db'].table('MSP_RESERVATION_HISTORY')
    with ctx['engine'].begin() as conn:
        conn.execute(delete(ctx['c']))
        for age in (90, 1):
            conn.execute(history.insert().values(reservation_id=row['reservation_id'], event_type='CANCELED',
                new_reservation_status='CANCELED', created_at=ctx['at'] - timedelta(days=age)))
    assert run(ctx['db'], ctx['storage'], apply=True, at=ctx['at'])['deleted'] == 1
    assert saved(ctx, hid)['media_state_json']['_retention']['expiresAt'] == ctx['at'].isoformat() + 'Z'


def closed(ctx, monkeypatch, remaining=0):
    at = datetime(2027, 3, 4, 1, 2, 3)
    c, r = [ctx['db'].table(n) for n in ('MSP_RENTAL_CONTRACT', 'MSP_RESERVATION')]
    with ctx['engine'].begin() as conn:
        conn.execute(update(c).where(c.c.reservation_id == ctx['rid']).values(contract_status='RETURNED',
            actual_end_time=at - timedelta(days=90) + timedelta(seconds=remaining)))
        conn.execute(update(r).where(r.c.reservation_id == ctx['rid']).values(reservation_status='RETURNED'))
    monkeypatch.setattr('app.handover.now', lambda: at)
    return at


def test_expired_reads_are_blocked_before_the_storage_batch(privacy, monkeypatch):
    ctx = privacy
    closed(ctx, monkeypatch)
    for prefix, headers in [('/api/v1/nadree/rental/handovers/', ctx['headers']), ('/nadreego/handovers/', ctx['admin'])]:
        detail = ctx['client'].get(prefix + ctx['hid'], headers=headers)
        assert detail.status_code == 200, detail.text
        value = detail.json()['item']
        assert value['personalDataStatus'] == 'EXPIRED' and value['form'] is None and value['pendingChange'] is None
        media = ctx['client'].get(prefix + ctx['hid'] + '/media', headers=headers)
        assert media.status_code == 200 and media.json()['items'] == []
        assert media.json()['personalDataStatus'] == 'EXPIRED'
    addresses = ctx['client'].get('/api/v1/nadree/user/accommodation-history', headers=ctx['headers'])
    assert addresses.status_code == 200 and addresses.json()['items'] == []


def test_signed_url_lifetime_never_exceeds_remaining_retention(privacy, monkeypatch):
    ctx = privacy
    at = closed(ctx, monkeypatch, remaining=30)
    calls = []
    monkeypatch.setattr(ctx['app'].state.handover_media, 'url', lambda key, ttl=None: calls.append(ttl) or 'https://example.invalid/media')
    response = ctx['client'].get('/api/v1/nadree/rental/handovers/' + ctx['hid'] + '/media', headers=ctx['headers'])
    assert response.status_code == 200, response.text
    assert calls and all(value == 30 for value in calls)
    for item in response.json()['items']:
        assert datetime.fromisoformat(item['expiresAt']) <= (at + timedelta(seconds=30)).replace(tzinfo=timezone.utc)
