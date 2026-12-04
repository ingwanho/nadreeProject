import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.availability import (apply_assignments, compute_assignment, price_key, reservation_end,
                              reservation_history, reservation_price)
from app.db import transaction
from app.errors import Problem
from app.fcm import queue_reservation_decision
from app.headers import bearer
from app.passport import decode_masked_image, passport_key
from app.pricing import daily_price, load_tiers
from app.paypal import execute_refund
from app.refunds import prepare_booking_refund
from app.reservation_payments import (EXTERNAL, checkout_enabled, paid_booking_payment,
                                     payment_flags, payment_method, require_no_payment_records)
from app.rental_common import (OPEN, action_result, context, contracts_for, day_end, effective_state,
                               expire_maintenance, fleet, is_open, iso, local_date, lock_key, resolve_spot, rows, verify_qr)
from app.rental_inputs import VehicleReturn, BookingAction, BookingLocationCorrection, PassportUpload, Qr, RentApprove, ReceiptRecovery
from app.receipt import (PENDING, hold_reason, is_onsite,
                         prepare as prepare_receipt, view as receipt_view)
from app.security import now

router = APIRouter(tags=["W06 Reservations and rentals"], dependencies=[bearer])
DB = Depends(transaction, scope="function")


def booking(request, session, root, booked_no):
    t = request.app.state.db.table("MSP_RESERVATION")
    row = session.execute(select(t).where(t.c.reservation_id == booked_no[2:],
        t.c.spot_master_id == root["spot_master_id"]).with_for_update()).mappings().first()
    if not row:
        raise Problem(404, "RESERVATION_NOT_FOUND")
    return dict(row)


def require_no_contract(request, session, reservation):
    t = request.app.state.db.table("MSP_RENTAL_CONTRACT")
    if session.execute(select(t.c.rental_contract_id).where(t.c.reservation_id == reservation["reservation_id"])).first():
        raise Problem(409, "RESERVATION_ALREADY_HANDED_OVER")


@router.post("/nadreego/booking/location-correction", summary="Correct a reservation's shop location before handover",
             description="Only primary administrators may correct REQUESTED or APPROVED reservations in their own shop or its descendants. changeType=CORRECTION only fixes an address or map pin for the same location. Use shop/update for an actual relocation; it does not update existing reservations. previousLocation must match the current snapshot. Delivery destinations, fees, and quotes remain unchanged.")
def correct_booking_location(body: BookingLocationCorrection, request: Request, session: Session = DB):
    actor, root = context(request, session, write=True, representative=True)
    root = resolve_spot(request, session, root, body.spotMasterId, lock=True)
    reservation = booking(request, session, root, body.bookedNo)
    require_no_contract(request, session, reservation)
    if reservation["reservation_status"] not in ("REQUESTED", "APPROVED"):
        raise Problem(409, "RESERVATION_STATE_INVALID")
    db = request.app.state.db
    history = db.table("MSP_RESERVATION_HISTORY")
    if "details" not in history.c:
        raise Problem(503, "LOCATION_HISTORY_SCHEMA_UPDATE_REQUIRED")
    criteria = dict(reservation["required_criteria_json"] or {})
    key = "pickupLocationSnapshot" if body.target == "PICKUP" else "returnLocationSnapshot"
    before = criteria.get(key)
    expected = body.previousLocation.model_dump() if body.previousLocation else None
    after = body.correctedLocation.model_dump()
    if before != expected:
        raise Problem(409, "LOCATION_SNAPSHOT_CHANGED")
    if before == after:
        return {"status": "success", "bookedNo": body.bookedNo, "changed": False, "location": after}
    criteria[key] = after
    at = now()
    table = db.table("MSP_RESERVATION")
    session.execute(update(table).where(table.c.reservation_id == reservation["reservation_id"]).values(
        required_criteria_json=criteria, updated_at=at))
    session.execute(history.insert().values(reservation_id=reservation["reservation_id"], event_type="LOCATION_CORRECTED",
        previous_reservation_status=reservation["reservation_status"], new_reservation_status=reservation["reservation_status"],
        changed_by=actor.admin["admin_id"], reason=body.reason, created_at=at,
        details={"changeType": "CORRECTION", "target": body.target, "before": before, "after": after}))
    return {"status": "success", "bookedNo": body.bookedNo, "changed": True, "location": after}


@router.get("/nadreego/booking/{booked_no}/location-corrections", summary="View reservation location corrections as a primary administrator")
def booking_location_corrections(booked_no: str, request: Request, spotMasterId: str | None = Query(None), session: Session = DB):
    _, root = context(request, session, representative=True)
    root = resolve_spot(request, session, root, spotMasterId)
    if not booked_no.startswith("BO"):
        raise Problem(404, "RESERVATION_NOT_FOUND")
    reservation = booking(request, session, root, booked_no)
    table = request.app.state.db.table("MSP_RESERVATION_HISTORY")
    if "details" not in table.c:
        raise Problem(503, "LOCATION_HISTORY_SCHEMA_UPDATE_REQUIRED")
    rows = session.execute(select(table).where(table.c.reservation_id == reservation["reservation_id"],
        table.c.event_type == "LOCATION_CORRECTED").order_by(table.c.history_id)).mappings()
    return {"status": "success", "items": [{"historyId": row["history_id"], "changedBy": row["changed_by"],
        "reason": row["reason"], "createdAt": iso(request, row["created_at"]), **row["details"]} for row in rows]}


