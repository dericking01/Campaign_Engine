import {
  Activity,
  BarChart3,
  BellRing,
  BrainCircuit,
  CalendarRange,
  Database,
  FileText,
  Gauge,
  History,
  KeyRound,
  LayoutDashboard,
  Megaphone,
  Settings,
  ShieldCheck,
  ShieldOff,
  UploadCloud,
  UserCog,
  Users,
} from "lucide-react";

export interface NavItem {
  href: string;
  label: string;
  icon: React.ElementType;
  /** Only shown when the user has this permission. */
  permission?: string;
  keywords?: string;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    label: "Overview",
    items: [
      { href: "/", label: "Dashboard", icon: LayoutDashboard, keywords: "home kpis today switches" },
      { href: "/intelligence", label: "Intelligence", icon: BrainCircuit, keywords: "analytics conversion revenue experiments performance" },
      { href: "/alerts", label: "Alerts", icon: BellRing, keywords: "incidents monitoring warnings" },
    ],
  },
  {
    label: "Campaigns",
    items: [
      { href: "/campaigns", label: "Campaigns", icon: Megaphone, keywords: "approve schedule variants strategy" },
      { href: "/templates", label: "Templates", icon: FileText, keywords: "messages sms content library" },
      { href: "/planner", label: "Planner", icon: CalendarRange, keywords: "calendar plans schedule week month" },
      { href: "/runs", label: "Execution Monitor", icon: Activity, keywords: "runs live progress tps reconcile" },
    ],
  },
  {
    label: "Audience",
    items: [
      { href: "/imports", label: "Data Imports", icon: UploadCloud, keywords: "upload csv drop path" },
      { href: "/bases", label: "Bases", icon: Database, keywords: "eligibility versions customers" },
      { href: "/dnd", label: "DND", icon: ShieldOff, keywords: "do not disturb opt out" },
      { href: "/frequency", label: "Frequency", icon: ShieldCheck, keywords: "contact cap protection 168h" },
    ],
  },
  {
    label: "Insights",
    items: [
      { href: "/reports", label: "Reports", icon: BarChart3, keywords: "outcomes analytics engagement export" },
      { href: "/audit", label: "Audit Log", icon: History, keywords: "history who did what" },
    ],
  },
  {
    label: "Administration",
    items: [
      { href: "/users", label: "Users", icon: UserCog, permission: "user:manage", keywords: "accounts people" },
      { href: "/roles", label: "Roles & Permissions", icon: KeyRound, permission: "user:manage", keywords: "rbac access" },
      { href: "/staff", label: "Staff Directory", icon: Users, keywords: "compliance msisdn" },
      { href: "/settings", label: "Settings & Operations", icon: Settings, keywords: "kill switch zones channels sender dispatch automation" },
    ],
  },
];

export const PROFILE_ITEM: NavItem = { href: "/profile", label: "My Profile", icon: Gauge, keywords: "account password 2fa" };

export function isActive(pathname: string | null, href: string): boolean {
  if (!pathname) return false;
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

/** Group + item for the current route (for breadcrumbs). */
export function locate(pathname: string | null): { group: string | null; item: NavItem | null } {
  if (pathname === "/profile") return { group: "Account", item: PROFILE_ITEM };
  for (const g of NAV_GROUPS) {
    const item = g.items.find((i) => isActive(pathname, i.href));
    if (item) return { group: g.label, item };
  }
  return { group: null, item: null };
}
