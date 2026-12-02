from datetime import date as Date
from typing import Annotated, Literal

from pydantic import Field, SecretStr, StrictBool, field_validator, model_validator

from app.schemas import Body, Identifier, Token
from app.rental_profile import CONSENT_FIELDS, DocumentNumber, SnsInfo

Positive = Annotated[int, Field(strict=True, ge=1)]
Money = Annotated[int, Field(strict=True, ge=0, le=2147483647)]
Cc = Annotated[int, Field(strict=True, ge=0, le=2147483647)]
Plate = Annotated[str, Field(min_length=1, max_length=25, pattern=r"\S")]
Spot = Annotated[str, Field(min_length=1, max_length=60)]
ModelId = Annotated[str, Field(min_length=1, max_length=50)]
VehicleState = Literal["AVAILABLE", "ON_RENT", "MAINTENANCE", "DISABLED", "UNTRACKED_RENT"]
ReservationState = Literal["REQUESTED", "APPROVED", "HANDOVER_PENDING", "HANDED_OVER", "RETURNED", "REJECTED", "CANCELED", "EXPIRED", "NO_RESPONSE"]
RentalState = Literal["ON_RENT", "OVERDUE", "RETURNED", "CANCELED"]
Reason = Annotated[str, Field(max_length=200)]
Uid = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^\S+$")]
Currency = Annotated[str, Field(min_length=3, max_length=3, pattern=r"[A-Z]{3}")]
Address = Annotated[str, Field(min_length=1, max_length=500, pattern=r"\S")]


class Page(Body):
    page: Positive
    pageSize: Annotated[int, Field(strict=True, ge=1, le=100)]


class Calendar(Page):
    spotCode: Spot | None = None
    startDate: Date
    endDate: Date
    modelId: ModelId | None = None
    vehicleStatus: VehicleState | None = None
    keyword: Annotated[str, Field(max_length=100)] | None = None

    @model_validator(mode="after")
    def dates(self):
        if not 0 < (self.endDate - self.startDate).days <= 30:
            raise ValueError("calendar interval must be 1 to 30 days")
        return self


class Operations(Page):
    bookedNo: Annotated[str, Field(min_length=3, max_length=52, pattern=r"^(BO|RT)\S+$")] | None = None
    keyword: Annotated[str, Field(max_length=100)] | None = None
    startDate: Date | None = None
    endDate: Date | None = None
    recordType: Literal["RESERVATION", "RENTAL"] | None = None
    reservationStatus: ReservationState | None = None
    rentalStatus: RentalState | None = None

    @model_validator(mode="after")
    def filters(self):
        if (self.startDate is None) != (self.endDate is None):
            raise ValueError("both dates required")
        if self.startDate and self.startDate > self.endDate:
            raise ValueError("invalid period")
        if self.recordType == "RESERVATION" and self.rentalStatus:
            raise ValueError("contradictory filters")
        return self


class VehicleNumber(Body):
    vehicleNumber: Plate


class BookingLocation(Body):
    address: Annotated[str, Field(min_length=1, max_length=500, pattern=r"\S")]
    zipCode: Annotated[str, Field(max_length=20)] | None = None
    latitude: Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]
    longitude: Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)]


class BookingLocationCorrection(Body):
    bookedNo: Annotated[str, Field(min_length=3, max_length=52, pattern=r"^BO.+$")]
    spotMasterId: Identifier | None = None
    changeType: Literal["CORRECTION"]
    target: Literal["PICKUP", "RETURN"]
    previousLocation: BookingLocation | None
    correctedLocation: BookingLocation
    reason: Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]


class VehicleCreate(Body):
    sensorId: Identifier | None = None
    qrToken: SecretStr = Field(min_length=1, max_length=4096)
    brand: Annotated[str, Field(min_length=1, max_length=50)]
    vehicleName: Annotated[str, Field(min_length=1, max_length=50)]
    modelId: ModelId
    plateNumber: Plate
    vehicleImageKey: Annotated[str, Field(max_length=500,
        description="Optional image object key under vehicles/ in the configured S3 bucket, or an existing public HTTPS image URL. Store the key, not a temporary signed URL.")] | None = None

    @model_validator(mode="after")
    def registration(self):
        if self.sensorId is None and self.qrToken is None:
            raise ValueError("sensor or QR required")
        return self


class Detach(VehicleNumber):
    division: Literal["SENSOR", "QR"]