def customer(request, session, ident):
    db = request.app.state.db
    rental_user = db.table("MSP_RENTAL_USER")
    row = session.execute(select(rental_user).where(rental_user.c.uid_token == ident)).mappings().first()
    if row is None:
        raise Problem(404, "RENTAL_CUSTOMER_NOT_FOUND")
    return row


def passport_contract(request, session, root, booked_no, *, lock=False):
    if not booked_no or not (booked_no.startswith("BO") or booked_no.startswith("RT")):
        raise Problem(404, "PASSPORT_RENTAL_NOT_FOUND")
    contracts = request.app.state.db.table("MSP_RENTAL_CONTRACT")
    query = select(contracts).where(contracts.c.pickup_spot_master_id == root["spot_master_id"])
    if booked_no.startswith("BO"):
        query = query.where(contracts.c.reservation_id == booked_no[2:])
    else:
        query = query.where(contracts.c.rental_contract_id == booked_no[2:])
    if lock:
        query = query.with_for_update()
    contract = session.execute(query).mappings().first()
    if not contract or contract["contract_status"] not in OPEN or contract["actual_end_time"] is not None:
        raise Problem(404, "PASSPORT_RENTAL_NOT_ACTIVE")
    user = customer(request, session, contract["uid_token"])
    users = request.app.state.db.table("MSP_RENTAL_USER")
    if "passport_img_key" not in users.c:
        raise Problem(503, "PASSPORT_SCHEMA_REQUIRED")
    return dict(contract), dict(user)


def passport_storage(request):
    storage = request.app.state.passport_storage
    if not storage.configured:
        raise Problem(503, "PASSPORT_STORAGE_NOT_CONFIGURED")
    return storage


# 여권 API 사용 보류: 재사용 승인 전에는 라우트를 등록하지 않는다.
# @router.put(
#     "/nadreego/rent/passport",
#     response_model=PassportUploadResult,
#     summary="활성 렌탈의 비식별 여권 이미지 업로드",
#     description=(
#         "진행 중인 렌탈(`ON_RENT` 또는 `OVERDUE`)에 한해 이미 마스킹된 JPEG/PNG를 업로드합니다. "
#         "`imageBase64`는 data URL 접두사 없이 보내며, 여권번호와 개인정보가 보이지 않는 이미지일 때만 "
#         "`masked=true`로 요청해야 합니다. 반납된 렌탈은 업로드할 수 없습니다."
#     ),
# )
def upload_passport(body: PassportUpload, request: Request, session: Session = DB):
    _, root = context(request, session, write=True)
    contract, user = passport_contract(request, session, root, body.bookedNo, lock=True)
    image = decode_masked_image(body.imageBase64, body.contentType, body.masked)
    storage = passport_storage(request)
    key = passport_key(root["spot_master_id"], contract["rental_contract_id"], body.contentType)
    storage.write(key, image)
    at = now()
    users = request.app.state.db.table("MSP_RENTAL_USER")
    try:
        session.execute(update(users).where(users.c.uid_token == user["uid_token"]).values(
            passport_img_key=key, updated_at=at))
    except Exception:
        storage.delete(key)
        raise
    if user.get("passport_img_key") and user["passport_img_key"] != key:
        storage.delete(user["passport_img_key"])
    return {"status": "success", "bookedNo": body.bookedNo, "available": True,
            "contentType": body.contentType, "sizeBytes": len(image), "uploadedAt": iso(request, at),
            "downloadPath": "/nadreego/rent/passport/" + body.bookedNo}


# 여권 API 사용 보류: 재사용 승인 전에는 라우트를 등록하지 않는다.
# @router.get(
#     "/nadreego/rent/passport/{booked_no}",
#     response_class=Response,
#     summary="활성 렌탈의 비식별 여권 이미지 조회",
#     description=(
#         "활성 렌탈의 비식별 여권 이미지를 원본 바이트로 반환합니다. 응답 Content-Type은 업로드 형식에 따라 "
#         "`image/jpeg` 또는 `image/png`이며, 반납된 렌탈은 조회할 수 없습니다."
#     ),
#     responses={
#         200: {
#             "description": "비식별 여권 이미지 바이너리",
#             "content": {
#                 "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
#                 "image/png": {"schema": {"type": "string", "format": "binary"}},
#             },
#         },
#     },
# )
def view_passport(booked_no: str, request: Request, session: Session = DB):
    _, root = context(request, session)
    _, user = passport_contract(request, session, root, booked_no)
    key = user.get("passport_img_key")
    if not key:
        raise Problem(404, "PASSPORT_NOT_FOUND")
    data = passport_storage(request).read(key)
    content_type = "image/png" if key.lower().endswith(".png") else "image/jpeg"
    return Response(content=data, media_type=content_type,
                    headers={"Cache-Control": "no-store", "Content-Disposition": "inline"})


def paid_booking(request, session, reservation):
    if payment_method(reservation) == EXTERNAL:
        require_no_payment_records(request.app.state.db, session, reservation)
        return None
    t = request.app.state.db.table("MSP_RENTAL_PAYMENT")
    payments = session.execute(select(t).where(t.c.reservation_id == reservation["reservation_id"],
        t.c.payment_environment == request.app.state.settings.paypal_environment)
        .order_by(t.c.payment_id).with_for_update()).mappings().all()
    return paid_booking_payment(payments)


