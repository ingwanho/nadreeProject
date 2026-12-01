"""Admit public searches before opening a DB connection, across API workers."""
import logging
import secrets
from ipaddress import ip_address

from fastapi import Request
from redis import RedisError

from app.errors import Problem
from app.security import fingerprint

logger = logging.getLogger("uvicorn.error")

# One atomic admission in the existing Redis. The shared hash tag also keeps
# the three keys in one slot if Redis Cluster is introduced later.
ADMIT = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
for i = 2, 3 do redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now) end
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], 60) end
if n > tonumber(ARGV[1]) then return {1, math.max(1, redis.call('TTL', KEYS[1]))} end
if redis.call('ZCARD', KEYS[2]) >= tonumber(ARGV[2]) then return {2, 1} end
if redis.call('ZCARD', KEYS[3]) >= tonumber(ARGV[3]) then return {3, 1} end
for i = 2, 3 do
  redis.call('ZADD', KEYS[i], now + 60000, ARGV[4])
  redis.call('EXPIRE', KEYS[i], 60)
end
return {0, 0}
"""
RELEASE = "for i = 1, 2 do redis.call('ZREM', KEYS[i], ARGV[1]) end"


def search_guard(request: Request):
    settings = request.app.state.settings
    redis = request.app.state.limiter.redis
    if redis is None:
        raise Problem(503, "RATE_LIMIT_NOT_CONFIGURED")
    # Trust only the ASGI client address. Uvicorn's trusted-proxy settings must
    # supply the actual client; arbitrary forwarded headers are never read here.
    host = request.client.host if request.client else "unknown"
    try:
        address = ip_address(host)
        host = str(getattr(address, "ipv4_mapped", None) or address)
    except ValueError:
        pass
    prefix = "nadree:{availability}:"
    digest, token = fingerprint(host), secrets.token_hex(16)
    keys = [prefix + "rate:" + digest, prefix + "active:" + digest, prefix + "active"]
    try:
        reason, retry = redis.eval(ADMIT, 3, *keys, settings.availability_requests_per_minute,
            settings.availability_per_ip_concurrency, settings.availability_total_concurrency, token)
    except RedisError:
        logger.warning("availability_admission outcome=unavailable")
        raise Problem(503, "RATE_LIMIT_UNAVAILABLE") from None
    if reason:
        logger.info("availability_admission outcome=%s retry_after=%d",
                    ("rate_limited", "ip_concurrency", "global_concurrency")[reason - 1], retry)
        raise Problem(429, "RATE_LIMITED", retry_after=retry)
    try:
        yield
    finally:
        try:
            redis.eval(RELEASE, 2, *keys[1:], token)
        except RedisError:
            # The lease expires automatically if the worker or Redis fails.
            logger.warning("availability_admission outcome=release_deferred")
