"""Backfill verified stored assignments, without changing permissions or old history."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.admin_spot_history import history_table, record_assignment
from app.config import Settings
from app.db import Database
from app.security import now


def utc_naive(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def build_plan(admins, spots, scopes, histories, *, at):
    """Use scope permissions and actual grant times, rather than inferring access.

    Do not infer assignment from account creation/login/profile changes, or
    reconstruct assignments that have already been explicitly closed.
    """
    at = utc_naive(at)
    admin_ids = {row["admin_id"] for row in admins}
    spot_ids = {row["spot_master_id"] for row in spots}
    open_keys = Counter((row["admin_id"], row["spot_master_id"], row["access_type"])
                        for row in histories if row["released_at"] is None)
    closed_keys = {(row["admin_id"], row["spot_master_id"], row["access_type"])
                   for row in histories if row["released_at"] is not None}
    candidates, invalid_scopes = {}, 0
    for row in scopes:
        if (row["admin_id"] not in admin_ids or row["spot_master_id"] not in spot_ids
                or not row.get("access_type") or len(row["access_type"]) > 20):
            invalid_scopes += 1
            continue
        key = row["admin_id"], row["spot_master_id"], row["access_type"]
        known = row.get("granted_at") is not None
        candidate = dict(admin_id=key[0], spot_master_id=key[1], access_type=key[2],
            assigned_at=utc_naive(row["granted_at"]) if known else at,
            assigned_by=row.get("granted_by") if row.get("granted_by") in admin_ids else None,
            source="scope", timeSource="scope.granted_at" if known else "backfill_observed_at")
        previous = candidates.get(key)
        if previous is None or (known and (previous["timeSource"] == "backfill_observed_at"
                                          or candidate["assigned_at"] < previous["assigned_at"])):
            candidates[key] = candidate
    invalid_primary = 0
    primary_without_scope = 0
    assigned_pairs = {(key[0], key[1]) for key in candidates}
    for row in admins:
        ident = row.get("primary_spot_master_id")
        if ident is None:
            continue
        if ident not in spot_ids:
            invalid_primary += 1
            continue
        if (row["admin_id"], ident) not in assigned_pairs:
            # A primary reference alone does not establish manage/accident/read
            # permission. Keep it for review; never manufacture a manage grant.
            primary_without_scope += 1
    closed_conflicts = sum(key not in open_keys and key in closed_keys for key in candidates)
    future_grants = sum(key not in open_keys and key not in closed_keys and row["assigned_at"] > at
                        for key, row in candidates.items())
    rows = [row for key, row in sorted(candidates.items())
            if key not in open_keys and key not in closed_keys and row["assigned_at"] <= at]
    return {"rows": rows, "summary": {
        "historyRows": len(histories), "openHistoryRows": sum(open_keys.values()),
        "duplicateOpenHistoryKeys": sum(count > 1 for count in open_keys.values()),
        "storedConnectionKeys": len(candidates), "alreadyRecordedKeys": len(set(candidates) & set(open_keys)),
        "insertCount": len(rows), "fromScope": sum(row["source"] == "scope" for row in rows),
        "fromPrimaryOnly": sum(row["source"] == "primary_spot_master_id" for row in rows),
        "knownGrantTimeCount": sum(row["timeSource"] == "scope.granted_at" for row in rows),
        "observationTimeCount": sum(row["timeSource"] == "backfill_observed_at" for row in rows),
        "skippedInvalidScopeRows": invalid_scopes, "skippedInvalidPrimaryRows": invalid_primary,
        "skippedPrimaryWithoutScope": primary_without_scope,
        "skippedClosedHistoryConflicts": closed_conflicts, "skippedFutureGrants": future_grants}}


def snapshot(db, session, *, lock=False):
    admins, spots, scopes = (db.table(name) for name in ("MSP_ADMIN", "MSP_SPOT_MASTER", "MSP_ADMIN_SPOT_SCOPE"))
    history = history_table(db)
    queries = {
        "admins": select(admins.c.admin_id, admins.c.primary_spot_master_id).order_by(admins.c.admin_id),
        "spots": select(spots.c.spot_master_id).order_by(spots.c.spot_master_id),
        "scopes": select(scopes).order_by(scopes.c.admin_id, scopes.c.spot_master_id, scopes.c.access_type),
        "histories": select(history).order_by(history.c.history_id)}
    # Membership writers serialize on their administrator. Avoid locking the
    # entire shared organization tree in an inverse order to normal APIs.
    return {name: [dict(row) for row in session.execute(query.with_for_update() if lock and name == "admins" else query).mappings()]
            for name, query in queries.items()}


def save_backup(directory, database, data, plan, at):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder = Path(tempfile.mkdtemp(prefix="admin-spot-history-", dir=directory))
    path = folder / "before.private.json"
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as file:
        json.dump({"database": database, "capturedAtUtc": at.isoformat(), "snapshot": data, "plan": plan},
                  file, default=lambda value: value.isoformat(), ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
    return folder


def execute(db, *, apply=False, confirm_database=None, backup_directory=None):
    with db.engine.connect() as connection:
        mysql = connection.dialect.name == "mysql"
        if not apply and mysql:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        database = connection.scalar(text("SELECT DATABASE()")) if mysql else "isolated-sqlite"
        if apply and (not confirm_database or confirm_database != database or not backup_directory):
            raise ValueError("Apply requires the exact database name and a private backup directory")
        advisory = False
        if apply and mysql:
            advisory = connection.scalar(text("SELECT GET_LOCK('nadree:admin-spot-history-backfill', 0)")) == 1
            if not advisory:
                raise ValueError("Another administrator history backfill is running")
        # Finish metadata/advisory queries before the explicitly owned transaction.
        if apply:
            connection.commit()
        try:
            with Session(connection) as session, session.begin():
                data = snapshot(db, session, lock=apply)
                at = now()
                plan = build_plan(**data, at=at)
                result = {"database": database, "mode": "apply" if apply else "plan", "observedAtUtc": at.isoformat(), **plan["summary"]}
                if not apply:
                    return result
                if plan["summary"]["duplicateOpenHistoryKeys"]:
                    raise ValueError("Existing duplicate open history must be reviewed before applying")
                folder = save_backup(backup_directory, database, data, plan, at)
                inserted = []
                for row in plan["rows"]:
                    if record_assignment(db, session, **{key: value for key, value in row.items()
                            if key not in {"source", "timeSource"}}):
                        inserted.append(row)
                after = snapshot(db, session)
                old = {row["history_id"]: row for row in data["histories"]}
                after_history = {row["history_id"]: row for row in after["histories"]}
                assert all(after_history.get(ident) == row for ident, row in old.items())
                assert len(after["histories"]) == len(old) + len(inserted)
                assert all(after[name] == data[name] for name in ("admins", "spots", "scopes"))
                remaining = build_plan(**after, at=at)["summary"]["insertCount"]
                assert remaining == 0
                result.update(insertedCount=len(inserted), remainingInsertCount=remaining, existingHistoryPreserved=True,
                              storedConnectionsPreserved=True, backupDirectory=str(folder))
                manifest = {"database": database, "preparedAtUtc": at.isoformat(),
                    "insertedHistoryIds": sorted(set(after_history) - set(old)),
                    "insertedRows": [row for row in after["histories"] if row["history_id"] not in old],
                    "note": "Prepared inside the SQL transaction; verify committed rows before any manual rollback."}
                with os.fdopen(os.open(folder / "added-rows.private.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as file:
                    json.dump(manifest, file, default=lambda value: value.isoformat(), ensure_ascii=False)
                    file.flush()
                    os.fsync(file.fileno())
            return result
        finally:
            if advisory:
                connection.execute(text("SELECT RELEASE_LOCK('nadree:admin-spot-history-backfill')"))
                connection.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-database")
    parser.add_argument("--backup-directory")
    args = parser.parse_args()
    db = Database(Settings().database_url.get_secret_value())
    try:
        print(json.dumps(execute(db, apply=args.apply, confirm_database=args.confirm_database,
                                 backup_directory=args.backup_directory), ensure_ascii=False))
    finally:
        db.engine.dispose()


if __name__ == "__main__":
    main()
