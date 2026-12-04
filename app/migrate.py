import argparse
import re
from pathlib import Path

from sqlalchemy import Column, MetaData, VARCHAR, inspect, select, text
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import CreateColumn, CreateIndex, CreateTable

from app.config import Settings
from app.db import Database
from app.errors import Problem
from app.schema_check import REQUIRED
from app.security import GENERAL, PRIMARY


PERFORMANCE_INDEXES = {
    # Calendar and vehicle-location reads first narrow to the active spot membership.
    "MSP_VEHICLE_SPOT_HISTORY": [
        ("idx_vehicle_spot_current", ("spot_master_id", "released_at", "vehicle_id")),
    ],
    # Keep ix_reservation_availability for model-specific assignment. This order serves
    # the calendar path when all models at a spot are requested.
    "MSP_RESERVATION": [
        ("idx_reservation_calendar", ("spot_master_id", "reservation_status", "start_datetime", "model_id")),
    ],
    "MSP_RENTAL_CONTRACT": [
        ("idx_rental_contract_calendar", (
            "pickup_spot_master_id", "vehicle_id", "contract_status", "actual_start_time", "actual_end_time")),
    ],
}


def handover_create_sql(inspector, *, mysql_references=False):
    """Match the actual shared parent ID collations, not the DB's current default."""
    from app.rental_schema import metadata
    copied = MetaData()
    for name in ("MSP_RESERVATION", "MSP_RENTAL_USER", "MSP_RENTAL_HANDOVER"):
        metadata.tables[name].to_metadata(copied)
    handover = copied.tables["MSP_RENTAL_HANDOVER"]
    if mysql_references:
        for target, parent, column in (("reservation_id", "MSP_RESERVATION", "reservation_id"),
                                       ("uid_token", "MSP_RENTAL_USER", "uid_token")):
            parent_type = next(c["type"] for c in inspector.get_columns(parent) if c["name"] == column)
            options = inspector.get_table_options(parent)
            collation = getattr(parent_type, "collation", None) or options.get("mysql_collate")
            charset = getattr(parent_type, "charset", None) or options.get("mysql_charset") or options.get("mysql_default charset")
            if not collation:
                raise ValueError(parent + "." + column + " collation must be verified before handover migration")
            handover.c[target].type = mysql.VARCHAR(parent_type.length, charset=charset, collation=collation)
    return str(CreateTable(handover).compile(dialect=mysql.dialect()))


