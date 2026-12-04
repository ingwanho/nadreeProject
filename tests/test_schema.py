import pytest
from sqlalchemy import VARCHAR, delete, inspect, text, update
from sqlalchemy.dialects import mysql

from app.errors import Problem
from app.migrate import migration_plan
from app.schema_check import check_schema
from app.security import GENERAL, PRIMARY


def test_schema_reports_known_unmapped_features(setup):
    with setup["engine"].connect() as conn:
        limitations = check_schema(setup["db"], conn)
    assert "ADMIN_REQUEST_STORAGE_NOT_CONFIGURED" not in limitations
    assert "PHONE_STORAGE_MAPPING_REQUIRED" not in limitations
    assert "SHOP_PROFILE_MAPPING_REQUIRED" not in limitations
    assert limitations == ["MFA_FLOW_NOT_IMPLEMENTED"]


def test_receipt_migration_plans_three_nullable_columns_and_preserves_old_statuses(setup):
    with setup["engine"].begin() as conn:
        conn.execute(text("""CREATE TABLE MSP_RESERVATION (
            reservation_id VARCHAR(50) PRIMARY KEY, uid_token VARCHAR(36) NOT NULL,
            spot_master_id VARCHAR(36), model_id VARCHAR(50), start_datetime DATETIME,
            reservation_status VARCHAR(20) NOT NULL,
            CONSTRAINT old_reservation_status CHECK (reservation_status IN ('REQUESTED','APPROVED','HANDED_OVER','EXPIRED'))
        )"""))
    plan = migration_plan(setup["db"])
    sql = {label: statement for label, statement, _ in plan}
    for column in ("client_request_id", "handed_over_at", "receipt_deadline_at"):
        assert "DEFAULT NULL" in sql["add MSP_RESERVATION." + column]
    assert "(uid_token, client_request_id)" in sql["unique MSP_RESERVATION.client_request_id"]
    expanded = sql["expand MSP_RESERVATION.reservation_status"]
    assert "DROP CHECK `old_reservation_status`" in expanded
    assert "'APPROVED','HANDOVER_PENDING'" in expanded and "'HANDED_OVER'" in expanded
    assert "handed_over_at" not in {c["name"] for c in inspect(setup["engine"]).get_columns("MSP_RESERVATION")}


def test_receipt_schema_has_no_new_payment_or_qr_tables():
    from sqlalchemy.schema import CreateTable
    from app.rental_schema import metadata
    ddl = str(CreateTable(metadata.tables["MSP_RESERVATION"]).compile(dialect=mysql.dialect()))
    assert "HANDOVER_PENDING" in ddl and "UNIQUE (uid_token, client_request_id)" in ddl
    assert "client_request_id VARCHAR(64)" in ddl
    assert "customer_qr" not in metadata.tables["MSP_VEHICLE_QR"].c


def test_feedback_migration_adds_only_nullable_evidence_and_current_state_metadata(setup):
    from test_nadri_flow import prepare_rental_schema
    from app.rental_schema import metadata
    prepare_rental_schema(setup)
    additions = {"MSP_RENTAL_HANDOVER": ("sns_snapshot_enc", "signature_completed_at"),
                 "MSP_VEHICLE_STATUS": ("operation_id", "state_version")}
    with setup["engine"].begin() as connection:
        for table, columns in additions.items():
            for column in columns:
                connection.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
    operations = migration_plan(setup["db"])
    expected = {"add " + table + "." + column for table, columns in additions.items() for column in columns}
    assert expected.issubset({label for label, _, _ in operations})
    assert metadata.tables["MSP_RENTAL_CONTRACT"].c.uid_token.nullable is True
    assert not any("uid_token" in sql and "ALTER TABLE MSP_RENTAL_CONTRACT" in sql for _, sql, _ in operations)
    with setup["engine"].begin() as connection:
        for label, sql, params in operations:
            if label in expected:
                connection.execute(text(sql), params)
    assert not expected.intersection({label for label, _, _ in migration_plan(setup["db"])})


