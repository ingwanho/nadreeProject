import re
import secrets
import string
import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.admin_spot_history import record_assignment
from app.db import require_columns, transaction
from app.errors import Problem
from app.reservation_payments import checkout_enabled
from app.headers import bearer
from app.responses import AdminAccountDeletion, Admins, Applicants, CreatedSpot, Hierarchy, PrimaryResult, ShopProfile, ShopResult, Status, ShopPayPalMerchantResult
from app.schemas import AdminId, RequestAction, Shop, ShopPayPalMerchant, SpotCreate
from app.rental_common import context, editable_spot, lock_key, resolve_spot
from app.spot_hierarchy import active_predicate, unit_name
from app.security import (GENERAL, PRIMARY, SESSION_MARKER, active_spot, check_contract, in_subtree,
                          now, principal, roles)

router = APIRouter(tags=["W02 Organizations and admins"], dependencies=[bearer])
DB = Depends(transaction, scope="function")
CHILD_LEVELS = {"org": "region", "region": "local", "local": "spot"}


def representative(request, session):
    actor = principal(request, session)
    root = active_spot(request, session, actor, representative=True, lock=True)
    return actor, root


def new_invite_code(session, rent):
    alphabet = string.ascii_uppercase + string.digits
    for _ in range(10):
        candidate = "".join(secrets.choice(alphabet) for _ in range(8))
        lock_key(session, "invite-code", candidate)
        if not session.scalar(select(rent.c.spot_master_id).where(rent.c.invite_code == candidate)):
            return candidate
    raise Problem(503, "INVITE_CODE_GENERATION_FAILED")


def member(session, db, admin_id, root):
    table = db.table("MSP_ADMIN")
    row = session.execute(select(table).where(table.c.admin_id == admin_id, table.c.is_active == 1,
        table.c.primary_spot_master_id == root["spot_master_id"]).with_for_update()).mappings().first()
    if not row:
        raise Problem(404, "ADMIN_NOT_FOUND")
    scope = db.table("MSP_ADMIN_SPOT_SCOPE")
    if not session.execute(select(scope.c.admin_id).where(scope.c.admin_id == admin_id,
        scope.c.spot_master_id == root["spot_master_id"], scope.c.access_type == "manage")).first():
        raise Problem(409, "ADMIN_SCOPE_INCONSISTENT")
    return dict(row)


def set_role(session, db, admin_id, value):
    mapping = db.table("MSP_ADMIN_ROLE")
    session.execute(delete(mapping).where(mapping.c.admin_id == admin_id, mapping.c.role_code.in_([PRIMARY, GENERAL])))
    session.execute(mapping.insert().values(admin_id=admin_id, role_code=value, assigned_at=now()))


@router.post("/nadreego/admin/roleChange", response_model=PrimaryResult)
def change_role(body: AdminId, request: Request, session: Session = DB):
    actor, root = representative(request, session)
    from app.account_deletion_scope import account_change_allowed
    account_change_allowed(request, actor.admin["admin_id"])
    account_change_allowed(request, body.adminId)
    db = request.app.state.db
    target = member(session, db, body.adminId, root)
    if body.adminId == actor.admin["admin_id"]:
        return {"status": "success", "primaryAdminId": body.adminId}
    if roles(session, db, target["admin_id"]) & {PRIMARY, GENERAL} != {GENERAL}:
        raise Problem(409, "TARGET_ROLE_INVALID")
    admins, mapping = db.table("MSP_ADMIN"), db.table("MSP_ADMIN_ROLE")
    primaries = session.scalars(select(admins.c.admin_id).join(mapping, admins.c.admin_id == mapping.c.admin_id)
        .where(admins.c.primary_spot_master_id == root["spot_master_id"], admins.c.is_active == 1,
               mapping.c.role_code == PRIMARY, or_(mapping.c.expires_at.is_(None), mapping.c.expires_at > now()))).all()
    if primaries != [actor.admin["admin_id"]]:
        raise Problem(409, "PRIMARY_ADMIN_INCONSISTENT")
    # Serialize demotion with issuance of the outgoing primary's chat session.
    from app.security import lock_account
    lock_account(request, session, actor.admin["admin_id"], actor.session_id)
    from app.chat import revoke_admin_chat
    revoke_admin_chat(request, actor.admin["admin_id"])
    revoke_admin_chat(request, target["admin_id"])
    set_role(session, db, actor.admin["admin_id"], GENERAL)
    set_role(session, db, target["admin_id"], PRIMARY)
    return {"status": "success", "primaryAdminId": target["admin_id"]}