def check_handover_vehicle(request, item, contracts, tiers):
    ident = item["vehicle"]["vehicle_id"]
    if any(c["vehicle_id"] == ident and is_open(c) for c in contracts):
        raise Problem(409, "VEHICLE_ALREADY_ON_RENT")
    if (effective_state(request, item, contracts) != "AVAILABLE" or not item["vehicle"]["is_active"]
            or not item["rental"]["rental_enabled"] or not item["model"] or not item["model"]["is_active"]):
        raise Problem(409, "VEHICLE_UNAVAILABLE")
    if len(item["sensors"]) > 1:
        raise Problem(409, "SENSOR_STATE_INCONSISTENT")
    if daily_price(item, tiers) is None:
        raise Problem(409, "PRICE_NOT_CONFIGURED")
    qr = item["qr"]
    if not qr:
        raise Problem(404, "QR_NOT_FOUND")
    if qr["qr_status"] == "EXPIRED" or qr["expired_at"] is not None and qr["expired_at"] <= now():
        raise Problem(410, "QR_EXPIRED")
    if qr["qr_status"] != "ACTIVE":
        raise Problem(409, "QR_INACTIVE")
    if len(request.app.state.settings.qr_hash_key.get_secret_value().encode()) < 32:
        raise Problem(503, "QR_VALIDATION_UNAVAILABLE")


def check_handover_reservation(request, r, item, vehicles, tiers):
    if r["reservation_status"] != "APPROVED":
        raise Problem(409, "RESERVATION_NOT_APPROVED")
    if r["model_id"] != item["rental"]["model_id"] or (r.get("assigned_vehicle_id") != item["vehicle"]["vehicle_id"]
            and reservation_price(r, vehicles, tiers) != price_key(item, tiers)):
        raise Problem(409, "RESERVATION_VEHICLE_MISMATCH")
    onsite_vehicle = (r.get("required_criteria_json") or {}).get("onsiteVehicleId")
    if onsite_vehicle and onsite_vehicle != item["vehicle"]["vehicle_id"]:
        raise Problem(409, "RESERVATION_VEHICLE_MISMATCH")
    if r["vehicle_assignment_status"] == "LOCKED" and r["assigned_vehicle_id"] != item["vehicle"]["vehicle_id"]:
        raise Problem(409, "VEHICLE_ASSIGNMENT_LOCKED")
    if r["vehicle_assignment_status"] not in ("PROVISIONAL", "REALLOCATED", "LOCKED"):
        raise Problem(409, "RESERVATION_ASSIGNMENT_INVALID")
    if now() < r["start_datetime"] or now() >= reservation_end(request, r):
        raise Problem(409, "OUTSIDE_RESERVATION_PERIOD")
    if is_onsite(r) and r.get("hold_expires_at") and now() >= reservation_end(request, r):
        raise Problem(409, "ONSITE_REQUEST_EXPIRED")


def booking_handover_status(request, session, root, reservation, *, payments=None, cache=None, read_context=None):
    """Read-only action eligibility using the same guards as the locked write API."""
    if read_context is not None:
        key = root["spot_master_id"], (reservation or {}).get("reservation_id"), read_context.admin_id
        if key not in read_context.status_cache:
            read_context.status_cache[key] = _booking_handover_status(
                request, session, root, reservation, payments=payments,
                cache=read_context.model_cache, read_context=read_context)
        return dict(read_context.status_cache[key])
    return _booking_handover_status(request, session, root, reservation, payments=payments, cache=cache)