def test_handover_mysql_schema_has_one_price_and_unique_active_preparation():
    from sqlalchemy.schema import CreateTable
    from app.rental_schema import metadata
    handover = metadata.tables["MSP_RENTAL_HANDOVER"]
    ddl = str(CreateTable(handover).compile(dialect=mysql.dialect()))
    assert "GENERATED ALWAYS AS" in ddl and "STORED" in ddl
    assert "UNIQUE (active_reservation_id)" in ddl
    assert "UNIQUE (uid_token, client_request_id)" in ddl
    assert "final_price" in handover.c and "signature_status" in handover.c
    assert "final_price" not in metadata.tables["MSP_RENTAL_CONTRACT"].c
    assert "passport_img_key" not in metadata.tables["MSP_RENTAL_USER"].c
    assert "display_snapshot_json" not in handover.c and "pending_change_id" not in handover.c


def test_handover_ddl_matches_parent_column_collations():
    from app.migrate import handover_create_sql
    class Parents:
        def get_columns(self, table):
            return [{"name": "reservation_id" if table == "MSP_RESERVATION" else "uid_token",
                     "type": mysql.VARCHAR(50 if table == "MSP_RESERVATION" else 36)}]
        def get_table_options(self, table):
            return {"mysql_default charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}
    sql = handover_create_sql(Parents(), mysql_references=True)
    assert "reservation_id VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci" in sql
    assert "uid_token VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci" in sql
    assert "handover_id VARCHAR(36) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin" in sql


def test_migration_will_not_discard_legacy_passport_references(setup):
    with setup["engine"].begin() as conn:
        conn.execute(text("CREATE TABLE MSP_RENTAL_USER (uid_token VARCHAR(36) PRIMARY KEY, passport_img_key VARCHAR(500))"))
        conn.execute(text("INSERT INTO MSP_RENTAL_USER VALUES ('synthetic-user', 'private/legacy.jpg')"))
    with pytest.raises(ValueError, match="[Pp]assport|passport"):
        migration_plan(setup["db"])
    with setup["engine"].begin() as conn:
        conn.execute(text("UPDATE MSP_RENTAL_USER SET passport_img_key = NULL"))
    plan = {label: sql for label, sql, _ in migration_plan(setup["db"])}
    assert "DROP COLUMN passport_img_key" in plan["drop retired MSP_RENTAL_USER.passport_img_key"]
    assert "passport_img_key" in {c["name"] for c in inspect(setup["engine"]).get_columns("MSP_RENTAL_USER")}


def test_onsite_request_migration_is_read_only_and_idempotent(setup):
    from app.rental_schema import metadata
    plan = migration_plan(setup["db"])
    sql = next(sql for label, sql, _ in plan if label == "create MSP_RENTAL_ONSITE_REQUEST")
    assert "PRIMARY KEY (uid_token, client_request_id)" in sql
    assert "InnoDB" in sql and "utf8mb4_bin" in sql and "ck_onsite_request_outcome" in sql
    assert "MSP_RENTAL_ONSITE_REQUEST" not in inspect(setup["engine"]).get_table_names()
    metadata.tables["MSP_RENTAL_ONSITE_REQUEST"].create(setup["engine"])
    assert "create MSP_RENTAL_ONSITE_REQUEST" not in {label for label, _, _ in migration_plan(setup["db"])}


def test_onsite_request_migration_rejects_incompatible_existing_table(setup):
    with setup["engine"].begin() as conn:
        conn.execute(text("CREATE TABLE MSP_RENTAL_ONSITE_REQUEST (uid_token VARCHAR(36) PRIMARY KEY)"))
    with pytest.raises(ValueError, match="incompatible definition"):
        migration_plan(setup["db"])


@pytest.mark.parametrize("index_name", ["uq_reservation_client_request", "idx_reservation_receipt_deadline"])
def test_receipt_migration_rejects_conflicting_index_name(setup, index_name):
    with setup["engine"].begin() as conn:
        conn.execute(text("""CREATE TABLE MSP_RESERVATION (
            reservation_id VARCHAR(50) PRIMARY KEY, uid_token VARCHAR(36), client_request_id VARCHAR(64),
            spot_master_id VARCHAR(36), model_id VARCHAR(50), start_datetime DATETIME, reservation_status VARCHAR(20)
        )"""))
        conn.execute(text("CREATE INDEX " + index_name + " ON MSP_RESERVATION (reservation_id)"))
    with pytest.raises(ValueError, match="incompatible definition"):
        migration_plan(setup["db"])


def test_schema_requires_active_rental_roles(setup):
    table = setup["db"].table("MSP_ROLE")
    with setup["engine"].begin() as conn:
        conn.execute(update(table).where(table.c.role_code == PRIMARY).values(is_active=0))
    with setup["engine"].connect() as conn, pytest.raises(Problem) as error:
        check_schema(setup["db"], conn)
    assert error.value.code == "RENTAL_ROLE_NOT_CONFIGURED"


def test_privacy_migration_adds_only_nullable_pointer_to_existing_spot_table(setup):
    with setup["engine"].begin() as conn:
        conn.execute(text("ALTER TABLE MSP_SPOT_RENT DROP COLUMN deletion_request_id"))
    plan = migration_plan(setup["db"])
    ddl = next(sql for label, sql, _ in plan if label == "add MSP_SPOT_RENT.deletion_request_id")
    assert ddl == "ALTER TABLE MSP_SPOT_RENT ADD COLUMN deletion_request_id VARCHAR(80) DEFAULT NULL"
    assert "deletion_request_id" not in {col["name"] for col in inspect(setup["engine"]).get_columns("MSP_SPOT_RENT")}


def test_migration_plan_is_read_only_and_idempotent_after_expected_changes(setup):
    from app.rental_schema import metadata
    assert "MSP_RENTAL_REQUEST_RESULT" not in metadata.tables
    assert "MSP_RENTAL_PRIVACY_TASK" not in metadata.tables
    assert "MSP_PAYPAL_ONBOARDING" not in metadata.tables
    metadata.tables["MSP_RENTAL_NOTIFICATION"].create(setup["engine"])
    metadata.tables["MSP_RENTAL_ONSITE_REQUEST"].create(setup["engine"])
    plan = migration_plan(setup["db"])
    assert [label for label, sql, params in plan] == ["index MSP_ADMIN.fcm_token"]
    with setup["engine"].begin() as conn:
        conn.execute(text("CREATE INDEX idx_admin_fcm_token ON MSP_ADMIN (fcm_token)"))
    assert migration_plan(setup["db"]) == []


def test_migration_plan_does_not_repurpose_legacy_notification_table(setup):
    with setup["engine"].begin() as conn:
        conn.execute(text("CREATE TABLE MSP_RENTAL_NOTIFICATION (notification_id INTEGER PRIMARY KEY)"))
    with pytest.raises(ValueError, match="legacy definition"):
        migration_plan(setup["db"])


def test_payment_safety_and_location_columns_are_planned_without_writes(setup):
    from app.rental_schema import metadata
    metadata.create_all(setup["engine"])
    expected = {("MSP_RENTAL_PAYMENT", name) for name in ("order_requested_at", "capture_requested_at", "refund_attempt_state")}
    expected.add(("MSP_RESERVATION_HISTORY", "details"))
    with setup["engine"].begin() as conn:
        for table, column in expected:
            conn.execute(text("ALTER TABLE " + table + " DROP COLUMN " + column))
    labels = {"add " + table + "." + column for table, column in expected}
    plan = migration_plan(setup["db"])
    assert labels.issubset({label for label, _, _ in plan})
    for table, column in expected:
        assert column not in {item["name"] for item in inspect(setup["engine"]).get_columns(table)}
    with setup["engine"].begin() as conn:
        for label, sql, params in plan:
            if label in labels:
                conn.execute(text(sql), params)
    assert not labels.intersection({label for label, _, _ in migration_plan(setup["db"])})


def test_migration_plan_adds_rental_performance_indexes_once(setup):
    with setup["engine"].begin() as conn:
        conn.execute(text("""
            CREATE TABLE MSP_VEHICLE_SPOT_HISTORY (
                history_id INTEGER PRIMARY KEY,
                vehicle_id VARCHAR(36) NOT NULL,
                spot_master_id VARCHAR(36) NOT NULL,
                released_at DATETIME
            )
        """))
        conn.execute(text("""
            CREATE TABLE MSP_RESERVATION (
                reservation_id VARCHAR(50) PRIMARY KEY,
                uid_token VARCHAR(36),
                spot_master_id VARCHAR(36) NOT NULL,
                model_id VARCHAR(50) NOT NULL,
                reservation_status VARCHAR(20) NOT NULL,
                start_datetime DATETIME NOT NULL
            )
        """))
        conn.execute(text("""
            CREATE TABLE MSP_RENTAL_CONTRACT (
                rental_contract_id VARCHAR(50) PRIMARY KEY,
                pickup_spot_master_id VARCHAR(36) NOT NULL,
                vehicle_id VARCHAR(36) NOT NULL,
                contract_status VARCHAR(20) NOT NULL,
                actual_start_time DATETIME,
                actual_end_time DATETIME
            )
        """))

    plan = migration_plan(setup["db"])
    labels = {label for label, _, _ in plan}
    expected = {
        "index MSP_VEHICLE_SPOT_HISTORY.idx_vehicle_spot_current",
        "index MSP_RESERVATION.idx_reservation_calendar",
        "index MSP_RENTAL_CONTRACT.idx_rental_contract_calendar",
    }
    assert expected.issubset(labels)

    with setup["engine"].begin() as conn:
        conn.execute(text("CREATE INDEX idx_admin_fcm_token ON MSP_ADMIN (fcm_token)"))
        for label, sql, params in plan:
            if label in expected:
                conn.execute(text(sql), params)

    remaining = {label for label, _, _ in migration_plan(setup["db"])}
    assert not expected & remaining


def test_migration_plan_rejects_conflicting_performance_index(setup):
    with setup["engine"].begin() as conn:
        conn.execute(text("""
            CREATE TABLE MSP_VEHICLE_SPOT_HISTORY (
                history_id INTEGER PRIMARY KEY,
                vehicle_id VARCHAR(36) NOT NULL,
                spot_master_id VARCHAR(36) NOT NULL,
                released_at DATETIME
            )
        """))
        conn.execute(text(
            "CREATE INDEX idx_vehicle_spot_current ON MSP_VEHICLE_SPOT_HISTORY (vehicle_id)"))

    with pytest.raises(ValueError, match="idx_vehicle_spot_current has an incompatible definition"):
        migration_plan(setup["db"])


def test_missing_role_has_seed_plan_but_is_not_written(setup):
    roles = setup["db"].table("MSP_ROLE")
    with setup["engine"].begin() as conn:
        conn.execute(delete(roles).where(roles.c.role_code == GENERAL))
    plan = migration_plan(setup["db"])
    assert any(label == "seed role " + GENERAL for label, sql, params in plan)
    assert any(label == "seed role " + GENERAL for label, sql, params in migration_plan(setup["db"]))


def test_missing_request_table_has_read_only_creation_plan(setup):
    table = setup["db"].table("MSP_RENTAL_ADMIN_REQUEST")
    table.drop(setup["engine"])
    plan = migration_plan(setup["db"])
    statements = [sql for label, sql, params in plan if label.startswith("create MSP_RENTAL_ADMIN_REQUEST")]
    assert len(statements) == 1 and "uq_rental_admin_request_email" in statements[0]
    assert "MSP_RENTAL_ADMIN_REQUEST" not in inspect(setup["engine"]).get_table_names()


def test_existing_rental_user_gets_refresh_token_table_plan(setup):
    with setup["engine"].begin() as connection:
        connection.execute(text("""
            CREATE TABLE MSP_RENTAL_USER (
                uid_token VARCHAR(36) PRIMARY KEY,
                fcm_token VARCHAR(512),
                fcm_token_updated_at DATETIME
            )
        """))
    plan = migration_plan(setup["db"])
    labels = {label for label, _, _ in plan}
    assert "add MSP_RENTAL_USER.user_access_revoked_at" in labels
    assert "add MSP_RENTAL_USER.passport_img_key" not in labels
    assert "add MSP_RENTAL_USER.passport_number_enc" in labels
    assert "add MSP_RENTAL_USER.driver_license_number_enc" in labels
    assert "add MSP_RENTAL_USER.sns_info" in labels
    assert "create MSP_RENTAL_USER_REFRESH_TOKEN (nadri user sessions)" in labels


def test_existing_paypal_webhook_table_requires_event_uniqueness(setup):
    with setup["engine"].begin() as connection:
        connection.execute(text("""
            CREATE TABLE MSP_PAYPAL_WEBHOOK_EVENT (
                webhook_event_id INTEGER PRIMARY KEY,
                paypal_event_id VARCHAR(100) NOT NULL,
                payment_environment VARCHAR(10) NOT NULL
            )
        """))
    plan = migration_plan(setup["db"])
    assert any(label == "unique MSP_PAYPAL_WEBHOOK_EVENT.event_id" for label, _, _ in plan)


def test_request_uniqueness_required_in_migration_preflight(setup, monkeypatch):
    from app import migrate
    inspector = inspect(setup["engine"])
    original = inspector.get_unique_constraints
    monkeypatch.setattr(inspector, "get_unique_constraints", lambda name: [] if name == "MSP_RENTAL_ADMIN_REQUEST" else original(name))
    monkeypatch.setattr(migrate, "inspect", lambda engine: inspector)
    with pytest.raises(ValueError, match="request uniqueness"):
        migration_plan(setup["db"])


def reflected_columns(setup, monkeypatch, transform):
    from app import migrate
    inspector = inspect(setup["engine"])
    original = inspector.get_columns
    monkeypatch.setattr(inspector, "get_columns", lambda name: transform(name, original(name)))
    monkeypatch.setattr(migrate, "inspect", lambda engine: inspector)


@pytest.mark.parametrize("existing", [[], ["introduction"], ["contact_email"]])
def test_profile_migration_only_adds_missing_columns(setup, monkeypatch, existing):
    from app.rental_schema import metadata
    assert "MSP_PAYPAL_ONBOARDING" not in metadata.tables
    metadata.tables["MSP_RENTAL_NOTIFICATION"].create(setup["engine"])
    metadata.tables["MSP_RENTAL_ONSITE_REQUEST"].create(setup["engine"])
    profile = {"introduction", "contact_email"}
    reflected_columns(setup, monkeypatch, lambda name, columns:
        [column for column in columns if column["name"] not in profile - set(existing)] if name == "MSP_SPOT_RENT" else columns)
    plan = migration_plan(setup["db"])
    labels = {label for label, _, _ in plan}
    assert labels == {"index MSP_ADMIN.fcm_token"} | {"add MSP_SPOT_RENT." + name for name in profile - set(existing)}
    assert "introduction" in setup["db"].table("MSP_SPOT_RENT").c


def test_customer_privacy_plan_preserves_uid_types_and_does_not_write(setup, monkeypatch):
    from sqlalchemy.dialects.mysql import VARCHAR
    from test_nadri_flow import prepare_rental_schema
    prepare_rental_schema(setup)
    with setup['engine'].begin() as connection:
        connection.execute(text('ALTER TABLE MSP_RENTAL_USER DROP COLUMN account_deleted_at'))
    targets = {'MSP_RESERVATION', 'MSP_RENTAL_CONTRACT', 'MSP_RENTAL_HANDOVER'}
    def older(name, columns):
        return [{**column, 'nullable': False, 'type': VARCHAR(36, charset='utf8mb4', collation='utf8mb4_unicode_ci'),
                 'comment': 'customer reference'} if name in targets and column['name'] == 'uid_token' else column
                for column in columns]
    reflected_columns(setup, monkeypatch, older)
    plan = migration_plan(setup['db'])
    changes = [(label, sql) for label, sql, _ in plan if label.startswith('allow deleted customer NULL')]
    assert len(changes) == 3
    assert all('NOT NULL' not in sql and 'CHARACTER SET utf8mb4' in sql and 'COLLATE utf8mb4_unicode_ci' in sql
               and 'customer reference' in sql for _, sql in changes)
    assert any(label == 'add MSP_RENTAL_USER.account_deleted_at' for label, _, _ in plan)
    assert 'account_deleted_at' not in {column['name'] for column in inspect(setup['engine']).get_columns('MSP_RENTAL_USER')}


def test_new_spot_table_plan_includes_profile_columns(setup):
    setup["db"].table("MSP_SPOT_RENT").drop(setup["engine"])
    plan = migration_plan(setup["db"])
    labels = [label for label, _, _ in plan]
    creation = next(i for i, label in enumerate(labels) if label.startswith("create MSP_SPOT_RENT"))
    assert labels[creation + 1:creation + 3] == ["add MSP_SPOT_RENT.introduction", "add MSP_SPOT_RENT.contact_email"]
    assert "MSP_SPOT_RENT" not in inspect(setup["engine"]).get_table_names()


@pytest.mark.parametrize("nullable", [True, False])
def test_phone_expansion_preserves_attributes_and_is_read_only(setup, monkeypatch, nullable):
    def previous(name, columns):
        return [{**column, "type": mysql.VARCHAR(20, charset="utf8mb4", collation="utf8mb4_bin"),
                 "nullable": nullable, "comment": "Account's phone", "default": None}
                if name == "MSP_ADMIN" and column["name"] == "phone" else column for column in columns]
    reflected_columns(setup, monkeypatch, previous)
    sql = next(sql for label, sql, params in migration_plan(setup["db"]) if label.startswith("expand MSP_ADMIN.phone"))
    assert "VARCHAR(200)" in sql and "CHARACTER SET utf8mb4" in sql and "COLLATE utf8mb4_bin" in sql
    assert "Account''s phone" in sql
    assert ("NOT NULL" in sql) == (not nullable)
    assert any(label.startswith("expand MSP_ADMIN.phone") for label, _, _ in migration_plan(setup["db"]))


@pytest.mark.parametrize("length", [200, 255])
def test_phone_migration_does_not_shrink_existing_column(setup, monkeypatch, length):
    reflected_columns(setup, monkeypatch, lambda name, columns: [
        {**column, "type": VARCHAR(length)} if name == "MSP_ADMIN" and column["name"] == "phone" else column
        for column in columns])
    assert not any(label.startswith("expand MSP_ADMIN.phone") for label, _, _ in migration_plan(setup["db"]))


def test_phone_custom_default_requires_review(setup, monkeypatch):
    reflected_columns(setup, monkeypatch, lambda name, columns: [
        {**column, "type": VARCHAR(20), "default": "'custom'"} if name == "MSP_ADMIN" and column["name"] == "phone" else column
        for column in columns])
    with pytest.raises(ValueError, match="custom storage/default"):
        migration_plan(setup["db"])


def test_incompatible_existing_profile_column_requires_review(setup, monkeypatch):
    reflected_columns(setup, monkeypatch, lambda name, columns: [
        {**column, "type": VARCHAR(30)} if name == "MSP_SPOT_RENT" and column["name"] == "introduction" else column
        for column in columns])
    with pytest.raises(ValueError, match="introduction has an incompatible"):
        migration_plan(setup["db"])