def migration_plan(db):
    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())
    planned_tables = {"MSP_SPOT_RENT": "001_spot_rent.sql", "MSP_RENTAL_ADMIN_REQUEST": "002_rental_admin_request.sql"}
    spot_profile = {"introduction": 500, "contact_email": 200, "address_detail": 200, "directions": 500,
                    "paypal_merchant_id": 13, "paypal_environment": 10, "deletion_request_id": 80}
    missing_tables = set(REQUIRED) - set(planned_tables) - tables
    if missing_tables:
        raise ValueError("Existing service tables missing: " + ", ".join(sorted(missing_tables)))
    operations = []
    for name in ('MSP_RESERVATION', 'MSP_RENTAL_CONTRACT', 'MSP_RENTAL_HANDOVER'):
        if name not in tables:
            continue
        uid = next((column for column in inspector.get_columns(name) if column['name'] == 'uid_token'), None)
        if uid and not uid['nullable']:
            definition = CreateColumn(Column('uid_token', uid['type'], nullable=True,
                server_default=text(uid['default']) if uid.get('default') is not None else None,
                comment=uid.get('comment'))).compile(dialect=mysql.dialect())
            operations.append(('allow deleted customer NULL ' + name + '.uid_token',
                f'ALTER TABLE {name} MODIFY COLUMN {definition}', {}))
    from app.rental_schema import metadata as rental_metadata
    if {"MSP_RESERVATION", "MSP_RENTAL_USER"}.issubset(tables):
        handover = rental_metadata.tables["MSP_RENTAL_HANDOVER"]
        if handover.name not in tables:
            operations.append(("create " + handover.name, handover_create_sql(inspector,
                mysql_references=db.engine.dialect.name == "mysql"), {}))
            for index in sorted(handover.indexes, key=lambda item: item.name):
                operations.append(("index " + index.name, str(CreateIndex(index).compile(dialect=mysql.dialect())), {}))
        else:
            columns = {row["name"] for row in inspector.get_columns(handover.name)}
            optional = {"sns_snapshot_enc": "TEXT DEFAULT NULL", "signature_completed_at": "DATETIME DEFAULT NULL",
                        "deposit_amount": "INTEGER DEFAULT NULL" + (
                            " CHECK (deposit_amount IS NULL OR (deposit_amount >= 0 AND deposit_amount <= final_price))" if db.engine.dialect.name == "sqlite" else "")}
            if set(handover.c.keys()) - columns - optional.keys():
                raise ValueError("MSP_RENTAL_HANDOVER has an incompatible definition; manual migration required")
            for column, definition in optional.items():
                if column not in columns:
                    operations.append(("add MSP_RENTAL_HANDOVER." + column,
                        "ALTER TABLE MSP_RENTAL_HANDOVER ADD COLUMN " + column + " " + definition, {}))
            if db.engine.dialect.name == "mysql":
                checks = {row["name"] for row in inspector.get_check_constraints(handover.name)}
                if "ck_handover_deposit" not in checks:
                    operations.append(("check MSP_RENTAL_HANDOVER.deposit_amount",
                        "ALTER TABLE MSP_RENTAL_HANDOVER ADD CONSTRAINT ck_handover_deposit "
                        "CHECK (deposit_amount IS NULL OR (deposit_amount >= 0 AND deposit_amount <= final_price))", {}))
            unique = {tuple(row["column_names"]) for row in inspector.get_unique_constraints(handover.name)}
            unique.update(tuple(row["column_names"]) for row in inspector.get_indexes(handover.name) if row["unique"])
            if not {("active_reservation_id",), ("uid_token", "client_request_id")}.issubset(unique):
                raise ValueError("MSP_RENTAL_HANDOVER missing active/request uniqueness; manual review required")
    name = "MSP_RENTAL_ONSITE_REQUEST"
    table = rental_metadata.tables[name]
    if name not in tables:
        operations.append(("create " + name, str(CreateTable(table).compile(dialect=mysql.dialect())), {}))
    else:
        columns = {row["name"] for row in inspector.get_columns(name)}
        if set(table.c.keys()) - columns or tuple(inspector.get_pk_constraint(name)["constrained_columns"]) != ("uid_token", "client_request_id"):
            raise ValueError(name + " has an incompatible definition; manual migration required")
    if "MSP_RENTAL_NOTIFICATION" not in tables:
        table = rental_metadata.tables["MSP_RENTAL_NOTIFICATION"]
        operations.append(("create MSP_RENTAL_NOTIFICATION", str(CreateTable(table).compile(dialect=mysql.dialect())), {}))
        for index in table.indexes:
            operations.append(("index " + index.name, str(CreateIndex(index).compile(dialect=mysql.dialect())), {}))
    else:
        table = rental_metadata.tables["MSP_RENTAL_NOTIFICATION"]
        columns = {row["name"] for row in inspector.get_columns(table.name)}
        if set(table.c.keys()) - columns:
            raise ValueError("MSP_RENTAL_NOTIFICATION has a legacy definition; manual migration required")
        unique = {tuple(item["column_names"]) for item in inspector.get_unique_constraints(table.name)}
        indexes = inspector.get_indexes(table.name)
        unique.update(tuple(item["column_names"]) for item in indexes if item["unique"])
        if ("event_key",) not in unique:
            raise ValueError("MSP_RENTAL_NOTIFICATION missing event_key uniqueness; manual review required")
        for index in table.indexes:
            expected = tuple(column.name for column in index.columns)
            if any(item["name"] == index.name and tuple(item["column_names"]) != expected for item in indexes):
                raise ValueError(index.name + " has an incompatible definition")
            if not any(tuple(item["column_names"]) == expected for item in indexes):
                operations.append(("index " + index.name, str(CreateIndex(index).compile(dialect=mysql.dialect())), {}))
    for name, required in REQUIRED.items():
        if name in planned_tables and name not in tables:
            sql = (Path(__file__).resolve().parent.parent / "migrations" / planned_tables[name]).read_text()
            operations.append(("create " + name + " (approved DB plan v2.24)", sql, {}))
            if name == "MSP_SPOT_RENT":
                for column, length in spot_profile.items():
                    operations.append(("add MSP_SPOT_RENT." + column,
                        f"ALTER TABLE MSP_SPOT_RENT ADD COLUMN {column} VARCHAR({length}) DEFAULT NULL", {}))
            continue
        columns = {row["name"]: row for row in inspector.get_columns(name)}
        missing = set(required.split()) - set(columns)
        if name == "MSP_ADMIN":
            for column, kind in [("fcm_token", "VARCHAR(512)"), ("fcm_token_updated_at", "DATETIME")]:
                if column in missing:
                    operations.append(("add MSP_ADMIN." + column,
                        f"ALTER TABLE MSP_ADMIN ADD COLUMN {column} {kind} DEFAULT NULL", {}))
                    missing.remove(column)
            if "fcm_token" in columns and getattr(columns["fcm_token"]["type"], "length", 0) < 512:
                raise ValueError("MSP_ADMIN.fcm_token has an incompatible type/length; manual review required")
            if "phone" in columns:
                phone = columns["phone"]
                if not isinstance(phone["type"], VARCHAR) or not phone["type"].length:
                    raise ValueError("MSP_ADMIN.phone is not VARCHAR; manual review required")
                if phone["type"].length < 200:
                    if phone.get("computed") or phone.get("default") not in (None, "NULL"):
                        raise ValueError("MSP_ADMIN.phone has custom storage/default; manual review required")
                    # Preserve reflected charset, collation, nullability and comment when widening.
                    kind = phone["type"].copy()
                    kind.length = 200
                    definition = CreateColumn(Column("phone", kind, nullable=phone["nullable"],
                        server_default=text("NULL") if phone["nullable"] else None, comment=phone.get("comment")))
                    operations.append(("expand MSP_ADMIN.phone to VARCHAR(200)",
                        "ALTER TABLE MSP_ADMIN MODIFY COLUMN " + str(definition.compile(dialect=mysql.dialect())), {}))
        if name == "MSP_SPOT_RENT":
            for column, length in spot_profile.items():
                if column not in columns:
                    operations.append(("add MSP_SPOT_RENT." + column,
                        f"ALTER TABLE MSP_SPOT_RENT ADD COLUMN {column} VARCHAR({length}) DEFAULT NULL", {}))
                    missing.discard(column)
                elif not isinstance(columns[column]["type"], VARCHAR) or (columns[column]["type"].length or 0) < length:
                    raise ValueError("MSP_SPOT_RENT." + column + " has an incompatible type/length; manual review required")
        if missing:
            raise ValueError(name + " missing existing columns: " + ", ".join(sorted(missing)))
        if name == "MSP_RENTAL_ADMIN_REQUEST":
            unique = {tuple(item["column_names"]) for item in inspector.get_unique_constraints(name)}
            unique.update(tuple(item["column_names"]) for item in inspector.get_indexes(name) if item["unique"])
            if not {("spot_master_id", "email"), ("spot_master_id", "admin_id")}.issubset(unique):
                raise ValueError(name + " missing request uniqueness constraints; manual review required")
    if "MSP_RENTAL_PAYMENT" in tables:
        columns = {row["name"] for row in inspector.get_columns("MSP_RENTAL_PAYMENT")}
        payment_columns = [
            ("paypal_merchant_id", "VARCHAR(13) DEFAULT NULL"),
            ("refund_status", "VARCHAR(20) NOT NULL DEFAULT 'NONE'"),
            ("paypal_refund_id", "VARCHAR(50) DEFAULT NULL"),
            ("refund_requested_at", "DATETIME DEFAULT NULL"),
            ("refund_requested_by_admin_id", "VARCHAR(36) DEFAULT NULL"),
            ("refund_reason", "VARCHAR(200) DEFAULT NULL"),
            ("refund_requested_amount", "DECIMAL(18,2) DEFAULT NULL"),
            ("cancellation_requested_by_type", "VARCHAR(20) DEFAULT NULL"),
            ("cancellation_requested_by_id", "VARCHAR(36) DEFAULT NULL"),
            ("refund_percentage", "INT DEFAULT NULL"),
            ("order_requested_at", "DATETIME DEFAULT NULL"),
            ("capture_requested_at", "DATETIME DEFAULT NULL"),
            ("refund_attempt_state", "JSON DEFAULT NULL"),
        ]
        for column, definition in payment_columns:
            if column not in columns:
                operations.append(("add MSP_RENTAL_PAYMENT." + column,
                    "ALTER TABLE MSP_RENTAL_PAYMENT ADD COLUMN " + column + " " + definition, {}))
        indexes = {tuple(item["column_names"]) for item in inspector.get_indexes("MSP_RENTAL_PAYMENT")}
        if ("refund_status", "updated_at") not in indexes:
            operations.append(("index MSP_RENTAL_PAYMENT.refund_status",
                "CREATE INDEX idx_rental_payment_refund ON MSP_RENTAL_PAYMENT (refund_status, updated_at)", {}))
        checks = {item.get("name") for item in inspector.get_check_constraints("MSP_RENTAL_PAYMENT")}
        if "ck_refund_status" not in checks:
            operations.append(("constraint MSP_RENTAL_PAYMENT.refund_status",
                "ALTER TABLE MSP_RENTAL_PAYMENT ADD CONSTRAINT ck_refund_status CHECK "
                "(refund_status IN ('NONE','NOT_REQUIRED','REQUESTED','PENDING','COMPLETED','FAILED'))", {}))
    if "MSP_RESERVATION" in tables:
        name = "MSP_RESERVATION"
        columns = {row["name"] for row in inspector.get_columns(name)}
        for column, definition in (("client_request_id", "VARCHAR(64) DEFAULT NULL"),
                                   ("handed_over_at", "DATETIME DEFAULT NULL"),
                                   ("receipt_deadline_at", "DATETIME DEFAULT NULL")):
            if column not in columns:
                operations.append(("add " + name + "." + column,
                    "ALTER TABLE " + name + " ADD COLUMN " + column + " " + definition, {}))
        indexes = inspector.get_indexes(name)
        unique = {tuple(item["column_names"]) for item in inspector.get_unique_constraints(name)}
        unique.update(tuple(item["column_names"]) for item in indexes if item["unique"])
        if ("uid_token", "client_request_id") not in unique:
            if "uid_token" not in columns:
                raise ValueError("MSP_RESERVATION.uid_token missing; receipt migration requires owner mapping")
            if any(item["name"] == "uq_reservation_client_request" for item in indexes):
                raise ValueError("uq_reservation_client_request has an incompatible definition")
            operations.append(("unique MSP_RESERVATION.client_request_id",
                "CREATE UNIQUE INDEX uq_reservation_client_request ON MSP_RESERVATION (uid_token, client_request_id)", {}))
        if not any(tuple(item["column_names"]) == ("reservation_status", "receipt_deadline_at") for item in indexes):
            if any(item["name"] == "idx_reservation_receipt_deadline" for item in indexes):
                raise ValueError("idx_reservation_receipt_deadline has an incompatible definition")
            operations.append(("index MSP_RESERVATION.receipt_deadline_at",
                "CREATE INDEX idx_reservation_receipt_deadline ON MSP_RESERVATION (reservation_status, receipt_deadline_at)", {}))
        checks = [item for item in inspector.get_check_constraints(name)
                  if re.search(r"\breservation_status\b", item.get("sqltext", ""), re.I)]
        for check in checks:
            if "HANDOVER_PENDING" in check["sqltext"] and "NO_RESPONSE" in check["sqltext"]:
                continue
            constraint = check.get("name") or ""
            if not re.fullmatch(r"[A-Za-z0-9_]+", constraint) or not re.search(r"['\"]APPROVED['\"]", check["sqltext"]):
                raise ValueError("Reservation status constraint requires manual review")
            expanded = check["sqltext"]
            if "HANDOVER_PENDING" not in expanded:
                expanded = re.sub(r"(['\"])APPROVED\1", "'APPROVED','HANDOVER_PENDING'", expanded)
            if "NO_RESPONSE" not in expanded:
                expanded = re.sub(r"(['\"])REQUESTED\1", "'REQUESTED','NO_RESPONSE'", expanded)
            operations.append(("expand MSP_RESERVATION.reservation_status",
                f"ALTER TABLE MSP_RESERVATION DROP CHECK `{constraint}`, ADD CONSTRAINT `{constraint}` CHECK ({expanded})", {}))
        if not checks:
            operations.append(("constraint MSP_RESERVATION.reservation_status",
                "ALTER TABLE MSP_RESERVATION ADD CONSTRAINT ck_reservation_status CHECK (reservation_status IN "
                "('REQUESTED','APPROVED','HANDOVER_PENDING','HANDED_OVER','RETURNED','REJECTED','CANCELED','EXPIRED','NO_RESPONSE'))", {}))
    if "MSP_RESERVATION_HISTORY" in tables:
        columns = {row["name"] for row in inspector.get_columns("MSP_RESERVATION_HISTORY")}
        if "details" not in columns:
            operations.append(("add MSP_RESERVATION_HISTORY.details",
                "ALTER TABLE MSP_RESERVATION_HISTORY ADD COLUMN details JSON DEFAULT NULL", {}))
    if "MSP_RENTAL_CONTRACT" in tables:
        columns = {row["name"] for row in inspector.get_columns("MSP_RENTAL_CONTRACT")}
        for column in ("pickup_location_snapshot", "return_location_snapshot"):
            if column not in columns:
                operations.append(("add MSP_RENTAL_CONTRACT." + column,
                    "ALTER TABLE MSP_RENTAL_CONTRACT ADD COLUMN " + column + " JSON DEFAULT NULL", {}))
        if "handover_id" not in columns:
            operations.append(("add MSP_RENTAL_CONTRACT.handover_id",
                "ALTER TABLE MSP_RENTAL_CONTRACT ADD COLUMN handover_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL", {}))
        unique = {tuple(row["column_names"]) for row in inspector.get_unique_constraints("MSP_RENTAL_CONTRACT")}
        unique.update(tuple(row["column_names"]) for row in inspector.get_indexes("MSP_RENTAL_CONTRACT") if row["unique"])
        if ("handover_id",) not in unique:
            operations.append(("unique MSP_RENTAL_CONTRACT.handover_id",
                "CREATE UNIQUE INDEX uq_contract_handover ON MSP_RENTAL_CONTRACT (handover_id)", {}))
        if not any(tuple(fk["constrained_columns"]) == ("handover_id",) for fk in inspector.get_foreign_keys("MSP_RENTAL_CONTRACT")):
            operations.append(("foreign key MSP_RENTAL_CONTRACT.handover_id",
                "ALTER TABLE MSP_RENTAL_CONTRACT ADD CONSTRAINT fk_contract_handover FOREIGN KEY (handover_id) "
                "REFERENCES MSP_RENTAL_HANDOVER (handover_id)", {}))
    if "MSP_VEHICLE_STATUS" in tables:
        columns = {row["name"] for row in inspector.get_columns("MSP_VEHICLE_STATUS")}
        for column, definition in {"operation_id": "VARCHAR(64) DEFAULT NULL", "state_version": "INT NOT NULL DEFAULT 0"}.items():
            if column not in columns:
                operations.append(("add MSP_VEHICLE_STATUS." + column,
                    "ALTER TABLE MSP_VEHICLE_STATUS ADD COLUMN " + column + " " + definition, {}))
        if "untracked_rent_until" not in columns:
            operations.append(("add MSP_VEHICLE_STATUS.untracked_rent_until",
                "ALTER TABLE MSP_VEHICLE_STATUS ADD COLUMN untracked_rent_until DATE DEFAULT NULL", {}))
        checks = inspector.get_check_constraints("MSP_VEHICLE_STATUS")
        state_checks = [c for c in checks if re.search(r"\bstatus\b", c.get("sqltext", ""), re.I)
                        and "AVAILABLE" in c.get("sqltext", "")]
        for check in state_checks:
            if "UNTRACKED_RENT" not in check["sqltext"]:
                name = check.get("name") or ""
                if not re.fullmatch(r"[A-Za-z0-9_]+", name) or not re.search(r"['\"]DISABLED['\"]", check["sqltext"]):
                    raise ValueError("Vehicle status constraint requires manual review")
                expanded = re.sub(r"(['\"])DISABLED\1", "'DISABLED','UNTRACKED_RENT'", check["sqltext"])
                operations.append(("expand MSP_VEHICLE_STATUS.status", f"ALTER TABLE MSP_VEHICLE_STATUS DROP CHECK `{name}`, "
                    f"ADD CONSTRAINT `{name}` CHECK ({expanded})", {}))
        if not state_checks:
            operations.append(("constraint MSP_VEHICLE_STATUS.status",
                "ALTER TABLE MSP_VEHICLE_STATUS ADD CONSTRAINT ck_vehicle_status CHECK "
                "(status IN ('AVAILABLE','ON_RENT','MAINTENANCE','DISABLED','UNTRACKED_RENT'))", {}))
        if not any(c.get("name") == "ck_untracked_rent_until" for c in checks):
            operations.append(("constraint MSP_VEHICLE_STATUS.untracked_rent_until",
                "ALTER TABLE MSP_VEHICLE_STATUS ADD CONSTRAINT ck_untracked_rent_until CHECK "
                "((status = 'UNTRACKED_RENT' AND untracked_rent_until IS NOT NULL) OR "
                "(status != 'UNTRACKED_RENT' AND untracked_rent_until IS NULL))", {}))
    if "MSP_PAYPAL_WEBHOOK_EVENT" in tables:
        webhook_unique = {tuple(item["column_names"]) for item in inspector.get_unique_constraints("MSP_PAYPAL_WEBHOOK_EVENT")}
        webhook_unique.update(tuple(item["column_names"]) for item in inspector.get_indexes("MSP_PAYPAL_WEBHOOK_EVENT") if item["unique"])
        if ("payment_environment", "paypal_event_id") not in webhook_unique:
            operations.append(("unique MSP_PAYPAL_WEBHOOK_EVENT.event_id",
                "CREATE UNIQUE INDEX uq_paypal_event ON MSP_PAYPAL_WEBHOOK_EVENT "
                "(payment_environment, paypal_event_id)", {}))
    if "MSP_RENTAL_USER" in tables:
        user_columns = {row["name"] for row in inspector.get_columns("MSP_RENTAL_USER")}
        if "user_access_revoked_at" not in user_columns:
            operations.append(("add MSP_RENTAL_USER.user_access_revoked_at",
                "ALTER TABLE MSP_RENTAL_USER ADD COLUMN user_access_revoked_at DATETIME DEFAULT NULL", {}))
        if "account_deleted_at" not in user_columns:
            operations.append(('add MSP_RENTAL_USER.account_deleted_at',
                'ALTER TABLE MSP_RENTAL_USER ADD COLUMN account_deleted_at DATETIME DEFAULT NULL', {}))
        for column in ("passport_number_enc", "driver_license_number_enc", "sns_info"):
            if column not in user_columns:
                operations.append(("add MSP_RENTAL_USER." + column,
                    "ALTER TABLE MSP_RENTAL_USER ADD COLUMN " + column + " TEXT DEFAULT NULL", {}))
        for column in ("privacy_policy_agreed_at", "terms_agreed_at"):
            if column not in user_columns:
                operations.append(("add MSP_RENTAL_USER." + column,
                    "ALTER TABLE MSP_RENTAL_USER ADD COLUMN " + column + " DATETIME DEFAULT NULL", {}))
        if "MSP_RENTAL_HANDOVER" in tables:
            handover_columns = {row["name"] for row in inspector.get_columns("MSP_RENTAL_HANDOVER")}
            retired_consent_operations = []
            for column in ("privacy_policy_agreed_at", "terms_agreed_at"):
                if column not in handover_columns:
                    continue
                with db.engine.connect() as connection:
                    orphan = connection.execute(text("SELECT 1 FROM MSP_RENTAL_HANDOVER h "
                        "LEFT JOIN MSP_RENTAL_USER u ON u.uid_token = h.uid_token "
                        f"WHERE h.{column} IS NOT NULL AND u.uid_token IS NULL LIMIT 1")).first()
                if orphan:
                    raise ValueError("Handover consent has no matching customer; restore the customer mapping before migration")
                earliest = f"(SELECT MIN(h.{column}) FROM MSP_RENTAL_HANDOVER h WHERE h.uid_token = MSP_RENTAL_USER.uid_token)"
                operations.append(("copy earliest consent to MSP_RENTAL_USER." + column,
                    f"UPDATE MSP_RENTAL_USER SET {column} = {earliest} WHERE {earliest} IS NOT NULL "
                    f"AND (MSP_RENTAL_USER.{column} IS NULL OR MSP_RENTAL_USER.{column} > {earliest})", {}))
                retired_consent_operations.append(("drop retired MSP_RENTAL_HANDOVER." + column,
                    "ALTER TABLE MSP_RENTAL_HANDOVER DROP COLUMN " + column, {}))
            operations.extend(retired_consent_operations)
        if "passport_img_key" in user_columns:
            with db.engine.connect() as connection:
                if connection.execute(text("SELECT 1 FROM MSP_RENTAL_USER WHERE passport_img_key IS NOT NULL LIMIT 1")).first():
                    raise ValueError("Existing passport image references require backup/retention review before column removal")
            operations.append(("drop retired MSP_RENTAL_USER.passport_img_key",
                "ALTER TABLE MSP_RENTAL_USER DROP COLUMN passport_img_key", {}))
        if "MSP_RENTAL_USER_REFRESH_TOKEN" not in tables:
            sql = (Path(__file__).resolve().parent.parent / "migrations" / "008_rental_user_refresh_token.sql").read_text()
            operations.append(("create MSP_RENTAL_USER_REFRESH_TOKEN (nadri user sessions)", sql, {}))

    indexes = inspector.get_indexes("MSP_ADMIN")
    if not any(index["column_names"] == ["fcm_token"] for index in indexes):
        if any(index["name"] == "idx_admin_fcm_token" for index in indexes):
            raise ValueError("idx_admin_fcm_token has an incompatible definition")
        operations.append(("index MSP_ADMIN.fcm_token", "CREATE INDEX idx_admin_fcm_token ON MSP_ADMIN (fcm_token)", {}))
    for table_name, definitions in PERFORMANCE_INDEXES.items():
        if table_name not in tables:
            continue
        table_columns = {column["name"] for column in inspector.get_columns(table_name)}
        required_columns = {column for _, columns in definitions for column in columns}
        missing_columns = required_columns - table_columns
        if missing_columns:
            raise ValueError(table_name + " missing performance index columns: " + ", ".join(sorted(missing_columns)))
        reflected = inspector.get_indexes(table_name)
        by_columns = {tuple(index.get("column_names") or ()): index["name"] for index in reflected}
        by_name = {index["name"]: tuple(index.get("column_names") or ()) for index in reflected}
        for index_name, columns in definitions:
            if columns in by_columns:
                continue
            if index_name in by_name:
                raise ValueError(index_name + " has an incompatible definition")
            operations.append((
                "index " + table_name + "." + index_name,
                "CREATE INDEX " + index_name + " ON " + table_name + " (" + ", ".join(columns) + ")",
                {},
            ))
    role_table = db.table("MSP_ROLE")
    with db.engine.connect() as conn:
        rows = {row["role_code"]: row for row in conn.execute(select(role_table)).mappings()}
    for code, title in [(PRIMARY, "Rental primary admin"), (GENERAL, "Rental manager")]:
        if code not in rows:
            operations.append(("seed role " + code,
                "INSERT INTO MSP_ROLE (role_code, role_name, is_active) VALUES (:code, :name, 1)", {"code": code, "name": title}))
        elif not rows[code]["is_active"]:
            raise ValueError("Role is disabled; manual approval required: " + code)
    return operations


