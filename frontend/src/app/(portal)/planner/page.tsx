"use client";

import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, CalendarDays, CalendarRange, ChevronLeft, ChevronRight, Clock, ListChecks, Plus, Rows3 } from "lucide-react";
import { api } from "@/services/api";
import type { CampaignPlan, Occurrence } from "@/types";
import { useAuth } from "@/features/auth/AuthProvider";
import { useResource } from "@/lib/hooks";
import { addDays, fmtDate, fmtDateTime, todayEAT } from "@/lib/format";
import { cn } from "@/lib/cn";
import { PageHeader } from "@/components/PageHeader";
import { useBreadcrumbs } from "@/components/shell/Breadcrumbs";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  DataTable,
  EmptyState,
  ErrorState,
  Segmented,
  SkeletonRows,
  StatTile,
  TabPanel,
  Tabs,
  type Column,
} from "@/components/ui";
import { AgendaList, MonthGrid, OccurrenceChip, OccurrenceDrawer, WeekGrid, capacityMap, isOver } from "@/features/planner/OccurrenceViews";
import { DuplicatePlanDialog, PlanFormDialog } from "@/features/planner/PlanForms";
import { PlanDetailDrawer, approvalBadge } from "@/features/planner/PlanDetailDrawer";
import {
  RECURRENCE_LABEL,
  UPCOMING_STATUSES,
  datesBetween,
  hhmm,
  monthLabel,
  rangeFor,
  shiftAnchor,
  sortOccurrences,
  type CalendarView,
} from "@/features/planner/utils";

type Tab = "calendar" | "plans";
const UPCOMING_DAYS = 14;