class QrLink(VehicleNumber):
    qrToken: SecretStr = Field(min_length=1, max_length=4096)


class PriceChange(VehicleNumber):
    priceType: Literal["BASIC", "PREMIUM"]
    priceInfo: Money | None = None

    @model_validator(mode="after")
    def amount(self):
        if (self.priceType == "PREMIUM") != (self.priceInfo is not None):
            raise ValueError("priceInfo required only for PREMIUM")
        return self


class Qr(Body):
    qrCode: SecretStr = Field(min_length=1, max_length=4096)


class Repair(VehicleNumber):
    date: Date
    reason: Reason | None = None
    qrCode: SecretStr = Field(min_length=1, max_length=4096)
    clientRequestId: Annotated[str, Field(min_length=16, max_length=64, pattern=r"^[a-z0-9_-]+$")]
    expectedStateVersion: Annotated[int, Field(strict=True, ge=0)]


class VehicleReturn(Qr):
    untrackedRentId: Annotated[str, Field(min_length=16, max_length=64)] | None = None
    vehicleReturned: Literal[True] | None = None


class Move(VehicleNumber):
    spotCode: Spot


class BookingAction(Body):
    bookedNo: Annotated[str, Field(min_length=3, max_length=52, pattern=r"^BO.+$")]
    action: Literal["APPROVE", "REJECT", "CANCEL"]
    reason: Reason | None = None
    cancellationReasonType: Literal["BRANCH_FAULT"] | None = None
    finalPrice: Money | None = Field(default=None, description="Required on APPROVE for new handover-flow reservations. Total USD amount including depositAmount; rental amount is finalPrice minus depositAmount. Currency is not an input field.")
    depositAmount: Money = Field(default=0, description="Deposit included in finalPrice, recorded separately in USD on APPROVE. Omission or null means 0. Must not exceed finalPrice. No automatic deposit charge or refund is added.")

    @field_validator("depositAmount", mode="before", json_schema_input_type=Money | None)
    @classmethod
    def default_deposit(cls, value):
        return 0 if value is None else value

    @model_validator(mode="after")
    def cancellation_reason(self):
        if self.cancellationReasonType is not None and self.action != "CANCEL":
            raise ValueError("cancellation reason requires CANCEL")
        if "depositAmount" in self.model_fields_set and self.action != "APPROVE":
            raise ValueError("deposit amount requires APPROVE and a nonnegative integer")
        if self.finalPrice is not None and self.depositAmount > self.finalPrice:
            raise ValueError("deposit amount must not exceed final price")
        return self


class ReservationCancel(Body):
    reservationId: Annotated[str, Field(min_length=1, max_length=50)]
    reason: Reason | None = None


class CustomerConsentFields(Body):
    privacyPolicyAgreed: StrictBool | None = None
    termsAgreed: StrictBool | None = None

    @model_validator(mode="after")
    def consent_flags(self):
        if any(key in self.model_fields_set and getattr(self, key) is not True for key in CONSENT_FIELDS):
            raise ValueError("Consent fields must be explicit true booleans")
        return self


class NadriLogin(CustomerConsentFields):
    UID: Uid
    fcmToken: Token | None = None


class NadriProfile(CustomerConsentFields):
    NAME: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    Age: Annotated[int, Field(strict=True, ge=0, le=150)] | None = None
    GENDER: Literal["M", "F", "OTHER"] | None = None
    NATIONALITY: Annotated[str, Field(min_length=2, max_length=2, pattern=r"^[A-Z]{2}$")] | None = None
    fcmToken: Token | None = None
    passportNumber: DocumentNumber | None = Field(default=None,
        description="Passport number. Omit to preserve, send a valid string to replace, or JSON null to delete only the profile value. Existing handover snapshots are preserved.",
        examples=["TEST-PASSPORT", None])
    driverLicenseNumber: DocumentNumber | None = Field(default=None,
        description="International driving permit number. Omit to preserve, send a valid string to replace, or JSON null to delete only the profile value. Existing handover snapshots are preserved.",
        examples=["TEST-IDP", None])
    snsInfo: SnsInfo | None = None