@router.get("/nadreego/shop/admin", response_model=Admins)
def list_admins(request: Request, session: Session = DB):
    actor = principal(request, session)
    root = active_spot(request, session, actor)
    db = request.app.state.db
    table = db.table("MSP_ADMIN")
    rows = session.execute(select(table).where(table.c.primary_spot_master_id == root["spot_master_id"],
        table.c.is_active == 1).order_by(table.c.admin_id)).mappings().all()
    items = []
    for row in rows:
        granted = roles(session, db, row["admin_id"])
        if granted & {PRIMARY, GENERAL}:
            items.append({"adminId": row["admin_id"], "name": row["admin_name"], "email": row["email"],
                          "role": PRIMARY if PRIMARY in granted else GENERAL})
    return {"status": "success", "admin": items}


@router.post("/nadreego/shop/adminDelete", response_model=Status,
             description="A primary administrator removes a general administrator. Unfinished work approved by that administrator is transferred to the primary administrator of the same shop. Reservation, rental, payment, and vehicle states are preserved. If exactly one eligible primary administrator cannot be identified, returns 409 PRIMARY_ADMIN_REQUIRED_FOR_HANDOVER.")
def delete_admin(body: AdminId, request: Request, session: Session = DB):
    actor, root = representative(request, session)
    from app.account_deletion_scope import account_change_allowed
    account_change_allowed(request, body.adminId)
    db = request.app.state.db
    target = member(session, db, body.adminId, root)
    if roles(session, db, target["admin_id"]) & {PRIMARY, GENERAL} != {GENERAL}:
        raise Problem(409, "PRIMARY_ADMIN_CANNOT_BE_REMOVED")
    from app.admin_rental_exit import transfer_approved_work
    transfer_approved_work(db, session, root["spot_master_id"], body.adminId)
    from app.chat import revoke_admin_chat
    revoke_admin_chat(request, body.adminId)
    # Remove rental membership, not a shared account or its unrelated web roles.
    mapping = db.table("MSP_ADMIN_ROLE")
    session.execute(delete(mapping).where(mapping.c.admin_id == body.adminId, mapping.c.role_code == GENERAL))
    tokens = db.table("MSP_REFRESH_TOKEN")
    session.execute(update(tokens).where(tokens.c.admin_id == body.adminId, tokens.c.user_agent == SESSION_MARKER,
        tokens.c.revoked_at.is_(None)).values(revoked_at=now()))
    admins = db.table("MSP_ADMIN")
    session.execute(update(admins).where(admins.c.admin_id == body.adminId)
                    .values(fcm_token=None, fcm_token_updated_at=now()))
    return {"status": "success"}


@router.delete("/nadreego/admin/account", response_model=AdminAccountDeletion,
               summary="Withdraw the authenticated administrator account",
               description="No request body. General administrators transfer their approved unfinished work to the primary administrator of the same shop, then withdraw only their own account. Reservations, rentals, vehicles, and payments are neither canceled nor deleted. Primary administrators can withdraw all administrators, including themselves, and deactivate their shop and all descendant shops only after reservations, rentals, vehicle recovery, refunds, and settlement are complete throughout that subtree. Otherwise, returns 409 DELETION_OBLIGATIONS_REMAIN and preserves roles, sessions, and business state. The scope is limited to the same contract, company, and subtree; ancestors, siblings, and other companies are excluded. Existing authentication, active-shop, contract, and manage-permission checks apply.")
