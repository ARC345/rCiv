"""Webhook registry (PostgreSQL) and delivery.

Each delivery has an `X-RCiv-Signature: sha256=<hex>` header: the HMAC-SHA256 of the raw
request body with the webhook secret. Delivery is best-effort: a few attempts from this
process, with no replay after a restart.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import socket
from uuid import uuid4

import httpx

from backend.config import settings
from backend.constants import (
    WEBHOOK_ATTEMPTS,
    WEBHOOK_MAX_PENDING,
    WEBHOOK_RETRY_BASE_SECONDS,
    WEBHOOK_TIMEOUT,
)
from backend.db.postgres import get_pool

logger = logging.getLogger(__name__)

EVENT_TYPES = frozenset(
    {
        "*",
        "claim.created",
        "claim.resolved",
        "claim.merged",
        "claim.challenged",
        "claim.conflict_detected",
        "claim.tag_changed",
        "claim.superseded",
    }
)

# Keep a reference to each task: asyncio itself keeps only a weak one.
_deliveries: set[asyncio.Task] = set()


class UnsafeURLError(ValueError):
    pass


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        # Forms that carry an IPv4 address could hide an internal target.
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded or ip in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return ip.is_global and not ip.is_multicast


async def resolve_target(url: str) -> tuple[httpx.URL, str]:
    """Return (parsed URL, IP address to connect to), or raise UnsafeURLError.

    The caller connects to the returned address. A second DNS lookup could give a
    different, internal address."""
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as e:
        raise UnsafeURLError(f"invalid URL: {e}") from e
    private_ok = settings.webhook_allow_private
    if parsed.scheme not in ({"http", "https"} if private_ok else {"https"}):
        raise UnsafeURLError("the webhook URL must use https")
    if not parsed.host or parsed.userinfo:
        raise UnsafeURLError("the webhook URL needs a host and no credentials")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            parsed.host, port, type=socket.SOCK_STREAM
        )
    except (OSError, UnicodeError) as e:
        raise UnsafeURLError("the webhook host does not resolve") from e
    addresses = [info[4][0] for info in infos]
    if not addresses:
        raise UnsafeURLError("the webhook host does not resolve")
    if not private_ok and not all(_is_public(a) for a in addresses):
        raise UnsafeURLError("the webhook host must have only public addresses")
    return parsed, addresses[0]


async def register_webhook(event_type: str, url: str, secret: str) -> str:
    """Save a webhook. The same event type and URL replaces the secret. Returns the id."""
    pool = await get_pool()
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "INSERT INTO webhooks (event_type, url, secret) VALUES (%s, %s, %s) "
                "ON CONFLICT (event_type, url) DO UPDATE SET secret = EXCLUDED.secret "
                "RETURNING id",
                (event_type, url, secret),
            )
        ).fetchone()
    return str(row[0])


async def emit(event_type: str, payload: dict) -> None:
    """Send an event to all matching webhooks in the background. Never raises."""
    try:
        pool = await get_pool()
        async with pool.connection() as conn:
            hooks = await (
                await conn.execute(
                    "SELECT url, MIN(secret) FROM webhooks "
                    "WHERE event_type IN (%s, '*') GROUP BY url",
                    (event_type,),
                )
            ).fetchall()
    except Exception as e:
        logger.error("webhook lookup for %s failed: %s", event_type, e)
        return
    for url, secret in hooks:
        if len(_deliveries) >= WEBHOOK_MAX_PENDING:
            logger.error("webhook queue is full: %s dropped", event_type)
            return
        task = asyncio.create_task(_deliver(url, secret, event_type, payload))
        _deliveries.add(task)
        task.add_done_callback(_deliveries.discard)


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def _post(url: str, body: bytes, headers: dict) -> httpx.Response:
    target, address = await resolve_target(url)
    # trust_env=False: a proxy would do its own DNS lookup and bypass the check.
    async with httpx.AsyncClient(timeout=WEBHOOK_TIMEOUT, trust_env=False) as client:
        return await client.post(
            target.copy_with(host=address),
            content=body,
            headers={**headers, "Host": target.netloc.decode()},
            extensions={"sni_hostname": target.host},
        )


async def _deliver(url: str, secret: str, event_type: str, payload: dict) -> None:
    delivery_id = str(uuid4())
    body = json.dumps({"id": delivery_id, "event": event_type, **payload}).encode()
    headers = {
        "Content-Type": "application/json",
        "X-RCiv-Delivery": delivery_id,
        "X-RCiv-Signature": sign(secret, body),
    }
    for attempt in range(WEBHOOK_ATTEMPTS):
        if attempt:
            await asyncio.sleep(WEBHOOK_RETRY_BASE_SECONDS * 2 ** (attempt - 1))
        try:
            (await _post(url, body, headers)).raise_for_status()
            return
        except UnsafeURLError as e:
            logger.warning("webhook %s not sent: %s", delivery_id, e)
            return
        except Exception as e:
            logger.warning(
                "webhook %s attempt %d failed: %s",
                delivery_id,
                attempt + 1,
                type(e).__name__,
            )
    logger.error("webhook %s dropped after %d attempts", delivery_id, WEBHOOK_ATTEMPTS)


async def stop_deliveries() -> None:
    """Give open deliveries a short time to finish, then cancel them."""
    if not _deliveries:
        return
    _, pending = await asyncio.wait(set(_deliveries), timeout=WEBHOOK_TIMEOUT)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
