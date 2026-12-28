"use client";

import { useEffect, useState } from "react";
import { api } from "@/services/api";
import type { SmsInfo } from "@/types";
import { Badge, Textarea } from "@/components/ui";
import { estimateSms } from "@/lib/sms";

/** Client-side estimate in the server's SmsInfo shape (used until/unless
 * the server preview answers). */
function localInfo(text: string): SmsInfo {
  const e = estimateSms(text);
  return {
    encoding: e.encoding === "GSM7" ? "GSM-7" : "UCS-2",
    characters: e.characters,
    units: e.units,
    segments: e.segments,
    non_gsm_characters: e.nonGsmChars,
  };
}

/** Default message plus optional per-channel overrides, with live
 * server-side validation (encoding, characters, SMS segments, sender ID,
 * content errors) and an instant client-side estimate as fallback. */
export function ContentEditor({
  channels,
  template,
  setTemplate,
  channelMessages,
  setChannelMessages,
  senderId,
}: {
  channels: string[];
  template: string;
  setTemplate: (v: string) => void;
  channelMessages: Record<string, string>;
  setChannelMessages: (v: Record<string, string>) => void;
  senderId: string;
}) {
  const [info, setInfo] = useState<Record<string, SmsInfo>>({});
  const [errors, setErrors] = useState<string[]>([]);
  const [serverOk, setServerOk] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => {
      const cm = Object.fromEntries(Object.entries(channelMessages).filter(([ch, v]) => channels.includes(ch) && v.trim()));
      api
        .contentPreview({ channels, message_template: template || undefined, channel_messages: cm, sender_id: senderId || undefined })
        .then((r) => {
          setInfo(r.channels);
          setErrors(r.errors);
          setServerOk(true);
        })
        .catch(() => setServerOk(false));
    }, 350);
    return () => clearTimeout(t);
  }, [channels, template, channelMessages, senderId]);

  return (
    <div className="space-y-4">
      <Textarea
        label="Default message (all channels)"
        rows={4}
        value={template}
        onChange={(e) => setTemplate(e.target.value)}
        placeholder="Message sent on every channel without its own content. Use {{variable}} placeholders from approved templates."
        data-testid="message-template"
      />
      {channels.map((ch) => {
        const text = channelMessages[ch]?.trim() ? channelMessages[ch] : template;
        const i = (serverOk ? info[ch] : undefined) ?? (text ? localInfo(text) : undefined);
        return (
          <div key={ch}>
            <Textarea
              label={`${ch} content (optional override)`}
              rows={2}
              value={channelMessages[ch] ?? ""}
              onChange={(e) => setChannelMessages({ ...channelMessages, [ch]: e.target.value })}
              placeholder={`Leave blank to send the default message on ${ch}`}
              labelAction={
                i ? (
                  <span className="flex items-center gap-2 text-[12px] text-ink-faint" data-testid={`segments-${ch}`} data-tabular>
                    <Badge tone={i.encoding === "UCS-2" ? "warning" : "neutral"}>{i.encoding}</Badge>
                    {i.characters} chars · {i.segments} segment{i.segments === 1 ? "" : "s"}
                    {!(serverOk && info[ch]) && <span title="Client-side estimate; the server check is unavailable">(estimate)</span>}
                  </span>
                ) : undefined
              }
            />
            {i?.non_gsm_characters?.length ? (
              <p className="mt-1 text-[12px] text-warning-ink">
                Non-GSM characters force UCS-2 (70 chars/segment): {i.non_gsm_characters.join(" ")}
              </p>
            ) : null}
          </div>
        );
      })}
      {errors.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-5 text-[12.5px] text-danger-ink" data-testid="content-errors">
          {errors.map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