def delete_own_admin_account(request: Request, session: Session = DB):
    actor = principal(request, session)
    from app.account_deletion_scope import account_change_allowed
    account_change_allowed(request, actor.admin["admin_id"])
    root = active_spot(request, session, actor, lock=True)
    db = request.app.state.db
    admins, mapping = db.table("MSP_ADMIN"), db.table("MSP_ADMIN_ROLE")
    delete_subtree = PRIMARY in roles(session, db, actor.admin["admin_id"])
    spots = [root]
    if delete_subtree:
        master = db.table("MSP_SPOT_MASTER")
        condition = ((master.c.contract_id == root["contract_id"]) & (master.c.org_id == root["org_id"]) &
                     or_(master.c.spot_master_id == root["spot_master_id"],
                         master.c.unit_code.startswith(root["unit_code"] + "-", autoescape=True)))
        locked = set()
        while True:
            spots = session.execute(select(master).where(condition)
                .order_by(master.c.unit_code, master.c.spot_master_id).with_for_update()).mappings().all()
            spot_ids = {spot["spot_master_id"] for spot in spots}
            if spot_ids == locked:
                break
            # A descendant may have been created while waiting for its parent
            # lock. Re-read after all existing parents are locked.
            locked = spot_ids
    query = select(admins.c.admin_id).where(admins.c.primary_spot_master_id.in_(
        [spot["spot_master_id"] for spot in spots]))
    if delete_subtree:
        query = query.where(admins.c.admin_id.in_(select(mapping.c.admin_id).where(
            mapping.c.role_code.in_([PRIMARY, GENERAL]))))
    else:
        query = query.where(admins.c.admin_id == actor.admin["admin_id"])
    # The spot lock serializes membership/role changes; account locks prevent
    # login, refresh and chat issuance from restoring a removed session.
    admin_ids = session.scalars(query.order_by(admins.c.admin_id).with_for_update()).all()
    # A representative's old DELETE must not revoke a descendant whose
    # recoverable privacy request is already in progress.
    for admin_id in admin_ids:
        account_change_allowed(request, admin_id)
    from app.account_deletion_scope import new_work_allowed, pending_scope_allowed
    pending_scope_allowed(request.app.state.deletions, {
        "scope": "SUBTREE" if delete_subtree else "SELF",
        "admins": [{"id": ident} for ident in admin_ids],
        "spots": [{"id": spot["spot_master_id"]} for spot in spots]})
    for spot in spots:
        new_work_allowed(db, session, spot["spot_master_id"], lock=True)
    from app.security import lock_account
    lock_account(request, session, actor.admin["admin_id"], actor.session_id)
    if delete_subtree:
        from app.account_deletion_scope import outstanding
        work = outstanding(db, session, {"scope": "SUBTREE", "spots": [{"id": spot["spot_master_id"]} for spot in spots]})
        if any(work.values()):
            raise Problem(409, "DELETION_OBLIGATIONS_REMAIN", request_outcome={"nextAction": "SETTLE_OUTSTANDING_WORK"})
    else:
        from app.admin_rental_exit import transfer_approved_work
        transfer_approved_work(db, session, root["spot_master_id"], actor.admin["admin_id"])
    from app.chat import revoke_admin_chat
    for admin_id in admin_ids:
        revoke_admin_chat(request, admin_id)
    session.execute(delete(mapping).where(mapping.c.admin_id.in_(admin_ids),
        mapping.c.role_code.in_([PRIMARY, GENERAL])))
    current = now()
    tokens = db.table("MSP_REFRESH_TOKEN")
    session.execute(update(tokens).where(tokens.c.admin_id.in_(admin_ids),
        tokens.c.user_agent == SESSION_MARKER, tokens.c.revoked_at.is_(None)).values(revoked_at=current))
    session.execute(update(admins).where(admins.c.admin_id.in_(admin_ids))
                    .values(fcm_token=None, fcm_token_updated_at=current))
    if delete_subtree:
        session.execute(update(master).where(master.c.spot_master_id.in_(spot_ids)).values(is_active=0))
        for level in ("org", "region", "local", "spot"):
            codes = [spot["unit_code"] for spot in spots if spot["hierarchy_level"] == level]
            if codes:
                normal = db.table("MSP_" + level.upper())
                session.execute(update(normal).where(normal.c.contract_id == root["contract_id"],
                    normal.c.unit_code.in_(codes)).values(is_active=0))
    return {"status": "success", "deleted": True, "scope": "SUBTREE" if delete_subtree else "SELF",
            "spotMasterId": root["spot_master_id"], "deletedAdminCount": len(admin_ids),
            "deletedSpotCount": len(spots) if delete_subtree else 0}


@router.get("/nadreego/shop/profile", response_model=ShopProfile, summary="Get the complete shop profile")
def shop_profile(request: Request, spotMasterId: str | None = Query(None, max_length=36), session: Session = DB):
    _, root = context(request, session)
    root = resolve_spot(request, session, root, spotMasterId)
    table = request.app.state.db.table("MSP_SPOT_RENT")
    row = session.execute(select(table).where(table.c.spot_master_id == root["spot_master_id"])).mappings().first()
    if not row:
        raise Problem(404, "RENTAL_SPOT_NOT_CONFIGURED")
    return {"status": "success", "spotMasterId": root["spot_master_id"], "spotCode": root["unit_code"],
        "shopName": unit_name(root), "companyId": root["org_id"], "contact": root["phone"],
        "email": row.get("contact_email"), "address": root["address"], "location": root["address"],
        "lat": root["lat"], "lng": root["lng"], "addressDetail": row.get("address_detail"),
        "zipCode": root["zip_code"], "directions": row.get("directions"),
        "introduction": row.get("introduction"), "deliveryServiceType": row["delivery_service_type"]}


@router.put("/nadreego/shop/paypal-merchant", response_model=ShopPayPalMerchantResult, summary="Disconnect the shop PayPal account",
            description="Only the primary administrator directly assigned to the shop can disconnect its account (merchantId=null). Direct merchant ID input returns 409 PAYPAL_ONBOARDING_REQUIRED. To connect an account, use paypal-onboarding/start followed by verify.")
