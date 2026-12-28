import Image from "next/image";
import { CalendarClock, ShieldCheck, Sparkles, Activity } from "lucide-react";

const CAPABILITIES = [
  { icon: ShieldCheck, title: "Consent first", body: "DND, subscriber and frequency protections enforced on every send." },
  { icon: CalendarClock, title: "Planned, approved, on time", body: "Campaign plans bind content, audience and schedule before anything runs." },
  { icon: Activity, title: "Live execution control", body: "Throughput, progress and kill switches in one place." },
  { icon: Sparkles, title: "Intelligence that tells the truth", body: "Attribution with explicit data sources, never invented numbers." },
];

/** Left-side brand panel of the split-screen auth layout. A fixed brand
 * surface (deep teal) in both themes; the raster logo sits on a white
 * tile because its "afya" wordmark is dark teal. Qualitative only - no
 * numbers that are not read from the backend. */
export function AuthHeroPanel() {
  return (
    <div className="relative hidden h-full flex-col justify-between overflow-hidden bg-gradient-to-br from-brand-800 via-brand-900 to-brand-950 px-12 py-12 text-white lg:flex xl:px-16">
      <div className="pointer-events-none absolute inset-0" aria-hidden="true">
        <div className="absolute -left-24 -top-32 h-[460px] w-[460px] rounded-full bg-lime-400/20 blur-[120px]" />
        <div className="absolute -bottom-40 -right-24 h-[420px] w-[420px] rounded-full bg-brand-400/30 blur-[110px]" />
        <div
          className="absolute inset-0 opacity-[0.06]"
          style={{
            backgroundImage:
              "linear-gradient(to right, white 1px, transparent 1px), linear-gradient(to bottom, white 1px, transparent 1px)",
            backgroundSize: "44px 44px",
            maskImage: "radial-gradient(ellipse at 30% 40%, black 40%, transparent 75%)",
            WebkitMaskImage: "radial-gradient(ellipse at 30% 40%, black 40%, transparent 75%)",
          }}
        />
      </div>

      <div className="relative animate-fade-in">
        <div className="inline-flex items-center rounded-xl bg-white px-4 py-2.5 shadow-lifted">
          <Image src="/afyacall-logo.png" alt="AfyaCall" width={140} height={53} priority className="h-8 w-auto" />
        </div>
      </div>

      <div className="relative max-w-lg animate-slide-up">
        <p className="mb-4 inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/[0.06] px-3 py-1 text-[12px] font-medium uppercase tracking-[0.14em] text-lime-300">
          <span className="h-1.5 w-1.5 rounded-full bg-lime-400" aria-hidden="true" />
          Campaign Engine
        </p>
        <h1 className="text-[36px] font-semibold leading-[1.1] tracking-[-0.02em] xl:text-[42px]">
          Reach the right patients,
          <span className="block bg-gradient-to-r from-lime-300 to-lime-100 bg-clip-text text-transparent">with care and control.</span>
        </h1>
        <p className="mt-4 text-[15px] leading-relaxed text-white/70">
          Import, validate, plan and run SMS, IVR and Doctor campaigns, with every protection on by default.
        </p>

        <ul className="mt-10 grid grid-cols-1 gap-3 xl:grid-cols-2">
          {CAPABILITIES.map(({ icon: Icon, title, body }) => (
            <li key={title} className="rounded-xl border border-white/10 bg-white/[0.05] px-4 py-3.5 backdrop-blur-sm">
              <Icon className="mb-2 h-4 w-4 text-lime-300" aria-hidden="true" />
              <p className="text-[14px] font-semibold leading-snug">{title}</p>
              <p className="mt-1 text-[12.5px] leading-snug text-white/60">{body}</p>
            </li>
          ))}
        </ul>
      </div>

      <p className="relative text-[12.5px] text-white/45">&copy; {new Date().getFullYear()} AfyaCall · Daktari Kiganjani</p>
    </div>
  );
}
