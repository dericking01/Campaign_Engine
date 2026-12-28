"use client";

import { Plus, Trash2 } from "lucide-react";
import type { AudienceAttribute, ConditionOp, VariantCondition } from "@/types";
import { Button, Checkbox } from "@/components/ui";

const OP_LABEL: Record<ConditionOp, string> = {
  eq: "is",
  neq: "is not",
  in: "is one of",
  not_in: "is none of",
  between: "is between",
  is_null: "is unknown",
  not_null: "is known",
};

const OPS_BY_TYPE: Record<AudienceAttribute["type"], ConditionOp[]> = {
  enum: ["eq", "neq", "in", "not_in", "is_null", "not_null"],
  number: ["eq", "neq", "between", "is_null", "not_null"],
  date: ["eq", "between", "is_null", "not_null"],
  bool: ["eq", "is_null", "not_null"],
};

const ctl =
  "h-9 rounded-lg border border-line-strong bg-surface px-2.5 text-[13px] text-ink focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20 disabled:opacity-60";

function defaultValue(attr: AudienceAttribute | undefined, op: ConditionOp): unknown {
  if (op === "is_null" || op === "not_null") return null;
  if (op === "in" || op === "not_in") return [];
  if (op === "between") return ["", ""];
  if (attr?.type === "bool") return true;
  if (attr?.type === "enum") return attr.values?.[0] ?? "";
  return "";
}

/** Coerces a typed input to the attribute's JSON type. */
function coerce(attr: AudienceAttribute | undefined, raw: string): unknown {
  if (attr?.type === "number") return raw === "" ? "" : Number(raw);
  return raw;
}

/** A condition is complete when its value matches its operator. */
export function conditionComplete(c: VariantCondition): boolean {
  if (!c.attribute) return false;
  if (c.op === "is_null" || c.op === "not_null") return true;
  if (c.op === "in" || c.op === "not_in") return Array.isArray(c.value) && c.value.length > 0;
  if (c.op === "between") return Array.isArray(c.value) && c.value.length === 2 && c.value.every((v) => v !== "" && v != null);
  return c.value !== "" && c.value != null;
}

/** Visual "all of these conditions" rule builder over the audience
 * attributes the server exposes. */
export function RuleBuilder({
  conditions,
  onChange,
  attributes,
  disabled,
}: {
  conditions: VariantCondition[];
  onChange: (c: VariantCondition[]) => void;
  attributes: AudienceAttribute[];
  disabled?: boolean;
}) {
  const update = (i: number, patch: Partial<VariantCondition>) => onChange(conditions.map((c, j) => (j === i ? { ...c, ...patch } : c)));

  return (
    <div className="space-y-2">
      {conditions.length === 0 && <p className="text-[12.5px] text-ink-faint">No conditions: this variant matches every customer.</p>}
      {conditions.map((c, i) => {
        const attr = attributes.find((a) => a.key === c.attribute);
        const ops = attr ? OPS_BY_TYPE[attr.type] : (["eq"] as ConditionOp[]);
        return (
          <div key={i} className="rounded-lg border border-line bg-surface p-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="w-10 text-[12px] font-medium text-ink-faint">{i === 0 ? "Where" : "and"}</span>
              <label className="sr-only" htmlFor={`attr-${i}`}>
                Attribute
              </label>
              <select
                id={`attr-${i}`}
                className={ctl}
                disabled={disabled}
                value={c.attribute}
                onChange={(e) => {
                  const a = attributes.find((x) => x.key === e.target.value);
                  const op = a ? OPS_BY_TYPE[a.type][0] : "eq";
                  update(i, { attribute: e.target.value, op, value: defaultValue(a, op) });
                }}
              >
                <option value="">Choose attribute…</option>
                {attributes.map((a) => (
                  <option key={a.key} value={a.key}>
                    {a.label}
                  </option>
                ))}
              </select>
              <label className="sr-only" htmlFor={`op-${i}`}>
                Operator
              </label>
              <select
                id={`op-${i}`}
                className={ctl}
                disabled={disabled || !attr}
                value={c.op}
                onChange={(e) => {
                  const op = e.target.value as ConditionOp;
                  update(i, { op, value: defaultValue(attr, op) });
                }}
              >
                {ops.map((o) => (
                  <option key={o} value={o}>
                    {OP_LABEL[o]}
                  </option>
                ))}
              </select>
              {attr && <ValueInput attr={attr} cond={c} disabled={disabled} onValue={(value) => update(i, { value })} index={i} />}
              {!disabled && (
                <Button
                  variant="ghost"
                  size="icon-sm"
                  className="ml-auto"
                  aria-label={`Remove condition ${i + 1}`}
                  onClick={() => onChange(conditions.filter((_, j) => j !== i))}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              )}
            </div>
            {attr && (
              <p className="mt-1.5 pl-12 text-[11.5px] text-ink-faint">
                Source: {attr.source}
                {" · "}
                {attr.coverage_pct == null ? "coverage unknown" : `known for ${attr.coverage_pct.toFixed(1)}% of customers`}
                {attr.coverage_pct != null && attr.coverage_pct < 50 && " — customers without a value never match"}
              </p>
            )}
          </div>
        );
      })}
      {!disabled && (
        <Button
          size="xs"
          variant="outline"
          icon={<Plus />}
          onClick={() => onChange([...conditions, { attribute: "", op: "eq", value: "" }])}
          disabled={attributes.length === 0}
        >
          Add condition
        </Button>
      )}
    </div>
  );
}