def _booking_handover_status(request, session, root, reservation, *, payments=None, cache=None, read_context=None):
    if not reservation or reservation["reservation_status"] != "APPROVED":
        return {"canHandOver": False, "handoverBlockedReason": "RESERVATION_NOT_APPROVED"}
    from app.handover import current, is_v2, summary
    if is_v2(reservation):
        h = (read_context.current(reservation["reservation_id"], include_canceled=False) if read_context is not None else
             current(request, session, reservation["reservation_id"], include_canceled=False))
        if read_context is not None and read_context.admin_id is not None:
            admin_id = read_context.admin_id
        else:
            from app.security import principal
            admin_id = principal(request, session).admin["admin_id"]
        if not h:
            return {"canHandOver": False, "handoverBlockedReason": "HANDOVER_REQUIRED"}
        status = summary(h, admin_id=admin_id)
        if not status["canStartRental"]:
            return {"canHandOver": False, "handoverBlockedReason": "HANDOVER_NOT_READY"}
    try:
        cache = cache if cache is not None else {}
        model_id = reservation["model_id"]
        cache_key = (root["spot_master_id"], model_id) if read_context is not None else model_id
        if cache_key not in cache:
            vehicles = fleet(request, session, root, model_id=model_id)
            cache[cache_key] = (vehicles, contracts_for(request, session, list(vehicles)),
                               load_tiers(request, session, root["spot_master_id"]))
        vehicles, contracts, tiers = cache[cache_key]
        item = vehicles.get(reservation["assigned_vehicle_id"])
        if item is None:
            raise Problem(404, "VEHICLE_NOT_FOUND")
        if read_context is None:
            require_no_contract(request, session, reservation)
        else:
            read_context.require_no_contract(reservation)
        check_handover_vehicle(request, item, contracts, tiers)
        check_handover_reservation(request, reservation, item, vehicles, tiers)
        if read_context is None:
            customer(request, session, reservation["uid_token"])
        else:
            read_context.customer(reservation["uid_token"])
        if payment_method(reservation) == EXTERNAL:
            if read_context is None:
                require_no_payment_records(request.app.state.db, session, reservation)
            else:
                read_context.require_no_payment_records(reservation)
        else:
            if payments is None:
                if read_context is None:
                    t = request.app.state.db.table("MSP_RENTAL_PAYMENT")
                    payments = session.execute(select(t).where(t.c.reservation_id == reservation["reservation_id"],
                        t.c.payment_environment == request.app.state.settings.paypal_environment)).mappings().all()
                else:
                    payments = [p for p in read_context.payments(reservation["reservation_id"])
                                if p["payment_environment"] == request.app.state.settings.paypal_environment]
            paid_booking_payment(payments)
        inputs = ({"search_inputs": read_context.assignment_inputs(root, model_id, tiers)}
                  if read_context is not None else {})
        compute_assignment(request, session, root, vehicles, contracts,
            checkout=(item["vehicle"]["vehicle_id"], now(), day_end(request, local_date(request, reservation["end_datetime"]))),
            omit_reservation=reservation["reservation_id"], **inputs)
    except Problem as error:
        return {"canHandOver": False, "handoverBlockedReason": error.code}
    return {"canHandOver": True, "handoverBlockedReason": None}




def contract_history(request, session, ident, previous, new, actor, event):
    from app.notifications import record_notification
    t = request.app.state.db.table("MSP_RENTAL_CONTRACT_HISTORY")
    session.execute(t.insert().values(rental_contract_id=ident, event_type=event,
        previous_contract_status=previous, new_contract_status=new, changed_by=actor, created_at=now()))
    contracts = request.app.state.db.table("MSP_RENTAL_CONTRACT")
    from app.chat import queue_booking_chat
    booking_id = session.scalar(select(contracts.c.reservation_id).where(contracts.c.rental_contract_id == ident))
    if booking_id:
        queue_booking_chat(request, session, booking_id, new)
    shop_id = session.scalar(select(contracts.c.pickup_spot_master_id).where(contracts.c.rental_contract_id == ident))
    if shop_id:
        record_notification(request.app.state.db, session, shop_id, "RENTAL_" + event,
                            "RENTAL", ident, "rental:" + ident + ":" + event)


@router.post("/nadreego/booking/action",
             summary="Approve, reject, or cancel a reservation as an administrator",
             description="Approval rechecks the request vehicle under the existing shop/model locks. If that vehicle is unavailable, the reservation becomes REJECTED and the response is HTTP 200 with currentState=REJECTED and data.rejectionReasonCode=VEHICLE_UNAVAILABLE; no replacement vehicle or handover is created. REJECT preserves the request vehicle for history. Clients must inspect the returned state. APPROVE accepts finalPrice (rental amount plus deposit) and optional depositAmount for current advance/onsite handover-flow reservations. Both are nonnegative integer USD, with depositAmount no greater than finalPrice. Omitted or null depositAmount is 0; historical missing/null deposits read as 0 without backfilling stored rows. Rental amount is finalPrice minus depositAmount. Approval atomically fixes both amounts; a different deposit on replay returns 409 DEPOSIT_AMOUNT_ALREADY_CONFIRMED. No additional deposit charge or refund is introduced. EXTERNAL approval does not require a PayPal seller. Existing PAYPAL reservations retain seller/environment checks. CANCEL is a shop-fault cancellation before handover; existing completed online payments retain the 100% refund policy.")
