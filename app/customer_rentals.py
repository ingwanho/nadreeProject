import secrets
import uuid
from datetime import date, timedelta, timezone
from decimal import Decimal, InvalidOperation
from time import perf_counter

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import String, func, literal, or_, select, union_all, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.availability import compute_assignment, reservation_history
from app.availability_guard import search_guard
from app.availability_read import load_search, search_metrics, remaining_seconds
from app.availability_visibility import public_search_predicate
from app.db import payment_transaction, request_transaction, require_columns, transaction
from app.errors import Problem
from app.spot_hierarchy import unit_name
from app.fcm import queue_reservation_request
from app.headers import fcm_header, refresh_header
from app.images import image_fields
from app.paypal import execute_refund, identifier
from app.receipt import is_onsite, view as receipt_view
from app.reservation_payments import (EXTERNAL, PAYPAL, checkout_enabled, payment_flags,
                                     payment_method, require_checkout)
from app.merchant_accounts import payment_client, spot_merchant
from app.refunds import prepare_booking_refund
from app.payment_policy import payment_deadline
from app.payment_attempts import attempts, guard_other_attempts, inspect_order, replay_allowed
from app.pricing import daily_price, load_tiers
from app.rental_profile import CONSENT_FIELDS, NUMBER_FIELDS, personal_view, sync_personal
from app.rental_common import contracts_for, day_end, fleet, iso, local_date, location_snapshot, lock_key, midnight
from app.rental_inputs import (NadriAvailability, NadriLogin, NadriPaymentCapture,
                               NadriPaymentOrder, NadriProfile, NadriRentalRequest, ReservationCancel)
from app.responses import (CustomerAccountDeletion, CustomerAvailability, CustomerCancellation, CustomerLogin, Error,
                           CustomerPage, CustomerPayment, CustomerProfileResult,
                           CustomerRequest, CustomerReservationDetail, Status, Tokens)
from app.security import fingerprint, now, sign_user_access, user_principal

router = APIRouter(prefix="/api/v1/nadree/rental", tags=["Nadree customer rentals"])
user_router = APIRouter(prefix="/api/v1/nadree/user", tags=["Nadree customer users"])
DB = Depends(transaction, scope="function")
PAYMENT_DB = Depends(payment_transaction, scope="function")
USER_REFRESH_PREFIX = "nadri.rt."
_NOT_LOADED = object()
firebase_id_token = HTTPBearer(auto_error=False, scheme_name="FirebaseIDToken",
                               description="Firebase ID token used for customer sign-in")
customer_access_token = HTTPBearer(auto_error=False, scheme_name="NadreeUserAccessToken",
                                   description="Customer access token issued by Nadree after sign-in")


def _db(request):
    return request.app.state.db


def _user_refresh_raw(request):
    raw = request.headers.get("X-Refresh-Token", "")
    if not raw.startswith(USER_REFRESH_PREFIX) or len(raw) > 256:
        raise Problem(401, "INVALID_REFRESH_TOKEN")
    return raw


def _user_refresh_row(request, session, raw=None, *, locked=False):
    raw = raw or _user_refresh_raw(request)
    table = _db(request).table("MSP_RENTAL_USER_REFRESH_TOKEN")
    query = select(table).where(table.c.token_hash == fingerprint(raw), table.c.revoked_at.is_(None),
                                table.c.expires_at > now())
    if locked:
        query = query.with_for_update()
    row = session.execute(query).mappings().first()
    if not row:
        raise Problem(401, "INVALID_REFRESH_TOKEN")
    return table, row


def _issue_user_refresh(request, session, uid_token, current):
    from app.chat import revoke_customer_chat
    revoke_customer_chat(request, uid_token)
    table = _db(request).table("MSP_RENTAL_USER_REFRESH_TOKEN")
    session.execute(update(table).where(table.c.uid_token == uid_token, table.c.revoked_at.is_(None),
                                        table.c.expires_at > current).values(revoked_at=current))
    raw = USER_REFRESH_PREFIX + secrets.token_urlsafe(48)
    token_id = str(uuid.uuid4())
    session.execute(table.insert().values(token_id=token_id, uid_token=uid_token, token_hash=fingerprint(raw),
                                          issued_at=current, expires_at=current + timedelta(days=request.app.state.settings.refresh_days)))
    return raw


def _local_period(request, start_date, return_date):
    return midnight(request, start_date), day_end(request, return_date) - timedelta(seconds=1)


def _days(start_date, return_date):
    return (return_date - start_date).days + 1


def _active_spots(request, session):
    db = _db(request)
    master, contracts = db.table("MSP_SPOT_MASTER"), db.table("MSP_CONTRACT")
    result = []
    from app.spot_hierarchy import active_predicate
    spots = [dict(row) for row in session.execute(select(master).where(
        active_predicate(master), public_search_predicate(master))).mappings()]
    if not spots:
        return result
    contract_rows = {row["contract_id"]: row for row in session.execute(select(contracts).where(
        contracts.c.contract_id.in_({row["contract_id"] for row in spots}))).mappings()}
    rent_table = db.table("MSP_SPOT_RENT")
    rent_rows = {row["spot_master_id"]: dict(row) for row in session.execute(select(rent_table).where(
        rent_table.c.spot_master_id.in_([row["spot_master_id"] for row in spots]))).mappings()}
    today = local_date(request, now())
    for row in spots:
        contract = contract_rows.get(row["contract_id"])
        if not contract or contract["status"] != "active":
            continue
        if (contract.get("start_date") and contract["start_date"] > today) or (contract.get("end_date") and contract["end_date"] < today):
            continue
        if (row.get("contract_start") and row["contract_start"] > today) or (row.get("contract_end") and row["contract_end"] < today):
            continue
        rent = rent_rows.get(row["spot_master_id"])
        if rent and rent.get("deletion_request_id"):
            continue
        row["rent"] = dict(rent) if rent else {}
        result.append(row)
    return result


def _spot(request, session, spot_id, *, active=True):
    db = _db(request)
    master = db.table("MSP_SPOT_MASTER")
    row = session.execute(select(master).where(master.c.spot_master_id == spot_id)).mappings().first()
    if not row:
        raise Problem(404, "SPOT_NOT_FOUND")
    row = dict(row)
    from app.spot_hierarchy import active_predicate
    if active and not session.scalar(select(master.c.spot_master_id).where(
            master.c.spot_master_id == spot_id, active_predicate(master))):
        raise Problem(409, "SPOT_UNAVAILABLE")
    contract = session.execute(select(db.table("MSP_CONTRACT")).where(
        db.table("MSP_CONTRACT").c.contract_id == row["contract_id"])).mappings().first()
    today = local_date(request, now())
    if active and (not contract or contract["status"] != "active" or
                   (contract.get("start_date") and contract["start_date"] > today) or
                   (contract.get("end_date") and contract["end_date"] < today) or
                   (row.get("contract_start") and row["contract_start"] > today) or
                   (row.get("contract_end") and row["contract_end"] < today)):
        raise Problem(409, "SPOT_UNAVAILABLE")
    rent = db.table("MSP_SPOT_RENT")
    rent_row = session.execute(select(rent).where(rent.c.spot_master_id == spot_id)).mappings().first()
    row["rent"] = dict(rent_row) if rent_row else {}
    return row


def _model(request, session, model_id):
    table = _db(request).table("MSP_VEHICLE_MODEL")
    row = session.execute(select(table).where(table.c.model_id == model_id, table.c.is_active == 1)).mappings().first()
    if not row:
        raise Problem(404, "MODEL_NOT_FOUND")
    return dict(row)


def _spot_view(spot):
    return {"shopId": spot["spot_master_id"], "spotMasterId": spot["spot_master_id"],
            "spotCode": spot.get("unit_code"), "unitCode": spot.get("unit_code"),
            "spotName": unit_name(spot), "phone": spot.get("phone"),
            "location": {"address": spot.get("address"), "zipCode": spot.get("zip_code"),
                         "latitude": float(spot["lat"]) if spot.get("lat") is not None else None,
                         "longitude": float(spot["lng"]) if spot.get("lng") is not None else None}}


def _model_view(request, model, *, vehicle_image_key=None):
    if vehicle_image_key in (None, ""):
        image_key = model.get("model_image_key")
        image_url = request.app.state.images.model_url(image_key)
    else:
        image_key = vehicle_image_key
        image_url = request.app.state.images.vehicle_url(image_key)
    return {"modelId": model["model_id"], "brand": model.get("brand"), "modelName": model.get("model_name"),
            "cc": model.get("cc"), "vehicleType": model.get("vehicle_type"),
            **image_fields(request.app.state.settings, "model", image_key, image_url)}


def _delivery(request, session, spot, model, pickup, returned, *, required=False, region_id=None, delivery_type=None,
              configured=None):
    if not required:
        return {"deliveryRegionId": None, "deliveryStartFee": 0, "deliveryReturnFee": 0,
                "deliveryTotalFee": 0, "deliveryRequestType": "PICKUP"}
    service = (spot.get("rent") or {}).get("delivery_service_type") or "NONE"
    kind = delivery_type or ("START_AND_RETURN" if returned else "START_ONLY")
    if service not in ("START_ONLY", "START_AND_RETURN") or model.get("is_delivery_supported") != 1 or (kind == "START_AND_RETURN" and service != "START_AND_RETURN"):
        raise Problem(409, "DELIVERY_NOT_SUPPORTED")
    db = _db(request)
    link, region = db.table("MSP_SPOT_DELIVERY_REGION"), db.table("MSP_DELIVERY_REGION")
    if configured is None:
        configured = session.execute(select(link, region).join(region, region.c.delivery_region_id == link.c.delivery_region_id).where(
            link.c.spot_master_id == spot["spot_master_id"], link.c.is_delivery_enabled == 1,
            region.c.is_active == 1)).mappings().all()
    if not configured:
        raise Problem(409, "DELIVERY_NOT_SUPPORTED")

    # Region selection chooses a fee schedule, not proof of geographic coverage.
    selected = [row for row in configured if row["delivery_region_id"] == region_id] if region_id is not None else configured
    if len(selected) != 1:
        raise Problem(409, "DELIVERY_REGION_REQUIRED" if region_id is None else "DELIVERY_REGION_NOT_SUPPORTED")
    row = dict(selected[0])
    return_fee = int(row.get("return_delivery_fee") or 0) if kind == "START_AND_RETURN" else 0
    return {"deliveryRegionId": row["delivery_region_id"],
            "deliveryStartFee": int(row.get("start_delivery_fee") or 0),
            "deliveryReturnFee": return_fee,
            "deliveryTotalFee": int(row.get("start_delivery_fee") or 0) + return_fee,
            "deliveryRequestType": kind}


