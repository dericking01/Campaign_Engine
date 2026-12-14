"""Redaction of credentials and subscriber MSISDNs from free text.

Used by the logging pipeline (every string value of every log event, including
rendered tracebacks) and by the Kannel client before an exception message is
persisted to message_attempts.response_body. httpx exception text embeds the
full request URL, which carries the Kannel username/password as query
parameters - that is the main leak this module exists to stop.
"""

import re

_SENSITIVE_KEYS = ("password", "passwd", "secret", "token", "authorization", "api_key", "otp_code")

# key=value / key: value pairs, incl. URL query parameters (?password=...&)
_KV_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|pass|secret|token|api_key|jwt_secret_key|username|user)"
    r"(\s*[=:]\s*)([^&\s,;\"'}]+)"
)
# user:pass@host in connection URLs (postgresql://u:p@h, redis://:p@h)
_URL_CRED_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)([^:/@\s]*):([^@\s/]+)@")
# Tanzanian MSISDNs in canonical form; keep the operator prefix for debugging.
_MSISDN_RE = re.compile(r"(?<!\d)(255\d{3})\d{6}(?!\d)")


def redact_text(value: str) -> str:
    if not value:
        return value
    value = _URL_CRED_RE.sub(r"\1\2:***@", value)
    value = _KV_RE.sub(r"\1\2***", value)
    return _MSISDN_RE.sub(r"\1******", value)


def mask_msisdn(msisdn: str | None) -> str | None:
    if not msisdn:
        return msisdn
    return redact_text(msisdn) if len(msisdn) >= 12 else "***"


def _redact(obj: object, key: str | None = None) -> object:
    if key is not None and any(s in key.lower() for s in _SENSITIVE_KEYS):
        return "***"
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        return {k: _redact(v, str(k)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(_redact(v) for v in obj)
    return obj


def redaction_processor(_logger: object, _method: str, event_dict: dict) -> dict:
    """structlog processor: must run after format_exc_info so the rendered
    traceback text is redacted too."""
    return {k: _redact(v, k) for k, v in event_dict.items()}