def booking_action(body: BookingAction, request: Request, background_tasks: BackgroundTasks, session: Session = DB):
    action, reason, rejection_code = body.action, body.reason, None
    actor, root = context(request, session, write=True, settlement=action in ("CANCEL", "REJECT"))
    r = booking(request, session, root, body.bookedNo)
    from app.handover import current, is_v2, prepare
    new_flow = is_v2(r)
    if body.depositAmount and not new_flow:
        raise Problem(422, "INVALID_INPUT")
    if new_flow and action == "APPROVE":
        if body.finalPrice is None:
            raise Problem(422, "INVALID_INPUT")
        currency = ((r.get("required_criteria_json") or {}).get("quote") or {}).get("currency")
        if currency != "USD":
            raise Problem(409, "CURRENCY_NOT_SUPPORTED")
        if r["reservation_status"] == "APPROVED":
            h = current(request, session, r["reservation_id"], include_canceled=False)
            if not h or h["final_price"] != body.finalPrice:
                raise Problem(409, "FINAL_PRICE_ALREADY_CONFIRMED")
            if (h.get("deposit_amount") or 0) != body.depositAmount:
                raise Problem(409, "DEPOSIT_AMOUNT_ALREADY_CONFIRMED")
            return action_result(request, actor, "APPROVED", dict(bookedNo=body.bookedNo,
                reservationStatus="APPROVED", handoverId=h["handover_id"], handoverStatus=h["handover_status"], vehicleId=h["vehicle_id"],
                finalPrice=h["final_price"], depositAmount=(h.get("deposit_amount") or 0),
                currency=currency, **payment_flags(request.app.state.settings, r)))
    if is_onsite(r) and r["reservation_status"] in ("REQUESTED", "APPROVED") and r.get("hold_expires_at") and now() >= reservation_end(request, r):
        raise Problem(409, "ONSITE_REQUEST_EXPIRED")
    expected = "APPROVED" if action == "CANCEL" else "REQUESTED"
    if r["reservation_status"] != expected:
        raise Problem(409, "RESERVATION_STATE_INVALID")
    require_no_contract(request, session, r)
    if action == "APPROVE":
        if payment_method(r) == EXTERNAL:
            require_no_payment_records(request.app.state.db, session, r)
        else:
            from app.merchant_accounts import spot_merchant
            seller = spot_merchant(request.app.state.db, session, r["spot_master_id"],
                                   request.app.state.settings.paypal_environment)
            request.app.state.paypal.verify_merchant(seller)
        # Serialize approval with customer requests for the same spot/model.
        # The final availability check then uses the same resource lock.
        lock_key(session, "nadri-model", r["spot_master_id"] + ":" + r["model_id"])
    refund_payment_id, refund_status, refund_ready, refund_amount, refund_reason = (None, None, False, None, None)
    if action == "CANCEL":
        refund_payment_id, refund_status, refund_ready, refund_amount, refund_reason = prepare_booking_refund(
            request, session, r, reason, admin_id=actor.admin["admin_id"])
    values = dict(updated_at=now())
    if action == "APPROVE":
        if now() >= reservation_end(request, r):
            raise Problem(409, "RESERVATION_PERIOD_ENDED")
        if is_onsite(r) and (not r.get("hold_expires_at") or now() >= reservation_end(request, r)):
            raise Problem(409, "ONSITE_REQUEST_EXPIRED")
        customer(request, session, r["uid_token"])
        try:
            vehicles = fleet(request, session, root, model_id=r["model_id"], lock=True)
            if not vehicles:
                raise Problem(409, "VEHICLE_UNAVAILABLE")
            contracts = contracts_for(request, session, list(vehicles))
            expire_maintenance(request, session, vehicles, contracts)
            assignment, records = compute_assignment(request, session, root, vehicles, contracts,
                                                      candidate=r, omit_reservation=r["reservation_id"])
        except Problem as error:
            if error.code != "VEHICLE_UNAVAILABLE":
                raise
            action, reason, rejection_code = "REJECT", "Requested vehicle is unavailable", "VEHICLE_UNAVAILABLE"
        if action == "APPROVE":
            apply_assignments(request, session, assignment, records, actor.admin["admin_id"], skip=r["reservation_id"])
            values.update(reservation_status="APPROVED", vehicle_assignment_status="PROVISIONAL",
                          assigned_vehicle_id=assignment[r["reservation_id"]], vehicle_assigned_at=now())
            criteria = dict(r["required_criteria_json"] or {})
            kind, price = reservation_price(r, vehicles, load_tiers(request, session, root["spot_master_id"]))
            criteria.update(priceType=kind, dailyPrice=price)
            values["required_criteria_json"] = criteria
            event = "APPROVED"
    if action != "APPROVE":
        values.update(reservation_status="CANCELED" if action == "CANCEL" else "REJECTED",
                      vehicle_assignment_status="RELEASED",
                      assigned_vehicle_id=None if action == "CANCEL" else r["assigned_vehicle_id"],
                      vehicle_assigned_at=None if action == "CANCEL" else r["vehicle_assigned_at"])
        if action == "CANCEL":
            criteria = dict(r["required_criteria_json"] or {})
            criteria["cancellation"] = {"requestedByType": "ADMIN", "requestedById": actor.admin["admin_id"],
                                        "reasonType": "BRANCH_FAULT", "refundPercentage": None if payment_method(r) == EXTERNAL else 100,
                                        "paymentMethod": payment_method(r)}
            values["required_criteria_json"] = criteria
        event = "CANCELLED" if action == "CANCEL" else "REJECTED"
    table = request.app.state.db.table("MSP_RESERVATION")
    session.execute(update(table).where(table.c.reservation_id == r["reservation_id"]).values(**values))
    prepared = prepare(request, session, {**r, **values}, body.finalPrice, body.depositAmount) if new_flow and action == "APPROVE" else None
    reservation_history(request, session, r, values, event, actor.admin["admin_id"], reason)
    if action in ("APPROVE", "REJECT"):
        queue_reservation_decision(request.app.state.db, session, r["uid_token"],
                                   r["reservation_id"], values["reservation_status"],
                                   payment_method=payment_method(r), online_enabled=checkout_enabled(request.app.state.settings))
    if refund_payment_id and refund_status == "REQUESTED" and refund_ready:
        background_tasks.add_task(execute_refund, request.app.state.db, request.app.state.paypal, refund_payment_id)
    data = dict(bookedNo=body.bookedNo, reservationStatus=values["reservation_status"],
                vehicleAssignmentStatus=values["vehicle_assignment_status"],
                **payment_flags(request.app.state.settings, r))
    data["vehicleId"] = values["assigned_vehicle_id"]
    if rejection_code:
        data["rejectionReasonCode"] = rejection_code
    if prepared:
        data.update(handoverId=prepared["handover_id"], handoverStatus=prepared["handover_status"],
                    finalPrice=prepared["final_price"], depositAmount=(prepared.get("deposit_amount") or 0), currency="USD")
    if payment_method(r) == EXTERNAL:
        data.update(paymentDeadline=None, canPay=False, canCapture=False)
    data.update(booking_handover_status(request, session, root, {**r, **values}))
    if refund_status is not None:
        data["refundStatus"] = refund_status
    if refund_amount is not None:
        data["refundAmount"] = float(refund_amount)
    if refund_reason is not None:
        data["refundReason"] = refund_reason
    return action_result(request, actor, values["reservation_status"], data)