def _price_groups(request, session, spot, model_id, start, end, *, check_availability=True, prepared=None, metrics=None):
    if prepared is not None and prepared["inconsistent"]:
        raise Problem(409, "VEHICLE_SPOT_INCONSISTENT")
    vehicles = fleet(request, session, spot, model_id=model_id) if prepared is None else prepared["vehicles"]
    if not vehicles:
        return []
    if prepared is not None:
        from app.booking_lifecycle import needs_recovery
        at = now()
        for row in prepared["recovery"]:
            if needs_recovery(request.app.state.settings, row, at):
                vehicles[row["assigned_vehicle_id"]].setdefault("recoveryReservationIds", []).append(row["reservation_id"])
    # The solver uses current returns and dated blocks. A cached daily snapshot
    # must not hide capacity released by an early return or an ended block.
    tiers = load_tiers(request, session, spot["spot_master_id"]) if prepared is None else prepared["assignment"]["tiers"]
    prices = {}
    for item in vehicles.values():
        price = daily_price(item, tiers)
        if price is None:
            continue
        kind = item["rental"]["price_type"]
        prices[(kind, int(price))] = True
    if not check_availability:
        return [(kind, price) for kind, price in sorted(prices)]
    contracts = contracts_for(request, session, list(vehicles)) if prepared is None else prepared["contracts"]
    groups = []
    for kind, price in sorted(prices):
        candidate = {"reservation_id": "QUOTE-" + uuid.uuid4().hex[:28],
                     "start_datetime": start, "end_datetime": end, "model_id": model_id,
                     "assigned_vehicle_id": None, "vehicle_assignment_status": "SOFT_HOLD",
                     "required_criteria_json": {"priceType": kind, "dailyPrice": price}}
        started = perf_counter()
        try:
            if metrics is not None:
                prepared["assignment"]["timeout"] = remaining_seconds(metrics)
            inputs = {"search_inputs": prepared["assignment"]} if prepared is not None else {}
            compute_assignment(request, session, spot, vehicles, contracts, candidate=candidate, **inputs)
        except Problem as error:
            if error.code == "VEHICLE_UNAVAILABLE":
                continue
            raise
        finally:
            if metrics is not None:
                metrics["assignment_count"] += 1
                metrics["assignment_ms"] += (perf_counter() - started) * 1000
        groups.append((kind, price))
    return groups


def _price_view(request, groups, start_date, return_date, delivery, requested_total=None, model=None, *, configured=None):
    days = _days(start_date, return_date)
    currency = request.app.state.settings.rental_currency
    totals = [price * days + delivery["deliveryTotalFee"] for _, price in groups]
    daily = [price for _, price in groups]
    tiers = []
    if configured is None and model is not None:
        try:
            configured = load_tiers(request, request._nadri_session, request._nadri_spot["spot_master_id"])
        except AttributeError:
            configured = []
    configured = configured or []
    for kind, price in groups:
        if kind == "PREMIUM":
            tier = {"priceType": kind, "tierType": None, "minCc": None, "maxCc": None,
                    "dailyPriceFrom": price, "dailyPriceTo": price}
        else:
            matches = [row for row in configured if model is not None and model.get("cc") is not None
                       and row["min_cc"] <= model["cc"] <= row["max_cc"]]
            specific = [row for row in matches if row["tier_type"] == "BASIC"]
            chosen = specific or [row for row in matches if row["tier_type"] == "BASE"]
            row = chosen[0] if chosen else None
            tier = {"priceType": kind, "tierType": row["tier_type"] if row else "BASIC",
                    "minCc": row["min_cc"] if row else None, "maxCc": row["max_cc"] if row else None,
                    "dailyPriceFrom": price, "dailyPriceTo": price}
        tier["priceOptionId"] = kind + ":" + str(price)
        tier["totalPrice"] = price * days + delivery["deliveryTotalFee"]
        tiers.append(tier)
    return {"currency": currency, "rentalDays": days, "dailyFrom": min(daily), "dailyTo": max(daily),
            "dailyPriceFrom": min(daily), "dailyPriceTo": max(daily),
            "rentalFrom": min(daily) * days, "rentalTo": max(daily) * days,
            # The client may choose one of the server-calculated price groups,
            # but may not invent an amount between the displayed bounds.
            "totalOptions": sorted(set(totals)),
            "pricingTiers": tiers, "deliveryStart": delivery["deliveryStartFee"],
            "deliveryReturn": delivery["deliveryReturnFee"], "deliveryTotal": delivery["deliveryTotalFee"],
            "deliveryStartFee": delivery["deliveryStartFee"], "deliveryReturnFee": delivery["deliveryReturnFee"],
            "deliveryTotalFee": delivery["deliveryTotalFee"], "totalFrom": min(totals), "totalTo": max(totals),
            "requestedTotal": requested_total}


def _availability_for(request, session, body, *, selected_spot=None, selected_model=None, check_availability=True, metrics=None):
    start, end = _local_period(request, body.startDate, body.returnDate)
    start_passed = start <= now()
    spots = [_spot(request, session, selected_spot)] if selected_spot else _active_spots(request, session)
    models = [_model(request, session, selected_model)] if selected_model else None
    search = None
    if selected_spot is None and selected_model is None:
        models, search, deliveries = load_search(request, session, spots, body)
    items = []
    for spot in spots:
        candidate_models = models if models is not None else [dict(row) for row in session.execute(select(_db(request).table("MSP_VEHICLE_MODEL")).where(
            _db(request).table("MSP_VEHICLE_MODEL").c.is_active == 1,
            (_db(request).table("MSP_VEHICLE_MODEL").c.cc >= body.minCc) if hasattr(body, "minCc") else _db(request).table("MSP_VEHICLE_MODEL").c.model_id == selected_model,
            (_db(request).table("MSP_VEHICLE_MODEL").c.cc <= body.maxCc) if hasattr(body, "maxCc") and body.maxCc is not None else True)).mappings()]
        for model in candidate_models:
            if selected_model and model["model_id"] != selected_model:
                continue
            prepared = search.get((spot["spot_master_id"], model["model_id"])) if search is not None else None
            if search is not None and prepared is None:
                continue
            try:
                delivery = _delivery(request, session, spot, model, getattr(body, "pickupLocation", None),
                                     getattr(body, "returnLocation", None), required=body.deliveryRequested,
                                     region_id=body.deliveryRegionId, delivery_type=body.deliveryRequestType,
                                     configured=deliveries[spot["spot_master_id"]] if search is not None else None)
            except Problem as error:
                if selected_spot or error.code not in ("DELIVERY_NOT_SUPPORTED", "DELIVERY_REGION_NOT_SUPPORTED", "DELIVERY_REGION_REQUIRED"):
                    raise
                continue
            request._nadri_session, request._nadri_spot = session, spot
            groups = _price_groups(request, session, spot, model["model_id"], start, end,
                                   check_availability=check_availability, prepared=prepared, metrics=metrics)
            if not groups:
                continue
            price = _price_view(request, groups, body.startDate, body.returnDate, delivery,
                                getattr(body, "totalPrice", None), model=model,
                                configured=prepared["assignment"]["tiers"] if prepared is not None else None)
            reason = "RESERVATION_START_PASSED" if start_passed else (
                None if location_snapshot(spot) is not None else "SHOP_LOCATION_REQUIRED")
            items.append({"spot": _spot_view(spot), "model": _model_view(request, model), "price": price,
                          "canRequest": reason is None,
                          "cannotRequestReason": reason,
                          "delivery": {**delivery, "pickupLocation": getattr(body, "pickupLocation", None),
                                       "returnLocation": getattr(body, "returnLocation", None)}})
    return items


def _quote_for_request(request, session, body):
    if body.currency != request.app.state.settings.rental_currency:
        raise Problem(409, "CURRENCY_NOT_SUPPORTED")
    items = _availability_for(request, session, body, selected_spot=body.spotMasterId,
                              selected_model=body.modelId)
    if not items:
        raise Problem(409, "RENTAL_UNAVAILABLE")
    item = items[0]
    if not item["canRequest"]:
        raise Problem(409, item["cannotRequestReason"])
    price = item["price"]
    if body.totalPrice not in set(price.get("totalOptions", [price["totalFrom"], price["totalTo"]])):
        raise Problem(409, "PRICE_QUOTE_MISMATCH")
    candidates = [tier for tier in price["pricingTiers"] if tier["totalPrice"] == body.totalPrice]
    if body.priceOptionId is not None:
        candidates = [tier for tier in candidates if tier["priceOptionId"] == body.priceOptionId]
    if len(candidates) != 1:
        raise Problem(409, "PRICE_OPTION_INVALID" if body.priceOptionId else "PRICE_OPTION_REQUIRED")
    chosen = candidates[0]
    price["pricingTiers"] = [chosen]
    price["dailyFrom"] = price["dailyTo"] = chosen["dailyPriceFrom"]
    price["dailyPriceFrom"] = price["dailyPriceTo"] = chosen["dailyPriceFrom"]
    price["rentalFrom"] = price["rentalTo"] = chosen["dailyPriceFrom"] * price["rentalDays"]
    price["totalFrom"] = price["totalTo"] = body.totalPrice
    price["totalOptions"] = [body.totalPrice]
    return item


def _number(value):
    if value is None:
        return None
    value = Decimal(value)
    return int(value) if value == value.to_integral_value() else float(value)


def _payment_view(payment):
    if not payment:
        return None
    return {"paymentId": payment["payment_id"], "paymentProvider": payment.get("payment_provider"),
            "paymentStatus": payment.get("payment_status"), "paymentEnvironment": payment.get("payment_environment"),
            "paypalOrderId": payment.get("paypal_order_id"), "paypalCaptureId": payment.get("paypal_capture_id"),
            "totalPrice": _number(payment.get("total_price")), "currency": payment.get("currency"),
            "refundedAmount": _number(payment.get("refunded_amount")), "refundStatus": payment.get("refund_status", "NONE"),
            "refundRequestedAmount": _number(payment.get("refund_requested_amount")),
            "refundPercentage": payment.get("refund_percentage"),
            "cancellationRequestedByType": payment.get("cancellation_requested_by_type"),
            "paypalRefundId": payment.get("paypal_refund_id"), "paidAt": payment.get("paid_at").isoformat() if payment.get("paid_at") else None}


def _latest_payment(request, session, reservation_id=None, contract_id=None):
    table = _db(request).table("MSP_RENTAL_PAYMENT")
    cond = []
    if reservation_id:
        cond.append(table.c.reservation_id == reservation_id)
    if contract_id:
        cond.append(table.c.rental_contract_id == contract_id)
    if not cond:
        return None
    return session.execute(select(table).where(or_(*cond), table.c.payment_environment == request.app.state.settings.paypal_environment)
                           .order_by(table.c.payment_id.desc())).mappings().first()