def update_paypal_merchant(body: ShopPayPalMerchant, request: Request, session: Session = DB):
    actor, root = context(request, session, write=True, representative=True)
    target = editable_spot(request, session, actor, root, body.spotMasterId)
    if target["spot_master_id"] != root["spot_master_id"]:
        raise Problem(403, "PAYPAL_DIRECT_PRIMARY_REQUIRED")
    if body.merchantId is not None:
        raise Problem(409, "PAYPAL_ONBOARDING_REQUIRED")
    table = request.app.state.db.table("MSP_SPOT_RENT")
    require_columns(table, {"paypal_merchant_id": body.merchantId, "paypal_environment": None})
    row = session.execute(select(table).where(table.c.spot_master_id == target["spot_master_id"])
                          .with_for_update()).mappings().first()
    if not row:
        raise Problem(404, "RENTAL_SPOT_NOT_CONFIGURED")
    environment = request.app.state.settings.paypal_environment if body.merchantId else None
    session.execute(update(table).where(table.c.spot_master_id == target["spot_master_id"]).values(
        paypal_merchant_id=body.merchantId, paypal_environment=environment, updated_at=now()))
    return {"status": "success", "spotMasterId": target["spot_master_id"],
            "merchantId": body.merchantId, "paymentEnvironment": environment,
            "onlinePaymentEnabled": checkout_enabled(request.app.state.settings),
            "newReservationPaymentMethod": request.app.state.settings.reservation_payment_method}


@router.get("/nadreego/shop/paypal-merchant", response_model=ShopPayPalMerchantResult, summary="Get shop PayPal merchant settings")
def get_paypal_merchant(request: Request, spotMasterId: str = Query(..., min_length=1, max_length=36),
                        session: Session = DB):
    actor, root = context(request, session)
    target = editable_spot(request, session, actor, root, spotMasterId)
    table = request.app.state.db.table("MSP_SPOT_RENT")
    require_columns(table, {"paypal_merchant_id": None, "paypal_environment": None})
    row = session.execute(select(table).where(table.c.spot_master_id == target["spot_master_id"])).mappings().first()
    if not row:
        raise Problem(404, "RENTAL_SPOT_NOT_CONFIGURED")
    return {"status": "success", "spotMasterId": target["spot_master_id"],
            "merchantId": row["paypal_merchant_id"], "paymentEnvironment": row["paypal_environment"],
            "onlinePaymentEnabled": checkout_enabled(request.app.state.settings),
            "newReservationPaymentMethod": request.app.state.settings.reservation_payment_method}


@router.post("/nadreego/shop/update", response_model=ShopResult,
             description="If spotMasterId is omitted, uses the current shop. Primary administrators can update profiles for their own shop and descendant shops. General administrators can update only deliveryServiceType for their directly assigned shop. Required fields cannot be cleared with null or empty values. For optional fields, empty strings are preserved and null clears the value. Send lat and lng together.")
