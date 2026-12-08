"""Read-only branch totals, with a separate browser-only statistics session."""
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.security import APIKeyCookie
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.db import transaction
from app.errors import Problem
from app.responses import Status
from app.schemas import Body
from app.security import verify_password
from app.spot_hierarchy import unit_name

router = APIRouter(prefix="/rental-stats", tags=["Rental statistics"])
COOKIE = "nadree_stats_session"
AUDIENCE = "nadree-rental-statistics"
PAGE = Path(__file__).parent / "web" / "rental-stats.html"
statistics_cookie = APIKeyCookie(name=COOKIE, scheme_name="StatisticsSession", auto_error=False)


class StatisticsLogin(Body):
    username: str = Field(min_length=1, max_length=100)
    password: SecretStr = Field(min_length=1, max_length=200)


class StatisticsCounts(BaseModel):
    totalRentals: int = Field(ge=0)
    totalReservations: int = Field(ge=0)
    completedRentals: int = Field(ge=0)


class StatisticsBranch(StatisticsCounts):
    spotMasterId: str
    spotName: str | None
    unitCode: str
    isActive: bool


class StatisticsResult(Status, StatisticsCounts):
    spotMasterId: str
    spotName: str | None
    spotCount: int
    generatedAt: str
    items: list[StatisticsBranch]


def session_key(settings):
    secret = settings.jwt_secret.get_secret_value()
    hashed = settings.stats_password_hash.get_secret_value()
    if len(secret.encode()) < 32 or not hashed.startswith(("$2a$", "$2b$", "$2y$")):
        raise Problem(503, "STATISTICS_NOT_CONFIGURED")
    return hmac.digest(secret.encode(), (AUDIENCE + hashed).encode(), "sha256")


def require_session(request: Request, token: Annotated[str | None, Depends(statistics_cookie)]):
    if not token:
        raise Problem(401, "AUTH_REQUIRED")
    try:
        claims = jwt.decode(token, session_key(request.app.state.settings), algorithms=["HS256"],
            audience=AUDIENCE, issuer=request.app.state.settings.jwt_issuer,
            options={"require": ["sub", "iss", "aud", "iat", "exp", "jti"]})
        if claims["sub"] != "admin":
            raise ValueError
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise Problem(401, "AUTH_REQUIRED") from None


@router.get("", response_class=HTMLResponse, include_in_schema=False)
def page():
    nonce = secrets.token_urlsafe(24)
    return HTMLResponse(PAGE.read_text().replace("__NONCE__", nonce), headers={
        "Content-Security-Policy": "default-src 'self'; script-src 'nonce-" + nonce
            + "'; style-src 'nonce-" + nonce + "'; img-src 'self' data:; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"})


@router.post("/api/login", response_model=Status,
    description="Separate statistics-only admin login. Sets a one-hour HttpOnly, SameSite=Strict cookie. Does not create or revoke Nadree administrator/app sessions.")
def login(body: StatisticsLogin, request: Request, response: Response):
    ip = request.client.host if request.client else "unknown"
    request.app.state.limiter.check("statistics-login:ip:" + ip, limit=5)
    settings = request.app.state.settings
    key = session_key(settings)
    valid = verify_password(body.password.get_secret_value(), settings.stats_password_hash.get_secret_value())
    if not hmac.compare_digest(body.username.encode(), b"admin") or not valid:
        raise Problem(401, "INVALID_CREDENTIALS")
    current = datetime.now(timezone.utc)
    token = jwt.encode({"sub": "admin", "iss": settings.jwt_issuer, "aud": AUDIENCE,
        "iat": current, "exp": current + timedelta(hours=1), "jti": secrets.token_urlsafe(24)}, key, algorithm="HS256")
    response.set_cookie(COOKIE, token, max_age=3600, path="/rental-stats", httponly=True,
        secure=settings.env == "production" or request.url.scheme == "https", samesite="strict")
    return {"status": "success"}


@router.get("/api/session", response_model=Status, dependencies=[Depends(require_session)])
def session():
    return {"status": "success"}


@router.post("/api/logout", response_model=Status)
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/rental-stats", httponly=True, samesite="strict")
    return {"status": "success"}


@router.get("/api/summary", response_model=StatisticsResult, dependencies=[Depends(require_session)],
    description="All-time totals for exactly this spot_master_id and its descendants in the same contract and organization, including inactive nodes. Reservations include every status; rentals count contracts at their pickup branch; completed rentals have contract_status=RETURNED. Untracked rentals have no history and are excluded. No customer data, state reconciliation, or database writes.")
def summary(request: Request, spot_master_id: Annotated[str, Query(min_length=1, max_length=36)],
            session: Session = Depends(transaction, scope="function")):
    db = request.app.state.db
    spots, reservations, contracts = (db.table(name) for name in
        ("MSP_SPOT_MASTER", "MSP_RESERVATION", "MSP_RENTAL_CONTRACT"))
    root = session.execute(select(spots).where(spots.c.spot_master_id == spot_master_id)).mappings().first()
    if not root:
        raise Problem(404, "SPOT_NOT_FOUND")
    scope = and_(spots.c.contract_id == root["contract_id"], spots.c.org_id == root["org_id"],
        or_(spots.c.spot_master_id == root["spot_master_id"],
            func.substr(spots.c.unit_code, 1, len(root["unit_code"]) + 1) == root["unit_code"] + "-"))
    rows = session.execute(select(spots).where(scope)
        .order_by(spots.c.unit_code, spots.c.spot_master_id)).mappings().all()
    # Bind IDs as values: shared legacy spot-ID columns can have different
    # MySQL collations. Do not compare or join those columns to each other.
    ids = [row["spot_master_id"] for row in rows]
    reserved = dict(session.execute(select(reservations.c.spot_master_id, func.count())
        .where(reservations.c.spot_master_id.in_(ids)).group_by(reservations.c.spot_master_id)).all())
    rented = {ident: (int(total), int(completed)) for ident, total, completed in session.execute(select(
        contracts.c.pickup_spot_master_id, func.count(),
        func.sum(case((contracts.c.contract_status == "RETURNED", 1), else_=0)))
        .where(contracts.c.pickup_spot_master_id.in_(ids)).group_by(contracts.c.pickup_spot_master_id))}
    items = [dict(spotMasterId=row["spot_master_id"], spotName=unit_name(row), unitCode=row["unit_code"],
        isActive=bool(row["is_active"]), totalRentals=rented.get(row["spot_master_id"], (0, 0))[0],
        totalReservations=reserved.get(row["spot_master_id"], 0),
        completedRentals=rented.get(row["spot_master_id"], (0, 0))[1]) for row in rows]
    return dict(status="success", spotMasterId=root["spot_master_id"], spotName=unit_name(root),
        spotCount=len(items), generatedAt=datetime.now(timezone.utc).isoformat(), items=items,
        **{key: sum(row[key] for row in items) for key in ("totalRentals", "totalReservations", "completedRentals")})
