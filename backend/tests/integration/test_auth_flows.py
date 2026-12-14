"""Auth hardening end to end through the real API (staging scratch DB +
staging Redis DB 9): lockout, server-side logout, session revocation on
password change/reset, OTP throttling, auditing. OTP SMS is captured by
monkeypatching the gateway - nothing is sent anywhere."""

import re
import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import engine
from app.core.security import hash_password
from app.gateways import kannel
from app.main import app

PASSWORD = secrets.token_urlsafe(12)  # generated per run


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def sms(monkeypatch):
    sent: list[str] = []

    def fake_send(*, to_msisdn, text, sender_id=None, **_kw):
        sent.append(text)
        return kannel.KannelResult(outcome=kannel.DispatchOutcome.SENT, kannel_port=13013, http_status=202,
                                   response_body="0: Accepted", detail=kannel.GatewayDetail.ACCEPTED)

    monkeypatch.setattr(kannel, "send", fake_send)
    return sent


@pytest.fixture
def users():
    with engine.begin() as c:
        c.execute(text("DELETE FROM campaign.user_sessions; DELETE FROM campaign.otp_codes"))
        c.execute(text("DELETE FROM campaign.users WHERE email LIKE '%@itest.example'"))
        ids = {}
        for email, twofa, phone in [("plain@itest.example", False, None),
                                    ("twofa@itest.example", True, "255799000001")]:
            ids[email] = c.execute(text("""
                INSERT INTO campaign.users (email, password_hash, role, two_factor_enabled, phone)
                VALUES (:e, :p, 'SUPER_ADMIN', :t, :ph) RETURNING id"""),
                {"e": email, "p": hash_password(PASSWORD), "t": twofa, "ph": phone}).scalar()
    return ids


def login(client, ident, pw=PASSWORD):
    return client.post("/api/v1/auth/login", data={"username": ident, "password": pw})


def bearer(tok):
    return {"Authorization": f"Bearer {tok}"}


def code_from(msg):
    return re.search(r"code is ([A-Z0-9]{4})", msg).group(1)


def audit_actions():
    with engine.connect() as c:
        return [r[0] for r in c.execute(text("SELECT action FROM campaign.audit_logs ORDER BY id"))]


def test_identifier_lockout_then_correct_password_refused(client, users):
    limit = get_settings().login_max_failures_per_identifier
    for _ in range(limit):
        assert login(client, "plain@itest.example", "wrong-password").status_code == 401
    r = login(client, "plain@itest.example")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert login(client, "twofa@itest.example").status_code == 200  # other accounts unaffected
    assert audit_actions().count("AUTH_LOGIN_FAILED") == limit


def test_logout_revokes_token_server_side(client, users):
    tok = login(client, "plain@itest.example").json()["access_token"]
    assert client.get("/api/v1/auth/me", headers=bearer(tok)).status_code == 200
    assert client.post("/api/v1/auth/logout", headers=bearer(tok)).status_code == 200
    assert client.get("/api/v1/auth/me", headers=bearer(tok)).status_code == 401
    assert "AUTH_LOGOUT" in audit_actions()


def test_password_change_revokes_other_sessions_only(client, users, sms):
    a = login(client, "plain@itest.example").json()["access_token"]
    b = login(client, "plain@itest.example").json()["access_token"]
    with engine.begin() as c:
        c.execute(text("UPDATE campaign.users SET phone='255799000002' WHERE email='plain@itest.example'"))
    p = client.post("/api/v1/auth/change-password/request", json={"current_password": PASSWORD}, headers=bearer(a))
    assert p.status_code == 200
    r = client.post("/api/v1/auth/change-password/confirm", headers=bearer(a), json={
        "pending_token": p.json()["pending_token"], "code": code_from(sms[-1]), "new_password": secrets.token_urlsafe(12)})
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/auth/me", headers=bearer(a)).status_code == 200
    assert client.get("/api/v1/auth/me", headers=bearer(b)).status_code == 401
    assert "AUTH_PASSWORD_CHANGED" in audit_actions()


def test_password_reset_revokes_all_sessions(client, users, sms):
    first = login(client, "twofa@itest.example").json()
    v = client.post("/api/v1/auth/login/verify-otp",
                    json={"pending_token": first["pending_token"], "code": code_from(sms[-1])})
    tok = v.json()["access_token"]
    p = client.post("/api/v1/auth/forgot-password/request", json={"identifier": "twofa@itest.example"})
    r = client.post("/api/v1/auth/forgot-password/reset", json={
        "pending_token": p.json()["pending_token"], "code": code_from(sms[-1]), "new_password": secrets.token_urlsafe(12)})
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/auth/me", headers=bearer(tok)).status_code == 401
    assert "AUTH_PASSWORD_RESET" in audit_actions()


def test_otp_requests_throttled_per_user(client, users, sms):
    cap = get_settings().otp_max_requests_per_user
    codes = [login(client, "twofa@itest.example").status_code for _ in range(cap + 1)]
    assert codes[:cap] == [200] * cap and codes[cap] == 429
    assert len(sms) == cap  # the throttled request sent no SMS


def test_forgot_password_throttle_does_not_reveal_accounts(client, users, sms):
    cap = get_settings().otp_max_requests_per_user
    for ident in ("twofa@itest.example", "nobody@itest.example"):
        res = [client.post("/api/v1/auth/forgot-password/request", json={"identifier": ident}).status_code
               for _ in range(cap + 1)]
        assert res == [200] * cap + [429], (ident, res)


def test_spoofed_forwarding_headers_do_not_bypass_ip_limit(client, users, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "login_max_attempts_per_ip", 3)
    codes = [client.post("/api/v1/auth/login", data={"username": f"x{i}@itest.example", "password": "x"},
                         headers={"X-Real-IP": f"203.0.113.{i}", "X-Forwarded-For": f"198.51.100.{i}"}).status_code
             for i in range(4)]
    assert codes == [401, 401, 401, 429]