@router.post("/nadreego/rent/approve", description="New reservations require bookedNo and handoverId. Only the assigned admin can start after customer form, verified video, signature completion and admin review are complete. This call creates the rental contract once. Direct admin walk-in creation is disabled. Legacy reservations retain the customer receive flow. EXTERNAL does not require online payment; PAYPAL requires captured payment. Shop, Bali start date, QR, vehicle, model, price and inventory are revalidated.")
def approve_rent(body: RentApprove, request: Request, session: Session = DB):
    actor, root = context(request, session, write=True)
    if not body.bookedNo:
        raise Problem(409, "CUSTOMER_RENTAL_REQUEST_REQUIRED")
    from app.handover import is_v2, start_rental
    reservation = booking(request, session, root, body.bookedNo)
    if is_v2(reservation):
        return start_rental(request, session, actor, root, reservation, body)
    if body.receiptRequired is not True:
        raise Problem(409, "CLIENT_UPDATE_REQUIRED")
    qr = verify_qr(request, session, root, body.qrCode.get_secret_value(), lock=True)
    db = request.app.state.db
    rv = db.table("MSP_RENTAL_VEHICLE")
    model = session.scalar(select(rv.c.model_id).where(rv.c.vehicle_id == qr["vehicle_id"]))
    if model is None:
        raise Problem(409, "RENTAL_VEHICLE_NOT_CONFIGURED")
    vehicles = fleet(request, session, root, model_id=model, lock=True)
    item = vehicles.get(qr["vehicle_id"])
    if item is None:
        raise Problem(404, "VEHICLE_NOT_FOUND")
    # Same completed preparation returns the original deadline, without another push.
    if body.bookedNo:
        existing = booking(request, session, root, body.bookedNo)
        if existing["reservation_status"] == PENDING:
            if existing["assigned_vehicle_id"] != qr["vehicle_id"]:
                raise Problem(409, "RESERVATION_VEHICLE_MISMATCH")
            return action_result(request, actor, PENDING, dict(bookedNo=body.bookedNo,
                reservationStatus=PENDING, vehicleAssignmentStatus="LOCKED", **receipt_view(request, existing)))
    contracts = contracts_for(request, session, list(vehicles))
    expire_maintenance(request, session, vehicles, contracts)
    tiers = load_tiers(request, session, root["spot_master_id"])
    check_handover_vehicle(request, item, contracts, tiers)
    r = None
    at = now()
    if body.bookedNo:
        r = booking(request, session, root, body.bookedNo)
        require_no_contract(request, session, r)
        check_handover_reservation(request, r, item, vehicles, tiers)
        uid_token = r["uid_token"]
        end_date = local_date(request, r["end_datetime"])
        paid_booking(request, session, r)
    else:
        uid_token, end_date = body.uidToken, body.plannedEndDate
    customer(request, session, uid_token)
    if end_date < local_date(request, at):
        raise Problem(400, "PLANNED_END_DATE_INVALID")
    if r is None:
        from app.customer_qr import create_walkin
        r = create_walkin(request, session, root, item, uid_token, end_date, actor.admin["admin_id"])
    compute_assignment(request, session, root, vehicles, contracts,
        checkout=(qr["vehicle_id"], at, day_end(request, end_date)), omit_reservation=r["reservation_id"])
    r = prepare_receipt(request, session, r, qr["vehicle_id"], actor.admin["admin_id"])
    return action_result(request, actor, PENDING, dict(bookedNo="BO" + r["reservation_id"],
        reservationId=r["reservation_id"], reservationStatus=PENDING, vehicleAssignmentStatus="LOCKED",
        **payment_flags(request.app.state.settings, r), **receipt_view(request, r)))