function ValueInput({
  attr,
  cond,
  onValue,
  disabled,
  index,
}: {
  attr: AudienceAttribute;
  cond: VariantCondition;
  onValue: (v: unknown) => void;
  disabled?: boolean;
  index: number;
}) {
  const { op } = cond;
  if (op === "is_null" || op === "not_null") return null;
  const inputType = attr.type === "number" ? "number" : attr.type === "date" ? "date" : "text";
  if (op === "in" || op === "not_in") {
    const selected = Array.isArray(cond.value) ? (cond.value as string[]) : [];
    if (attr.values?.length) {
      return (
        <fieldset className="flex w-full flex-wrap gap-x-4 gap-y-1.5 pl-12 pt-1">
          <legend className="sr-only">Values</legend>
          {attr.values.map((v) => (
            <Checkbox
              key={v}
              label={v}
              disabled={disabled}
              checked={selected.includes(v)}
              onChange={(e) => onValue(e.target.checked ? [...selected, v] : selected.filter((x) => x !== v))}
            />
          ))}
        </fieldset>
      );
    }
    return (
      <input
        aria-label="Values (comma-separated)"
        className={`${ctl} min-w-[200px] flex-1`}
        disabled={disabled}
        placeholder="value, value, …"
        value={selected.join(", ")}
        onChange={(e) =>
          onValue(
            e.target.value
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean)
          )
        }
      />
    );
  }
  if (op === "between") {
    const pair = Array.isArray(cond.value) ? (cond.value as unknown[]) : ["", ""];
    return (
      <span className="flex items-center gap-1.5">
        <input
          aria-label="From"
          type={inputType}
          className={`${ctl} w-32`}
          disabled={disabled}
          value={String(pair[0] ?? "")}
          onChange={(e) => onValue([coerce(attr, e.target.value), pair[1] ?? ""])}
        />
        <span className="text-[12px] text-ink-faint">and</span>
        <input
          aria-label="To"
          type={inputType}
          className={`${ctl} w-32`}
          disabled={disabled}
          value={String(pair[1] ?? "")}
          onChange={(e) => onValue([pair[0] ?? "", coerce(attr, e.target.value)])}
        />
      </span>
    );
  }
  if (attr.type === "bool") {
    return (
      <select
        aria-label="Value"
        className={ctl}
        disabled={disabled}
        value={String(cond.value)}
        onChange={(e) => onValue(e.target.value === "true")}
      >
        <option value="true">true</option>
        <option value="false">false</option>
      </select>
    );
  }
  if (attr.type === "enum" && attr.values?.length) {
    return (
      <select aria-label="Value" id={`val-${index}`} className={ctl} disabled={disabled} value={String(cond.value ?? "")} onChange={(e) => onValue(e.target.value)}>
        {attr.values.map((v) => (
          <option key={v} value={v}>
            {v}
          </option>
        ))}
      </select>
    );
  }
  return (
    <input
      aria-label="Value"
      type={inputType}
      className={`${ctl} w-40`}
      disabled={disabled}
      value={String(cond.value ?? "")}
      onChange={(e) => onValue(coerce(attr, e.target.value))}
    />
  );
}
