"use client";

import { useCallback, useEffect, useState } from "react";
import { Coins, FlaskConical, LayoutGrid, Megaphone, MessageSquareText, Server, UserMinus } from "lucide-react";
import { api } from "@/services/api";
import { useResource } from "@/lib/hooks";
import { PageHeader } from "@/components/PageHeader";
import { TabPanel, Tabs, rangeForDays } from "@/components/ui";
import type { IntelFilters } from "@/types";
import { FilterBar } from "@/features/intelligence/FilterBar";
import { OverviewTab } from "@/features/intelligence/OverviewTab";
import { CampaignsTab } from "@/features/intelligence/CampaignsTab";
import { CampaignDrawer } from "@/features/intelligence/CampaignDrawer";
import { MessagesTab } from "@/features/intelligence/MessagesTab";
import { ExperimentsTab } from "@/features/intelligence/ExperimentsTab";
import { ChurnTab } from "@/features/intelligence/ChurnTab";
import { RevenueTab } from "@/features/intelligence/RevenueTab";
import { DispatchTab } from "@/features/intelligence/DispatchTab";

type Tab = "overview" | "campaigns" | "messages" | "churn" | "revenue" | "experiments" | "dispatch";
const TABS: Tab[] = ["overview", "campaigns", "messages", "churn", "revenue", "experiments", "dispatch"];

export default function IntelligencePage() {
  const [tab, setTab] = useState<Tab>("overview");
  const [filters, setFilters] = useState<IntelFilters>(() => rangeForDays(30));
  const [drill, setDrill] = useState<number | null>(null);
  const campaigns = useResource(() => api.campaigns(), []);
  const zones = useResource(() => api.zones(), []);

  // Deep links: ?campaign=<id> opens that campaign's drill-down, ?tab=<tab>.
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const c = Number(q.get("campaign"));
    if (c) {
      setTab("campaigns");
      setDrill(c);
    }
    const t = q.get("tab") as Tab | null;
    if (t && TABS.includes(t)) setTab(t);
  }, []);

  const openCampaign = useCallback((id: number) => {
    setDrill(id);
    const url = new URL(window.location.href);
    url.searchParams.set("campaign", String(id));
    window.history.replaceState(null, "", url.toString());
  }, []);

  const closeDrill = useCallback(() => {
    setDrill(null);
    const url = new URL(window.location.href);
    url.searchParams.delete("campaign");
    window.history.replaceState(null, "", url.toString());
  }, []);

  const idBase = "intel";
  return (
    <>
      <PageHeader
        eyebrow="Analytics"
        title="Campaign Intelligence"
        description="What campaigns achieved, from verified data: messages sent, new subscriptions, paying customers, revenue and post-campaign churn. Attribution starts at the send. Metrics that cannot be computed are shown as not available, never as zero."
      />
      <div className="space-y-5">
        <FilterBar value={filters} onChange={setFilters} campaigns={campaigns.data ?? []} zones={zones.data ?? []} />
        <Tabs<Tab>
          idBase={idBase}
          aria-label="Intelligence views"
          value={tab}
          onChange={setTab}
          items={[
            { key: "overview", label: "Overview", icon: <LayoutGrid /> },
            { key: "campaigns", label: "Campaigns", icon: <Megaphone /> },
            { key: "messages", label: "Messages & zones", icon: <MessageSquareText /> },
            { key: "churn", label: "Subscription & churn", icon: <UserMinus /> },
            { key: "revenue", label: "Billing & revenue", icon: <Coins /> },
            { key: "experiments", label: "A/B experiments", icon: <FlaskConical /> },
            { key: "dispatch", label: "Dispatch & technical", icon: <Server /> },
          ]}
        />
        <TabPanel idBase={idBase} tabKey={tab}>
          {tab === "overview" && <OverviewTab filters={filters} />}
          {tab === "campaigns" && <CampaignsTab filters={filters} onOpen={openCampaign} />}
          {tab === "messages" && <MessagesTab filters={filters} />}
          {tab === "churn" && <ChurnTab filters={filters} />}
          {tab === "revenue" && <RevenueTab filters={filters} />}
          {tab === "experiments" && <ExperimentsTab filters={filters} campaigns={campaigns.data ?? []} />}
          {tab === "dispatch" && <DispatchTab filters={filters} />}
        </TabPanel>
      </div>
      <CampaignDrawer campaignId={drill} filters={filters} onClose={closeDrill} />
    </>
  );
}