def start_contract(request, session, root, item, vehicles, contracts, uid_token, end_date, *, reservation, handover_id=None, actor_id=None):
    """Atomically start the contract only after validated customer confirmation."""
    db, r, at = request.app.state.db, reservation, now()
    vehicle_id = item["vehicle"]["vehicle_id"]
    assignment, records = compute_assignment(request, session, root, vehicles, contracts,
        checkout=(vehicle_id, at, day_end(request, end_date)), omit_reservation=r["reservation_id"])
    apply_assignments(request, session, assignment, records, None)
    ident = str(uuid.uuid4())
    t, state = db.table("MSP_RENTAL_CONTRACT"), db.table("MSP_VEHICLE_STATUS")
    criteria = r.get("required_criteria_json") or {}
    pickup = criteria.get("pickupLocationSnapshot")
    return_location = criteria.get("returnLocationSnapshot")
    session.execute(t.insert().values(rental_contract_id=ident, reservation_id=r["reservation_id"], handover_id=handover_id,
        vehicle_id=vehicle_id, uid_token=uid_token, sensor_id=item["sensors"][0]["sensor_id"] if item["sensors"] else None,
        pickup_spot_master_id=root["spot_master_id"], actual_start_time=at, planned_end_date=end_date,
        pickup_location_snapshot=pickup, return_location_snapshot=return_location,
        contract_status="ON_RENT", created_at=at, updated_at=at))
    session.execute(update(state).where(state.c.vehicle_id == vehicle_id).values(status="ON_RENT", state_version=state.c.state_version + 1, operation_id=None,
        maintenance_until=None, untracked_rent_until=None, status_reason=None, status_changed_at=at, changed_by=None, updated_at=at))
    reservation = db.table("MSP_RESERVATION")
    values = dict(reservation_status="HANDED_OVER", assigned_vehicle_id=vehicle_id,
                  vehicle_assignment_status="LOCKED", vehicle_assigned_at=at, updated_at=at)
    session.execute(update(reservation).where(reservation.c.reservation_id == r["reservation_id"]).values(**values))
    reservation_history(request, session, r, values, "HANDED_OVER", actor_id or uid_token, customer=actor_id is None)
    if payment_method(r) != EXTERNAL:
        pt = db.table("MSP_RENTAL_PAYMENT")
        session.execute(update(pt).where(pt.c.reservation_id == r["reservation_id"], pt.c.rental_contract_id.is_(None))
            .values(rental_contract_id=ident, updated_at=at))
    contract_history(request, session, ident, None, "ON_RENT", actor_id, "STARTED")
    return dict(bookedNo="BO" + r["reservation_id"],
        rentalContractId=ident, contractStatus="ON_RENT", vehicleStatus="ON_RENT", plannedEndDate=end_date,
        pickupLocationSnapshot=pickup, returnLocationSnapshot=return_location,
        **payment_flags(request.app.state.settings, r),
        reservationStatus="HANDED_OVER", vehicleAssignmentStatus="LOCKED")


@router.post("/nadreego/booking/{booked_no}/receipt-recovery", summary="Release the receipt hold after confirming physical recovery of the vehicle and keys")
def recover_receipt(booked_no: str, body: ReceiptRecovery, request: Request, background_tasks: BackgroundTasks, session: Session = DB):
    actor, root = context(request, session, write=True, settlement=True)
    if not booked_no.startswith("BO"):
        raise Problem(404, "RESERVATION_NOT_FOUND")
    r = booking(request, session, root, booked_no)
    criteria = dict(r.get("required_criteria_json") or {})
    if r["reservation_status"] in ("CANCELED", "EXPIRED") and criteria.get("receiptRecoveredAt"):
        return action_result(request, actor, r["reservation_status"], {"bookedNo": booked_no,
            "reservationStatus": r["reservation_status"], "vehicleRecoveryRequired": False})
    from app.booking_lifecycle import needs_recovery
    if r["reservation_status"] != PENDING and not needs_recovery(request.app.state.settings, r, now()):
        raise Problem(409, "NOT_AWAITING_RECOVERY")
    require_no_contract(request, session, r)
    db, vehicle_id = request.app.state.db, r["assigned_vehicle_id"]
    qr = db.table("MSP_VEHICLE_QR")
    from app.rental_common import qr_digest
    if not session.scalar(select(qr.c.qr_id).where(qr.c.vehicle_id == vehicle_id,
            qr.c.qr_code_hash == qr_digest(request, body.qrCode.get_secret_value()))):
        raise Problem(409, "RESERVATION_VEHICLE_MISMATCH")
    item = fleet(request, session, root, vehicle_ids=[vehicle_id], lock=True).get(vehicle_id)
    if not item or any(is_open(c) for c in contracts_for(request, session, [vehicle_id])):
        raise Problem(409, "RECEIPT_HOLD_INCONSISTENT")
    expired = r["reservation_status"] == "EXPIRED"
    payment_id, refund_status, ready, amount, refund_reason = (None, None, False, 0, None) if expired else prepare_booking_refund(
        request, session, r, body.reason, admin_id=actor.admin["admin_id"])
    at = now()
    criteria["receiptRecoveredAt"] = at.isoformat()
    criteria["vehicleRecoveryRequired"] = False
    target = "EXPIRED" if expired else "CANCELED"
    values = dict(reservation_status=target, vehicle_assignment_status="RELEASED",
                  assigned_vehicle_id=None, vehicle_assigned_at=None, required_criteria_json=criteria, updated_at=at)
    session.execute(update(db.table("MSP_RESERVATION")).where(
        db.table("MSP_RESERVATION").c.reservation_id == r["reservation_id"]).values(**values))
    state = db.table("MSP_VEHICLE_STATUS")
    # Only this booking's physical hold may be cleared. Other current protections stay intact.
    if item["state"]["status"] == "DISABLED" and item["state"]["status_reason"] == hold_reason(r["reservation_id"]):
        session.execute(update(state).where(state.c.vehicle_id == vehicle_id).values(status="AVAILABLE",
            state_version=state.c.state_version + 1, operation_id=None,
            status_reason=None, status_changed_at=at, changed_by=actor.admin["admin_id"], updated_at=at))
    reservation_history(request, session, r, values, "RECOVERED" if expired else "CANCELLED", actor.admin["admin_id"], body.reason)
    if payment_id and ready:
        background_tasks.add_task(execute_refund, db, request.app.state.paypal, payment_id)
    fresh = fleet(request, session, root, vehicle_ids=[vehicle_id])[vehicle_id]
    return action_result(request, actor, target, dict(bookedNo=booked_no, reservationStatus=target,
        vehicleRecoveryRequired=False, vehicleStatus=effective_state(request, fresh, contracts_for(request, session, [vehicle_id])),
        refundStatus=refund_status, refundAmount=float(amount), refundReason=refund_reason))


