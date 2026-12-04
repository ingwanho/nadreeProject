"""Delete handover private data and S3 media 90 days after a proven ending."""
import argparse
import json
import logging
from collections import Counter

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import Session

from app.handover_privacy import PRIVATE_COLUMNS, RETENTION, closure, scrub_booking
from app.config import Settings
from app.db import Database
from app.handover import SLOTS
from app.handover_media import HandoverMedia
from app.security import now

logger = logging.getLogger(__name__)


def prefixes(row):
    spot, ident = row['spot_master_id'], row['handover_id']
    if any(not value or value in ('.', '..') or '/' in value or '\\' in value for value in (spot, ident)):
        raise ValueError('Invalid handover namespace')
    return ('handover-media/' + spot + '/' + ident + '/', 'handover-upload-tmp/' + ident + '/')


def validate_references(row):
    allowed = prefixes(row)
    keys = [row.get(column) for _, column in SLOTS.values()]
    for kind in SLOTS:
        slot = (row.get('media_state_json') or {}).get(kind) or {}
        keys.extend(slot.get(name) for name in ('key', 'temporaryKey'))
    if any(key and (not key.startswith(allowed) or any(part in ('.', '..') for part in key.split('/'))) for key in keys):
        raise ValueError('Media reference outside handover namespace')
    return allowed


class Storage:
    def __init__(self, settings, s3=None):
        self.adapter = HandoverMedia(settings, s3)
        self.bucket = settings.s3_image_bucket

    def delete(self, objects):
        for start in range(0, len(objects), 1000):
            result = self.adapter.client().delete_objects(Bucket=self.bucket, Delete={
                'Objects': objects[start:start + 1000], 'Quiet': True})
            if result.get('Errors'):
                raise RuntimeError('Some media objects could not be deleted')

    def purge(self, paths):
        client = self.adapter.client()
        for prefix in paths:
            versions, markers = [], []
            for page in client.get_paginator('list_object_versions').paginate(Bucket=self.bucket, Prefix=prefix):
                for name, target in [('Versions', versions), ('DeleteMarkers', markers)]:
                    for obj in page.get(name, []):
                        if not obj['Key'].startswith(prefix):
                            raise ValueError('Unexpected object outside prefix')
                        target.append({'Key': obj['Key'], 'VersionId': obj['VersionId']})
            # A simple delete can leave old bytes in S3. Delete versions first;
            # only remove the hiding markers after all version deletions succeed.
            self.delete(versions)
            self.delete(markers)

    def close(self):
        self.adapter.close()


def candidates(db, cutoff):
    h, c, r = (db.table(name) for name in ('MSP_RENTAL_HANDOVER', 'MSP_RENTAL_CONTRACT', 'MSP_RESERVATION'))
    handover_spot = h.c.spot_master_id
    if db.engine.dialect.name == 'mysql' and r.c.spot_master_id.type.collation:
        # Older handover tables inherit the database default for this column.
        # Keep the shared reservation's comparison rules without altering it.
        handover_spot = handover_spot.collate(r.c.spot_master_id.type.collation)
    ended_at = closure(db, r, c)
    source = r.outerjoin(c, c.c.reservation_id == r.c.reservation_id).join(h, h.c.reservation_id == r.c.reservation_id)
    return (select(h, ended_at.label('ended_at')).select_from(source)
        .where(ended_at.is_not(None), ended_at <= cutoff,
               or_(c.c.rental_contract_id.is_(None),
                   (c.c.uid_token == r.c.uid_token) & (c.c.pickup_spot_master_id == r.c.spot_master_id)),
               h.c.uid_token == r.c.uid_token, handover_spot == r.c.spot_master_id,
               h.c.media_state_json['_retention']['personalDataDeletedAt'].as_string().is_(None)))


def run(db, storage, *, apply=False, at=None):
    at = at or now()
    query = candidates(db, at - RETENTION)
    with db.engine.connect() as conn:
        count = conn.scalar(select(func.count()).select_from(query.subquery()))
    result = {'mode': 'apply' if apply else 'plan', 'cutoffUtc': (at - RETENTION).isoformat(), 'eligibleHandovers': count}
    if not apply or not count:
        return result
    counters = Counter(deleted=0, changed=0, failed=0)
    h = db.table('MSP_RENTAL_HANDOVER')
    with db.engine.connect() as lock:
        mysql = lock.dialect.name == 'mysql'
        name = 'nadree:job:handover-media-retention'
        if mysql and lock.scalar(text('SELECT GET_LOCK(:name, 0)'), {'name': name}) != 1:
            return {**result, 'busy': True}
        try:
            last = ''
            while True:
                with db.engine.connect() as conn:
                    ids = list(conn.scalars(query.with_only_columns(h.c.handover_id)
                        .where(h.c.handover_id > last).order_by(h.c.handover_id).limit(100)))
                if not ids:
                    break
                for ident in ids:
                    try:
                        with Session(db.engine) as session, session.begin():
                            row = session.execute(query.where(h.c.handover_id == ident).with_for_update()).mappings().first()
                            if row is None:
                                counters['changed'] += 1
                                continue
                            storage.purge(validate_references(row))
                            states = {kind: {'status': 'DELETED'} for kind in SLOTS}
                            states['_retention'] = {'deletedAt': at.isoformat(), 'personalDataDeletedAt': at.isoformat(),
                                'expiresAt': (row['ended_at'] + RETENTION).isoformat() + 'Z'}
                            session.execute(update(h).where(h.c.handover_id == ident).values(
                                media_state_json=states, **{column: None for _, column in SLOTS.values()},
                                **{column: None for column in PRIVATE_COLUMNS}))
                            scrub_booking(db, session, row['reservation_id'])
                        counters['deleted'] += 1
                    except Exception as error:
                        counters['failed'] += 1
                        logger.warning('Handover media retention deferred: %s', type(error).__name__)
                last = ids[-1]
        finally:
            if mysql:
                lock.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': name})
    return {**result, **counters}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Delete eligible media; default is a SQL-only plan')
    args = parser.parse_args()
    settings = Settings()
    storage = Storage(settings)
    db = None
    try:
        db = Database(settings.database_url.get_secret_value())
        if db.engine is None:
            raise SystemExit('NADREE_DATABASE_URL is required')
        result = run(db, storage, apply=args.apply)
        print(json.dumps(result, default=str))
        if result.get('failed'):
            raise SystemExit(1)
    finally:
        storage.close()
        if db and db.engine is not None:
            db.engine.dispose()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s %(message)s')
    main()