def apply_operation(connection, label, sql, parameters):
    for column in ("privacy_policy_agreed_at", "terms_agreed_at"):
        if label == "drop retired MSP_RENTAL_HANDOVER." + column:
            missing = connection.execute(text("SELECT 1 FROM MSP_RENTAL_HANDOVER h "
                "LEFT JOIN MSP_RENTAL_USER u ON u.uid_token = h.uid_token "
                f"WHERE h.{column} IS NOT NULL AND (u.uid_token IS NULL OR u.{column} IS NULL "
                f"OR u.{column} > h.{column}) LIMIT 1")).first()
            if missing:
                raise ValueError("Handover consent copy is incomplete; refusing to drop the source column")
    connection.execute(text(sql), parameters)


def main():
    parser = argparse.ArgumentParser(description="W00-W02 shared MySQL migration. Read-only plan by default.")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm-database", default="")
    args = parser.parse_args()
    settings = Settings()
    db = Database(settings.database_url.get_secret_value())
    if db.engine is None or db.engine.dialect.name != "mysql":
        parser.exit(2, "NADREE_DATABASE_URL must explicitly identify a MySQL database.\n")
    if args.apply and args.confirm_database != db.engine.url.database:
        parser.exit(2, "--apply requires --confirm-database matching the configured database name.\n")
    try:
        # Single migration owner, including plan recomputation under the connection lock.
        with db.engine.connect() as guard:
            if args.apply and guard.scalar(text("SELECT GET_LOCK('nadree:w00-w02:migration', 0)")) != 1:
                raise ValueError("Another Nadree migration is running")
            try:
                operations = migration_plan(db)
                for label, sql, parameters in operations:
                    print(("APPLY " if args.apply else "PENDING ") + label)
                    if args.apply:
                        with db.engine.begin() as conn:
                            apply_operation(conn, label, sql, parameters)
                print("No pending changes." if not operations else "Applied." if args.apply else "Read-only plan; no database writes.")
            finally:
                if args.apply:
                    guard.execute(text("SELECT RELEASE_LOCK('nadree:w00-w02:migration')"))
    except ValueError as error:
        parser.exit(2, str(error) + "\n")
    except (SQLAlchemyError, Problem):
        parser.exit(2, "Database operation failed; credentials/SQL parameters withheld. Recheck the schema before retrying.\n")
    finally:
        db.engine.dispose()


if __name__ == "__main__":
    main()
