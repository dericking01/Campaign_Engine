import io
import json
import sys

import structlog

from app.core.logging import configure_logging, get_logger
from app.core.redaction import mask_msisdn, redact_text


def test_redacts_kannel_url_credentials_and_msisdn():
    raw = (
        "ConnectTimeout for url 'http://10.0.0.1:13013/cgi-bin/sendsms?"
        "username=bulk&password=s3cr3t&from=15723&to=255712345678&text=hi'"
    )
    out = redact_text(raw)
    assert "s3cr3t" not in out
    assert "bulk" not in out
    assert "255712345678" not in out
    assert "255712******" in out


def test_redacts_connection_url_password():
    out = redact_text("could not connect postgresql://campaign_app:Pa55word@db:5432/x")
    assert "Pa55word" not in out
    assert "campaign_app:***@db" in out


def test_mask_msisdn():
    assert mask_msisdn("255712345678") == "255712******"
    assert mask_msisdn(None) is None


def test_exception_traceback_is_rendered_and_redacted(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    structlog.reset_defaults()
    configure_logging("production")
    log = get_logger(component="t")
    try:
        raise RuntimeError("boom password=hunter2 for 255754123456")
    except RuntimeError:
        log.exception("thing.failed", api_key="abc", msisdn="255754123456")
    structlog.reset_defaults()
    event = json.loads(buf.getvalue().strip().splitlines()[-1])
    assert "Traceback" in event["exception"]
    assert "RuntimeError" in event["exception"]
    blob = json.dumps(event)
    assert "hunter2" not in blob
    assert "255754123456" not in blob
    assert event["api_key"] == "***"
