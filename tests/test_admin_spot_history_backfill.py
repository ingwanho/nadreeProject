from datetime import datetime, timedelta
import json

import pytest
from sqlalchemy import select

from app.admin_spot_history_backfill import build_plan, execute

AT = datetime(2026, 12, 14, 8)
GRANT = AT - timedelta(days=30)


def data():
    return dict(admins=[{'admin_id': 'a', 'primary_spot_master_id': 'root'},
                        {'admin_id': 'b', 'primary_spot_master_id': 'child'}],
        spots=[{'spot_master_id': 'root'}, {'spot_master_id': 'child'}],
        scopes=[dict(admin_id='a', spot_master_id='root', access_type='manage', granted_at=GRANT, granted_by='b')],
        histories=[])


def test_plan_uses_actual_grant_time_and_observation_time_without_inventing_actor():
    source = data()
    source['scopes'].append(dict(admin_id='b', spot_master_id='child', access_type='manage', granted_at=None))
    plan = build_plan(**source, at=AT)
    assert plan['summary']['insertCount'] == 2
    first, second = plan['rows']
    assert first['assigned_at'] == GRANT and first['assigned_by'] == 'b'
    assert first['timeSource'] == 'scope.granted_at'
    assert second['assigned_at'] == AT and second['assigned_by'] is None
    assert second['timeSource'] == 'backfill_observed_at'


def test_plan_preserves_open_and_closed_history_and_deduplicates_sources():
    source = data()
    source['scopes'].append(dict(admin_id='b', spot_master_id='child', access_type='manage', granted_at=GRANT))
    source['scopes'] *= 2
    source['histories'] = [dict(admin_id='a', spot_master_id='root', access_type='manage', released_at=None),
                           dict(admin_id='b', spot_master_id='child', access_type='manage', released_at=GRANT)]
    plan = build_plan(**source, at=AT)
    assert plan['rows'] == []
    assert plan['summary']['alreadyRecordedKeys'] == 1
    assert plan['summary']['skippedClosedHistoryConflicts'] == 1


def test_primary_reference_never_invents_manage_permission():
    source = data()
    source['scopes'][0]['access_type'] = 'read'
    plan = build_plan(**source, at=AT)
    assert plan['summary']['skippedPrimaryWithoutScope'] == 1
    assert len(plan['rows']) == 1
    assert plan['rows'][0]['access_type'] == 'read'


def test_plan_skips_orphans_and_future_grants_and_preserves_access_type():
    source = data()
    source['scopes'] += [dict(admin_id='missing', spot_master_id='root', access_type='manage'),
        dict(admin_id='a', spot_master_id='missing', access_type='manage'),
        dict(admin_id='a', spot_master_id='child', access_type='accident', granted_at=AT + timedelta(days=1)),
        dict(admin_id='a', spot_master_id='child', access_type='read', granted_at=GRANT, granted_by='missing')]
    plan = build_plan(**source, at=AT)
    assert plan['summary']['skippedInvalidScopeRows'] == 2
    assert plan['summary']['skippedFutureGrants'] == 1
    reader = next(row for row in plan['rows'] if row['access_type'] == 'read')
    assert reader['assigned_by'] is None
    assert reader['assigned_at'] == GRANT


def test_default_plan_is_read_only_and_apply_is_backed_up_and_idempotent(setup, tmp_path):
    db = setup['db']
    history = db.table('MSP_ADMIN_SPOT_HISTORY')
    before = execute(db)
    assert before['mode'] == 'plan' and before['insertCount'] == 4
    with setup['engine'].connect() as connection:
        assert connection.execute(select(history)).all() == []
    applied = execute(db, apply=True, confirm_database='isolated-sqlite', backup_directory=tmp_path)
    assert applied['insertedCount'] == 4 and applied['remainingInsertCount'] == 0
    assert applied['existingHistoryPreserved'] and applied['storedConnectionsPreserved']
    from pathlib import Path
    folder = Path(applied['backupDirectory'])
    saved = folder / 'before.private.json'
    assert folder.stat().st_mode & 0o777 == 0o700
    assert saved.stat().st_mode & 0o777 == 0o600
    backup = json.loads(saved.read_text())
    assert backup['snapshot']['histories'] == []
    assert 'password_hash' not in saved.read_text() and 'email' not in saved.read_text()
    again = execute(db, apply=True, confirm_database='isolated-sqlite', backup_directory=tmp_path)
    assert again['insertedCount'] == 0
    assert execute(db)['insertCount'] == 0


@pytest.mark.parametrize('confirmation,backup', [(None, True), ('wrong-database', True), ('isolated-sqlite', False)])
def test_apply_requires_exact_database_and_private_backup(setup, tmp_path, confirmation, backup):
    with pytest.raises(ValueError):
        execute(setup['db'], apply=True, confirm_database=confirmation,
                backup_directory=tmp_path if backup else None)


def test_partial_failure_rolls_back_all_inserted_history(setup, tmp_path, monkeypatch):
    import app.admin_spot_history_backfill as module
    original = module.record_assignment
    calls = []
    def fail_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError('Synthetic failure')
        return original(*args, **kwargs)
    monkeypatch.setattr(module, 'record_assignment', fail_second)
    with pytest.raises(RuntimeError):
        execute(setup['db'], apply=True, confirm_database='isolated-sqlite', backup_directory=tmp_path)
    with setup['engine'].connect() as connection:
        assert connection.execute(select(setup['db'].table('MSP_ADMIN_SPOT_HISTORY'))).all() == []
