"""Read-only registered vehicle totals for the signed-in administrator's branch."""
from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.db import transaction
from app.errors import Problem
from app.headers import bearer
from app.rental_common import context
from app.responses import Status
from app.spot_hierarchy import unit_name

router = APIRouter(tags=["Branch fleet"], dependencies=[bearer])


class FleetBranch(BaseModel):
    spotMasterId: str
    spotName: str | None
    unitCode: str
    isActive: bool
    vehicleCount: int = Field(ge=0)


class FleetResult(Status):
    spotMasterId: str
    spotName: str | None
    unitCode: str
    spotCount: int
    totalVehicles: int = Field(ge=0)
    generatedAt: str
    items: list[FleetBranch]


@router.get("/nadreego/organizations/fleet", response_model=FleetResult,
    description="Current registered vehicle counts for the signed-in administrator's primary branch and all descendants in the same contract and organization. The root is resolved from the authenticated account, not a client-supplied branch ID. Includes zero-vehicle and inactive descendant branches. Counts current unreleased vehicle assignments with a rental registration, regardless of availability, rental status, rental_enabled, or vehicle is_active, consistently with the existing vehicle list. Each branch's count is direct, not a repeated subtree total. No vehicle identities or customer data are returned, and no database writes occur.")
def fleet_summary(request: Request, session: Session = Depends(transaction, scope="function")):
    _, root = context(request, session)
    db = request.app.state.db
    spots, vehicles, rental, membership = (db.table(name) for name in
        ("MSP_SPOT_MASTER", "MSP_VEHICLE", "MSP_RENTAL_VEHICLE", "MSP_VEHICLE_SPOT_HISTORY"))
    scope = and_(spots.c.contract_id == root["contract_id"], spots.c.org_id == root["org_id"],
        or_(spots.c.spot_master_id == root["spot_master_id"],
            func.substr(spots.c.unit_code, 1, len(root["unit_code"]) + 1) == root["unit_code"] + "-"))
    branches = session.execute(select(spots).where(scope)
        .order_by(spots.c.unit_code, spots.c.spot_master_id)).mappings().all()
    # Bind spot IDs rather than joining legacy spot columns with different MySQL
    # collations. The registration scope matches rental_common.fleet().
    assigned = session.execute(select(membership.c.spot_master_id, vehicles.c.vehicle_id)
        .join(vehicles, vehicles.c.vehicle_id == membership.c.vehicle_id)
        .join(rental, rental.c.vehicle_id == vehicles.c.vehicle_id)
        .where(membership.c.spot_master_id.in_([row["spot_master_id"] for row in branches]),
               membership.c.released_at.is_(None))).all()
    vehicle_ids = {row.vehicle_id for row in assigned}
    if vehicle_ids:
        # A bad current assignment must not count one vehicle in two branches;
        # normal vehicle listing rejects the same inconsistent membership.
        inconsistent = session.scalar(select(membership.c.vehicle_id)
            .where(membership.c.vehicle_id.in_(sorted(vehicle_ids)), membership.c.released_at.is_(None))
            .group_by(membership.c.vehicle_id).having(func.count() != 1).limit(1))
        if inconsistent is not None:
            raise Problem(409, "VEHICLE_SPOT_INCONSISTENT")
    counts = Counter(row.spot_master_id for row in assigned)
    items = [dict(spotMasterId=row["spot_master_id"], spotName=unit_name(row), unitCode=row["unit_code"],
        isActive=bool(row["is_active"]), vehicleCount=counts[row["spot_master_id"]]) for row in branches]
    return dict(status="success", spotMasterId=root["spot_master_id"], spotName=unit_name(root),
        unitCode=root["unit_code"], spotCount=len(items), totalVehicles=sum(row["vehicleCount"] for row in items),
        generatedAt=datetime.now(timezone.utc).isoformat(), items=items)