def update_shop(body: Shop, request: Request, session: Session = DB):
    actor, root = context(request, session, write=True)
    fields = body.model_fields_set - {"spotMasterId"}
    if not fields:
        raise Problem(422, "EMPTY_OR_NULL_UPDATE")
    if fields - {"deliveryServiceType"} and PRIMARY not in roles(session, request.app.state.db, actor.admin["admin_id"]):
        raise Problem(403, "PRIMARY_ADMIN_REQUIRED")
    root = editable_spot(request, session, actor, root, body.spotMasterId)
    for field in fields & {"shopName", "location", "email", "lat", "lng", "deliveryServiceType"}:
        value = getattr(body, field)
        if value is None or isinstance(value, str) and not value.strip():
            raise Problem(422, "REQUIRED_SHOP_FIELD")
    if ("lat" in fields) != ("lng" in fields):
        raise Problem(422, "COORDINATE_PAIR_REQUIRED")
    # Empty optional strings preserve existing values; explicit null clears them.
    fields = {name for name in fields if getattr(body, name) != ""}
    db = request.app.state.db
    master, rent = db.table("MSP_SPOT_MASTER"), db.table("MSP_SPOT_RENT")
    values = {column: getattr(body, name) for name, column in
              [("location", "address"), ("contact", "phone"),
               ("lat", "lat"), ("lng", "lng"), ("zipCode", "zip_code")]
              if name in fields}
    level = root["hierarchy_level"]
    if "shopName" in fields:
        values["unit_name"] = body.shopName
        values["spot_name"] = body.shopName if level == "spot" else None
        if level in ("org", "region", "local"):
            values[level + "_name"] = body.shopName
    extra = {column: getattr(body, name) for name, column in
             [("introduction", "introduction"), ("email", "contact_email"), ("deliveryServiceType", "delivery_service_type"),
              ("addressDetail", "address_detail"), ("directions", "directions")]
             if name in fields}
    require_columns(master, values)
    require_columns(rent, extra)
    rent_row = session.execute(select(rent).where(rent.c.spot_master_id == root["spot_master_id"])).mappings().first()
    if not rent_row:
        raise Problem(409, "RENTAL_SPOT_NOT_CONFIGURED")
    if values:
        session.execute(update(master).where(master.c.spot_master_id == root["spot_master_id"]).values(**values))
        # Keep normalized hierarchy names/contact data consistent with the master.
        if level in ["org", "region", "local", "spot"]:
            normalized = db.table("MSP_" + level.upper())
            normalized_values = {key: value for key, value in values.items()
                if key not in ("unit_name", "spot_name", "org_name", "region_name", "local_name")}
            if "shopName" in fields:
                normalized_values[level + "_name"] = body.shopName
            require_columns(normalized, normalized_values)
            result = session.execute(update(normalized).where(normalized.c[level + "_id"] == root[level + "_id"])
                                     .values(**normalized_values))
            if result.rowcount != 1:
                raise Problem(409, "ORGANIZATION_MAPPING_INCONSISTENT")
            if "shopName" in fields and level in ["org", "region", "local"]:
                session.execute(update(master).where(master.c[level + "_id"] == root[level + "_id"],
                    master.c.org_id == root["org_id"], master.c.contract_id == root["contract_id"])
                    .values(**{level + "_name": body.shopName}))
    if extra:
        session.execute(update(rent).where(rent.c.spot_master_id == root["spot_master_id"]).values(**extra))
    return {"status": "success", "spotMasterId": root["spot_master_id"],
            "deliveryServiceType": extra.get("delivery_service_type", rent_row["delivery_service_type"])}


@router.get("/api/v1/organizations/spots/hierarchy", response_model=Hierarchy)
def hierarchy(request: Request, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
              search: str = Query("", max_length=100), unit_type: str = Query("", max_length=20),
              is_active: int = Query(-1, ge=-1, le=1), has_manager: int = Query(-1, ge=-1, le=1),
              includeSelf: bool = Query(False), session: Session = DB):
    actor = principal(request, session)
    root = active_spot(request, session, actor)
    db = request.app.state.db
    table = db.table("MSP_SPOT_MASTER")
    admins, mapping, role = db.table("MSP_ADMIN"), db.table("MSP_ADMIN_ROLE"), db.table("MSP_ROLE")
    scope = db.table("MSP_ADMIN_SPOT_SCOPE")
    managers = (select(admins.c.primary_spot_master_id.label("spot_master_id"), func.min(admins.c.admin_name).label("manager_name"))
        .join(mapping, admins.c.admin_id == mapping.c.admin_id).join(role, role.c.role_code == mapping.c.role_code)
        .join(scope, (scope.c.admin_id == admins.c.admin_id) & (scope.c.spot_master_id == admins.c.primary_spot_master_id))
        .where(admins.c.is_active == 1, mapping.c.role_code == PRIMARY, role.c.is_active == 1, scope.c.access_type == "manage",
               or_(mapping.c.expires_at.is_(None), mapping.c.expires_at > now()))
        .group_by(admins.c.primary_spot_master_id).subquery())
    source = table.outerjoin(managers, table.c.spot_master_id == managers.c.spot_master_id)
    # A segment delimiter prevents ORG01 from matching ORG010.
    condition = (table.c.contract_id == root["contract_id"]) & (table.c.org_id == root["org_id"]) & table.c.unit_code.startswith(root["unit_code"] + "-", autoescape=True)
    if includeSelf:
        condition |= table.c.spot_master_id == root["spot_master_id"]
    active = active_predicate(table)
    if search:
        own_name = table.c.unit_name if "unit_name" in table.c else table.c.spot_name
        condition &= or_(own_name.contains(search, autoescape=True), table.c.unit_code.contains(search, autoescape=True),
                         managers.c.manager_name.contains(search, autoescape=True))
    if unit_type:
        condition &= table.c.hierarchy_level == unit_type
    if is_active != -1:
        condition &= active if is_active else ~active
    if has_manager != -1:
        condition &= managers.c.spot_master_id.is_not(None) if has_manager else managers.c.spot_master_id.is_(None)
    total = session.scalar(select(func.count()).select_from(source).where(condition))
    rows = session.execute(select(table, managers.c.manager_name, active.label("effective_is_active")).select_from(source).where(condition).order_by(table.c.unit_code, table.c.spot_master_id)
                           .offset(offset).limit(limit)).mappings().all()
    keys = ["spot_master_id", "unit_code", "spot_name", "hierarchy_level", "org_name", "region_name", "is_active"]
    primary = PRIMARY in roles(session, db, actor.admin["admin_id"])
    company = session.execute(select(table.c.spot_master_id, table.c.unit_code).where(
        table.c.org_id == root["org_id"], table.c.contract_id == root["contract_id"])).all()
    parents = {item.unit_code: item.spot_master_id for item in company}
    vehicles, rental, membership = (db.table(name) for name in ("MSP_VEHICLE", "MSP_RENTAL_VEHICLE", "MSP_VEHICLE_SPOT_HISTORY"))
    counts = dict(session.execute(select(membership.c.spot_master_id, func.count(func.distinct(vehicles.c.vehicle_id)))
        .join(vehicles, vehicles.c.vehicle_id == membership.c.vehicle_id)
        .join(rental, rental.c.vehicle_id == vehicles.c.vehicle_id)
        .where(membership.c.spot_master_id.in_([r["spot_master_id"] for r in rows]), membership.c.released_at.is_(None))
        .group_by(membership.c.spot_master_id)).all())
    return {"items": [{**{k: row.get(k) for k in keys}, "spot_name": unit_name(row), "is_active": bool(row["effective_is_active"]),
                       "directVehicleCount": counts.get(row["spot_master_id"], 0),
                       "manager_name": row["manager_name"], "companyId": row["org_id"],
                       "parentSpotMasterId": parents.get(row["unit_code"].rsplit("-", 1)[0]),
                       "canEditProfile": primary and bool(row["effective_is_active"]),
                       "canEditPricing": bool(row["effective_is_active"]) and (primary or row["spot_master_id"] == root["spot_master_id"]),
                       "canEditDelivery": bool(row["effective_is_active"]) and (primary or row["spot_master_id"] == root["spot_master_id"]),
                       "canCreateChild": primary and bool(row["effective_is_active"]) and row["hierarchy_level"] in CHILD_LEVELS} for row in rows],
            "total": total, "currentSpotMasterId": root["spot_master_id"], "companyId": root["org_id"],
            "isCompanyPrimary": primary and root["hierarchy_level"] == "org"}


