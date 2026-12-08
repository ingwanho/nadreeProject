from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NADREE_", env_file=".env", extra="ignore")
    env: Literal["development", "test", "production"] = "development"
    database_url: SecretStr = SecretStr("")
    redis_url: SecretStr = SecretStr("")
    jwt_secret: SecretStr = SecretStr("")
    stats_password_hash: SecretStr = SecretStr("")
    jwt_issuer: str = "nadree-api"
    jwt_audience: str = "nadreego"
    user_jwt_audience: str = "nadri"
    access_minutes: int = 15
    user_access_minutes: int = 60
    refresh_days: int = 30
    rental_currency: str = "USD"
    business_timezone: str = "Asia/Makassar"
    passport_storage_root: str = ""
    cors_origins: str = ""
    s3_image_bucket: str = Field(default="", pattern=r"^(?:|[a-z0-9][a-z0-9.-]{1,61}[a-z0-9])$")
    s3_image_region: str = ""
    s3_image_url_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    media_ffprobe: str = "ffprobe"
    # Deprecated compatibility input. Images always use the normal key/URL layout.
    image_response_test_swap: bool = False
    field_encrypt_key: SecretStr = SecretStr("")
    handover_encrypt_key: SecretStr = SecretStr("")
    qr_hash_key: SecretStr = SecretStr("")
    availability_timeout_seconds: float = Field(default=2.0, gt=0, le=10)
    availability_requests_per_minute: int = Field(default=120, ge=1, le=10000)
    availability_per_ip_concurrency: int = Field(default=4, ge=1, le=100)
    availability_total_concurrency: int = Field(default=8, ge=1, le=100)
    availability_query_timeout_ms: int = Field(default=2000, ge=100, le=10000)
    availability_request_timeout_seconds: float = Field(default=15, ge=1, le=30)
    firestore_project: str = ""
    # Vehicle-location credentials are separate from the FCM project below.
    location_firebase_credential_type: str = "service_account"
    location_firebase_project_id: str = ""
    location_firebase_private_key_id: str = ""
    location_firebase_private_key: SecretStr = SecretStr("")
    location_firebase_client_email: str = ""
    location_firebase_client_id: str = ""
    location_firebase_auth_uri: str = "https://accounts.google.com/o/oauth2/auth"
    location_firebase_token_uri: str = "https://oauth2.googleapis.com/token"
    location_firebase_auth_provider_x509_cert_url: str = "https://www.googleapis.com/oauth2/v1/certs"
    location_firebase_client_x509_cert_url: str = ""
    location_firebase_universe_domain: str = "googleapis.com"
    location_firebase_database_url: str = ""
    fcm_credential_type: str = "service_account"
    fcm_project_id: str = ""
    fcm_chat_enabled: bool = False
    chat_push_audience: str = ""
    chat_push_invoker_email: str = ""
    chat_push_invoker_subject: str = ""
    fcm_private_key_id: str = ""
    fcm_private_key: SecretStr = SecretStr("")
    fcm_client_email: str = ""
    fcm_client_id: str = ""
    fcm_auth_uri: str = "https://accounts.google.com/o/oauth2/auth"
    fcm_token_uri: str = "https://oauth2.googleapis.com/token"
    fcm_auth_provider_x509_cert_url: str = "https://www.googleapis.com/oauth2/v1/certs"
    fcm_client_x509_cert_url: str = ""
    fcm_universe_domain: str = "googleapis.com"
    # Snapshot the creation policy into each reservation's existing JSON.
    reservation_payment_method: Literal["EXTERNAL", "PAYPAL"] = "EXTERNAL"
    # Blocks checkout/onboarding commands, not existing settlement or refunds.
    paypal_checkout_enabled: bool = False
    paypal_environment: Literal["SANDBOX", "LIVE"] = "SANDBOX"
    paypal_client_id: SecretStr = SecretStr("")
    paypal_client_secret: SecretStr = SecretStr("")
    paypal_webhook_id: SecretStr = SecretStr("")
    paypal_merchant_id: str = ""  # Legacy configuration only; never a seller fallback.
    paypal_partner_merchant_id: str = ""
    paypal_partner_attribution_id: str = ""
    paypal_onboarding_return_url: str = ""
    paypal_payment_return_url: str = "https://na-dree.com/api/v1/nadree/rental/payment/return"
    paypal_unpaid_minutes: int = Field(default=180, ge=1, le=10080)
    inventory_horizon_days: int = Field(default=180, ge=1, le=366)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = ""
    smtp_tls: Literal["starttls", "ssl"] = "starttls"

    @field_validator("business_timezone")
    @classmethod
    def valid_timezone(cls, value):
        ZoneInfo(value)
        return value

    @field_validator("access_minutes", "user_access_minutes", "refresh_days")
    @classmethod
    def positive(cls, value):
        if value <= 0:
            raise ValueError("must be positive")
        return value

    @field_validator("rental_currency")
    @classmethod
    def valid_currency(cls, value):
        if not isinstance(value, str) or len(value) != 3 or not value.isupper() or not value.isalpha():
            raise ValueError("currency must be an ISO uppercase code")
        return value
