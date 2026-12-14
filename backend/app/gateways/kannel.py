"""Kannel sendsms HTTP client - the only code that talks to the SMS gateway
(dispatch workers and the OTP service; never other components).

Phase 2 changes:

* one persistent, pooled ``httpx.Client`` per process (thread-safe) instead
  of a new connection per request; closed gracefully at shutdown
  (close_client()). Keep-alive reuse is configurable - see
  settings.kannel_keepalive / docs/architecture.md;
* a finer outcome classification (``GatewayDetail``) that separates
  "definitely not transmitted, safe to retry" failures from "possibly
  transmitted" ones (D-6). Only the former may ever be retried.

Classification (SENT means *accepted by Kannel* - not delivered to the
handset; exactly-once delivery is impossible over this HTTP API, which has
no idempotency key - see docs/architecture.md "Dispatch state machine"):

=========================  ====================  ==============================
Gateway behaviour          detail                outcome -> message status
=========================  ====================  ==============================
2xx "0: Accepted..."       ACCEPTED              SENT
2xx "3: Queued for later"  ACCEPTED_QUEUED       SENT (Kannel stored it)
400/401/403/404            REJECTED_PERMANENT    FAILED_PERMANENT -> DEAD
500/503                    REJECTED_TRANSIENT    FAILED_TRANSIENT -> RETRYING
connect refused / connect  NOT_TRANSMITTED       FAILED_TRANSIENT -> RETRYING
  timeout / pool timeout                         (request never left the host)
read timeout               AMBIGUOUS_TIMEOUT     FAILED_UNCONFIRMED (never auto-retried)
reset / closed w/o reply,  AMBIGUOUS_DISCONNECT  FAILED_UNCONFIRMED
  write error mid-request
2xx with other body, any   AMBIGUOUS_RESPONSE    FAILED_UNCONFIRMED
  other status code
=========================  ====================  ==============================
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from enum import StrEnum
from itertools import cycle

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.redaction import mask_msisdn, redact_text

settings = get_settings()
logger = get_logger(component="kannel_gateway")


class DispatchOutcome(StrEnum):
    SENT = "SENT"
    FAILED_PERMANENT = "FAILED_PERMANENT"  # bad request/auth - retrying won't help
    FAILED_TRANSIENT = "FAILED_TRANSIENT"  # not accepted and safe to retry
    FAILED_UNCONFIRMED = "FAILED_UNCONFIRMED"  # may have been accepted - never auto-retry


class GatewayDetail(StrEnum):
    ACCEPTED = "ACCEPTED"
    ACCEPTED_QUEUED = "ACCEPTED_QUEUED"
    REJECTED_PERMANENT = "REJECTED_PERMANENT"
    REJECTED_TRANSIENT = "REJECTED_TRANSIENT"
    NOT_TRANSMITTED = "NOT_TRANSMITTED"
    AMBIGUOUS_TIMEOUT = "AMBIGUOUS_TIMEOUT"
    AMBIGUOUS_DISCONNECT = "AMBIGUOUS_DISCONNECT"
    AMBIGUOUS_RESPONSE = "AMBIGUOUS_RESPONSE"


_OUTCOME_FOR_DETAIL = {
    GatewayDetail.ACCEPTED: DispatchOutcome.SENT,
    GatewayDetail.ACCEPTED_QUEUED: DispatchOutcome.SENT,
    GatewayDetail.REJECTED_PERMANENT: DispatchOutcome.FAILED_PERMANENT,
    GatewayDetail.REJECTED_TRANSIENT: DispatchOutcome.FAILED_TRANSIENT,
    GatewayDetail.NOT_TRANSMITTED: DispatchOutcome.FAILED_TRANSIENT,
    GatewayDetail.AMBIGUOUS_TIMEOUT: DispatchOutcome.FAILED_UNCONFIRMED,
    GatewayDetail.AMBIGUOUS_DISCONNECT: DispatchOutcome.FAILED_UNCONFIRMED,
    GatewayDetail.AMBIGUOUS_RESPONSE: DispatchOutcome.FAILED_UNCONFIRMED,
}


@dataclass(frozen=True, slots=True)
class KannelResult:
    outcome: DispatchOutcome
    kannel_port: int
    http_status: int | None
    response_body: str | None
    detail: GatewayDetail = GatewayDetail.AMBIGUOUS_RESPONSE
    latency_ms: int | None = None


_port_cycle = cycle(settings.kannel_port_list)
_port_lock = threading.Lock()
_client: httpx.Client | None = None
_client_lock = threading.Lock()


def next_port() -> int:
    with _port_lock:
        return next(_port_cycle)


def get_client() -> httpx.Client:
    global _client
    with _client_lock:
        if _client is None:
            limits = httpx.Limits(
                max_connections=settings.kannel_max_connections,
                max_keepalive_connections=settings.kannel_max_connections if settings.kannel_keepalive else 0,
                keepalive_expiry=settings.kannel_keepalive_expiry_seconds,
            )
            timeout = httpx.Timeout(
                connect=settings.kannel_connect_timeout_seconds,
                read=settings.kannel_read_timeout_seconds,
                write=settings.kannel_connect_timeout_seconds,
                # Waiting for a free pooled connection: nothing has been sent yet.
                pool=settings.kannel_connect_timeout_seconds,
            )
            _client = httpx.Client(limits=limits, timeout=timeout)
        return _client


def close_client() -> None:
    global _client
    with _client_lock:
        if _client is not None:
            _client.close()
            _client = None


def classify_exception(exc: Exception) -> GatewayDetail:
    # Order matters: ConnectTimeout/PoolTimeout are TimeoutException subclasses.
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        # The TCP connection was never established (or no pooled connection was
        # free) - the request bytes never left this host, so Kannel cannot have
        # accepted it. Safe to retry.
        return GatewayDetail.NOT_TRANSMITTED
    if isinstance(exc, httpx.TimeoutException):  # Read/Write timeout
        return GatewayDetail.AMBIGUOUS_TIMEOUT
    # ReadError/WriteError/RemoteProtocolError/CloseError...: the connection
    # broke after (possibly) sending the request - Kannel may have accepted it.
    return GatewayDetail.AMBIGUOUS_DISCONNECT


def classify_response(http_status: int, body: str | None) -> GatewayDetail:
    text = (body or "").strip()
    if http_status in (200, 202):
        if text.startswith("0:"):
            return GatewayDetail.ACCEPTED
        if text.startswith("3:"):
            return GatewayDetail.ACCEPTED_QUEUED
        return GatewayDetail.AMBIGUOUS_RESPONSE
    if http_status in (400, 401, 403, 404):
        return GatewayDetail.REJECTED_PERMANENT
    if http_status in (500, 503):
        return GatewayDetail.REJECTED_TRANSIENT
    return GatewayDetail.AMBIGUOUS_RESPONSE


def classify(http_status: int | None, body: str | None, exc: Exception | None) -> DispatchOutcome:
    """Backwards-compatible coarse classifier (outcome only)."""
    if exc is not None:
        return _OUTCOME_FOR_DETAIL[classify_exception(exc)]
    return _OUTCOME_FOR_DETAIL[classify_response(http_status or 0, body)]


def send(*, to_msisdn: str, text: str, sender_id: str, timeout_seconds: float | None = None) -> KannelResult:
    port = next_port()
    url = f"http://{settings.kannel_host}:{port}/cgi-bin/sendsms"
    params = {
        "username": settings.kannel_username,
        "password": settings.kannel_password,
        "from": sender_id,
        "to": to_msisdn,
        "text": text,
    }
    started = time.monotonic()
    try:
        kw = {"timeout": timeout_seconds} if timeout_seconds is not None else {}
        resp = get_client().get(url, params=params, **kw)
        detail = classify_response(resp.status_code, resp.text)
        return KannelResult(
            outcome=_OUTCOME_FOR_DETAIL[detail],
            kannel_port=port,
            http_status=resp.status_code,
            response_body=resp.text[:500],
            detail=detail,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
    except httpx.HTTPError as exc:
        # httpx exception text can embed the request URL, i.e. the Kannel
        # credentials and the recipient - redact before logging/persisting.
        error_text = redact_text(f"{type(exc).__name__}: {exc}")
        detail = classify_exception(exc)
        logger.warning(
            "kannel.request_failed",
            port=port,
            to_msisdn=mask_msisdn(to_msisdn),
            detail=detail.value,
            error=error_text,
        )
        return KannelResult(
            outcome=_OUTCOME_FOR_DETAIL[detail],
            kannel_port=port,
            http_status=None,
            response_body=error_text[:500],
            detail=detail,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
