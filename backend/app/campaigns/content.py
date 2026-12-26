"""Message content and configuration rules (Phase 4): SMS encoding and
segment count, sender IDs, and the approval hash of a campaign's
dispatch-relevant configuration."""

from __future__ import annotations

import hashlib
import json
import re

# GSM 03.38 basic character set (+ extension table, 2 septets each).
_GSM_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM_EXT = set("^{}\\[~]|€\f")

MAX_SEGMENTS = 6
ALNUM_SENDER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .\-]{0,10}$")
NUMERIC_SENDER = re.compile(r"^\+?[0-9]{3,15}$")


def sms_info(body: str) -> dict:
    """Encoding, length in characters/septets and number of SMS segments."""
    if all(c in _GSM_BASIC or c in _GSM_EXT for c in body):
        units = sum(2 if c in _GSM_EXT else 1 for c in body)
        single, multi, enc = 160, 153, "GSM-7"
    else:
        units = sum(2 if ord(c) > 0xFFFF else 1 for c in body)  # UTF-16 code units
        single, multi, enc = 70, 67, "UCS-2"
    segments = 0 if units == 0 else (1 if units <= single else -(-units // multi))
    non_gsm = sorted({c for c in body if c not in _GSM_BASIC and c not in _GSM_EXT})[:10]
    return {"encoding": enc, "characters": len(body), "units": units, "segments": segments,
            "non_gsm_characters": non_gsm if enc == "UCS-2" else []}


def validate_sender_id(sender: str | None) -> str | None:
    """Returns an error message or None. Alphanumeric senders: 1-11 chars;
    numeric senders: 3-15 digits."""
    if sender is None or sender == "":
        return None
    if sender.strip() != sender:
        return "sender ID must not start or end with spaces"
    if sender.lstrip("+").isdigit():
        return None if NUMERIC_SENDER.match(sender) else "numeric sender ID must be 3-15 digits"
    return None if ALNUM_SENDER.match(sender) else "alphanumeric sender ID must be 1-11 letters/digits/space/.-"


def validate_messages(channels: list[str], template: str | None, channel_messages: dict | None) -> tuple[dict, list]:
    """Per-channel effective body + info; returns (info_by_channel, errors)."""
    info, errors = {}, []
    extra = sorted(set(channel_messages or {}) - set(channels))
    if extra:
        errors.append(f"content given for channel(s) the campaign does not use: {', '.join(extra)}")
    for ch in channels:
        body = (channel_messages or {}).get(ch) or template or ""
        if not body.strip():
            errors.append(f"{ch}: message content is required")
            continue
        i = sms_info(body)
        if i["segments"] > MAX_SEGMENTS:
            errors.append(f"{ch}: {i['segments']} SMS segments exceeds the maximum of {MAX_SEGMENTS}")
        info[ch] = i
    return info, errors


def config_hash(cfg: dict) -> str:
    """Stable hash of everything that changes what is sent, to whom, or
    when. An approved campaign whose hash no longer matches needs
    re-approval."""
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()
