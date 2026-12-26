"use client";

import { useEffect, useState } from "react";
import { api } from "@/services/api";
import type { SmsInfo } from "@/types";
import { Badge } from "@/components/ui";

const textareaCls =
  "w-full rounded-lg border border-line-strong bg-white px-3 py-2 text-[13.5px] text-ink shadow-soft focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-100";

/** Default message plus optional per-channel overrides, with live
 * server-side validation: encoding (GSM-7 / UCS-2), characters and SMS
 * segment count per channel, sender ID and content errors. */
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

  useEffect(() => {
    const t = setTimeout(() => {
      const cm = Object.fromEntries(
        Object.entries(channelMessages).filter(([ch, v]) => channels.includes(ch) && v.trim())
      );
      api
        .contentPreview({ channels, message_template: template || undefined, channel_messages: cm,
          sender_id: senderId || undefined })
        .then((r) => {
          setInfo(r.channels);
          setErrors(r.errors);
        })
        .catch(() => undefined);
    }, 350);
    return () => clearTimeout(t);
  }, [channels, template, channelMessages, senderId]);

  return (
    <div className="space-y-3">
      <div>
        <label className="mb-1.5 block text-[13px] font-medium text-ink-muted">Default message (all channels)</label>
        <textarea className={textareaCls} rows={3} value={template} onChange={(e) => setTemplate(e.target.value)}
          placeholder="Message sent on every channel without its own content" data-testid="message-template" />
      </div>
      {channels.map((ch) => (
        <div key={ch}>
          <div className="mb-1.5 flex items-center justify-between">
            <label className="text-[13px] font-medium text-ink-muted">{ch} content (optional override)</label>
            {info[ch] && (
              <span className="flex items-center gap-2 text-[12px] text-ink-faint" data-testid={`segments-${ch}`}>
                <Badge tone={info[ch].encoding === "UCS-2" ? "warning" : "neutral"}>{info[ch].encoding}</Badge>
                {info[ch].characters} chars · {info[ch].segments} segment{info[ch].segments === 1 ? "" : "s"}
              </span>
            )}
          </div>
          <textarea className={textareaCls} rows={2} value={channelMessages[ch] ?? ""}
            onChange={(e) => setChannelMessages({ ...channelMessages, [ch]: e.target.value })}
            placeholder={`Leave blank to send the default message on ${ch}`} />
          {info[ch]?.non_gsm_characters?.length ? (
            <p className="mt-1 text-[12px] text-amber-700">
              Non-GSM characters force UCS-2 (70 chars/segment): {info[ch].non_gsm_characters.join(" ")}
            </p>
          ) : null}
        </div>
      ))}
      {errors.length > 0 && (
        <ul className="list-disc pl-5 text-[12.5px] text-red-600" data-testid="content-errors">
          {errors.map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