@router.post("/api/v1/organizations/spots", response_model=CreatedSpot,
             description="Creates a child of the locked parent master node at the next level: org to region, region to local, or local to spot. The legacy unit_type field remains accepted as a hint, but cannot skip levels; org is still forbidden. Spot, team, and agency parents cannot create children. Every child receives a master row, a matching normalized hierarchy row, and rental settings.")
def create_spot(body: SpotCreate, request: Request, session: Session = DB):
    actor, root = representative(request, session)
    if body.unit_type == "org":
        raise Problem(403, "TOP_LEVEL_ORG_FORBIDDEN")
    db = request.app.state.db
    table = db.table("MSP_SPOT_MASTER")
    # The existing request field carries the master key for every level.
    parent_master_id = body.parent_spot_id
    parent = session.execute(select(table).where(table.c.spot_master_id == parent_master_id,
        table.c.is_active == 1).with_for_update()).mappings().first()
    if not parent or not in_subtree(root, parent):
        raise Problem(404, "PARENT_SPOT_NOT_FOUND")
    from app.account_deletion_scope import new_work_allowed
    new_work_allowed(db, session, parent["spot_master_id"], lock=True)
    check_contract(session, db, parent, request.app.state.settings)
    child_level = CHILD_LEVELS.get(parent["hierarchy_level"])
    if child_level is None:
        raise Problem(422, "CHILD_HIERARCHY_NOT_SUPPORTED")
    required_ancestors = {"region": ("org_id",), "local": ("org_id", "region_id"),
                          "spot": ("org_id", "region_id", "local_id")}[child_level]
    if any(not parent.get(ancestor) for ancestor in required_ancestors):
        raise Problem(422, "PARENT_HIERARCHY_INCOMPLETE")
    if child_level == "spot":
        if not body.address or not body.address.strip() or body.email is None or body.lat is None or body.lng is None:
            raise Problem(422, "REQUIRED_SHOP_PROFILE_MISSING")
    end = body.contract_end or parent["contract_end"]
    start = body.contract_start or parent["contract_start"]
    if ((start and end and start > end) or (parent["contract_end"] and end and end > parent["contract_end"])
            or (parent["contract_start"] and start and start < parent["contract_start"])):
        raise Problem(422, "CONTRACT_DATES_INVALID")
    prefix = {"region": "R", "local": "L", "spot": "SP"}[child_level]
    stem = parent["unit_code"] + "-" + prefix
    codes = session.scalars(select(table.c.unit_code).where(table.c.unit_code.startswith(stem, autoescape=True))).all()
    pattern = re.compile(re.escape(stem) + r"(\d+)$")
    own_name = table.c.unit_name if "unit_name" in table.c else table.c.spot_name
    same_name = session.execute(select(table.c.unit_code).where(table.c.contract_id == parent["contract_id"],
        table.c.org_id == parent["org_id"], own_name == body.spot_name)).scalars().all()
    if any(pattern.fullmatch(code) for code in same_name):
        raise Problem(409, "DUPLICATE_SPOT_NAME")
    sequence = max([int(m[1]) for code in codes if (m := pattern.fullmatch(code))] + [0]) + 1
    unit_code = stem + f"{sequence:02d}"
    ident = str(uuid.uuid4())
    values = {"spot_master_id": ident, "contract_id": parent["contract_id"], "org_id": parent["org_id"],
              "org_name": parent.get("org_name"), "region_id": parent.get("region_id"), "local_id": parent.get("local_id"),
              "region_name": parent.get("region_name"), "local_name": parent.get("local_name"),
              "unit_code": unit_code, "unit_name": body.spot_name,
              "spot_name": body.spot_name if child_level == "spot" else None,
              "hierarchy_level": child_level, "phone": body.phone, "biz_reg_num": body.biz_reg_num,
              "address": body.address,
              "zip_code": body.zip_code, "lat": body.lat, "lng": body.lng,
              "contract_start": start, "contract_end": end, "is_active": 1}
    # spot_id is a legacy normalized-key bridge. Newer shared schemas use only
    # spot_master_id for rental scope, so write it only when the column exists.
    if "spot_id" in table.c:
        values["spot_id"] = ident if child_level == "spot" else None
    values[child_level + "_id"] = ident
    if child_level == "region":
        values.update(region_name=body.spot_name, local_id=None, local_name=None)
    if child_level == "local":
        values.update(local_name=body.spot_name)
    require_columns(table, values)
    normal = db.table("MSP_" + child_level.upper())
    normalized = {k: v for k, v in values.items() if k in normal.c}
    normalized[child_level + "_name"] = body.spot_name
    # Preserve shared-schema constraints in addition to the required ancestry
    # check above, even if the test schema permits nullable ancestor keys.
    for ancestor in ("org_id", "region_id", "local_id"):
        column = normal.c.get(ancestor)
        if column is not None and not column.nullable and normalized.get(ancestor) is None:
            raise Problem(422, "PARENT_HIERARCHY_INCOMPLETE")
    require_columns(normal, normalized)
    session.execute(normal.insert().values(**normalized))
    session.execute(table.insert().values(**values))
    rent = db.table("MSP_SPOT_RENT")
    invite_code = new_invite_code(session, rent) if "invite_code" in rent.c else None
    rent_values = {"spot_master_id": ident, "delivery_service_type": "NONE",
                   "contact_email": str(body.email) if body.email else None, "address_detail": body.address_detail}
    if invite_code is not None:
        rent_values["invite_code"] = invite_code
    require_columns(rent, rent_values)
    session.execute(rent.insert().values(**rent_values))
    return {"spot_id": ident, "unit_code": unit_code, "spot_name": unit_name(values),
            "hierarchy_level": child_level, "phone": body.phone, "biz_reg_num": body.biz_reg_num,
            "address": values["address"], "zip_code": body.zip_code, "lat": body.lat, "lng": body.lng,
            "contract_start": start, "contract_end": end, "is_active": True, "inviteCode": invite_code,
            "email": body.email, "parentSpotMasterId": parent_master_id}


