"use client";

import Image from "next/image";
import { Moon, SunMedium } from "lucide-react";
import { useTheme } from "@/lib/theme";
import { AuthHeroPanel } from "./AuthHeroPanel";

/** Split-screen shell shared by /login and /forgot-password. */
export function AuthLayout({ children }: { children: React.ReactNode }) {
  const { resolved, toggle } = useTheme();
  return (
    <div className="grid min-h-screen lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      <AuthHeroPanel />
      <div className="relative flex min-h-screen flex-col items-center justify-center bg-canvas px-6 py-12 sm:px-10">
        <button
          type="button"
          onClick={toggle}
          aria-label={resolved === "dark" ? "Switch to light theme" : "Switch to dark theme"}
          className="focus-ring absolute right-4 top-4 flex h-9 w-9 items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-surface-sunken hover:text-ink"
        >
          {resolved === "dark" ? <SunMedium className="h-[18px] w-[18px]" /> : <Moon className="h-[18px] w-[18px]" />}
        </button>
        <div className="w-full max-w-[400px] animate-scale-in">
          <div className="mb-8 flex justify-center lg:hidden">
            <span className="inline-flex rounded-xl bg-white px-4 py-2.5 shadow-soft ring-1 ring-black/5">
              <Image src="/afyacall-logo.png" alt="AfyaCall" width={148} height={56} priority className="h-8 w-auto" />
            </span>
          </div>
          <div className="rounded-2xl border border-line bg-surface p-7 shadow-card sm:p-8">{children}</div>
        </div>
      </div>
    </div>
  );
}

export function AuthHeading({ icon, title, description }: { icon?: React.ReactNode; title: string; description: React.ReactNode }) {
  return (
    <div className="mb-7">
      {icon && (
        <div className="mb-4 flex h-11 w-11 items-center justify-center rounded-xl bg-accent-soft text-accent-ink [&>svg]:h-5 [&>svg]:w-5">{icon}</div>
      )}
      <h2 className="text-[22px] font-semibold tracking-[-0.01em] text-ink">{title}</h2>
      <p className="mt-1.5 text-[14px] leading-relaxed text-ink-muted">{description}</p>
    </div>
  );
}
