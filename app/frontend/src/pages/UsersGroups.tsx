import { selectPowerUsers } from "../utils/powerUsers";
import { useState, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import {
  BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer,
  Cell, LabelList,
} from "recharts";
import { useUsersGroupsBundle } from "@/hooks/useBillingData";
import { KPITrendModal } from "@/components/KPITrendModal";
import { KPICard } from "@/components/ui/KPICard";

function InfoTooltip({ text }: { text: string }) {
  const [show, setShow] = useState(false);
  return (
    <span className="relative inline-flex items-center ml-1">
      <button
        onMouseEnter={() => setShow(true)}
        onMouseLeave={() => setShow(false)}
        className="text-gray-500 hover:text-gray-600"
        aria-label="More info"
      >
        <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
        </svg>
      </button>
      {show && (
        <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 z-50 w-56 rounded-lg bg-gray-900 px-3 py-2 text-xs text-white shadow-lg">
          {text}
          <div className="absolute top-full left-1/2 -translate-x-1/2 border-4 border-transparent border-t-gray-900" />
        </div>
      )}
    </span>
  );
}
import type { UserSpend } from "@/hooks/useBillingData";
import type { DateRange } from "@/types/billing";
import { formatIdentity, isServicePrincipal, useSpNameMap } from "@/utils/identity";
import { C } from "@/theme";
import { PageHero, InfoPanel } from "@/components/brand";

const COLORS = [C.s2, C.s5, C.s3, C.s3, C.s4, C.s5, C.s1, C.lava, C.slate, C.s5];

const PRODUCT_COLORS: Record<string, string> = {
  "ETL - Batch": C.s2,
  "ETL - Streaming": C.s5,
  "Interactive": C.s3,
  "SQL": C.s3,
  "Serverless": C.s4,
  "Model Serving": C.s5,
  "Fine-Tuning": C.s1,
  "AI Search": C.lava,
  "AI Functions": C.lava,
  "Other": C.slate,
};

function fmt(n: number) {
  if (n >= 1_000_000) return `$${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `$${(n / 1_000).toFixed(1)}K`;
  return `$${n.toFixed(2)}`;
}

function formatNumber(n: number) {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toLocaleString("en-US", { maximumFractionDigits: 0 });
}


// ── User Detail Modal ─────────────────────────────────────────────────────────

function UserDetailModal({ user, onClose }: { user: UserSpend; onClose: () => void }) {
  const spNameMap = useSpNameMap();
  const [detail, setDetail] = useState<{ permission_grants: { type: string; value: string }[] } | null>(null);
  useEffect(() => {
    fetch(`/api/users-groups/user-detail/${encodeURIComponent(user.user_email)}`)
      .then(r => r.json())
      .then(d => setDetail(d))
      .catch(() => {});
  }, [user.user_email]);

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <div className="w-full max-w-lg rounded-xl bg-white shadow-2xl overflow-hidden" onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between px-6 py-4 border-b border-gray-200">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h3 className="font-semibold text-gray-900 text-sm truncate max-w-75">{formatIdentity(user.user_email, spNameMap)}</h3>
            </div>
            <p className="text-xs text-gray-500 mt-0.5">{user.active_days} active days · {user.workspace_count} workspace{user.workspace_count !== 1 ? "s" : ""}</p>
          </div>
          <button onClick={onClose} className="ml-4 shrink-0 rounded-lg p-1.5 hover:bg-gray-100 text-gray-500">
            <svg className="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /></svg>
          </button>
        </div>
        <div className="p-6 space-y-5 max-h-[70vh] overflow-y-auto">
          <div className="grid grid-cols-2 gap-3">
            <div className="rounded-lg border border-gray-100 bg-gray-50 p-3">
              <p className="text-xs text-gray-500">Total spend</p>
              <p className="text-lg font-bold text-gray-900">{fmt(user.total_spend)}</p>
            </div>
            <div className="rounded-lg border border-gray-100 bg-gray-50 p-3">
              <p className="text-xs text-gray-500">Share of total</p>
              <p className="text-lg font-bold text-gray-900">{(user.percentage ?? 0).toFixed(1)}%</p>
            </div>
            <div className="rounded-lg border border-gray-100 bg-gray-50 p-3">
              <p className="text-xs text-gray-500">Total DBUs</p>
              <p className="text-lg font-bold text-gray-900">{(user.total_dbus ?? 0).toFixed(0)}</p>
              <p className="text-xs text-gray-500 mt-0.5">{fmt(user.total_spend)} spend</p>
            </div>
            <div className="rounded-lg border border-gray-100 bg-gray-50 p-3">
              <p className="text-xs text-gray-500">Primary product</p>
              <p className="text-sm font-semibold text-gray-900 mt-1">{user.primary_product}</p>
            </div>
          </div>

          {user.products.length > 0 && (
            <div>
              <h4 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-3">Spend by product</h4>
              <div className="space-y-2">
                {user.products.sort((a, b) => b.spend - a.spend).map(p => {
                  const pct = user.total_spend > 0 ? (p.spend / user.total_spend) * 100 : 0;
                  return (
                    <div key={p.product}>
                      <div className="flex justify-between text-xs mb-1">
                        <span className="text-gray-600">{p.product}</span>
                        <span className="font-medium text-gray-800">{fmt(p.spend)}</span>
                      </div>
                      <div className="h-1.5 w-full rounded-full bg-gray-100">
                        <div className="h-1.5 rounded-full" style={{ width: `${pct}%`, backgroundColor: PRODUCT_COLORS[p.product] || C.muted }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Permission grants */}
          {detail?.permission_grants && detail.permission_grants.length > 0 && (
            <div>
              <h4 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-3">Permission grants</h4>
              <div className="flex flex-wrap gap-1.5">
                {detail.permission_grants.map((pg, i) => (
                  <span key={i} className="inline-flex rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-700">{pg.value}</span>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body
  );
}


// ── Product Drill-down ────────────────────────────────────────────────────────

function ProductDrilldown({ topUsers }: { topUsers: UserSpend[] }) {
  const spNameMap = useSpNameMap();
  const [selectedProduct, setSelectedProduct] = useState<string | null>(null);

  const productTotals: Record<string, number> = {};
  topUsers.forEach(u => u.products.forEach(p => {
    productTotals[p.product] = (productTotals[p.product] || 0) + p.spend;
  }));
  const sorted = Object.entries(productTotals).sort((a, b) => b[1] - a[1]);
  const total = sorted.reduce((s, [, v]) => s + v, 0);

  // Top 5 users for the selected product
  const top5 = selectedProduct
    ? topUsers
        .map(u => ({ email: u.user_email, spend: u.products.find(p => p.product === selectedProduct)?.spend ?? 0 }))
        .filter(u => u.spend > 0)
        .sort((a, b) => b.spend - a.spend)
        .slice(0, 5)
    : [];

  return (
    <div className="rounded-lg bg-white p-6 border " style={{ borderColor: C.hairline }}>
      <div className="mb-4 flex items-center justify-between">
        <h3 className="text-lg font-medium text-gray-900">User Spend by Product</h3>
        <span className="text-xs font-medium" style={{ color: C.lava }}>Click a row to drill down ↓</span>
      </div>
      <div className="space-y-2.5">
        {sorted.map(([product, spend]) => {
          const pct = total > 0 ? (spend / total) * 100 : 0;
          const isSelected = selectedProduct === product;
          return (
            <div key={product}>
              <button
                className="w-full text-left group"
                onClick={() => setSelectedProduct(isSelected ? null : product)}
              >
                <div className="flex justify-between text-xs mb-1">
                  <span className={`font-medium ${isSelected ? 'text-lava' : 'text-gray-600 group-hover:text-gray-900'}`}>
                    {product}
                    <span className="ml-1 text-gray-500 text-[10px]">{isSelected ? '▲' : '▼'}</span>
                  </span>
                  <span className="font-medium text-gray-800">{fmt(spend)} <span className="text-gray-500">({pct.toFixed(1)}%)</span></span>
                </div>
                <div className="h-2 w-full rounded-full bg-gray-100">
                  <div className="h-2 rounded-full transition-all" style={{ width: `${pct}%`, backgroundColor: isSelected ? C.lava : (PRODUCT_COLORS[product] || C.muted) }} />
                </div>
              </button>
              {isSelected && top5.length > 0 && (
                <div className="mt-2 mb-1 ml-2 rounded-lg border border-gray-100 bg-gray-50 p-3">
                  <p className="text-[10px] font-semibold uppercase tracking-wide text-gray-500 mb-2">Top users — {product}</p>
                  <div className="space-y-1.5">
                    {top5.map((u, i) => (
                      <div key={u.email} className="flex items-center justify-between text-xs">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="text-gray-500 w-3 shrink-0">{i + 1}.</span>
                          <span className="text-gray-700 truncate">{formatIdentity(u.email, spNameMap)}</span>
                        </div>
                        <span className="ml-3 font-medium text-gray-800 shrink-0">{fmt(u.spend)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}


// ── Main page ─────────────────────────────────────────────────────────────────

interface Props {
  startDate: string;
  endDate: string;
  dateRange: DateRange;
  anonymizeUsers?: boolean;
  canDrillIntoUsers?: boolean;
  workspaceIds?: string[];
  workspaceNameMap?: Record<string, string>;
}

const PAGE_SIZE = 10;

export default function UsersGroups({ startDate, endDate, dateRange, anonymizeUsers = false, canDrillIntoUsers = false, workspaceIds, workspaceNameMap }: Props) {
  const spNameMap = useSpNameMap();
  const [selectedUser, setSelectedUser] = useState<UserSpend | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState<Array<"users" | "sps">>(["users", "sps"]);
  const [typeFilterOpen, setTypeFilterOpen] = useState(false);
  const typeFilterRef = useRef<HTMLDivElement>(null);
  const [page, setPage] = useState(0);
  const [productFilter, setProductFilter] = useState<string[]>([]);
  const productFilterInitialized = useRef(false);
  const [productFilterOpen, setProductFilterOpen] = useState(false);
  const productFilterRef = useRef<HTMLDivElement>(null);
  const [selectedKPI, setSelectedKPI] = useState<{kpi: string; label: string; variant?: "billing" | "platform"} | null>(null);
  const [infoMinimized, setInfoMinimized] = useState(() => {
    if (typeof window !== "undefined") return localStorage.getItem("cost-obs-minimize-users-info") === "true";
    return false;
  });
  const handleMinimizeToggle = (v: boolean) => {
    setInfoMinimized(v);
    if (v) localStorage.setItem("cost-obs-minimize-users-info", "true");
    else localStorage.removeItem("cost-obs-minimize-users-info");
  };

  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (typeFilterRef.current && !typeFilterRef.current.contains(e.target as Node)) {
        setTypeFilterOpen(false);
      }
      if (productFilterRef.current && !productFilterRef.current.contains(e.target as Node)) {
        setProductFilterOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, []);

  const { data, isLoading } = useUsersGroupsBundle(dateRange, workspaceIds);
  const summary = data?.summary;
  const topUsers = data?.top_users ?? [];
  const uniqueProducts = Array.from(new Set(topUsers.map(u => u.primary_product).filter(Boolean))).sort() as string[];

  useEffect(() => {
    if (productFilterInitialized.current) return;
    if (uniqueProducts.length > 0) {
      setProductFilter([...uniqueProducts]);
      productFilterInitialized.current = true;
    }
  }, [uniqueProducts]);

  const daysDiff = startDate && endDate
    ? Math.round((new Date(endDate).getTime() - new Date(startDate).getTime()) / (1000 * 60 * 60 * 24)) + 1
    : 30;
  const powerUsers = selectPowerUsers(topUsers, summary?.user_count);
  const powerUsersSpend = powerUsers.reduce((acc, u) => acc + (u.total_spend ?? 0), 0);

  // Stable anon index map: human users sorted by spend get User 1, User 2, …
  const anonMap = new Map<string, string>();
  if (anonymizeUsers) {
    let idx = 0;
    [...topUsers].sort((a, b) => b.total_spend - a.total_spend).forEach(u => {
      if (!isServicePrincipal(u.user_email)) {
        anonMap.set(u.user_email, `User ${idx + 1}`);
        idx++;
      }
    });
  }
  const displayUser = (email: string) =>
    anonymizeUsers && anonMap.has(email) ? anonMap.get(email)! : formatIdentity(email, spNameMap);

  const filtered = topUsers
    .filter(u => {
      if (searchQuery && !u.user_email.toLowerCase().includes(searchQuery.toLowerCase())) return false;
      const isSP = isServicePrincipal(u.user_email);
      const typeKey: "users" | "sps" = isSP ? "sps" : "users";
      if (!typeFilter.includes(typeKey)) return false;
      if (!productFilter.includes(u.primary_product)) return false;
      return true;
    })
    .sort((a, b) => b.total_spend - a.total_spend);

  const totalPages = Math.ceil(filtered.length / PAGE_SIZE);
  const paginated = filtered.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);

  // Bar chart — top 15 users (always from unfiltered top users)
  // Use raw email as the Recharts category key to avoid duplicate-key issues for SPs
  // Pre-format labels so Recharts category axis shows abbreviated SP names directly
  const seenLabels = new Set<string>();
  const barData = topUsers.slice(0, 15).map(u => {
    let label = displayUser(u.user_email);
    if (seenLabels.has(label)) {
      let n = 2;
      while (seenLabels.has(`${label} (${n})`)) n++;
      label = `${label} (${n})`;
    }
    seenLabels.add(label);
    return { user: label, rawEmail: u.user_email, spend: u.total_spend };
  });

  if (isLoading) {
    return (
      <div className="flex h-64 flex-col items-center justify-center gap-3">
        <div className="h-12 w-12 animate-spin rounded-full border-4 border-gray-200" style={{ borderTopColor: C.lava }} />
        <p className="text-sm text-gray-500">Loading user spend data…</p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <InfoPanel
        title="Users tab methodology"
        minimized={infoMinimized}
        onToggle={handleMinimizeToggle}
        minimizeLabel="Don't show again"
      >
        <ul className="list-inside list-disc space-y-1">
          <li><strong>Attribution model</strong>: Spend is attributed via <code>identity_metadata.run_as</code> in <code>system.billing.usage</code>, which identifies the user or service principal that triggered the workload.</li>
          <li><strong>Service principals</strong>: Jobs and automated pipelines run as service principals. High automated spend is normal; focus on human spend for personal cost governance.</li>
          <li><strong>Active users</strong>: Distinct identities with any DBU spend in the period, not just SQL query users.</li>
          <li><strong>Cost governance</strong>: Set user spend alerts to notify individuals or managers when spend exceeds a threshold.</li>
          <li><strong>Reducing costs</strong>: Review top spenders for long running interactive clusters, idle warehouses, or redundant notebook sessions.</li>
        </ul>
      </InfoPanel>

      {/* Header */}
      <PageHero
        icon={
          <svg fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z" />
          </svg>
        }
        title="Users"
        subtitle="User spend attribution and top consumers by product"
        dateRange={dateRange}
        workspaceScope={workspaceIds && workspaceIds.length > 0
          ? workspaceIds.length === 1
            ? (workspaceNameMap?.[workspaceIds[0]] || workspaceIds[0])
            : `${workspaceIds.length} workspaces`
          : undefined}
      />

      {<>
      {/* Summary Cards */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <KPICard
          title="Unique Active Users"
          value={summary?.user_count?.toLocaleString() ?? "—"}
          subtitle={`across ${summary?.workspace_count ?? "—"} workspaces`}
          infoText="Distinct users (humans and service principals) with any DBU spend in the selected date range, across all products."
          onActivate={startDate && endDate ? () => setSelectedKPI({kpi: "total_users", label: "Daily Unique Active Users", variant: "platform"}) : undefined}
          icon={
            <svg className="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" /></svg>
          }
        />
        <KPICard
          title="User Spend"
          value={summary ? fmt(summary.avg_spend_per_user) : "—"}
          subtitle={`Per-user spend over ${daysDiff} days`}
          infoText="Total list-price spend in the date range divided by the number of distinct active users. Includes all products."
          onActivate={startDate && endDate ? () => setSelectedKPI({kpi: "avg_spend_per_user", label: "Daily Per-User Spend"}) : undefined}
          icon={
            <svg className="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" /></svg>
          }
        />
        <KPICard
          title="Power Users"
          value={powerUsers.length}
          subtitle={`${fmt(powerUsersSpend)} spend over ${daysDiff} days`}
          infoText="The top 10% of users ranked by spend in the selected period (at least one user)."
          onActivate={startDate && endDate ? () => setSelectedKPI({kpi: "power_user_spend", label: "Power User Daily Spend"}) : undefined}
          icon={
            <svg className="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 3v4M3 5h4M6 17v4m-2-2h4m5-16l2.286 6.857L21 12l-5.714 2.143L13 21l-2.286-6.857L5 12l5.714-2.143L13 3z" /></svg>
          }
        />
        <KPICard
          title="User Spend Growth"
          value={
            summary?.spend_growth_pct != null
              ? `${summary.spend_growth_pct >= 0 ? "+" : ""}${summary.spend_growth_pct}%`
              : "—"
          }
          subtitle={`${summary?.user_count?.toLocaleString() ?? "—"} total users · ${daysDiff} days`}
          infoText="Compares total user spend in the first half of the selected date range to the second half. Positive = spend increased over the period."
          valueClassName={
            summary?.spend_growth_pct != null
              ? summary.spend_growth_pct >= 0 ? "text-red-600" : "text-green-600"
              : ""
          }
          onActivate={startDate && endDate ? () => setSelectedKPI({kpi: "user_spend", label: "Daily User Spend"}) : undefined}
          icon={
            <svg className="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 7h8m0 0v8m0-8l-8 8-4-4-6 6" /></svg>
          }
        />
      </div>

      {selectedKPI && startDate && endDate && (
        <KPITrendModal
          variant={selectedKPI.variant ?? "billing"}
          kpi={selectedKPI.kpi}
          kpiLabel={selectedKPI.label}
          isOpen={!!selectedKPI}
          onClose={() => setSelectedKPI(null)}
          startDate={startDate}
          endDate={endDate}
          workspaceIds={workspaceIds}
        />
      )}

      {/* Charts row */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Top users bar chart */}
        <div className="rounded-lg bg-white p-6 border " style={{ borderColor: C.hairline }}>
          <div className="mb-4 flex items-center justify-between">
            <h3 className="text-lg font-medium text-gray-900">Top Users by Spend</h3>
            {canDrillIntoUsers && <span className="text-xs font-medium" style={{ color: C.lava }}>Click a bar to drill down ↓</span>}
          </div>
          <ResponsiveContainer width="100%" height={320}>
            <BarChart data={barData} layout="vertical" margin={{ left: 8, right: 24, top: 0, bottom: 0 }}>
              <XAxis type="number" tickFormatter={v => fmt(v)} stroke={C.muted} fontSize={12} tickMargin={8} />
              <YAxis type="category" dataKey="user" width={140} stroke={C.muted} fontSize={12} tickMargin={8} interval={0} />
              <Tooltip formatter={(v: number | undefined) => fmt(v ?? 0)} />
              <Bar dataKey="spend" radius={[0, 4, 4, 0]} isAnimationActive={false} onClick={canDrillIntoUsers ? (d: unknown) => {
                const rawEmail = (d as { rawEmail?: string }).rawEmail;
                const u = topUsers.find(u => u.user_email === rawEmail);
                if (u) setSelectedUser(u);
              } : undefined} style={canDrillIntoUsers ? { cursor: "pointer" } : undefined}>
                {barData.map((_, i) => (
                  <Cell key={i} fill={COLORS[i % COLORS.length]} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>

        {/* Spend by product */}
        <ProductDrilldown topUsers={topUsers} />
      </div>

      {/* User growth charts — always last 6 months */}
      {data?.user_growth && data.user_growth.length > 1 && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <div className="rounded-lg bg-white p-6 border " style={{ borderColor: C.hairline }}>
            <h3 className="text-lg font-medium text-gray-900 mb-1 flex items-center">
              Monthly Active Users
              <InfoTooltip text="Distinct users (humans + service principals) with any DBU spend in that calendar month. Always shows the last 6 months regardless of the date filter above." />
            </h3>
            <p className="text-xs text-gray-500 mb-4">Last 6 months</p>
            <ResponsiveContainer width="100%" height={300}>
              <BarChart data={data!.user_growth} margin={{ left: 0, right: 16, top: 20, bottom: 0 }}>
                <XAxis dataKey="month" stroke={C.muted} fontSize={12} tickMargin={8} tickFormatter={m => { const months = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]; const parts = m.split("-"); return months[parseInt(parts[1], 10) - 1] || m; }} />
                <YAxis stroke={C.muted} fontSize={12} tickMargin={4} allowDecimals={false} />
                <Tooltip labelFormatter={l => String(l)} />
                <Bar dataKey="active_users" name="Active users" fill={C.lava} radius={[4, 4, 0, 0]} isAnimationActive={false}>
                  <LabelList dataKey="active_users" position="top" style={{ fontSize: 10, fill: C.slate }} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="rounded-lg bg-white p-6 border " style={{ borderColor: C.hairline }}>
            <h3 className="text-lg font-medium text-gray-900 mb-1 flex items-center">
              Monthly User Growth
              <InfoTooltip text="Counts distinct users whose earliest recorded DBU spend falls within each calendar month — i.e., users appearing for the first time that month. Always shows the last 6 months regardless of the date filter above." />
            </h3>
            <p className="text-xs text-gray-500 mb-4">New users appearing for the first time each month — last 6 months</p>
            <ResponsiveContainer width="100%" height={300}>
              <BarChart data={data!.user_growth} margin={{ left: 0, right: 16, top: 20, bottom: 0 }}>
                <XAxis dataKey="month" stroke={C.muted} fontSize={12} tickMargin={8} tickFormatter={m => { const months = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]; const parts = m.split("-"); return months[parseInt(parts[1], 10) - 1] || m; }} />
                <YAxis stroke={C.muted} fontSize={12} tickMargin={4} allowDecimals={false} />
                <Tooltip labelFormatter={l => String(l)} />
                <Bar dataKey="new_users" name="New users" fill={C.s2} radius={[4, 4, 0, 0]} isAnimationActive={false}>
                  <LabelList dataKey="new_users" position="top" style={{ fontSize: 10, fill: C.slate }} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      )}

      {/* User table */}
      <div className="rounded-xl border border-gray-200 bg-white ">
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4 border-b border-gray-100">
          <h2 className="text-base font-semibold text-gray-900">User Leaderboard</h2>
          <div className="flex flex-wrap items-center gap-2">
            {/* Type filter */}
            <div className="relative" ref={typeFilterRef}>
              <button
                onClick={() => setTypeFilterOpen(o => !o)}
                className={`flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors ${typeFilter.length > 0 && typeFilter.length < 2 ? "border-lava text-lava" : "border-gray-300 text-gray-700 hover:bg-gray-50"}`}
              >
                {typeFilter.length === 0
                  ? "Type"
                  : typeFilter.length === 2
                  ? "Type"
                  : typeFilter[0] === "users"
                  ? "Users"
                  : "Service Principals"}
                <svg className={`h-3 w-3 transition-transform ${typeFilterOpen ? "rotate-180" : ""}`} fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" /></svg>
              </button>
              {typeFilterOpen && (
                <div className="absolute left-0 top-full z-[9999] mt-1 w-52 rounded-lg border border-gray-200 bg-white shadow-lg">
                  <div className="sticky top-0 flex items-center justify-between border-b border-gray-100 bg-white px-3 py-2">
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-gray-500">Type</span>
                    <div className="flex items-center gap-2 text-xs">
                      <button onClick={(e) => { e.stopPropagation(); setTypeFilter(["users", "sps"]); setPage(0); }} className="text-gray-500 hover:text-gray-800">All</button>
                      <span className="text-gray-300">·</span>
                      <button onClick={(e) => { e.stopPropagation(); setTypeFilter([]); setPage(0); }} className="text-gray-500 hover:text-gray-800">Clear</button>
                    </div>
                  </div>
                  {(["users", "sps"] as const).map(t => (
                    <button
                      key={t}
                      onClick={() => { setTypeFilter(prev => prev.includes(t) ? prev.filter(x => x !== t) : [...prev, t]); setPage(0); }}
                      className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-xs hover:bg-gray-50"
                    >
                      <div className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border ${typeFilter.includes(t) ? "border-orange-500 bg-orange-500" : "border-gray-300"}`}>
                        {typeFilter.includes(t) && <svg className="h-3 w-3 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" /></svg>}
                      </div>
                      <span className="text-gray-700">{t === "users" ? "Users" : "Service Principals"}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            {/* Product filter */}
            <div className="relative" ref={productFilterRef}>
              <button
                onClick={() => setProductFilterOpen(o => !o)}
                className={`flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors ${productFilter.length > 0 && productFilter.length < uniqueProducts.length ? "border-lava text-lava" : "border-gray-300 text-gray-700 hover:bg-gray-50"}`}
              >
                {productFilter.length === 0
                  ? "Product"
                  : productFilter.length === 1
                  ? productFilter[0]
                  : productFilter.length === uniqueProducts.length
                  ? "Product"
                  : `${productFilter.length} products`}
                <svg className={`h-3 w-3 transition-transform ${productFilterOpen ? "rotate-180" : ""}`} fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" /></svg>
              </button>
              {productFilterOpen && (
                <div className="absolute left-0 top-full z-[9999] mt-1 w-52 overflow-y-auto rounded-lg border border-gray-200 bg-white shadow-lg" style={{ maxHeight: 260 }}>
                  <div className="sticky top-0 flex items-center justify-between border-b border-gray-100 bg-white px-3 py-2">
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-gray-500">Product</span>
                    <div className="flex items-center gap-2 text-xs">
                      <button onClick={(e) => { e.stopPropagation(); setProductFilter([...uniqueProducts]); setPage(0); }} className="text-gray-500 hover:text-gray-800">All</button>
                      <span className="text-gray-300">·</span>
                      <button onClick={(e) => { e.stopPropagation(); setProductFilter([]); setPage(0); }} className="text-gray-500 hover:text-gray-800">Clear</button>
                    </div>
                  </div>
                  {uniqueProducts.map(p => (
                    <button
                      key={p}
                      onClick={() => { setProductFilter(prev => prev.includes(p) ? prev.filter(x => x !== p) : [...prev, p]); setPage(0); }}
                      className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-xs hover:bg-gray-50"
                    >
                      <div className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border ${productFilter.includes(p) ? "border-orange-500 bg-orange-500" : "border-gray-300"}`}>
                        {productFilter.includes(p) && <svg className="h-3 w-3 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" /></svg>}
                      </div>
                      <span className="truncate text-gray-700">{p}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <div className="relative w-44">
              <svg className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-500" fill="none" viewBox="0 0 24 24" strokeWidth={2} stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
              </svg>
              <input
                type="text"
                placeholder="Search users..."
                value={searchQuery}
                onChange={e => { setSearchQuery(e.target.value); setPage(0); }}
                className="w-full rounded-full border border-gray-200 bg-white py-1.5 pl-9 pr-4 text-xs placeholder:text-gray-400 focus:border-lava focus:outline-none focus:ring-1 focus:ring-lava"
              />
            </div>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-gray-100 bg-gray-50 text-xs text-gray-500">
                <th className="px-5 py-3 text-left font-medium">User</th>
                <th className="px-4 py-3 text-right font-medium">Share</th>
                <th className="px-4 py-3 text-right font-medium">Spend</th>
                <th className="px-4 py-3 text-right font-medium">DBUs</th>
                <th className="px-4 py-3 text-right font-medium">Active days</th>
                <th className="px-4 py-3 text-left font-medium">Primary product</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody>
              {paginated.map((u, i) => {
                const globalIdx = page * PAGE_SIZE + i;
                const sp = isServicePrincipal(u.user_email);
                return (
                  <tr key={u.user_email} className="border-b border-gray-50 hover:bg-gray-50 transition-colors">
                    <td className="px-5 py-3">
                      <div className="flex items-center gap-2.5">
                        <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-white text-xs font-semibold" style={{ backgroundColor: COLORS[globalIdx % COLORS.length] }}>
                          {sp ? "SP" : (anonymizeUsers ? (globalIdx + 1).toString() : u.user_email.charAt(0).toUpperCase())}
                        </div>
                        <div className="min-w-0">
                          <span className="text-gray-800 font-medium truncate max-w-55 block">{displayUser(u.user_email)}</span>
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="flex items-center justify-end gap-2">
                        <div className="w-16 h-1.5 rounded-full bg-gray-100">
                          <div className="h-1.5 rounded-full" style={{ width: `${Math.min(u.percentage, 100)}%`, backgroundColor: COLORS[globalIdx % COLORS.length] }} />
                        </div>
                        <span className="text-gray-500 text-xs w-10 text-right">{(u.percentage ?? 0).toFixed(1)}%</span>
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right text-gray-600">{fmt(u.total_spend)}</td>
                    <td className="px-4 py-3 text-right text-gray-600">{formatNumber(u.total_dbus ?? 0)}</td>
                    <td className="px-4 py-3 text-right text-gray-600">{u.active_days}</td>
                    <td className="px-4 py-3">
                      <span className="rounded-full px-2 py-0.5 text-xs font-medium bg-gray-100 text-gray-600">{u.primary_product}</span>
                    </td>
                    <td className="px-4 py-3">
                      {canDrillIntoUsers && <button onClick={() => setSelectedUser(u)} className="text-xs text-gray-500 hover:text-gray-700 underline">
                        Details
                      </button>}
                    </td>
                  </tr>
                );
              })}
              {filtered.length === 0 && (
                <tr>
                  <td colSpan={7} className="px-5 py-8 text-center text-sm text-gray-500">
                    {searchQuery || typeFilter.length < 2 || productFilter.length < uniqueProducts.length ? "No users match your filters." : "No user spend data found for this date range."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {filtered.length > 0 && (
          <div className="flex items-center justify-between px-5 py-3 border-t border-gray-100">
            <span className="text-xs text-gray-500">
              {filtered.length} result{filtered.length !== 1 ? "s" : ""}
            </span>
            {totalPages > 1 && (
              <div className="flex items-center gap-1">
                <button
                  onClick={() => setPage(p => Math.max(0, p - 1))}
                  disabled={page === 0}
                  className="rounded-lg border border-gray-200 px-2.5 py-1 text-xs text-gray-600 hover:bg-gray-50 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  ‹ Prev
                </button>
                <span className="px-2 text-xs text-gray-500">{page + 1} / {totalPages}</span>
                <button
                  onClick={() => setPage(p => Math.min(totalPages - 1, p + 1))}
                  disabled={page >= totalPages - 1}
                  className="rounded-lg border border-gray-200 px-2.5 py-1 text-xs text-gray-600 hover:bg-gray-50 disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  Next ›
                </button>
              </div>
            )}
          </div>
        )}
      </div>

      {selectedUser && (
        <UserDetailModal user={selectedUser} onClose={() => setSelectedUser(null)} />
      )}
      </>}
    </div>
  );
}