def _page_payments(request, session, records):
    """Keep the existing reservation-OR-contract lookup and payment-id priority."""
    keys = [((contract or {}).get("reservation_id") if contract else (reservation or {}).get("reservation_id"),
             (contract or {}).get("rental_contract_id")) for reservation, contract in records]
    if not keys:
        return []
    table = _db(request).table("MSP_RENTAL_PAYMENT")
    sources = [select(literal(index).label("record_key"),
                      literal(rid, type_=String(50)).label("reservation_id"),
                      literal(cid, type_=String(50)).label("rental_contract_id"))
               for index, (rid, cid) in enumerate(keys)]
    page = (union_all(*sources) if len(sources) > 1 else sources[0]).cte("customer_page_records")
    ranked = select(page.c.record_key, table, func.row_number().over(
        partition_by=page.c.record_key, order_by=table.c.payment_id.desc()).label("rn")).select_from(
        page.join(table, or_(table.c.reservation_id == page.c.reservation_id,
                            table.c.rental_contract_id == page.c.rental_contract_id))).where(
        table.c.payment_environment == request.app.state.settings.paypal_environment).subquery()
    latest = {row["record_key"]: {column.name: row[column.name] for column in table.c}
              for row in session.execute(select(ranked).where(ranked.c.rn == 1)).mappings()}
    return [latest.get(index) for index in range(len(keys))]


def _page_approval_times(request, session, records):
    ids = {reservation["reservation_id"] for reservation, _ in records
           if reservation and payment_method(reservation) == PAYPAL}
    if not ids:
        return {}
    history = _db(request).table("MSP_RESERVATION_HISTORY")
    ranked = select(history.c.reservation_id, history.c.created_at, func.row_number().over(
        partition_by=history.c.reservation_id, order_by=history.c.created_at.asc()).label("rn")).where(
        history.c.reservation_id.in_(ids), history.c.event_type == "APPROVED").subquery()
    return {row["reservation_id"]: row["created_at"]
            for row in session.execute(select(ranked).where(ranked.c.rn == 1)).mappings()}


def _record_vehicle_id(reservation, contract):
    criteria = (reservation or {}).get("required_criteria_json") or {}
    onsite_vehicle = criteria.get("onsiteVehicleId") if isinstance(criteria, dict) else None
    return ((contract or {}).get("vehicle_id") or (reservation or {}).get("assigned_vehicle_id")
            or criteria.get("requestedVehicleId") or onsite_vehicle)


def _vehicle_summary(ident, number, model):
    if not ident:
        return None
    model = model or {}
    return {"vehicleId": ident, "vehicleNo": number,
            **{key: model.get(key) for key in ("modelId", "brand", "modelName", "cc", "vehicleType")},
            "vehicleImageKey": model.get("modelImageKey"), "vehicleImageUrl": model.get("modelImageUrl")}


def _record_view(request, reservation, contract, payment, spot, model, *, session=None, vehicle_images=None,
                 vehicle_numbers=None, detailed=False, read_context=None, approved_at=_NOT_LOADED, model_views=None):
    from app.booking_lifecycle import projected
    reservation = projected(request.app.state.settings, reservation, now())
    if not spot:
        return None
    criteria = (reservation or {}).get("required_criteria_json") or {}
    quote = criteria.get("quote") if isinstance(criteria, dict) else None
    if not isinstance(quote, dict):
        quote = {}
    start_value = (contract or {}).get("actual_start_time") or (reservation or {}).get("start_datetime")
    end_value = (contract or {}).get("actual_end_time") or (reservation or {}).get("end_datetime")
    return_date = (contract or {}).get("planned_end_date") or (local_date(request, end_value) if end_value else None)
    status = (contract or {}).get("contract_status")
    if contract and status in ("ON_RENT", "OVERDUE") and not contract.get("actual_end_time") and return_date and return_date < local_date(request, now()):
        status = "OVERDUE"
    reservation_status = (reservation or {}).get("reservation_status")
    pstatus = payment.get("payment_status") if payment else None
    flags = payment_flags(request.app.state.settings, reservation)
    external = flags["paymentMethod"] == EXTERNAL
    window = _payment_window(request, session, reservation, payment, approved_at=approved_at) if reservation and session is not None else {}
    if external:
        availability = "WAITING_APPROVAL" if reservation_status == "REQUESTED" else "EXTERNAL_PAYMENT"
    elif contract:
        availability = pstatus or "PAYMENT_NOT_REQUIRED"
    elif reservation_status == "REQUESTED":
        availability = "WAITING_APPROVAL"
    elif pstatus in ("CREATED", "PENDING"):
        availability = pstatus
    elif pstatus in ("PAID", "PARTIALLY_REFUNDED", "REFUNDED"):
        availability = "PAID"
    else:
        availability = "PAYMENT_REQUIRED" if reservation_status == "APPROVED" else pstatus
    if (reservation_status == "APPROVED" and not contract and not external
            and not checkout_enabled(request.app.state.settings)
            and pstatus not in ("PAID", "PARTIALLY_REFUNDED", "REFUNDED")):
        availability = "ONLINE_PAYMENT_DISABLED"
    delivery_type = (reservation or {}).get("delivery_request_type", "PICKUP")
    reservation_id = (reservation or {}).get("reservation_id")
    start_date = local_date(request, start_value) if start_value else None
    price_total = _number((payment or {}).get("total_price"))
    total_from = _number(quote.get("totalFrom", quote.get("calculatedTotalFrom", price_total)))
    total_to = _number(quote.get("totalTo", quote.get("calculatedTotalTo", price_total)))
    rental_days = ((return_date - start_date).days + 1 if start_date and isinstance(return_date, date) else None)
    price = {
        "currency": quote.get("currency") or (payment or {}).get("currency") or request.app.state.settings.rental_currency,
        "rentalDays": quote.get("rentalDays", rental_days),
        "dailyFrom": _number(quote.get("dailyFrom")), "dailyTo": _number(quote.get("dailyTo")),
        "rentalFrom": _number(quote.get("rentalFrom")), "rentalTo": _number(quote.get("rentalTo")),
        "pricingTiers": quote.get("pricingTiers", []),
        "deliveryStart": _number(quote.get("deliveryStart", (reservation or {}).get("start_delivery_fee_snapshot", 0))),
        "deliveryReturn": _number(quote.get("deliveryReturn", (reservation or {}).get("return_delivery_fee_snapshot", 0))),
        "deliveryTotal": _number(quote.get("deliveryTotal", (reservation or {}).get("delivery_total_fee_snapshot", 0))),
        "totalOptions": [_number(value) for value in quote.get("totalOptions", [total_from]) if value is not None],
        "totalFrom": total_from, "totalTo": total_to,
        "requestedTotal": _number(quote.get("requestedTotal")),
        "calculatedTotalFrom": _number(quote.get("calculatedTotalFrom", total_from)),
        "calculatedTotalTo": _number(quote.get("calculatedTotalTo", total_to)),
        "finalTotal": _number(quote.get("finalTotal", price_total)),
    }
    vehicle_id = _record_vehicle_id(reservation, contract)
    vehicle_image_key = None
    if vehicle_id:
        if vehicle_images is not None:
            vehicle_image_key = vehicle_images.get(vehicle_id)
        elif session is not None:
            vehicles = _db(request).table("MSP_RENTAL_VEHICLE")
            vehicle_image_key = session.scalar(select(vehicles.c.vehicle_image_key).where(
                vehicles.c.vehicle_id == vehicle_id))
    model_view = None
    if model:
        key = (id(model), vehicle_image_key)
        if model_views is not None and key in model_views:
            model_view = model_views[key]
        else:
            model_view = _model_view(request, model, vehicle_image_key=vehicle_image_key)
            if model_views is not None:
                model_views[key] = model_view
    result = {"recordType": "RENTAL" if contract else "RESERVATION",
            **receipt_view(request, reservation, contract),
            "reservationId": (reservation or {}).get("reservation_id"),
            # bookingId is the customer-app alias for the server reservation ID.
            # Walk-in rentals have no booking ID and use bookedNo/rentalContractId.
            "bookingId": reservation_id,
            "rentalContractId": (contract or {}).get("rental_contract_id"),
            "bookedNo": ("BO" + reservation["reservation_id"]) if reservation else ("RT" + contract["rental_contract_id"]),
            "reservationStatus": reservation_status, "rentalStatus": status,
            "vehicleAssignmentStatus": (reservation or {}).get("vehicle_assignment_status"),
            "shopId": spot["spot_master_id"], "spotMasterId": spot["spot_master_id"],
            "modelId": (reservation or {}).get("model_id") or (model or {}).get("model_id"),
            **flags, "paymentAvailability": availability, "paymentStatus": pstatus,
            "paymentDeadline": window.get("paymentDeadline"), "canPay": window.get("canPay", False),
            "cannotPayReason": window.get("cannotPayReason"), "canCapture": False,
            "spot": dict(_spot_view(spot), location=(criteria.get("pickupLocationSnapshot") or {})) if reservation else _spot_view(spot),
            "pickupLocationSnapshot": (contract or {}).get("pickup_location_snapshot") if contract else criteria.get("pickupLocationSnapshot"),
            "returnLocationSnapshot": (contract or {}).get("return_location_snapshot") if contract else criteria.get("returnLocationSnapshot"),
            "model": model_view,
            "startDate": start_date.isoformat() if start_date else None,
            "returnDate": return_date.isoformat() if isinstance(return_date, date) else None,
            "actualStartTime": iso(request, (contract or {}).get("actual_start_time")),
            "actualEndTime": iso(request, (contract or {}).get("actual_end_time")),
            "deliveryRequestType": delivery_type,
            "pickupLocation": (reservation or {}).get("delivery_start_address"),
            "returnLocation": (reservation or {}).get("delivery_return_address"),
            "delivery": {"deliveryRequestType": delivery_type,
                         "deliveryRegionId": (reservation or {}).get("delivery_region_id"),
                         "pickupLocation": (reservation or {}).get("delivery_start_address"),
                         "returnLocation": (reservation or {}).get("delivery_return_address"),
                         "startDeliveryFee": int((reservation or {}).get("start_delivery_fee_snapshot") or 0),
                         "returnDeliveryFee": int((reservation or {}).get("return_delivery_fee_snapshot") or 0),
                         "deliveryTotalFee": int((reservation or {}).get("delivery_total_fee_snapshot") or 0)},
            "price": price,
            "payment": _payment_view(payment)}
    if session is not None:
        from app.handover import detail_fields
        extra = detail_fields(request, session, reservation, contract, detailed=detailed, read_context=read_context)
        result.update(extra)
        if extra["finalPrice"] is not None:
            result["price"]["finalTotal"] = extra["finalPrice"]
        if vehicle_id and vehicle_numbers is not None:
            result["vehicleNo"] = vehicle_numbers.get(vehicle_id)
        elif vehicle_id:
            v, rv = _db(request).table("MSP_VEHICLE"), _db(request).table("MSP_RENTAL_VEHICLE")
            result["vehicleNo"] = session.scalar(select(func.coalesce(rv.c.plate_number_full, v.c.plate_number))
                .select_from(rv.join(v, v.c.vehicle_id == rv.c.vehicle_id)).where(rv.c.vehicle_id == vehicle_id))
    result["vehicle"] = _vehicle_summary(vehicle_id, result.get("vehicleNo"), result["model"])
    return result


