"""Read-only S3/image URL diagnosis. Never print signed URLs or credentials."""
import argparse
import hashlib
import json
import logging
import re
from xml.etree import ElementTree

import boto3
import httpx
from botocore.config import Config
from sqlalchemy import select

from app.config import Settings
from app.db import Database
from app.images import ImageURLs


def error_code(body):
    try:
        code = ElementTree.fromstring(body).findtext("Code") or "UNKNOWN"
        return code if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code) else "UNKNOWN"
    except ElementTree.ParseError:
        return "UNREADABLE_ERROR"


def probe(key, images, client):
    result = {"objectFingerprint": hashlib.sha256(key.encode()).hexdigest()[:16], "passed": False}
    # Raw HTTPS values may point to arbitrary hosts. Only generated S3 image
    # URLs are fetched by this server-side diagnostic.
    if not key.startswith("models/"):
        return {**result, "errorCode": "NOT_A_MODEL_S3_KEY"}
    url = images.model_url(key)
    if url is None:
        return {**result, "errorCode": "IMAGE_URL_UNAVAILABLE"}
    try:
        with client.stream("GET", url) as response:
            result.update(httpStatus=response.status_code,
                          contentType=response.headers.get("Content-Type", "").split(";", 1)[0])
            if response.status_code != 200:
                data = b""
                for chunk in response.iter_bytes(chunk_size=1024):
                    data += chunk
                    if len(data) >= 8192:
                        break
                result["errorCode"] = error_code(data)
            else:
                first = next(response.iter_bytes(chunk_size=16), b"")
                result["passed"] = bool(first and result["contentType"].startswith("image/"))
                if not result["passed"]:
                    result["errorCode"] = "EMPTY_OR_NON_IMAGE_RESPONSE"
    except httpx.HTTPError:
        result["errorCode"] = "IMAGE_NETWORK_ERROR"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-id", action="append", default=[])
    parser.add_argument("--limit", type=int, choices=range(1, 21), default=2)
    args = parser.parse_args()
    db, images = None, None
    previous_logging = logging.root.manager.disable
    # SDK debug and HTTP client INFO logs can contain the full signed URL.
    logging.disable(logging.CRITICAL)
    try:
        settings = Settings()
        if not settings.s3_image_bucket or not settings.s3_image_region:
            raise ValueError("S3 configuration missing")
        db = Database(settings.database_url.get_secret_value())
        model = db.table("MSP_VEHICLE_MODEL")
        query = select(model.c.model_id, model.c.model_image_key).where(
            model.c.is_active == 1, model.c.model_image_key.like("models/%"))
        if args.model_id:
            query = query.where(model.c.model_id.in_(args.model_id))
        with db.engine.connect() as connection:
            records = list(connection.execute(query.order_by(model.c.model_id).limit(args.limit)).mappings())
        sdk = boto3.session.Session().client("s3", region_name=settings.s3_image_region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"},
                          connect_timeout=5, read_timeout=10, retries={"max_attempts": 1}))
        images = ImageURLs(settings, client=sdk)
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
            results = [dict(modelId=row["model_id"], **probe(row["model_image_key"], images, client)) for row in records]
        passed = bool(results) and all(row["passed"] for row in results)
        print(json.dumps({"passed": passed, "urlTtlSeconds": images.ttl, "checks": results}))
        return 0 if passed else 1
    except Exception:
        # SDK/network/DB exception text may contain secrets or signed URLs.
        print('{"passed":false,"errorCode":"IMAGE_CHECK_CONFIGURATION_OR_DATABASE_ERROR"}')
        return 1
    finally:
        if images is not None:
            images.close()
        if db is not None and db.engine is not None:
            db.engine.dispose()
        logging.disable(previous_logging)


if __name__ == "__main__":
    raise SystemExit(main())
