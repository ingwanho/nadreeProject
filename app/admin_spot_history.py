"""Shared administrator/branch assignments, recorded with their owning transaction."""
from sqlalchemy import select, update

from app.errors import Problem
from app.security import now

TABLE = "MSP_ADMIN_SPOT_HISTORY"
COLUMNS = "history_id admin_id spot_master_id access_type assigned_at assigned_by released_at released_by".split()


def history_table(db):
    table = db.table(TABLE)
    if not set(COLUMNS).issubset(table.c.keys()):
        raise Problem(503, "SCHEMA_MAPPING_REQUIRED")
    return table


def _lock_admin(db, session, admin_id):
    admins = db.table("MSP_ADMIN")
    if session.scalar(select(admins.c.admin_id).where(admins.c.admin_id == admin_id).with_for_update()) is None:
        raise Problem(404, "ADMIN_NOT_FOUND")


def record_assignment(db, session, admin_id, spot_master_id, *, access_type="manage", assigned_at=None, assigned_by=None):
    """Keep one open record per assignment; a later reassignment gets a new row.

    Lock the shared administrator row even when no history exists yet. Nadree
    membership writers use this same lock; the shared table has no unique-open
    constraint, so callers outside this service must coordinate the same way.
    """
    _lock_admin(db, session, admin_id)
    spots = db.table("MSP_SPOT_MASTER")
    if session.scalar(select(spots.c.spot_master_id).where(spots.c.spot_master_id == spot_master_id)) is None:
        raise Problem(404, "SPOT_NOT_FOUND")
    table = history_table(db)
    existing = session.scalar(select(table.c.history_id).where(table.c.admin_id == admin_id,
        table.c.spot_master_id == spot_master_id, table.c.access_type == access_type,
        table.c.released_at.is_(None)).with_for_update().limit(1))
    if existing is not None:
        return False
    session.execute(table.insert().values(admin_id=admin_id, spot_master_id=spot_master_id,
        access_type=access_type, assigned_at=assigned_at if assigned_at is not None else now(),
        assigned_by=assigned_by, released_at=None, released_by=None))
    return True


def release_assignments(db, session, admin_id, *, released_at=None, released_by=None):
    """Close assignments only when their actual shared membership is removed.

    Removing a rental role alone leaves shared scopes in place and must not
    close this history. Closed audit rows and other administrators are retained.
    """
    _lock_admin(db, session, admin_id)
    table = history_table(db)
    result = session.execute(update(table).where(table.c.admin_id == admin_id,
        table.c.released_at.is_(None)).values(released_at=released_at if released_at is not None else now(),
                                             released_by=released_by))
    return result.rowcount