def _customer_records(request, session, uid, *, completed=False, page=1, size=20):
    db = _db(request)
    rt, ct = db.table("MSP_RESERVATION"), db.table("MSP_RENTAL_CONTRACT")
    from app.booking_lifecycle import projected
    reservations = [projected(request.app.state.settings, row, now()) for row in session.execute(select(rt).where(rt.c.uid_token == uid)).mappings()]
    contracts = [dict(row) for row in session.execute(select(ct).where(ct.c.uid_token == uid)).mappings()]
    if completed:
        contracts = [c for c in contracts if c["contract_status"] == "RETURNED" and c["actual_end_time"] is not None]
        linked_ids = {c.get("reservation_id") for c in contracts if c.get("reservation_id")}
        reservations = [r for r in reservations if r["reservation_id"] in linked_ids or
                        r["reservation_status"] in ("CANCELED", "REJECTED", "EXPIRED", "RETURNED", "NO_RESPONSE")]
    else:
        reservations = [r for r in reservations if r["reservation_status"] in ("REQUESTED", "APPROVED", "HANDOVER_PENDING", "HANDED_OVER")]
        contracts = [c for c in contracts if c["contract_status"] in ("ON_RENT", "OVERDUE") and c["actual_end_time"] is None]
    reservation_by_id = {r["reservation_id"]: r for r in reservations}
    records, linked = [], set()
    for contract in contracts:
        reservation = reservation_by_id.get(contract.get("reservation_id"))
        if reservation:
            linked.add(reservation["reservation_id"])
        records.append((reservation, contract))
    records.extend((reservation, None) for reservation in reservations if reservation["reservation_id"] not in linked)

    def order(record):
        reservation, contract = record
        if completed:
            return (iso(request, (contract or {}).get("actual_end_time")) or "",
                    (contract or {}).get("rental_contract_id") or "")
        actual = (contract or {}).get("actual_start_time")
        begin = actual or (reservation or {}).get("start_datetime")
        start_date = local_date(request, begin).isoformat() if begin else ""
        return (iso(request, actual) or start_date, (reservation or {}).get("reservation_id") or "")

    records.sort(key=order, reverse=completed)
    total = len(records)
    records = records[(page - 1) * size:page * size]
    if not records:
        return [], total
    reservations = [r for r, _ in records if r]
    contracts = [c for _, c in records if c]
    vehicle_ids = {_record_vehicle_id(r, None) for r in reservations} | {c["vehicle_id"] for c in contracts}
    vehicle_ids.discard(None)
    vehicle_models, vehicle_images, vehicle_numbers = {}, {}, {}
    if vehicle_ids:
        rv, models, v = db.table("MSP_RENTAL_VEHICLE"), db.table("MSP_VEHICLE_MODEL"), db.table("MSP_VEHICLE")
        for row in session.execute(select(rv.c.vehicle_id, rv.c.vehicle_image_key,
                func.coalesce(rv.c.plate_number_full, v.c.plate_number).label("vehicle_no"), models)
                .join(models, models.c.model_id == rv.c.model_id).join(v, v.c.vehicle_id == rv.c.vehicle_id)
                .where(rv.c.vehicle_id.in_(vehicle_ids))).mappings():
            vehicle_models[row["vehicle_id"]] = dict(row)
            vehicle_images[row["vehicle_id"]] = row["vehicle_image_key"]
            vehicle_numbers[row["vehicle_id"]] = row["vehicle_no"]
    spot_ids = {r["spot_master_id"] for r in reservations} | {c["pickup_spot_master_id"] for c in contracts}
    spots = {}
    if spot_ids:
        master = db.table("MSP_SPOT_MASTER")
        spots = {row["spot_master_id"]: dict(row) for row in session.execute(select(master).where(master.c.spot_master_id.in_(spot_ids))).mappings()}
    model_ids = {r["model_id"] for r in reservations}
    models = {}
    if model_ids:
        mt = db.table("MSP_VEHICLE_MODEL")
        models = {row["model_id"]: dict(row) for row in session.execute(select(mt).where(mt.c.model_id.in_(model_ids))).mappings()}
    from app.handover_reads import HandoverReads
    context = HandoverReads(request, session, reservations, contracts)
    payments = _page_payments(request, session, records)
    approved_times = _page_approval_times(request, session, records)
    result, model_views = [], {}
    for (reservation, contract), payment in zip(records, payments):
        model = models.get(reservation["model_id"]) if reservation else vehicle_models.get(contract["vehicle_id"])
        spot_id = reservation["spot_master_id"] if reservation else contract["pickup_spot_master_id"]
        result.append(_record_view(request, reservation, contract, payment, spots.get(spot_id), model,
            session=session, vehicle_images=vehicle_images, vehicle_numbers=vehicle_numbers,
            read_context=context, approved_at=approved_times.get(reservation["reservation_id"]) if reservation else None,
            model_views=model_views))
    return result, total


def _user_view(request, session, user):
    items, _ = _customer_records(request, session, user["uid_token"], page=1, size=100)
    return {"uidToken": user["uid_token"], "name": user.get("name"), "age": user.get("age"),
            "gender": user.get("gender"), "nationality": user.get("nationality"),
            **personal_view(request.app.state.settings, user), "ongoingRequests": items}


@user_router.post("/login", response_model=CustomerLogin,
                  summary="Sign in or create a Nadree customer account using Firebase authentication",
                  description="Validates the Firebase ID token's UID, revocation status, and account status. An auth_time at or before account deletion or logout returns 401 FIREBASE_REAUTHENTICATION_REQUIRED. Firebase reauthentication is required; refreshing the token alone is insufficient. A valid new UID creates a customer account. Optional privacyPolicyAgreed and termsAgreed must be explicit true booleans; each records the customer's first consent in server UTC seconds. Omitted flags remain unchanged and existing timestamps are preserved.")
def nadree_login(body: NadriLogin, request: Request, session: Session = DB,
                 credentials: HTTPAuthorizationCredentials | None = Depends(firebase_id_token)):
    id_token = credentials.credentials if credentials is not None else None
    db = _db(request)
    table = db.table("MSP_RENTAL_USER")
    lock_key(session, "nadri-user", body.UID)
    claims = request.app.state.customer_auth.verify_uid(body.UID, id_token)
    if request.app.state.deletions.customer(body.UID):
        raise Problem(409, 'CUSTOMER_DELETION_IN_PROGRESS')
    row = session.execute(select(table).where(table.c.uid_token == body.UID).with_for_update()).mappings().first()
    is_new = row is None
    if row is None:
        try:
            with session.begin_nested():
                session.execute(table.insert().values(uid_token=body.UID, created_at=now(), updated_at=now()))
        except IntegrityError:
            pass
        row = session.execute(select(table).where(table.c.uid_token == body.UID).with_for_update()).mappings().first()
    if row is None:
        raise Problem(503, "RENTAL_USER_STORAGE_UNAVAILABLE")
    user = dict(row)
    current = now()
    # Only the explicitly unconfigured development/test verifier lacks auth_time.
    auth_time = claims.get("auth_time")
    if claims.get("verified") is False and not request.app.state.customer_auth.configured:
        auth_time = int(current.replace(tzinfo=timezone.utc).timestamp())
    revoked = user.get("user_access_revoked_at")
    if revoked is not None and auth_time <= int(revoked.replace(tzinfo=timezone.utc).timestamp()):
        raise Problem(401, "FIREBASE_REAUTHENTICATION_REQUIRED")
    if user.get('account_deleted_at'):
        is_new = True
        session.execute(update(table).where(table.c.uid_token == body.UID).values(
            account_deleted_at=None, created_at=current, updated_at=current))
        user.update(account_deleted_at=None, created_at=current, updated_at=current)
    if body.fcmToken is not None:
        values = {"fcm_token": body.fcmToken, "fcm_token_updated_at": current, "updated_at": current}
        require_columns(table, values)
        session.execute(update(table).where(table.c.uid_token == body.UID).values(**values))
        user.update(values)
    consent_fields = body.model_dump(include=set(CONSENT_FIELDS), exclude_unset=True)
    if consent_fields:
        user = sync_personal(request, session, body.UID, consent_fields)
    refresh_token = _issue_user_refresh(request, session, body.UID, current)
    return {"status": "success", "isNewUser": is_new,
            "refreshToken": refresh_token,
            "accessToken": sign_user_access(request.app.state.settings, body.UID, auth_time=auth_time),
            "user": _user_view(request, session, user)}


@user_router.post("/refresh", response_model=Tokens, dependencies=[Depends(refresh_header)])
@user_router.get("/refresh", response_model=Tokens, dependencies=[Depends(refresh_header)])
def nadree_refresh(request: Request, session: Session = DB):
    raw = _user_refresh_raw(request)
    _, initial = _user_refresh_row(request, session, raw, locked=False)
    lock_key(session, "nadri-user", initial["uid_token"])
    users = _db(request).table("MSP_RENTAL_USER")
    user = session.execute(select(users).where(users.c.uid_token == initial["uid_token"]).with_for_update()).mappings().first()
    if not user:
        raise Problem(401, "INVALID_REFRESH_TOKEN")
    revoked = user.get("user_access_revoked_at")
    if revoked is not None and int(initial["issued_at"].replace(tzinfo=timezone.utc).timestamp()) <= int(revoked.replace(tzinfo=timezone.utc).timestamp()):
        raise Problem(401, "INVALID_REFRESH_TOKEN")
    table, row = _user_refresh_row(request, session, raw, locked=True)
    new_raw = USER_REFRESH_PREFIX + secrets.token_urlsafe(48)
    result = session.execute(update(table).where(table.c.token_id == row["token_id"],
                                                 table.c.token_hash == row["token_hash"],
                                                 table.c.revoked_at.is_(None)).values(token_hash=fingerprint(new_raw)))
    if result.rowcount != 1:
        raise Problem(401, "INVALID_REFRESH_TOKEN")
    issued = int(row["issued_at"].replace(tzinfo=timezone.utc).timestamp())
    return {"status": "success", "accessToken": sign_user_access(request.app.state.settings,
                                                                     row["uid_token"], auth_time=issued),
            "refreshToken": new_raw}


@user_router.patch("/profile", response_model=CustomerProfileResult,
                   summary="Update the Nadree customer profile",
                   description="Updates only supplied fields for the authenticated customer. Omit passportNumber or driverLicenseNumber to keep its value, send a valid string to replace it, or send explicit JSON null to delete that profile number. driverLicenseNumber is the international driving permit number. Empty/whitespace-only strings are invalid. Other profile fields do not accept null. Existing handover document snapshots are preserved. privacyPolicyAgreed and termsAgreed accept explicit true only and preserve the first server UTC acceptance time. Client timestamps and UIDs are not accepted. Omitted fields remain unchanged.",
                   dependencies=[Depends(customer_access_token)])