class NadriAvailability(Body):
    startDate: Date
    returnDate: Date
    minCc: Cc
    maxCc: Cc | None
    deliveryRequested: StrictBool
    pickupLocation: Address | None = None
    returnLocation: Address | None = None
    deliveryRegionId: Positive | None = None
    deliveryRequestType: Literal["START_ONLY", "START_AND_RETURN"] | None = None

    @model_validator(mode="after")
    def dates(self):
        if self.maxCc is not None and self.maxCc < self.minCc:
            raise ValueError("maxCc must be at least minCc")
        if self.returnDate < self.startDate or (self.returnDate - self.startDate).days >= 30:
            raise ValueError("invalid rental date range")
        if self.deliveryRequested and not self.pickupLocation:
            raise ValueError("pickup location required")
        if self.deliveryRequestType and not self.deliveryRequested:
            raise ValueError("delivery type requires delivery")
        if self.deliveryRequestType == "START_AND_RETURN" and not self.returnLocation:
            raise ValueError("return location required")
        if self.deliveryRequestType == "START_ONLY" and self.returnLocation is not None:
            raise ValueError("return location not used for start only")
        return self


class NadriRentalRequest(Body):
    spotMasterId: Identifier
    modelId: ModelId
    startDate: Date
    returnDate: Date
    totalPrice: Money
    currency: Currency
    deliveryRequested: StrictBool
    pickupLocation: Address | None = None
    returnLocation: Address | None = None
    deliveryRegionId: Positive | None = None
    deliveryRequestType: Literal["START_ONLY", "START_AND_RETURN"] | None = None
    priceOptionId: Annotated[str, Field(min_length=1, max_length=100)] | None = None

    @model_validator(mode="after")
    def dates_and_delivery(self):
        if self.returnDate < self.startDate or (self.returnDate - self.startDate).days >= 30:
            raise ValueError("invalid rental date range")
        if self.deliveryRequested and not self.pickupLocation:
            raise ValueError("pickup location required")
        if self.deliveryRequestType and not self.deliveryRequested:
            raise ValueError("delivery type requires delivery")
        if self.deliveryRequestType == "START_AND_RETURN" and not self.returnLocation:
            raise ValueError("return location required")
        if self.deliveryRequestType == "START_ONLY" and self.returnLocation is not None:
            raise ValueError("return location not used for start only")
        return self


class NadriPaymentOrder(Body):
    reservationId: Annotated[str, Field(min_length=1, max_length=50)]


class NadriPaymentCapture(Body):
    paymentId: Positive


class RentApprove(Qr):
    handoverId: Identifier | None = None
    receiptRequired: Literal[True] | None = None
    bookedNo: Annotated[str, Field(min_length=3, max_length=52, pattern=r"^BO.+$")] | None = None
    uidToken: Identifier | None = None
    plannedEndDate: Date | None = None

    @model_validator(mode="after")
    def subject(self):
        if self.bookedNo:
            if self.uidToken is not None or self.plannedEndDate is not None:
                raise ValueError("reservation supplies uid token and end date")
        elif self.uidToken is None or self.plannedEndDate is None:
            raise ValueError("walk-in requires uid token and end date")
        return self


class ReceiptRecovery(Qr):
    vehicleReturned: Literal[True]
    reason: Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]


class PassportUpload(Body):
    bookedNo: Annotated[str, Field(
        min_length=3, max_length=52, pattern=r"^(BO|RT)\S+$",
        description="Reservation number BO... or rental contract number RT...",
    )]
    contentType: Literal["image/jpeg", "image/png"]
    imageBase64: Annotated[str, Field(
        min_length=4, max_length=7000000,
        description="Base64-encoded redacted image without a data URL prefix",
    )]
    masked: StrictBool = Field(description="True when the passport number and personal information are hidden in the image")


class TierRange(Body):
    minCc: Cc
    maxCc: Cc

    @model_validator(mode="after")
    def ordered(self):
        if self.minCc > self.maxCc:
            raise ValueError("invalid cc interval")
        return self


class TierCreate(TierRange):
    price: Money
    type: Literal["BASIC"]
    spotCode: Spot | None = None


class Delivery(Body):
    spotCode: Spot
    deliveryRegionId: Positive
    isDeliveryEnabled: StrictBool
    startDeliveryFee: Money
    returnDeliveryFee: Money
    memo: Annotated[str, Field(max_length=300)] | None = None

    @model_validator(mode="after")
    def same_fee(self):
        if self.startDeliveryFee != self.returnDeliveryFee:
            raise ValueError("MVP delivery and return unit fees must match")
        return self


class DeliveryDelete(Body):
    spotDeliveryRegionId: Positive
