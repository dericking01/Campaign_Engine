"""Gateway outcome classification (D-6) and the pooled client, without a network."""

import httpx
import pytest

from app.gateways import kannel
from app.gateways.kannel import DispatchOutcome as O
from app.gateways.kannel import GatewayDetail as D


@pytest.mark.parametrize(
    ("status", "body", "detail", "outcome"),
    [
        (202, "0: Accepted for delivery", D.ACCEPTED, O.SENT),
        (200, "0: Accepted for delivery", D.ACCEPTED, O.SENT),
        (202, "3: Queued for later delivery", D.ACCEPTED_QUEUED, O.SENT),
        (200, "<html>proxy page</html>", D.AMBIGUOUS_RESPONSE, O.FAILED_UNCONFIRMED),
        (202, "", D.AMBIGUOUS_RESPONSE, O.FAILED_UNCONFIRMED),
        (400, "Missing receiver", D.REJECTED_PERMANENT, O.FAILED_PERMANENT),
        (403, "Authorization failed", D.REJECTED_PERMANENT, O.FAILED_PERMANENT),
        (404, "Unknown request", D.REJECTED_PERMANENT, O.FAILED_PERMANENT),
        (500, "Internal", D.REJECTED_TRANSIENT, O.FAILED_TRANSIENT),
        (503, "4: Queue full", D.REJECTED_TRANSIENT, O.FAILED_TRANSIENT),
        (502, "Bad gateway", D.AMBIGUOUS_RESPONSE, O.FAILED_UNCONFIRMED),
        (302, "", D.AMBIGUOUS_RESPONSE, O.FAILED_UNCONFIRMED),
    ],
)
def test_response_classification(status, body, detail, outcome):
    assert kannel.classify_response(status, body) is detail
    assert kannel.classify(status, body, None) is outcome


REQ = httpx.Request("GET", "http://kannel:13013/cgi-bin/sendsms")


@pytest.mark.parametrize(
    ("exc", "detail"),
    [
        # never transmitted -> safe to retry
        (httpx.ConnectError("refused", request=REQ), D.NOT_TRANSMITTED),
        (httpx.ConnectTimeout("connect timeout", request=REQ), D.NOT_TRANSMITTED),
        (httpx.PoolTimeout("pool", request=REQ), D.NOT_TRANSMITTED),
        # possibly transmitted -> ambiguous, never auto-retried
        (httpx.ReadTimeout("read timeout", request=REQ), D.AMBIGUOUS_TIMEOUT),
        (httpx.WriteTimeout("write timeout", request=REQ), D.AMBIGUOUS_TIMEOUT),
        (httpx.ReadError("reset", request=REQ), D.AMBIGUOUS_DISCONNECT),
        (httpx.WriteError("broken pipe", request=REQ), D.AMBIGUOUS_DISCONNECT),
        (httpx.RemoteProtocolError("closed without response", request=REQ), D.AMBIGUOUS_DISCONNECT),
    ],
)
def test_exception_classification(exc, detail):
    assert kannel.classify_exception(exc) is detail
    expected = O.FAILED_TRANSIENT if detail is D.NOT_TRANSMITTED else O.FAILED_UNCONFIRMED
    assert kannel.classify(None, None, exc) is expected


@pytest.fixture
def mock_client(monkeypatch):
    def install(handler):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(kannel, "_client", client)
        return client

    yield install
    kannel.close_client()


def test_send_accept_reuses_one_client(mock_client):
    calls = []

    def handler(request):
        calls.append(request.url.params["to"])
        return httpx.Response(202, text="0: Accepted for delivery")

    client = mock_client(handler)
    for _ in range(3):
        r = kannel.send(to_msisdn="255799000001", text="hi", sender_id="15723")
        assert r.outcome is O.SENT and r.detail is D.ACCEPTED and r.latency_ms is not None
    assert len(calls) == 3
    assert kannel.get_client() is client  # persistent pooled client, not one per request


def test_send_redacts_errors(mock_client, monkeypatch):
    monkeypatch.setattr(kannel.settings, "kannel_username", "unit-user")
    monkeypatch.setattr(kannel.settings, "kannel_password", "unit-secret-value")

    def handler(request):
        raise httpx.ReadTimeout("timed out " + str(request.url), request=request)

    mock_client(handler)
    r = kannel.send(to_msisdn="255799000001", text="hi", sender_id="15723")
    assert r.outcome is O.FAILED_UNCONFIRMED and r.detail is D.AMBIGUOUS_TIMEOUT
    assert "255799000001" not in (r.response_body or "")
    assert "unit-secret-value" not in (r.response_body or "")
    assert "password=" not in (r.response_body or "") or "password=***" in r.response_body


def test_send_connect_refused_is_safe_retry(mock_client):
    def handler(request):
        raise httpx.ConnectError("[Errno 111] Connection refused", request=request)

    mock_client(handler)
    r = kannel.send(to_msisdn="255799000001", text="hi", sender_id="15723")
    assert r.outcome is O.FAILED_TRANSIENT and r.detail is D.NOT_TRANSMITTED