def nadree_profile(body: NadriProfile, request: Request, session: Session = DB):
    user = user_principal(request, session)
    fields = body.model_fields_set
    if not fields or any(getattr(body, field) is None for field in fields if field not in NUMBER_FIELDS):
        raise Problem(422, "EMPTY_PROFILE_UPDATE")
    table = _db(request).table("MSP_RENTAL_USER")
    values = {}
    lock_key(session, "nadri-user", user.uid_token)
    user_principal(request, session)
    sync_personal(request, session, user.uid_token,
                  {key: getattr(body, key) for key in fields if key in {"passportNumber", "driverLicenseNumber", "snsInfo", *CONSENT_FIELDS}})
    for source, target in (("NAME", "name"), ("Age", "age"), ("GENDER", "gender"), ("NATIONALITY", "nationality")):
        if source in fields:
            values[target] = getattr(body, source)
    if "fcmToken" in fields:
        account = session.execute(select(table).where(table.c.uid_token == user.uid_token).with_for_update()).mappings().one()
        user_principal(request, session)
        if body.fcmToken != account.get("fcm_token"):
            from app.chat import revoke_customer_chat
            revoke_customer_chat(request, user.uid_token)
            values.update(fcm_token=body.fcmToken, fcm_token_updated_at=now())
    if values:
        values["updated_at"] = now()
        require_columns(table, values)
        session.execute(update(table).where(table.c.uid_token == user.uid_token).values(**values))
    row = session.execute(select(table).where(table.c.uid_token == user.uid_token)).mappings().one()
    return {"status": "success", "user": {"uidToken": row["uid_token"], "name": row.get("name"), "age": row.get("age"),
        "gender": row.get("gender"), "nationality": row.get("nationality"), **personal_view(request.app.state.settings, row)}}


@user_router.get("/profile", response_model=CustomerProfileResult,
                 summary="Get the current Nadree customer profile",
                 dependencies=[Depends(customer_access_token)])
def nadree_profile_view(request: Request, session: Session = DB):
    user = user_principal(request, session)
    table = _db(request).table("MSP_RENTAL_USER")
    row = session.execute(select(table).where(table.c.uid_token == user.uid_token)).mappings().first()
    if not row:
        raise Problem(401, "INVALID_NADRI_USER_TOKEN")
    return {"status": "success", "user": {"uidToken": row["uid_token"], "name": row.get("name"),
                                             "age": row.get("age"), "gender": row.get("gender"),
        "nationality": row.get("nationality"), **personal_view(request.app.state.settings, row)}}


@user_router.delete("/account", response_model=CustomerAccountDeletion,
                    summary="Delete the Nadree customer account",
                    description="Revokes access and removes customer/profile links immediately. A durable private job erases handover data, media and chats with retries; no email request is needed. Vehicle operations remain. Completed withdrawn-customer history keeps dates only. deleted=true means access is revoked and erasure is durably scheduled, not that every external file is already gone.",
                    dependencies=[Depends(customer_access_token)])
def nadree_delete_account(request: Request, background: BackgroundTasks,
                         session: Session = Depends(request_transaction, scope='function')):
    user = user_principal(request, session)
    lock_key(session, "nadri-user", user.uid_token)
    user_principal(request, session)
    from app.customer_privacy import capture, detach, execute
    db, store = _db(request), request.app.state.deletions
    if not store.configured:
        raise Problem(503, 'DELETION_NOT_CONFIGURED')
    row = store.customer(user.uid_token)
    if not row:
        row = capture(db, session, user.uid_token, now(), request.app.state.settings.business_timezone)
        store.put(row['requestId'], row)
    if not row.get('steps', {}).get('sql'):
        detach(db, session, row, now())
        session.commit()
        row['steps']['sql'] = True
        store.update(row['requestId'], {'steps': row['steps']})
    background.add_task(execute, db, request.app.state.settings, store, request.app.state.chat,
        request.app.state.customer_auth, row['requestId'])
    return {"status": "success", "deleted": True}


@user_router.post("/logout", response_model=Status,
                  dependencies=[Depends(customer_access_token), Depends(refresh_header), Depends(fcm_header)])
@user_router.get("/logout", response_model=Status,
                 dependencies=[Depends(customer_access_token), Depends(refresh_header), Depends(fcm_header)])
def nadree_logout(request: Request, session: Session = DB,
                  current_fcm_token: str | None = Depends(fcm_header)):
    user = user_principal(request, session)
    raw = request.headers.get("X-Refresh-Token")
    refresh_table = _db(request).table("MSP_RENTAL_USER_REFRESH_TOKEN")
    if raw is not None:
        raw = _user_refresh_raw(request)
        refresh_table, refresh_row = _user_refresh_row(request, session, raw, locked=False)
        if refresh_row["uid_token"] != user.uid_token:
            raise Problem(401, "TOKEN_PAIR_MISMATCH")
    lock_key(session, "nadri-user", user.uid_token)
    table = _db(request).table("MSP_RENTAL_USER")
    fresh = session.execute(select(table).where(table.c.uid_token == user.uid_token).with_for_update()).mappings().first()
    if not fresh:
        raise Problem(401, "INVALID_NADRI_USER_TOKEN")
    if raw is not None:
        _, refresh_row = _user_refresh_row(request, session, raw, locked=True)
        if refresh_row["uid_token"] != user.uid_token:
            raise Problem(401, "TOKEN_PAIR_MISMATCH")
    if "user_access_revoked_at" not in table.c:
        raise Problem(503, "RENTAL_USER_SCHEMA_UPDATE_REQUIRED")
    revoked_at = now()
    from app.chat import revoke_customer_chat
    revoke_customer_chat(request, user.uid_token)
    if current_fcm_token and fresh.get("fcm_token") == current_fcm_token:
        session.execute(update(table).where(table.c.uid_token == user.uid_token,
                                             table.c.fcm_token == current_fcm_token)
                        .values(fcm_token=None, fcm_token_updated_at=revoked_at))
    session.execute(update(table).where(table.c.uid_token == user.uid_token).values(user_access_revoked_at=revoked_at, updated_at=revoked_at))
    session.execute(update(refresh_table).where(refresh_table.c.uid_token == user.uid_token,
                                                refresh_table.c.revoked_at.is_(None)).values(revoked_at=revoked_at))
    return {"status": "success"}


@router.post("/availability", response_model=CustomerAvailability,
             dependencies=[Depends(search_guard, scope="function")],
             summary="List shops, vehicle models, USD prices, and delivery fees",
             description="Public read-only search of listed shops, protected before DB access by Redis IP rate and IP/global concurrency limits. 429 RATE_LIMITED includes Retry-After seconds; do not immediately retry in a loop. 503 may indicate unavailable admission protection or AVAILABILITY_CHECK_TIMEOUT, not an empty inventory. Today/past starts in Bali return canRequest=false with RESERVATION_START_PASSED; normal reservation creation rejects them without creating a reservation. Dedicated onsite rental remains available. The current web release uses deliveryRequested=false (store pickup/return). Model URLs must be used unchanged; private S3 URLs expire (default 15 minutes), and requerying refreshes them. Select current shop and model identifiers from the returned items; documentation examples do not guarantee available test inventory.",
             responses={429: {"model": Error,
                 "description": "RATE_LIMITED: IP request rate or IP/global simultaneous search limit reached.",
                 "headers": {"Retry-After": {"description": "Seconds to wait before a later retry.", "schema": {"type": "integer", "minimum": 1}}}}})
def nadree_availability(body: NadriAvailability, request: Request, session: Session = DB):
    with search_metrics(session, request.app.state.settings) as metrics:
        items = _availability_for(request, session, body, metrics=metrics)
        metrics["items"] = len(items)
    settings = request.app.state.settings
    return {"status": "success", "newReservationPaymentMethod": settings.reservation_payment_method,
        "onlinePaymentEnabled": settings.reservation_payment_method == PAYPAL and checkout_enabled(settings), "items": [
        {"shopId": item["spot"]["spotMasterId"], "modelId": item["model"]["modelId"],
         "spot": item["spot"], "model": item["model"], "price": item["price"],
         "canRequest": item["canRequest"], "cannotRequestReason": item["cannotRequestReason"]}
        for item in items]}


@router.post("/request", response_model=CustomerRequest,
             summary="Request a rental reservation",
             description="Selects and stores a concrete request vehicle, returned with its plate and image. REQUESTED/SOFT_HOLD is informational and does not occupy capacity. Only approval blocks overlapping reservations and walk-ins. Stores the server's payment method (EXTERNAL/PAYPAL) when creating the reservation. The default EXTERNAL reservation is confirmed by administrator approval; the shop manages payments in person or externally. Customers cannot select the payment method. Duplicate active reservations for the same customer, shop, model, and period are checked within 60 seconds. The delivery region selects a pricing table; geographic validation of the supplied address is not provided.",
             dependencies=[Depends(customer_access_token)])
