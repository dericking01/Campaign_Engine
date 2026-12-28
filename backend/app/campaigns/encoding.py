"""SMS encoding and segment estimation (GSM 03.38).

GSM-7 basic characters cost 1 septet, extension-table characters 2.
Single-part limits: GSM-7 160 septets, UCS-2 70 characters; concatenated
parts: 153 septets / 67 characters (UDH). Any character outside both GSM
tables forces UCS-2 for the whole message."""

from __future__ import annotations

import re

GSM_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
GSM_EXTENDED = set("^{}\\[~]|€\f")
VARIABLE_RE = re.compile(r"\{\{\s*([a-z][a-z0-9_]{0,31})\s*\}\}")


def analyze(body: str) -> dict:
    body = body or ""
    non_gsm = sorted({ch for ch in body if ch not in GSM_BASIC and ch not in GSM_EXTENDED})
    if non_gsm:
        units = sum(2 if ord(ch) > 0xFFFF else 1 for ch in body)  # UTF-16 code units
        single, multi, encoding = 70, 67, "UCS2"
    else:
        units = sum(2 if ch in GSM_EXTENDED else 1 for ch in body)
        single, multi, encoding = 160, 153, "GSM7"
    segments = 0 if units == 0 else (1 if units <= single else -(-units // multi))
    return {
        "encoding": encoding,
        "characters": units,
        "segments": segments,
        "per_segment_limit": single if segments <= 1 else multi,
        "non_gsm_chars": non_gsm,
        "variables": sorted(set(VARIABLE_RE.findall(body))),
        "single_segment": segments <= 1,
    }


def render(body: str, values: dict[str, str]) -> str:
    """Substitutes {{name}} with values[name]; unknown names stay visible so
    an unresolved variable can never be sent silently (rejected upstream)."""
    return VARIABLE_RE.sub(lambda m: str(values.get(m.group(1), m.group(0))), body or "")