export default function PlannerPage() {
  const { can } = useAuth();
  const perms = { edit: can("campaign:configure"), approve: can("campaign:approve"), operate: can("campaign:start_stop") };
  const today = todayEAT();

  const [tab, setTab] = useState<Tab>("calendar");
  const [view, setView] = useState<CalendarView>("week");
  const [anchor, setAnchor] = useState(today);
  const [openOcc, setOpenOcc] = useState<Occurrence | null>(null);
  const [planId, setPlanId] = useState<number | null>(null);
  const [form, setForm] = useState<{ plan: CampaignPlan | null } | null>(null);
  const [duplicating, setDuplicating] = useState<CampaignPlan | null>(null);
  const [detailKey, setDetailKey] = useState(0);

  const range = rangeFor(view, anchor);
  const calendar = useResource(() => api.plannerCalendar(range.from, range.to), [range.from, range.to]);
  const upcoming = useResource(() => api.plannerCalendar(today, addDays(today, UPCOMING_DAYS - 1)), [today]);
  const plans = useResource(() => api.plans(), []);

  // Command palette: /planner?new=1 opens the create form; ?plan=ID opens a plan.
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    if (q.get("new") === "1" && perms.edit) {
      setTab("plans");
      setForm({ plan: null });
    }
    const p = Number(q.get("plan"));
    if (p) setPlanId(p);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openPlan = plans.data?.find((p) => p.id === planId);
  useBreadcrumbs(openPlan ? [{ label: openPlan.name }] : []);

  function refreshAll() {
    setDetailKey((k) => k + 1);
    plans.reload();
    calendar.reload();
    upcoming.reload();
  }

  const cap = useMemo(() => capacityMap(calendar.data), [calendar.data]);
  const dates = datesBetween(range.from, range.to);
  const occ = calendar.data?.occurrences ?? [];
  const hours = calendar.data?.campaign_hours ?? upcoming.data?.campaign_hours ?? null;

  const upcomingList = useMemo(
    () => sortOccurrences((upcoming.data?.occurrences ?? []).filter((o) => UPCOMING_STATUSES.includes(o.status))).slice(0, 10),
    [upcoming.data]
  );
  const rangeWarnings = occ.filter((o) => o.warnings.length || o.status === "BLOCKED").length;
  const overDays = (calendar.data?.capacity ?? []).filter(isOver);

  const title =
    view === "month" ? monthLabel(anchor) : view === "week" ? `${fmtDate(range.from)} – ${fmtDate(range.to)}` : fmtDate(anchor, { weekday: true });

  const planColumns: Column<CampaignPlan>[] = [
    {
      id: "name",
      header: "Plan",
      accessor: (p) => p.name,
      cell: (p) => (
        <button type="button" onClick={() => setPlanId(p.id)} className="focus-ring min-w-0 rounded text-left">
          <span className="block truncate font-medium text-ink hover:text-accent-ink">{p.name}</span>
          {p.description && <span className="block max-w-sm truncate text-[12px] text-ink-faint">{p.description}</span>}
        </button>
      ),
    },
    { id: "status", header: "Status", accessor: (p) => p.status, cell: (p) => <Badge dot>{p.status}</Badge> },
    { id: "approval", header: "Approval", accessor: (p) => p.approval.status, cell: approvalBadge },
    { id: "recurrence", header: "Recurrence", accessor: (p) => p.recurrence, cell: (p) => RECURRENCE_LABEL[p.recurrence] },
    {
      id: "period",
      header: "Period",
      accessor: (p) => p.start_date,
      cell: (p) => (
        <span className="text-ink-muted">
          {fmtDate(p.start_date)} – {p.end_date ? fmtDate(p.end_date) : "open"}
        </span>
      ),
    },
    { id: "entries", header: "Entries", accessor: (p) => p.entry_count, align: "right" },
    { id: "updated", header: "Updated", accessor: (p) => p.updated_at, cell: (p) => <span className="text-ink-muted">{fmtDateTime(p.updated_at)}</span>, defaultHidden: true },
    {
      id: "open",
      header: <span className="sr-only">Open</span>,
      menuLabel: "Open",
      hideable: false,
      align: "right",
      cell: (p) => (
        <Button size="sm" variant="ghost" onClick={() => setPlanId(p.id)} aria-label={`Open plan ${p.name}`}>
          Open
        </Button>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        eyebrow="Campaigns"
        title="Planner"
        description="Plan when each campaign executes: recurring plans, daily windows and capacity across the calendar."
        meta={
          hours && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1 text-ink-muted">
              <Clock className="h-3.5 w-3.5" aria-hidden="true" />
              Campaign hours {hours.opens}–{hours.closes} · {hours.timezone}
            </span>
          )
        }
        action={
          perms.edit && (
            <Button icon={<Plus />} onClick={() => setForm({ plan: null })}>
              New plan
            </Button>
          )
        }
      />

      <Alert tone="info" className="mb-5">
        Every execution window must lie within the mandatory campaign hours,{" "}
        <b>
          {hours?.opens ?? "08:00"}–{hours?.closes ?? "18:30"} EAT
        </b>
        , every day. Nothing is dispatched to customers outside them.
      </Alert>

      <Tabs<Tab>
        idBase="planner"
        aria-label="Planner sections"
        className="mb-5"
        value={tab}
        onChange={setTab}
        items={[
          { key: "calendar", label: "Calendar", icon: <CalendarDays /> },
          { key: "plans", label: "Plans", icon: <ListChecks />, count: plans.data?.length ?? null },
        ]}
      />

      {tab === "calendar" && (
        <TabPanel idBase="planner" tabKey="calendar">
          <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_320px]">
            <Card padded={false} className="min-w-0">
              <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3 sm:px-5">
                <div className="flex items-center gap-1">
                  <Button size="icon-sm" variant="outline" aria-label={`Previous ${view}`} onClick={() => setAnchor(shiftAnchor(view, anchor, -1))}>
                    <ChevronLeft className="h-4 w-4" />
                  </Button>
                  <Button size="icon-sm" variant="outline" aria-label={`Next ${view}`} onClick={() => setAnchor(shiftAnchor(view, anchor, 1))}>
                    <ChevronRight className="h-4 w-4" />
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setAnchor(today)} disabled={range.from <= today && today <= range.to}>
                    Today
                  </Button>
                </div>
                <h2 className="min-w-0 flex-1 truncate text-[15px] font-semibold tracking-tight text-ink" aria-live="polite">
                  {title}
                </h2>
                <Segmented<CalendarView>
                  aria-label="Calendar view"
                  size="sm"
                  value={view}
                  onChange={setView}
                  options={[
                    { value: "day", label: "Day", icon: <Rows3 /> },
                    { value: "week", label: "Week", icon: <CalendarRange /> },
                    { value: "month", label: "Month", icon: <CalendarDays /> },
                  ]}
                />
              </div>

              <div className="p-4 sm:p-5">
                {calendar.error && !calendar.data ? (
                  <ErrorState error={calendar.error} moduleName="Planner" onRetry={calendar.reload} />
                ) : !calendar.data ? (
                  <SkeletonRows rows={6} className="p-0" />
                ) : (
                  <>
                    {(overDays.length > 0 || rangeWarnings > 0) && (
                      <Alert tone="warning" className="mb-4">
                        {overDays.length > 0 && (
                          <span className="block">
                            Planned messages exceed daily capacity on {overDays.length} day{overDays.length === 1 ? "" : "s"}:{" "}
                            {overDays.map((d) => fmtDate(d.date)).join(", ")}.
                          </span>
                        )}
                        {rangeWarnings > 0 && (
                          <span className="block">
                            {rangeWarnings} occurrence{rangeWarnings === 1 ? " has" : "s have"} conflicts or warnings. Open them for details.
                          </span>
                        )}
                      </Alert>
                    )}
                    {view === "day" && (
                      <AgendaList dates={dates} occurrences={occ} capacity={cap} onOpen={setOpenOcc} emptyLabel="Nothing planned on this day." />
                    )}
                    {view === "week" && (
                      <>
                        <div className="hidden overflow-x-auto lg:block">
                          <WeekGrid dates={dates} occurrences={occ} capacity={cap} onOpen={setOpenOcc} />
                        </div>
                        <div className="lg:hidden">
                          <AgendaList dates={dates} occurrences={occ} capacity={cap} onOpen={setOpenOcc} emptyLabel="Nothing planned this week." />
                        </div>
                      </>
                    )}
                    {view === "month" && (
                      <>
                        <div className="hidden md:block">
                          <MonthGrid
                            dates={dates}
                            month={anchor}
                            occurrences={occ}
                            capacity={cap}
                            onOpen={setOpenOcc}
                            onPickDay={(d) => {
                              setAnchor(d);
                              setView("day");
                            }}
                          />
                        </div>
                        <div className="md:hidden">
                          <AgendaList
                            dates={dates.filter((d) => d.slice(0, 7) === anchor.slice(0, 7))}
                            occurrences={occ}
                            capacity={cap}
                            onOpen={setOpenOcc}
                            emptyLabel="Nothing planned this month."
                          />
                        </div>
                      </>
                    )}
                  </>
                )}
              </div>
            </Card>

            <div className="space-y-5">
              <div className="grid grid-cols-2 gap-3 xl:grid-cols-1">
                <StatTile
                  label="Occurrences in view"
                  value={calendar.data ? occ.length.toLocaleString() : "—"}
                  hint={calendar.data ? `${fmtDate(range.from)} – ${fmtDate(range.to)}` : undefined}
                  size="sm"
                />
                <StatTile
                  label="With warnings"
                  value={calendar.data ? rangeWarnings.toLocaleString() : "—"}
                  tone={rangeWarnings > 0 ? "warning" : "default"}
                  hint={calendar.data ? `${overDays.length} day${overDays.length === 1 ? "" : "s"} over capacity` : undefined}
                  size="sm"
                />
              </div>

              <Card>
                <CardHeader title="Upcoming executions" description={`Next ${UPCOMING_DAYS} days`} className="mb-4" />
                {upcoming.error && !upcoming.data ? (
                  <ErrorState compact error={upcoming.error} moduleName="Planner" onRetry={upcoming.reload} />
                ) : !upcoming.data ? (
                  <SkeletonRows rows={4} className="p-0" />
                ) : upcomingList.length === 0 ? (
                  <EmptyState compact icon={<CalendarDays />} title="Nothing upcoming" description="No planned executions in the next two weeks." />
                ) : (
                  <ol className="space-y-3">
                    {upcomingList.map((o, i) => (
                      <li key={i}>
                        <p className={cn("mb-1 text-[11.5px] font-medium", o.date === today ? "text-accent-ink" : "text-ink-faint")}>
                          {o.date === today ? "Today" : fmtDate(o.date, { weekday: true })} · {hhmm(o.window_start)}
                        </p>
                        <OccurrenceChip o={o} onOpen={setOpenOcc} />
                      </li>
                    ))}
                  </ol>
                )}
              </Card>
            </div>
          </div>
        </TabPanel>
      )}

      {tab === "plans" && (
        <TabPanel idBase="planner" tabKey="plans">
          <Card padded={false}>
            {plans.error && !plans.data ? (
              <ErrorState error={plans.error} moduleName="Planner" onRetry={plans.reload} />
            ) : (
              <DataTable
                id="planner-plans"
                data={plans.data}
                loading={plans.loading}
                columns={planColumns}
                rowKey={(p) => p.id}
                searchPlaceholder="Search plans…"
                initialSort={{ id: "updated", desc: true }}
                filters={[
                  {
                    id: "status",
                    label: "Status",
                    options: ["DRAFT", "APPROVED", "ACTIVE", "PAUSED", "CANCELLED", "COMPLETED"].map((s) => ({ value: s, label: s.charAt(0) + s.slice(1).toLowerCase() })),
                  },
                  {
                    id: "approval",
                    label: "Approval",
                    options: [
                      { value: "APPROVED", label: "Approved" },
                      { value: "INVALIDATED", label: "Invalidated" },
                      { value: "NONE", label: "Not approved" },
                    ],
                  },
                ]}
                empty={
                  <EmptyState
                    icon={<ListChecks />}
                    title="No plans yet"
                    description="Create a plan to schedule recurring campaign executions within the campaign hours."
                  />
                }
              />
            )}
          </Card>
          {(plans.data ?? []).some((p) => p.approval.status === "INVALIDATED") && (
            <p className="mt-3 flex items-center gap-1.5 text-[12.5px] text-warning-ink">
              <AlertTriangle className="h-4 w-4" aria-hidden="true" /> Plans with an invalidated approval do not execute until approved again.
            </p>
          )}
        </TabPanel>
      )}

      <OccurrenceDrawer o={openOcc} onClose={() => setOpenOcc(null)} />

      <PlanDetailDrawer
        planId={planId}
        refreshKey={detailKey}
        perms={perms}
        onClose={() => setPlanId(null)}
        onChanged={refreshAll}
        onEdit={(p) => setForm({ plan: p })}
        onDuplicate={setDuplicating}
        onOpenOccurrence={setOpenOcc}
      />

      <PlanFormDialog
        open={!!form}
        plan={form?.plan}
        onClose={() => setForm(null)}
        onSaved={(p) => {
          setForm(null);
          refreshAll();
          setPlanId(p.id);
        }}
      />

      <DuplicatePlanDialog
        plan={duplicating}
        onClose={() => setDuplicating(null)}
        onDone={(p) => {
          setDuplicating(null);
          refreshAll();
          setPlanId(p.id);
        }}
      />
    </>
  );
}