@router.post("/nadreego/vehicle/return")
def return_vehicle(body: VehicleReturn, request: Request, session: Session = DB):
    actor, root = context(request, session, write=True, settlement=True)
    qr = verify_qr(request, session, root, body.qrCode.get_secret_value(), lock=True)
    db = request.app.state.db
    vehicle_state = db.table("MSP_VEHICLE_STATUS")
    reason = session.scalar(select(vehicle_state.c.status_reason).where(vehicle_state.c.vehicle_id == qr["vehicle_id"]))
    from app.receipt import HOLD_PREFIX
    if (reason or "").startswith(HOLD_PREFIX):
        raise Problem(409, "VEHICLE_RECEIPT_HOLD")
    current_status = session.scalar(select(vehicle_state.c.status).where(vehicle_state.c.vehicle_id == qr["vehicle_id"]))
    if body.untrackedRentId or current_status == "UNTRACKED_RENT":
        if not body.untrackedRentId or body.vehicleReturned is not True:
            raise Problem(409, "UNTRACKED_RENT_ID_REQUIRED")
        from app.vehicles import untracked_rent, vehicle_view
        from app.handover_inputs import UntrackedRent
        item = fleet(request, session, root, vehicle_ids=[qr["vehicle_id"]], lock=True)[qr["vehicle_id"]]
        return untracked_rent(UntrackedRent(vehicleNumber=vehicle_view(request, item, [])["vehicleNo"],
            action="END", untrackedRentId=body.untrackedRentId, vehicleReturned=True,
            qrCode=body.qrCode), request, session)
    t = db.table("MSP_RENTAL_CONTRACT")
    found = session.execute(select(t).where(t.c.vehicle_id == qr["vehicle_id"],
        t.c.contract_status.in_(OPEN), t.c.actual_end_time.is_(None)).with_for_update()).mappings().all()
    if len(found) != 1:
        raise Problem(404 if not found else 409, "RENTAL_NOT_FOUND" if not found else "RENTAL_STATE_INCONSISTENT")
    contract = found[0]
    if contract["pickup_spot_master_id"] != root["spot_master_id"] or contract["actual_start_time"] is None:
        raise Problem(409, "RENTAL_STATE_INCONSISTENT")
    state = db.table("MSP_VEHICLE_STATUS")
    current = session.scalar(select(state.c.status).where(state.c.vehicle_id == qr["vehicle_id"]))
    if current != "ON_RENT":
        raise Problem(409, "RENTAL_STATE_INCONSISTENT")
    r = None
    if contract["reservation_id"]:
        r = booking(request, session, root, "BO" + contract["reservation_id"])
        if r["reservation_status"] != "HANDED_OVER" or r["assigned_vehicle_id"] != qr["vehicle_id"] or r["vehicle_assignment_status"] != "LOCKED":
            raise Problem(409, "RENTAL_STATE_INCONSISTENT")
    at = now()
    if contract["actual_start_time"] > at:
        raise Problem(409, "RENTAL_STATE_INCONSISTENT")
    session.execute(update(t).where(t.c.rental_contract_id == contract["rental_contract_id"]).values(
        contract_status="RETURNED", actual_end_time=at, return_spot_master_id=root["spot_master_id"], updated_at=at))
    session.execute(update(state).where(state.c.vehicle_id == qr["vehicle_id"]).values(status="AVAILABLE", state_version=state.c.state_version + 1, operation_id=None,
        maintenance_until=None, untracked_rent_until=None, status_reason=None, status_changed_at=at, changed_by=actor.admin["admin_id"], updated_at=at))
    if r:
        reservation = db.table("MSP_RESERVATION")
        values = dict(reservation_status="RETURNED", vehicle_assignment_status="RELEASED", updated_at=at)
        session.execute(update(reservation).where(reservation.c.reservation_id == r["reservation_id"]).values(**values))
        reservation_history(request, session, r, values, "RETURNED", actor.admin["admin_id"])
    contract_history(request, session, contract["rental_contract_id"], contract["contract_status"], "RETURNED", actor.admin["admin_id"], "RETURNED")
    return action_result(request, actor, "RETURNED", dict(rentalContractId=contract["rental_contract_id"], actualEndTime=iso(request, at),
        pickupLocationSnapshot=contract.get("pickup_location_snapshot"), returnLocationSnapshot=contract.get("return_location_snapshot"),
        vehicleStatus="AVAILABLE", reservationStatus="RETURNED" if r else None, vehicleAssignmentStatus="RELEASED" if r else None))