@router.get("/nadreego/shop/adminRequest", response_model=Applicants)
def admin_requests(request: Request, includeSubtree: bool = Query(False), session: Session = DB):
    actor = principal(request, session)
    root = active_spot(request, session, actor, representative=True)
    db = request.app.state.db
    pending, admins, spots = db.table("MSP_RENTAL_ADMIN_REQUEST"), db.table("MSP_ADMIN"), db.table("MSP_SPOT_MASTER")
    target = (spots.c.spot_master_id == root["spot_master_id"])
    if includeSubtree:
        target = ((spots.c.contract_id == root["contract_id"]) &
                  ((spots.c.spot_master_id == root["spot_master_id"]) |
                   spots.c.unit_code.startswith(root["unit_code"] + "-", autoescape=True)))
    rows = session.execute(select(pending.c.email, admins.c.admin_name)
        .select_from(pending.outerjoin(admins, admins.c.admin_id == pending.c.admin_id).join(spots, spots.c.spot_master_id == pending.c.spot_master_id))
        .where(target, pending.c.status == "REQUESTED")
        .order_by(pending.c.requested_at, pending.c.request_id)).mappings().all()
    return {"status": "success", "admins": [{"email": row["email"], "name": row["admin_name"]} for row in rows]}


@router.post("/nadreego/shop/adminRequestAction", response_model=Status)
def admin_request_action(body: RequestAction, request: Request, session: Session = DB):
    actor, root = representative(request, session)
    db = request.app.state.db
    pending, spots = db.table("MSP_RENTAL_ADMIN_REQUEST"), db.table("MSP_SPOT_MASTER")
    if body.spotMasterId:
        target_condition = ((spots.c.contract_id == root["contract_id"]) &
                            ((spots.c.spot_master_id == body.spotMasterId) &
                             (spots.c.unit_code.startswith(root["unit_code"] + "-", autoescape=True) |
                              (spots.c.spot_master_id == root["spot_master_id"]))))
    else:
        target_condition = spots.c.spot_master_id == root["spot_master_id"]
    rows = session.execute(select(pending, spots.c.contract_id.label("target_contract_id"),
                                  spots.c.unit_code.label("target_unit_code"), spots.c.is_active.label("target_active"))
        .join(spots, spots.c.spot_master_id == pending.c.spot_master_id)
        .where(target_condition, pending.c.email == str(body.email).casefold())
        .with_for_update()).mappings().all()
    if len(rows) > 1:
        raise Problem(409, "ADMIN_REQUEST_AMBIGUOUS")
    if not rows:
        raise Problem(404, "ADMIN_REQUEST_NOT_FOUND")
    row = dict(rows[0])
    if row["status"] != "REQUESTED":
        raise Problem(409, "ADMIN_REQUEST_ALREADY_PROCESSED")
    current = now()
    if body.action == "APPROVE":
        # The account lock also serializes approvals for the same applicant at different spots.
        from app.account_deletion_scope import account_change_allowed, new_work_allowed
        new_work_allowed(db, session, row["spot_master_id"], lock=True)
        account_change_allowed(request, row["admin_id"])
        admins = db.table("MSP_ADMIN")
        target = session.execute(select(admins).where(admins.c.admin_id == row["admin_id"])
                                 .with_for_update()).mappings().first()
        if not target or not target["is_active"] or not row["target_active"]:
            raise Problem(409, "APPLICANT_ACCOUNT_UNAVAILABLE")
        if not target["email"] or target["email"].casefold() != row["email"]:
            raise Problem(409, "APPLICANT_EMAIL_CHANGED")
        if (target["primary_spot_master_id"] not in [None, row["spot_master_id"]]
                or target["contract_id"] not in [None, row["target_contract_id"]]):
            raise Problem(409, "APPLICANT_MEMBERSHIP_CONFLICT")
        mapping, role = db.table("MSP_ADMIN_ROLE"), db.table("MSP_ROLE")
        if session.execute(select(mapping.c.admin_id).where(mapping.c.admin_id == target["admin_id"],
                mapping.c.role_code.in_([PRIMARY, GENERAL]))).first():
            raise Problem(409, "APPLICANT_ALREADY_RENTAL_ADMIN")
        if not session.execute(select(role.c.role_code).where(role.c.role_code == GENERAL,
                role.c.is_active == 1)).first():
            raise Problem(503, "RENTAL_ROLE_NOT_CONFIGURED")
        session.execute(update(admins).where(admins.c.admin_id == target["admin_id"])
            .values(primary_spot_master_id=row["spot_master_id"], contract_id=row["target_contract_id"]))
        session.execute(mapping.insert().values(admin_id=target["admin_id"], role_code=GENERAL, assigned_at=current))
        scope = db.table("MSP_ADMIN_SPOT_SCOPE")
        if not session.execute(select(scope.c.admin_id).where(scope.c.admin_id == target["admin_id"],
                scope.c.spot_master_id == row["spot_master_id"], scope.c.access_type == "manage")).first():
            values = {"admin_id": target["admin_id"], "spot_master_id": row["spot_master_id"],
                "unit_code": row["target_unit_code"], "access_type": "manage",
                "granted_at": current, "granted_by": actor.admin["admin_id"]}
            if "spot_id" in scope.c:
                values["spot_id"] = None
            session.execute(scope.insert().values(**values))
        record_assignment(db, session, target["admin_id"], row["spot_master_id"],
                          assigned_at=current, assigned_by=actor.admin["admin_id"])
    result = session.execute(update(pending).where(pending.c.request_id == row["request_id"],
        pending.c.status == "REQUESTED").values(status="APPROVED" if body.action == "APPROVE" else "REJECTED",
            reviewed_at=current, reviewed_by_admin_id=actor.admin["admin_id"]))
    if result.rowcount != 1:
        raise Problem(409, "ADMIN_REQUEST_ALREADY_PROCESSED")
    return {"status": "success"}
