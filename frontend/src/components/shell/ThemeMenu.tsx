"use client";

import { Monitor, Moon, SunMedium } from "lucide-react";
import { useTheme } from "@/lib/theme";
import { Menu } from "@/components/ui";

export function ThemeMenu() {
  const { mode, resolved, setMode } = useTheme();
  const Icon = mode === "system" ? Monitor : resolved === "dark" ? Moon : SunMedium;
  return (
    <Menu
      label="Theme"
      items={[
        { type: "label", label: "Appearance" },
        { type: "radio", label: "Light", icon: <SunMedium />, checked: mode === "light", onSelect: () => setMode("light") },
        { type: "radio", label: "Dark", icon: <Moon />, checked: mode === "dark", onSelect: () => setMode("dark") },
        { type: "radio", label: "System", icon: <Monitor />, checked: mode === "system", onSelect: () => setMode("system") },
      ]}
      trigger={(p) => (
        <button
          {...p}
          type="button"
          aria-label={`Theme: ${mode}`}
          className="focus-ring flex h-9 w-9 items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-surface-sunken hover:text-ink"
        >
          <Icon className="h-[18px] w-[18px]" aria-hidden="true" />
        </button>
      )}
    />
  );
}