def nadree_request(body: NadriRentalRequest, request: Request, session: Session = DB):
    user = user_principal(request, session)
    lock_key(session, "nadri-user", user.uid_token)
    user = user_principal(request, session)
    db = _db(request)
    # Different users must share the same resource lock. A user-specific lock
    # cannot prevent two customers from claiming the last model at a spot.
    lock_key(session, "nadri-model", body.spotMasterId + ":" + body.modelId)
    from app.account_deletion_scope import new_work_allowed
    new_work_allowed(db, session, body.spotMasterId, lock=True)
    start, end = _local_period(request, body.startDate, body.returnDate)
    table = db.table("MSP_RESERVATION")
    if start <= now():
        raise Problem(409, "RESERVATION_START_PASSED")
    recent = session.execute(select(table.c.reservation_id).where(
        table.c.uid_token == user.uid_token, table.c.spot_master_id == body.spotMasterId, table.c.model_id == body.modelId,
        table.c.start_datetime == start, table.c.end_datetime == end, table.c.reservation_status.in_(("REQUESTED", "APPROVED")),
        table.c.created_at >= now() - timedelta(seconds=60))).first()
    if recent:
        raise Problem(409, "DUPLICATE_RENTAL_REQUEST")
    item = _quote_for_request(request, session, body)
    delivery = item["delivery"]
    reservation_id = str(uuid.uuid4())
    at = now()
    quote = dict(item["price"])
    quote["requestedTotal"] = body.totalPrice
    quote["finalTotal"] = body.totalPrice
    availability_request = {"startDate": body.startDate.isoformat(), "returnDate": body.returnDate.isoformat(),
                            "minCc": item["model"].get("cc"), "maxCc": item["model"].get("cc"), "deliveryRequested": body.deliveryRequested,
                            "pickupLocation": body.pickupLocation, "returnLocation": body.returnLocation}
    quote["calculatedTotalFrom"] = quote["totalFrom"]
    quote["calculatedTotalTo"] = quote["totalTo"]
    criteria = {"source": "nadri.rental.availability", "availabilityRequest": availability_request,
                "customerReceiptRequired": False, "handoverFlowVersion": 2,
                "paymentMethod": request.app.state.settings.reservation_payment_method,
                "pickupLocationSnapshot": item["spot"]["location"], "returnLocationSnapshot": item["spot"]["location"],
                "selected": {"spotMasterId": body.spotMasterId, "modelId": body.modelId,
                             "priceOptionId": item["price"]["pricingTiers"][0]["priceOptionId"]}, "quote": quote,
                "priceType": item["price"]["pricingTiers"][0]["priceType"], "dailyPrice": item["price"]["dailyFrom"]}
    values = dict(reservation_id=reservation_id, uid_token=user.uid_token, spot_master_id=body.spotMasterId, model_id=body.modelId,
                  assigned_vehicle_id=None, vehicle_assignment_status="SOFT_HOLD", required_criteria_json=criteria,
                  start_datetime=start, end_datetime=end, delivery_region_id=delivery["deliveryRegionId"],
                  delivery_request_type=delivery["deliveryRequestType"], delivery_start_address=body.pickupLocation,
                  delivery_return_address=body.returnLocation, start_delivery_fee_snapshot=delivery["deliveryStartFee"],
                  return_delivery_fee_snapshot=delivery["deliveryReturnFee"], delivery_total_fee_snapshot=delivery["deliveryTotalFee"],
                  reservation_status="REQUESTED", hold_expires_at=None,
                  created_at=at, updated_at=at)
    spot = {"spot_master_id": body.spotMasterId}
    vehicles = fleet(request, session, spot, model_id=body.modelId, lock=True)
    contracts = contracts_for(request, session, list(vehicles))
    assignment, _ = compute_assignment(request, session, spot, vehicles, contracts, candidate=values)
    vehicle_id = assignment[reservation_id]
    values["assigned_vehicle_id"] = vehicle_id
    criteria["requestedVehicleId"] = vehicle_id
    selected = vehicles[vehicle_id]
    model = _model_view(request, selected["model"], vehicle_image_key=selected["rental"]["vehicle_image_key"])
    vehicle_no = selected["rental"]["plate_number_full"] or selected["vehicle"]["plate_number"]
    session.execute(table.insert().values(**values))
    reservation = dict(values)
    reservation_history(request, session, reservation, values, "REQUESTED", user.uid_token, customer=True)
    queue_reservation_request(db, session, reservation_id, body.spotMasterId)
    return {"status": "success", "reservationId": reservation_id, "bookingId": reservation_id,
            "vehicleId": vehicle_id, "vehicleNo": vehicle_no, "requestedVehicleId": vehicle_id,
            "vehicle": _vehicle_summary(vehicle_id, vehicle_no, model),
            "bookedNo": "BO" + reservation_id,
            "reservationStatus": "REQUESTED", "vehicleAssignmentStatus": "SOFT_HOLD", "paymentAvailability": "WAITING_APPROVAL",
            "paymentStatus": None if payment_method(reservation) == EXTERNAL else "WAITING_APPROVAL",
            **payment_flags(request.app.state.settings, reservation),
            "paymentDeadline": None, "canPay": False, "canCapture": False,
            "shopId": body.spotMasterId, "spotMasterId": body.spotMasterId, "modelId": body.modelId,
            "totalPrice": body.totalPrice,
            "currency": body.currency, "deliveryRequestType": delivery["deliveryRequestType"],
            "spot": item["spot"], "model": model, "price": quote}


def _owned_locked_reservation(request, session, user, reservation_id):
    table = _db(request).table("MSP_RESERVATION")
    shop = session.scalar(select(table.c.spot_master_id).where(table.c.reservation_id == reservation_id,
        table.c.uid_token == user.uid_token))
    if not shop:
        raise Problem(404, "RESERVATION_NOT_FOUND")
    master = _db(request).table("MSP_SPOT_MASTER")
    session.execute(select(master.c.spot_master_id).where(master.c.spot_master_id == shop).with_for_update()).first()
    from app.booking_lifecycle import reconcile
    reconcile(_db(request), request.app.state.settings, session, now(), spot_id=shop)
    row = session.execute(select(table).where(table.c.reservation_id == reservation_id, table.c.uid_token == user.uid_token).with_for_update()).mappings().first()
    if not row:
        raise Problem(404, "RESERVATION_NOT_FOUND")
    return dict(row)


def _reservation_for_payment(request, session, user, reservation_id):
    row = _owned_locked_reservation(request, session, user, reservation_id)
    require_checkout(request.app.state.settings, row)
    if row["reservation_status"] != "APPROVED":
        raise Problem(409, "RESERVATION_NOT_APPROVED_FOR_PAYMENT")
    return dict(row)


def _payment_window(request, session, reservation, payment=None, *, approved_at=_NOT_LOADED):
    flags = payment_flags(request.app.state.settings, reservation)
    if flags["paymentMethod"] == EXTERNAL:
        return {**flags, "paymentDeadline": None, "canPay": False,
                "cannotPayReason": "ONLINE_PAYMENT_NOT_REQUIRED"}
    if approved_at is _NOT_LOADED:
        history = _db(request).table("MSP_RESERVATION_HISTORY")
        approved_at = session.execute(select(history.c.created_at).where(
            history.c.reservation_id == reservation["reservation_id"], history.c.event_type == "APPROVED")
            .order_by(history.c.created_at.asc()).limit(1)).scalar()
    approved_at = approved_at or reservation.get("created_at")
    deadline = payment_deadline(approved_at, reservation["start_datetime"])
    status = payment.get("payment_status") if payment else None
    if status in ("PAID", "PARTIALLY_REFUNDED", "REFUNDED"):
        can_pay, reason = False, "PAYMENT_ALREADY_COMPLETED"
    elif not checkout_enabled(request.app.state.settings):
        can_pay, reason = False, "ONLINE_PAYMENT_DISABLED"
    elif deadline is not None and now() >= deadline:
        can_pay, reason = False, "PAYMENT_DEADLINE_EXPIRED"
    elif reservation["reservation_status"] != "APPROVED":
        can_pay, reason = False, "RESERVATION_NOT_APPROVED_FOR_PAYMENT"
    elif status in ("PENDING", "REVERSED"):
        can_pay, reason = False, "PAYMENT_IN_PROGRESS" if status == "PENDING" else "PAYMENT_NOT_AVAILABLE"
    else:
        can_pay, reason = True, None
    return {**flags, "paymentDeadline": iso(request, deadline), "canPay": can_pay, "cannotPayReason": reason}


def _ensure_payment_window(request, session, reservation, payment=None):
    window = _payment_window(request, session, reservation, payment)
    if window["cannotPayReason"] == "PAYMENT_DEADLINE_EXPIRED":
        raise Problem(409, "PAYMENT_DEADLINE_EXPIRED")
    return window


def _revalidate_reservation_quote(request, session, reservation):
    criteria = reservation.get("required_criteria_json") or {}
    stored = criteria.get("quote") if isinstance(criteria, dict) else None
    if not isinstance(stored, dict) or stored.get("currency") != request.app.state.settings.rental_currency:
        raise Problem(409, "PAYMENT_QUOTE_CHANGED")
    from app.handover import current, is_v2
    if is_v2(reservation):
        h = current(request, session, reservation["reservation_id"], include_canceled=False)
        if not h or reservation["reservation_status"] != "APPROVED" or h["final_price"] <= 0:
            raise Problem(409, "PAYMENT_QUOTE_UNAVAILABLE")
        return dict(stored, finalTotal=Decimal(h["final_price"]))
    # Reservation creation validated the price and saved it server-side. Later
    # catalogue/delivery changes must not rewrite an accepted reservation.
    final_total = stored.get("finalTotal", stored.get("requestedTotal"))
    try:
        final_total = Decimal(str(final_total))
        valid_totals = {Decimal(str(value)) for value in stored.get("totalOptions", [])}
    except (InvalidOperation, TypeError, ValueError):
        raise Problem(409, "PAYMENT_QUOTE_UNAVAILABLE") from None
    if not final_total.is_finite() or final_total <= 0 or final_total not in valid_totals:
        raise Problem(409, "PAYMENT_QUOTE_CHANGED")
    stored = dict(stored, finalTotal=final_total)
    return stored


def _payment_next_action(payment, window, order_status, approval_url, review_required):
    if payment["payment_status"] in ("PAID", "PARTIALLY_REFUNDED", "REFUNDED"):
        return "DONE"
    if window.get("onlinePaymentEnabled") is False:
        if payment.get("paypal_capture_id"):
            return "WAIT"
        return "REVIEW" if review_required or payment.get("capture_requested_at") else "NONE"
    if review_required:
        return "REVIEW"
    if payment["payment_status"] not in ("CREATED", "PENDING"):
        return "NONE"
    if window.get("cannotPayReason") not in (None, "PAYMENT_IN_PROGRESS"):
        return "REVIEW" if payment.get("capture_requested_at") else "NONE"
    if payment.get("paypal_capture_id"):
        return "WAIT"
    if payment.get("capture_requested_at"):
        try:
            replay_allowed(payment["capture_requested_at"])
        except Problem:
            return "REVIEW"
        return "RETRY_CAPTURE" if order_status == "APPROVED" else "WAIT"
    if order_status == "APPROVED":
        return "CAPTURE"
    if approval_url and order_status in ("CREATED", "SAVED", "PAYER_ACTION_REQUIRED"):
        return "APPROVE"
    return "WAIT" if payment.get("paypal_order_id") else "REVIEW"


def _payment_result(payment, approval_url=None, payment_window=None, *, provider_order_status=None, review_required=False):
    if (payment_window or {}).get("onlinePaymentEnabled") is False:
        approval_url = None
    view = _payment_view(payment)
    next_action = _payment_next_action(payment, payment_window or {}, provider_order_status, approval_url, review_required)
    return {"status": "success", "paymentId": payment["payment_id"], "reservationId": payment.get("reservation_id"),
            "bookingId": payment.get("reservation_id"),
            "shopId": payment.get("_shop_master_id"),
            "paymentStatus": payment["payment_status"], "paypalOrderId": payment.get("paypal_order_id"),
            "paypalCaptureId": payment.get("paypal_capture_id"), "approvalUrl": approval_url,
            "paypalOrderStatus": provider_order_status, "nextAction": next_action,
            "canCapture": next_action in ("CAPTURE", "RETRY_CAPTURE"),
            "refundStatus": payment.get("refund_status", "NONE"),
            "refundedAmount": _number(payment.get("refunded_amount")),
            "refundRequestedAmount": _number(payment.get("refund_requested_amount")),
            "totalPrice": _number(payment.get("total_price")), "serverTotalPrice": _number(payment.get("total_price")),
            "currency": payment["currency"], "payment": view,
            "paymentMethod": (payment_window or {}).get("paymentMethod", PAYPAL),
            "onlinePaymentEnabled": (payment_window or {}).get("onlinePaymentEnabled", False),
            "paymentStateSource": "DATABASE",
            "paymentUpdatedAt": payment.get("updated_at").isoformat() if payment.get("updated_at") else None,
            "providerStateChecked": provider_order_status is not None,
            "paymentDeadline": (payment_window or {}).get("paymentDeadline"),
            "canPay": (payment_window or {}).get("canPay", False),
            "cannotPayReason": (payment_window or {}).get("cannotPayReason")}


