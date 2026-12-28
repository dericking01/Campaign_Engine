import type { Channel, TemplateLanguage, TemplateStatus } from "@/types";

export const CHANNELS: Channel[] = ["SMS", "IVR", "DOCTOR"];
export const STATUSES: TemplateStatus[] = ["DRAFT", "APPROVED", "ARCHIVED"];
export const LANGUAGE_LABEL: Record<TemplateLanguage, string> = { sw: "Swahili", en: "English" };
