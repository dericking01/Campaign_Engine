"use client";

import { ExternalLink, RefreshCw } from "lucide-react";
import type { MessageTemplate } from "@/types";
import { Alert, Badge, Button, Select } from "@/components/ui";

/** Picks one approved template per campaign channel (single-message
 * campaign types). The choice is saved as the campaign's one variant, so
 * the approved template version - not free text - is what gets sent. */
export function TemplateContentPicker({
  channels,
  templates,
  loading,
  onReload,
  value,
  onChange,
}: {
  channels: string[];
  templates: MessageTemplate[];
  loading: boolean;
  onReload: () => void;
  value: Record<string, number>;
  onChange: (v: Record<string, number>) => void;
}) {
  return (
    <div className="space-y-4" data-testid="template-picker">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[12.5px] text-ink-muted">Only approved templates are listed. A new template must be approved before it appears here.</p>
        <div className="flex gap-2">
          <Button size="xs" variant="ghost" icon={<RefreshCw />} loading={loading} onClick={onReload} type="button">
            Refresh list
          </Button>
          <a href="/templates?new=1" target="_blank" rel="noreferrer" data-testid="create-template-link">
            <Button size="xs" variant="outline" icon={<ExternalLink />} type="button">
              Create new template
            </Button>
          </a>
        </div>
      </div>
      {channels.length === 0 && <Alert tone="info">Select a channel first.</Alert>}
      {channels.map((ch) => {
        const options = templates.filter((t) => t.channel === ch);
        const chosen = options.find((t) => t.id === value[ch]);
        return (
          <div key={ch} className="space-y-2">
            <Select
              label={`${ch} template`}
              value={value[ch] ?? ""}
              onChange={(e) => {
                const next = { ...value };
                if (e.target.value) next[ch] = Number(e.target.value);
                else delete next[ch];
                onChange(next);
              }}
              hint={!loading && options.length === 0 ? `No approved ${ch} templates yet - create one, approve it, then refresh.` : undefined}
              data-testid={`template-select-${ch}`}
            >
              <option value="">Choose a template…</option>
              {options.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name} (v{t.current_version.version})
                </option>
              ))}
            </Select>
            {chosen && (
              <div className="rounded-md border border-line bg-surface-sunken p-3 text-[13px]">
                <div className="mb-1 flex items-center gap-2 text-[12px] text-ink-faint">
                  <Badge tone="success">Approved</Badge>
                  {chosen.language} · version {chosen.current_version.version}
                </div>
                <p className="whitespace-pre-wrap text-ink">{chosen.current_version.body}</p>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