@router.get("/payment/return", response_class=HTMLResponse,
            summary="Show return instructions after PayPal approval or cancellation",
            description="Public static instructions only. Return query parameters do not confirm payment success or trigger capture. After detecting this URL, the app must use authenticated payment status queries and an explicit capture API call.")
def nadree_payment_return():
    # Keep this fixed path before /payment/{paymentId}. The callback is only
    # navigation: untrusted query values must never settle or capture a payment.
    return HTMLResponse("""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Check payment status</title></head>
<body><h1>Check your payment status in the app</h1>
<p>You have returned from PayPal checkout. Return to the app to check your payment status.</p></body>
</html>""", headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                       "Content-Security-Policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'",
                       "X-Content-Type-Options": "nosniff"})


@router.post("/payment/order", response_model=CustomerPayment,
             summary="Create a PayPal order for an approved reservation using the shop's seller account",
             description="When online payments are disabled, returns 409 ONLINE_PAYMENT_DISABLED. EXTERNAL reservations return 409 ONLINE_PAYMENT_NOT_REQUIRED. Both checks occur before external calls or payment record creation. Only PAYPAL reservations with online payments enabled can create orders after duplicate-charge, seller, and deadline checks. Returning from PayPal does not mean payment is complete.",
             dependencies=[Depends(customer_access_token)])
def nadree_payment_order(body: NadriPaymentOrder, request: Request, session: Session = PAYMENT_DB):
    user = user_principal(request, session)
    reservation = _reservation_for_payment(request, session, user, body.reservationId)
    db = _db(request)
    table = db.table("MSP_RENTAL_PAYMENT")
    merchant_id = spot_merchant(db, session, reservation["spot_master_id"], request.app.state.settings.paypal_environment)
    if "paypal_merchant_id" not in table.c:
        raise Problem(503, "PAYPAL_MERCHANT_SCHEMA_UPDATE_REQUIRED")
    rows = attempts(db, session, reservation["reservation_id"], request.app.state.settings.paypal_environment)
    existing = next((row for row in reversed(rows) if row["payment_status"] in ("CREATED", "PENDING")), None)
    guard_other_attempts(rows, existing["payment_id"] if existing else None, request.app.state.paypal)
    payment_window = _ensure_payment_window(request, session, reservation, existing)
    if existing:
        if existing["payment_status"] in ("CREATED", "PENDING") and existing.get("paypal_order_id"):
            provider_order = inspect_order(request.app.state.paypal, existing)
            if provider_order["status"] in ("CREATED", "SAVED", "PAYER_ACTION_REQUIRED", "APPROVED"):
                if existing.get("capture_requested_at"):
                    raise Problem(409, "PAYMENT_IN_PROGRESS", payment_id=existing["payment_id"])
                # Approval has already completed; PayPal may now expose only
                # capture links. Keep capture as an explicit separate action.
                approval = (None if provider_order["status"] == "APPROVED"
                            else request.app.state.paypal.approval_url(provider_order))
                return _payment_result(dict(existing, _shop_master_id=reservation["spot_master_id"]), approval, payment_window,
                                       provider_order_status=provider_order["status"])
            if existing.get("capture_requested_at") or existing["payment_status"] == "PENDING":
                raise Problem(409, "PAYMENT_RECONCILIATION_REQUIRED", payment_id=existing["payment_id"])
            # The PayPal order can expire independently of this service. Close
            # the internal attempt and create a fresh order on the next call.
            session.execute(update(table).where(table.c.payment_id == existing["payment_id"],
                                                table.c.payment_status.in_(("CREATED", "PENDING")))
                            .values(payment_status="CANCELED", refund_status="NOT_REQUIRED", updated_at=now()))
            existing = None
    quote = _revalidate_reservation_quote(request, session, reservation)
    if quote.get("requestedTotal") is None:
        raise Problem(409, "PAYMENT_QUOTE_UNAVAILABLE")
    total = Decimal(str(quote.get("finalTotal", quote.get("requestedTotal"))))
    if total <= 0:
        raise Problem(409, "PAYMENT_QUOTE_UNAVAILABLE")
    payment_values = dict(reservation_id=reservation["reservation_id"], rental_contract_id=None, payment_provider="PAYPAL",
        paypal_merchant_id=merchant_id,
        payment_environment=request.app.state.settings.paypal_environment, payment_status="CREATED", paypal_order_id=None,
        paypal_capture_id=None, total_price=total, currency=quote.get("currency", request.app.state.settings.rental_currency),
        refunded_amount=Decimal("0"), refund_status="NONE", created_at=now(), updated_at=now())
    if existing:
        replay_allowed(existing.get("order_requested_at"))
        payment_id = existing["payment_id"]
        if not existing.get("order_requested_at"):
            session.execute(update(table).where(table.c.payment_id == payment_id).values(order_requested_at=now()))
    else:
        payment_values["order_requested_at"] = now()
        payment_id = session.execute(table.insert().values(**payment_values)).inserted_primary_key[0]
    # Persist the request identity before an irreversible external operation.
    session.commit()
    reservation = _reservation_for_payment(request, session, user, body.reservationId)
    rows = attempts(db, session, reservation["reservation_id"], request.app.state.settings.paypal_environment)
    guard_other_attempts(rows, payment_id, request.app.state.paypal)
    payment = next(row for row in rows if row["payment_id"] == payment_id)
    spot_merchant(db, session, reservation["spot_master_id"], request.app.state.settings.paypal_environment)
    payment_window = _ensure_payment_window(request, session, reservation, payment)
    if payment["payment_status"] != "CREATED":
        raise Problem(409, "PAYMENT_IN_PROGRESS")
    if payment.get("paypal_order_id"):
        result = inspect_order(request.app.state.paypal, payment)
    else:
        replay_allowed(payment["order_requested_at"])
        seller_client = payment_client(request.app.state.paypal, payment)
        seller_client.verify_merchant(payment["paypal_merchant_id"])
        result = seller_client.create_order("nadree-order-" + str(payment_id), payment["currency"], payment["total_price"], reservation["reservation_id"])
    order_id = identifier(result.get("id")) if isinstance(result, dict) and result.get("id") else None
    if not order_id:
        raise Problem(503, "PAYPAL_SERVICE_UNAVAILABLE")
    session.execute(update(table).where(table.c.payment_id == payment_id).values(paypal_order_id=order_id, updated_at=now()))
    session.commit()
    try:
        approval = (None if result.get("status") == "APPROVED"
                    else request.app.state.paypal.approval_url(result))
    except (Problem, AttributeError):
        raise Problem(503, "PAYPAL_APPROVAL_URL_MISSING")
    payment = dict(payment, paypal_order_id=order_id, _shop_master_id=reservation["spot_master_id"])
    return _payment_result(payment, approval, payment_window, provider_order_status=result.get("status"))


@router.post("/payment/capture", response_model=CustomerPayment,
             summary="Capture a PayPal payment",
             description="When online payments are disabled, capture retries for existing payments also return 409 ONLINE_PAYMENT_DISABLED. EXTERNAL reservations return ONLINE_PAYMENT_NOT_REQUIRED. Only enabled online reservations can be captured, using the same request identifier after ownership, seller, duplicate, and deadline checks.",
             dependencies=[Depends(customer_access_token)])
def nadree_payment_capture(body: NadriPaymentCapture, request: Request, session: Session = PAYMENT_DB):
    user = user_principal(request, session)
    db = _db(request)
    table = db.table("MSP_RENTAL_PAYMENT")
    payment = session.execute(select(table).where(table.c.payment_id == body.paymentId,
        table.c.payment_environment == request.app.state.settings.paypal_environment)).mappings().first()
    if not payment:
        raise Problem(404, "PAYMENT_NOT_FOUND")
    reservation = _reservation_for_payment(request, session, user, payment["reservation_id"]) if payment.get("reservation_id") else None
    if not reservation and payment.get("rental_contract_id"):
        contract = _db(request).table("MSP_RENTAL_CONTRACT")
        if not session.execute(select(contract.c.rental_contract_id).where(
                contract.c.rental_contract_id == payment["rental_contract_id"], contract.c.uid_token == user.uid_token)).first():
            raise Problem(404, "PAYMENT_NOT_FOUND")
        raise Problem(409, "PAYMENT_STATE_INVALID")
    if not reservation:
        raise Problem(404, "PAYMENT_NOT_FOUND")
    rows = attempts(db, session, reservation["reservation_id"], request.app.state.settings.paypal_environment)
    payment = next(row for row in rows if row["payment_id"] == body.paymentId)
    if payment["payment_status"] in ("PAID", "PARTIALLY_REFUNDED", "REFUNDED"):
        return _payment_result(dict(payment, _shop_master_id=reservation["spot_master_id"]),
                               payment_window=_payment_window(request, session, reservation, payment))
    if payment["payment_status"] == "PENDING" and payment.get("paypal_capture_id"):
        return _payment_result(dict(payment, _shop_master_id=reservation["spot_master_id"]),
                               payment_window=_payment_window(request, session, reservation, payment))
    if payment["payment_status"] not in ("CREATED", "PENDING") or not payment.get("paypal_order_id"):
        raise Problem(409, "PAYMENT_STATE_INVALID")
    spot_merchant(db, session, reservation["spot_master_id"], request.app.state.settings.paypal_environment)
    guard_other_attempts(rows, payment["payment_id"], request.app.state.paypal)
    payment_window = _ensure_payment_window(request, session, reservation, payment)
    replay_allowed(payment.get("capture_requested_at"))
    if not payment.get("capture_requested_at"):
        # Reject unapproved orders or missing seller consent before recording
        # a potentially irreversible capture attempt. Keep the checkpoint and
        # the second validation before sending the actual capture below.
        provider_order = inspect_order(request.app.state.paypal, payment)
        if provider_order["status"] != "APPROVED":
            raise Problem(409, "PAYMENT_STATE_INVALID")
        payment_client(request.app.state.paypal, payment).verify_merchant(payment["paypal_merchant_id"])
        session.execute(update(table).where(table.c.payment_id == payment["payment_id"]).values(
            capture_requested_at=now(), payment_status="PENDING", updated_at=now()))
    session.commit()
    reservation = _reservation_for_payment(request, session, user, payment["reservation_id"])
    rows = attempts(db, session, reservation["reservation_id"], request.app.state.settings.paypal_environment)
    payment = next(row for row in rows if row["payment_id"] == body.paymentId)
    guard_other_attempts(rows, payment["payment_id"], request.app.state.paypal)
    if payment["payment_status"] in ("PAID", "PARTIALLY_REFUNDED", "REFUNDED") or payment.get("paypal_capture_id"):
        return _payment_result(dict(payment, _shop_master_id=reservation["spot_master_id"]),
                               payment_window=_payment_window(request, session, reservation, payment))
    if payment["payment_status"] != "PENDING":
        raise Problem(409, "PAYMENT_STATE_INVALID")
    payment_window = _ensure_payment_window(request, session, reservation, payment)
    replay_allowed(payment["capture_requested_at"])
    provider_order = inspect_order(request.app.state.paypal, payment)
    if provider_order["status"] != "APPROVED":
        raise Problem(409, "PAYMENT_STATE_INVALID")
    spot_merchant(db, session, reservation["spot_master_id"], request.app.state.settings.paypal_environment)
    payment_client(request.app.state.paypal, payment).verify_merchant(payment["paypal_merchant_id"])
    result = payment_client(request.app.state.paypal, payment).capture_order(payment["paypal_order_id"], "nadree-capture-" + str(payment["payment_id"]))
    capture_id = request.app.state.paypal.capture_reference_from_order(result)
    capture_status = result.get("status") if isinstance(result, dict) else None
    status = "FAILED" if capture_status in ("DECLINED", "DENIED") else "PENDING"
    values = dict(payment_status=status, updated_at=now())
    if capture_id:
        values["paypal_capture_id"] = capture_id
    session.execute(update(table).where(table.c.payment_id == payment["payment_id"]).values(**values))
    payment = dict(payment)
    payment.update(values)
    return _payment_result(dict(payment, _shop_master_id=reservation["spot_master_id"]),
                           payment_window=payment_window, provider_order_status=capture_status)


