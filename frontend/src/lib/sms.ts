// Client-side SMS encoding and segment estimate (GSM 03.38). The server's
// analysis (/templates/analyze, /campaigns/content-preview) is
// authoritative; this gives instant feedback while typing and a fallback
// when the server cannot be reached.

const GSM_BASIC =
  "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\u001bÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà";
// Extension table characters cost two septets (ESC + char).
const GSM_EXTENDED = "^{}\\[~]|€\f";

const BASIC = new Set(Array.from(GSM_BASIC));
const EXTENDED = new Set(Array.from(GSM_EXTENDED));

export interface SmsEstimate {
  encoding: "GSM7" | "UCS2";
  /** User-visible characters (code points). */
  characters: number;
  /** Billing units: septets for GSM-7, UTF-16 code units for UCS-2. */
  units: number;
  segments: number;
  perSegmentLimit: number;
  nonGsmChars: string[];
  singleSegment: boolean;
  /** Units left before the next segment starts. */
  remainingInSegment: number;
}

export function estimateSms(text: string): SmsEstimate {
  const chars = Array.from(text);
  const nonGsm: string[] = [];
  let septets = 0;
  for (const ch of chars) {
    if (BASIC.has(ch)) septets += 1;
    else if (EXTENDED.has(ch)) septets += 2;
    else if (!nonGsm.includes(ch)) nonGsm.push(ch);
  }
  if (nonGsm.length === 0) {
    const single = septets <= 160;
    const per = single ? 160 : 153;
    const segments = septets === 0 ? 0 : Math.ceil(septets / per);
    return {
      encoding: "GSM7",
      characters: chars.length,
      units: septets,
      segments,
      perSegmentLimit: per,
      nonGsmChars: [],
      singleSegment: segments <= 1,
      remainingInSegment: segments === 0 ? 160 : segments * per - septets,
    };
  }
  const units = text.length; // UTF-16 code units
  const single = units <= 70;
  const per = single ? 70 : 67;
  const segments = units === 0 ? 0 : Math.ceil(units / per);
  return {
    encoding: "UCS2",
    characters: chars.length,
    units,
    segments,
    perSegmentLimit: per,
    nonGsmChars: nonGsm,
    singleSegment: segments <= 1,
    remainingInSegment: segments * per - units,
  };
}

export const VARIABLE_RE = /\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}/g;

export function extractVariables(body: string): string[] {
  const out: string[] = [];
  for (const m of Array.from(body.matchAll(VARIABLE_RE))) if (!out.includes(m[1])) out.push(m[1]);
  return out;
}

/** Replaces {{name}} with values[name] (falls back to the raw placeholder). */
export function renderTemplate(body: string, values: Record<string, string | undefined>): string {
  return body.replace(VARIABLE_RE, (raw, name: string) => {
    const v = values[name];
    return v != null && v !== "" ? v : raw;
  });
}