def _owned_customer_payment(request, session, user, payment_id):
    payments = _db(request).table("MSP_RENTAL_PAYMENT")
    payment = session.execute(select(payments).where(
        payments.c.payment_id == payment_id,
        payments.c.payment_environment == request.app.state.settings.paypal_environment)).mappings().first()
    if not payment:
        raise Problem(404, "PAYMENT_NOT_FOUND")
    payment = dict(payment)
    if payment.get("reservation_id"):
        reservations = _db(request).table("MSP_RESERVATION")
        subject = session.execute(select(reservations.c.uid_token,
                                         reservations.c.spot_master_id, reservations.c.reservation_id, reservations.c.reservation_status,
                                         reservations.c.start_datetime, reservations.c.created_at,
                                         reservations.c.updated_at).where(
            reservations.c.reservation_id == payment["reservation_id"])).mappings().first()
    elif payment.get("rental_contract_id"):
        contracts = _db(request).table("MSP_RENTAL_CONTRACT")
        subject = session.execute(select(contracts.c.uid_token,
                                         contracts.c.pickup_spot_master_id.label("spot_master_id")).where(
            contracts.c.rental_contract_id == payment["rental_contract_id"])).mappings().first()
    else:
        subject = None
    if not subject or subject["uid_token"] != user.uid_token:
        raise Problem(404, "PAYMENT_NOT_FOUND")
    payment["_shop_master_id"] = subject["spot_master_id"]
    if payment.get("reservation_id"):
        payment["_reservation"] = dict(subject)
    return payment


@router.get("/payment/{paymentId}", response_model=CustomerPayment,
            summary="Get the status of an existing online payment",
            description="While online payments are disabled, returns stored database records without querying PayPal. Includes paymentStateSource=DATABASE, providerStateChecked=false, and the stored update timestamp. WAIT after a capture request means waiting for webhook or settlement processing; it does not authorize another capture.",
            dependencies=[Depends(customer_access_token)])
def nadree_payment_status(paymentId: int, request: Request, session: Session = DB):
    """Read stored payment and webhook state after a payment response is lost."""
    user = user_principal(request, session)
    payment = _owned_customer_payment(request, session, user, paymentId)
    reservation = payment.pop("_reservation", None)
    window = _payment_window(request, session, reservation, payment) if reservation else {
        "paymentMethod": PAYPAL, "onlinePaymentEnabled": checkout_enabled(request.app.state.settings),
        "canPay": False, "cannotPayReason": "PAYMENT_NOT_AVAILABLE"}
    provider_status, approval, review_required = None, None, reservation is None
    if (window["onlinePaymentEnabled"] and payment["payment_status"] in ("CREATED", "PENDING") and payment.get("paypal_order_id")
            and not payment.get("paypal_capture_id") and reservation):
        request.app.state.limiter.check("paypal-payment-status:" + user.uid_token, limit=30, seconds=60)
        try:
            provider = inspect_order(request.app.state.paypal, payment)
            provider_status = provider["status"]
            if provider_status in ("CREATED", "SAVED", "PAYER_ACTION_REQUIRED") and not payment.get("capture_requested_at"):
                approval = request.app.state.paypal.approval_url(provider)
            elif provider_status in ("VOIDED", "EXPIRED", "CANCELED"):
                review_required = True
        except Problem as error:
            # A failed read is never permission to retry a charge. Keep this
            # endpoint read-only; settlement remains with webhook/recovery.
            review_required = error.code not in ("PAYPAL_SERVICE_UNAVAILABLE", "PAYMENT_IN_PROGRESS")
    return _payment_result(payment, approval, window, provider_order_status=provider_status, review_required=review_required)


@router.get("/ongoing", response_model=CustomerPage,
            summary="List ongoing reservations and rentals",
            dependencies=[Depends(customer_access_token)])
def nadree_ongoing(request: Request, page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=100), session: Session = DB):
    user = user_principal(request, session)
    items, total = _customer_records(request, session, user.uid_token, page=page, size=pageSize)
    return {"status": "success", "items": items, "page": page, "pageSize": pageSize, "totalCount": total,
            "hasNext": page * pageSize < total}


@router.get("/completed", response_model=CustomerPage,
            summary="List completed history: returns, cancellations, rejections, and expiry",
            dependencies=[Depends(customer_access_token)])
def nadree_completed(request: Request, page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=100), session: Session = DB):
    user = user_principal(request, session)
    items, total = _customer_records(request, session, user.uid_token, completed=True, page=page, size=pageSize)
    return {"status": "success", "items": items, "page": page, "pageSize": pageSize, "totalCount": total,
            "hasNext": page * pageSize < total}


@router.get("/reservations/{reservation_id}", response_model=CustomerReservationDetail, dependencies=[Depends(customer_access_token)],
            summary="Get the customer's own reservation by ID, including completed reservations")
def nadree_reservation_detail(reservation_id: str, request: Request, session: Session = DB):
    user = user_principal(request, session)
    db = _db(request)
    rt, ct = db.table("MSP_RESERVATION"), db.table("MSP_RENTAL_CONTRACT")
    row = session.execute(select(rt).where(rt.c.reservation_id == reservation_id,
                                           rt.c.uid_token == user.uid_token)).mappings().first()
    if row is None:
        raise Problem(404, "RESERVATION_NOT_FOUND")
    reservation = dict(row)
    contract = session.execute(select(ct).where(ct.c.reservation_id == reservation_id,
                                                ct.c.uid_token == user.uid_token)).mappings().first()
    payment = _latest_payment(request, session, reservation_id=reservation_id,
                              contract_id=contract["rental_contract_id"] if contract else None)
    model_table = db.table("MSP_VEHICLE_MODEL")
    model = session.execute(select(model_table).where(model_table.c.model_id == reservation["model_id"])).mappings().first()
    return {"status": "success", "item": _record_view(request, reservation, dict(contract) if contract else None,
        payment, _spot(request, session, reservation["spot_master_id"], active=False), dict(model) if model else None, session=session, detailed=True)}


@router.get("/contracts/{rental_contract_id}", response_model=CustomerReservationDetail,
            dependencies=[Depends(customer_access_token)], summary="Get the customer's own rental by contract ID")
def contract_detail(rental_contract_id: str, request: Request, session: Session = DB):
    user = user_principal(request, session)
    ct, rv, models = (_db(request).table(name) for name in ("MSP_RENTAL_CONTRACT", "MSP_RENTAL_VEHICLE", "MSP_VEHICLE_MODEL"))
    contract = session.execute(select(ct).where(ct.c.rental_contract_id == rental_contract_id,
                                               ct.c.uid_token == user.uid_token)).mappings().first()
    if not contract:
        raise Problem(404, "RENTAL_NOT_FOUND")
    if contract["reservation_id"]:
        return nadree_reservation_detail(contract["reservation_id"], request, session)
    model = session.execute(select(models).join(rv, rv.c.model_id == models.c.model_id)
        .where(rv.c.vehicle_id == contract["vehicle_id"])).mappings().first()
    payment = _latest_payment(request, session, contract_id=rental_contract_id)
    return {"status": "success", "item": _record_view(request, None, dict(contract), payment,
        _spot(request, session, contract["pickup_spot_master_id"], active=False), dict(model) if model else None,
        session=session, detailed=True)}


@router.post("/request/cancel", response_model=CustomerCancellation,
             summary="Cancel a customer reservation: 90% refund before the start date, 0% from the start date",
             description="Cancels the customer's own REQUESTED/APPROVED reservation before handover. EXTERNAL reservations are canceled without a payment-provider refund; the shop manages refunds for payments collected in person or externally. Existing PAYPAL reservations retain the 90% refund policy before the start date and 0% from midnight on the start date. Captures in progress return PAYMENT_IN_PROGRESS.",
             dependencies=[Depends(customer_access_token)])
def cancel_request(body: ReservationCancel, request: Request, background_tasks: BackgroundTasks, session: Session = DB):
    user = user_principal(request, session)
    db = request.app.state.db
    reservation_table = db.table("MSP_RESERVATION")
    reservation = _owned_locked_reservation(request, session, user, body.reservationId)
    if reservation["reservation_status"] not in ("REQUESTED", "APPROVED"):
        raise Problem(409, "RESERVATION_STATE_INVALID")
    if is_onsite(reservation) and now() >= day_end(request, local_date(request, reservation["end_datetime"])):
        raise Problem(409, "ONSITE_REQUEST_EXPIRED")
    rental_day = local_date(request, now()) >= local_date(request, reservation["start_datetime"])
    contract_table = db.table("MSP_RENTAL_CONTRACT")
    if session.execute(select(contract_table.c.rental_contract_id).where(
            contract_table.c.reservation_id == reservation["reservation_id"])).first():
        raise Problem(409, "RESERVATION_ALREADY_HANDED_OVER")

    payment_id, refund_status, refund_ready, refund_amount, refund_reason = prepare_booking_refund(
        request, session, reservation, body.reason, customer=True, rental_day=rental_day)

    at = now()
    values = dict(reservation_status="CANCELED", vehicle_assignment_status="RELEASED",
                  assigned_vehicle_id=None, vehicle_assigned_at=None, updated_at=at)
    session.execute(update(reservation_table).where(
        reservation_table.c.reservation_id == reservation["reservation_id"],
        reservation_table.c.reservation_status.in_(("REQUESTED", "APPROVED"))).values(**values))
    reservation_history(request, session, reservation, values, "CANCELLED", user.uid_token, body.reason, customer=True)
    if refund_ready:
        background_tasks.add_task(execute_refund, db, request.app.state.paypal, payment_id)
    return {"status": "success", "reservationId": reservation["reservation_id"],
            "bookedNo": "BO" + reservation["reservation_id"], "reservationStatus": "CANCELED",
            "refundStatus": refund_status, "refundRequestedAmount": _number(refund_amount),
            "refundReason": refund_reason}
