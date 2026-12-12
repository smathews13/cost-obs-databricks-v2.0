import { useState } from "react";
import {
  AreaChart, Area, BarChart, Bar, XAxis, YAxis,
  CartesianGrid, Tooltip, ResponsiveContainer, Legend,
} from "recharts";
import { format, parseISO } from "date-fns";
import type {
  AIGatewayDashboardBundle,
  AIGatewayModelRow,
  AIGatewayRouteRow,
  AIGatewayTimeseriesRow,
  AIMLDashboardBundle,
  UnityGatewayInventory,
} from "@/types/billing";
import { formatCurrency } from "@/utils/formatters";
import { AIMLCostCenter } from "@/components/AIMLCostCenter";
import { PageHero, InfoPanel, SourceCapabilityNotice } from "@/components/brand";
import { KPICard } from "@/components/ui/KPICard";
import { C } from "@/theme";

// ── Number formatting helpers ─────────────────────────────────────────────────

function fmtTokens(n: number): string {
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(1)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

function fmtRequests(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

function fmtLatency(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.round(ms)}ms`;
}

// ── KPI card ──────────────────────────────────────────────────────────────────

function KpiCard({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return <KPICard title={label} value={value} subtitle={sub} />;
}

// ── Not-configured banner ─────────────────────────────────────────────────────

function NotConfiguredBanner({ message }: { message?: string }) {
  return (
    <div className="rounded-lg bg-white border p-8 flex flex-col items-center justify-center gap-3 text-center" style={{ borderColor: "#E5E5E5" }}>
      <div className="flex h-12 w-12 items-center justify-center rounded-full" style={{ background: "rgba(255,54,33,0.08)" }}>
        <svg className="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" style={{ color: "#FF3621" }}>
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
        </svg>
      </div>
      <h3 className="text-base font-semibold text-gray-900">Unity Gateway data not configured</h3>
      <p className="max-w-md text-sm text-gray-500">
        {message ?? (
          <>
            An account admin must create a derived table from <code className="bg-gray-100 px-1 rounded text-xs">system.ai_gateway.usage</code> and set{" "}
            <code className="bg-gray-100 px-1 rounded text-xs">AI_GATEWAY_USAGE_TABLE</code> in the app environment.
          </>
        )}
      </p>
      <a
        href="https://docs.databricks.com/aws/en/admin/system-tables/ai-gateway"
        target="_blank"
        rel="noopener noreferrer"
        className="mt-1 text-xs font-medium hover:underline"
        style={{ color: "#FF3621" }}
      >
        View setup documentation →
      </a>
    </div>
  );
}

// ── Model table ───────────────────────────────────────────────────────────────

function ModelTable({ rows }: { rows: AIGatewayModelRow[] }) {
  const total = rows.reduce((s, r) => s + r.request_count, 0);
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full">
        <thead className="bg-gray-50">
          <tr className="border-b border-gray-200">
            <th className="px-3 py-3 text-left text-xs font-medium uppercase tracking-wider text-gray-500">Model</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Requests</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Tokens</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Avg Latency</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Errors</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500" title="Gateway logs record tokens, not cost. Billed spend is in the Cost sub-tab.">Billed spend</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-100 bg-white">
          {rows.map((r, i) => {
            const sharePct = total > 0 ? (r.request_count / total * 100) : 0;
            return (
              <tr key={i} className="hover:bg-gray-50">
                <td className="px-3 py-3">
                  <div className="text-sm font-medium text-gray-900 max-w-[220px] truncate" title={r.model_name}>
                    {r.model_name || "(unknown)"}
                  </div>
                  <div className="mt-0.5 h-1 w-full rounded-full bg-gray-100">
                    <div className="h-1 rounded-full" style={{ width: `${sharePct}%`, background: "#FF3621" }} />
                  </div>
                </td>
                <td className="whitespace-nowrap px-3 py-3 text-right text-sm text-gray-900">
                  {fmtRequests(r.request_count)}
                  <span className="ml-1 text-xs text-gray-500">{sharePct.toFixed(0)}%</span>
                </td>
                <td className="whitespace-nowrap px-3 py-3 text-right text-sm text-gray-600">
                  {fmtTokens(r.total_tokens)}
                </td>
                <td className="whitespace-nowrap px-3 py-3 text-right text-sm text-gray-600">
                  {fmtLatency(r.avg_latency_ms)}
                </td>
                <td className="whitespace-nowrap px-3 py-3 text-right text-sm">
                  {r.error_count > 0 ? (
                    <span className="text-red-600 font-medium">{fmtRequests(r.error_count)}</span>
                  ) : (
                    <span className="text-gray-500">—</span>
                  )}
                </td>
                <td className="whitespace-nowrap px-3 py-3 text-right text-sm">
                  {r.cost_source === "unavailable" ? (
                    <span className="text-gray-500">—</span>
                  ) : (
                    <span className="text-gray-900">{formatCurrency(r.estimated_cost_usd ?? 0)}</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// ── Route table ───────────────────────────────────────────────────────────────

function CatalogPanel({ inventory }: { inventory?: UnityGatewayInventory }) {
  const models = inventory?.model_services ?? [];
  const mcps = inventory?.mcp_services ?? [];
  if (inventory && inventory.available === false) {
    return (
      <div className="rounded-lg bg-white border p-5 text-sm text-gray-500" style={{ borderColor: "#E5E5E5" }}>
        Unity Gateway catalog is unavailable{inventory.error ? `: ${inventory.error}` : "."}
      </div>
    );
  }
  if (models.length === 0 && mcps.length === 0) {
    return (
      <div className="rounded-lg bg-white border p-5 text-sm text-gray-500" style={{ borderColor: "#E5E5E5" }}>
        No model or MCP services were visible to this app identity. Grant EXECUTE on the services you want listed.
      </div>
    );
  }
  const rows = [
    ...models.map((s) => ({ ...s, kindLabel: "Model service" })),
    ...mcps.map((s) => ({ ...s, kindLabel: "MCP service" })),
  ];
  return (
    <div className="rounded-lg bg-white border p-5" style={{ borderColor: "#E5E5E5" }}>
      <h3 className="mb-3 text-sm font-semibold text-gray-700">Unity Gateway catalog</h3>
      <div className="overflow-x-auto">
        <table className="min-w-full">
          <thead className="bg-gray-50">
            <tr className="border-b border-gray-200">
              <th className="px-3 py-2.5 text-left text-xs font-medium uppercase tracking-wider text-gray-500">Name</th>
              <th className="px-3 py-2.5 text-left text-xs font-medium uppercase tracking-wider text-gray-500">Kind</th>
              <th className="px-3 py-2.5 text-left text-xs font-medium uppercase tracking-wider text-gray-500">Destinations</th>
              <th className="px-3 py-2.5 text-left text-xs font-medium uppercase tracking-wider text-gray-500">Owner</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <tr key={`${s.kind}-${s.name}`} className="border-b border-gray-100 last:border-0">
                <td className="px-3 py-2.5">
                  <div className="text-sm font-medium text-gray-900">{s.name}</div>
                  {s.comment && <div className="text-xs text-gray-500">{s.comment}</div>}
                </td>
                <td className="px-3 py-2.5 text-sm text-gray-700">{s.kindLabel}</td>
                <td className="px-3 py-2.5 text-xs text-gray-600">{s.destinations.join(", ") || "—"}</td>
                <td className="px-3 py-2.5 text-xs text-gray-500">{s.owner || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function RouteTable({ rows }: { rows: AIGatewayRouteRow[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full">
        <thead className="bg-gray-50">
          <tr className="border-b border-gray-200">
            <th className="px-3 py-3 text-left text-xs font-medium uppercase tracking-wider text-gray-500">Service</th>
            <th className="px-3 py-3 text-left text-xs font-medium uppercase tracking-wider text-gray-500">Model</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Requests</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Tokens</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Avg Latency</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500" title="Gateway logs record tokens, not cost. Billed spend is in the Cost sub-tab.">Billed spend</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-100 bg-white">
          {rows.map((r, i) => (
            <tr key={i} className="hover:bg-gray-50">
              <td className="px-3 py-3 text-sm font-medium text-gray-900 max-w-[180px] truncate" title={r.route_name}>
                {r.route_name}
              </td>
              <td className="px-3 py-3 text-sm text-gray-600 max-w-[160px] truncate" title={r.model_name}>
                {r.model_name}
              </td>
              <td className="whitespace-nowrap px-3 py-3 text-right text-sm text-gray-900">
                {fmtRequests(r.request_count)}
              </td>
              <td className="whitespace-nowrap px-3 py-3 text-right text-sm text-gray-600">
                {fmtTokens(r.total_tokens)}
              </td>
              <td className="whitespace-nowrap px-3 py-3 text-right text-sm text-gray-600">
                {fmtLatency(r.avg_latency_ms)}
              </td>
              <td className="whitespace-nowrap px-3 py-3 text-right text-sm">
                {r.cost_source === "unavailable" ? (
                  <span className="text-gray-500">—</span>
                ) : (
                  <span className="text-gray-900">{formatCurrency(r.estimated_cost_usd ?? 0)}</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ── Timeseries chart ──────────────────────────────────────────────────────────

function TimeseriesChart({ rows }: { rows: AIGatewayTimeseriesRow[] }) {
  // Aggregate by date across all models for the area chart
  const byDate = new Map<string, { requests: number; tokens: number }>();
  for (const r of rows) {
    const d = r.usage_date;
    const cur = byDate.get(d) ?? { requests: 0, tokens: 0 };
    byDate.set(d, {
      requests: cur.requests + r.request_count,
      tokens: cur.tokens + r.total_tokens,
    });
  }
  const chartData = Array.from(byDate.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, vals]) => ({
      date,
      label: format(parseISO(date), "MMM d"),
      requests: vals.requests,
      tokens_k: Math.round(vals.tokens / 1000),
    }));

  return (
    <ResponsiveContainer width="100%" height={220}>
      <AreaChart data={chartData} margin={{ top: 4, right: 16, left: 0, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#f0f0f0" />
        <XAxis dataKey="label" tick={{ fontSize: 11 }} interval="preserveStartEnd" />
        <YAxis yAxisId="req" tick={{ fontSize: 11 }} tickFormatter={fmtRequests} />
        <YAxis yAxisId="tok" orientation="right" tick={{ fontSize: 11 }} tickFormatter={v => `${v}K`} />
        <Tooltip
          contentStyle={{ fontSize: 12, borderRadius: 8 }}
          formatter={(v: number | undefined, name: string | undefined) =>
            name === "Requests"
              ? [fmtRequests(v ?? 0), name ?? ""]
              : [`${(v ?? 0).toLocaleString()}K tokens`, "Tokens"]
          }
        />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Area isAnimationActive={false} yAxisId="req" type="monotone" dataKey="requests" name="Requests" stroke="#FF3621" fill="rgba(255,54,33,0.12)" strokeWidth={2} dot={false} />
        <Area isAnimationActive={false} yAxisId="tok" type="monotone" dataKey="tokens_k" name="Tokens" stroke="#06B6D4" fill="rgba(6,182,212,0.08)" strokeWidth={2} dot={false} />
      </AreaChart>
    </ResponsiveContainer>
  );
}

// ── Top users table ───────────────────────────────────────────────────────────

function TopUsersTable({ rows }: { rows: Array<{ client_user: string; request_count: number; routes_used: number; total_tokens: number }> }) {
  const total = rows.reduce((s, r) => s + r.request_count, 0);
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full">
        <thead className="bg-gray-50">
          <tr className="border-b border-gray-200">
            <th className="px-3 py-3 text-left text-xs font-medium uppercase tracking-wider text-gray-500">User / SP</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Requests</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Routes</th>
            <th className="px-3 py-3 text-right text-xs font-medium uppercase tracking-wider text-gray-500">Tokens</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-100 bg-white">
          {rows.map((r, i) => (
            <tr key={i} className="hover:bg-gray-50">
              <td className="px-3 py-3 text-sm text-gray-900 max-w-[220px] truncate" title={r.client_user}>
                {r.client_user}
              </td>
              <td className="whitespace-nowrap px-3 py-3 text-right text-sm text-gray-900">
                {fmtRequests(r.request_count)}
                <span className="ml-1 text-xs text-gray-500">
                  {total > 0 ? (r.request_count / total * 100).toFixed(0) : 0}%
                </span>
              </td>
              <td className="whitespace-nowrap px-3 py-3 text-right text-sm text-gray-600">{r.routes_used}</td>
              <td className="whitespace-nowrap px-3 py-3 text-right text-sm text-gray-600">{fmtTokens(r.total_tokens)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ── Main component ────────────────────────────────────────────────────────────

// V2.1: AI/ML content was merged into this tab (Option A). "cost" is the new
// default sub-tab and shows the former AI/ML tab surface via AIMLCostCenter;
// the Unity Gateway analytics sub-tabs (overview/models/routes/users) require
// AI_GATEWAY_USAGE_TABLE to be configured and gracefully degrade otherwise.
type SubTab = "cost" | "overview" | "models" | "routes" | "users" | "services";

interface AIGatewayViewProps {
  data: AIGatewayDashboardBundle | undefined;
  isLoading: boolean;
  // AI/ML cost data — absorbed from the former AI/ML tab per V2.1_SPEC §4.3.
  aimlData: AIMLDashboardBundle | undefined;
  aimlLoading: boolean;
  startDate?: string;
  endDate?: string;
  host?: string | null;
  workspaceIds?: string[];
  workspaceNameMap?: Record<string, string>;
}

export function AIGatewayView({
  data,
  isLoading,
  aimlData,
  aimlLoading,
  startDate,
  endDate,
  host,
  workspaceIds,
  workspaceNameMap,
}: AIGatewayViewProps) {
  const [subTab, setSubTab] = useState<SubTab>("cost");
  const [gatewaySearch, setGatewaySearch] = useState("");
  const [infoMinimized, setInfoMinimized] = useState(false);

  // The AI/ML "cost" sub-tab (default) doesn't need the Unity Gateway derived
  // table to be configured — it reads system.billing.usage directly. So
  // handle the loading + not-configured states differently by sub-tab.
  const gatewayConfigured = !!data?.configured;

  // Derived values from the gateway payload — computed only when configured
  // so the "cost" sub-tab still renders when the gateway isn't set up yet.
  const s = data?.summary;
  const models = data?.by_model ?? [];
  const routes = data?.by_route ?? [];
  const users = data?.top_users ?? [];
  const timeseries: AIGatewayTimeseriesRow[] = data?.timeseries ?? [];

  const inventory = data?.inventory;
  const serviceCount = (inventory?.model_services.length ?? 0) + (inventory?.mcp_services.length ?? 0);
  const SUB_TABS: { id: SubTab; label: string }[] = [
    { id: "cost",     label: "Cost" },
    { id: "overview", label: "Gateway Overview" },
    { id: "models",   label: `Models${gatewayConfigured ? ` (${models.length})` : ""}` },
    { id: "routes",   label: `Services${gatewayConfigured ? ` (${routes.length})` : ""}` },
    { id: "users",    label: "Top Users" },
    { id: "services", label: `Catalog${serviceCount ? ` (${serviceCount})` : ""}` },
  ];

  // Shared header: methodology panel, standard PageHero (date + workspace
  // chips) and the pill sub-tab strip. Used by every sub-tab and state.
  const header = (subtitle: string) => (
    <div className="space-y-4">
      <InfoPanel
        title="Unity Gateway tab methodology"
        minimized={infoMinimized}
        onToggle={setInfoMinimized}
      >
        <ul className="list-inside list-disc space-y-1">
          <li><strong>Cost</strong>: AI/ML product spend from billing (serving, clusters, agents)</li>
          <li><strong>Overview / Models / Services / Users</strong>: Request, token, and requester traffic from Unity Gateway usage</li>
          <li><strong>Catalog</strong>: Model and MCP services listed through the Unity Gateway SDK</li>
        </ul>
      </InfoPanel>
      <PageHero
        icon={
          <svg fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 10V3L4 14h7v7l9-11h-7z" />
          </svg>
        }
        title="Unity Gateway"
        subtitle={subtitle}
        dateRange={{ startDate, endDate }}
        workspaceScope={workspaceIds && workspaceIds.length > 0
          ? workspaceIds.length === 1
            ? (workspaceNameMap?.[workspaceIds[0]] || workspaceIds[0])
            : `${workspaceIds.length} workspaces`
          : undefined}
      />
      <div className="flex">
        <div className="flex rounded-lg border border-gray-200 overflow-hidden text-xs font-medium">
          {SUB_TABS.map(tab => (
            <button
              key={tab.id}
              onClick={() => setSubTab(tab.id)}
              className={`px-3 py-1.5 transition-colors ${subTab === tab.id ? "text-white" : "text-gray-600 hover:bg-gray-50"}`}
              style={subTab === tab.id ? { backgroundColor: C.navy } : {}}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>
    </div>
  );

  // Cost sub-tab: render AIMLCostCenter with the previously-standalone props.
  if (subTab === "cost") {
    return (
      <div className="animate-fade-in space-y-5">
        {header("AI/ML product cost + governed Unity Gateway traffic")}
        <AIMLCostCenter
          data={aimlData}
          isLoading={aimlLoading}
          startDate={startDate}
          endDate={endDate}
          host={host}
          workspaceIds={workspaceIds}
          workspaceNameMap={workspaceNameMap}
          embedded
        />
      </div>
    );
  }

  // Gateway sub-tabs need the derived table. If it's loading or not configured,
  // show the appropriate state with the sub-tab strip still visible so users
  // can bounce back to Cost.
  if (isLoading) {
    return (
      <div className="animate-fade-in space-y-5">
        {header("Governed model traffic")}
        <div className="rounded-lg bg-white p-8 border flex items-center justify-center gap-3" style={{ borderColor: "#E5E5E5" }}>
          <div className="h-10 w-10 animate-spin rounded-full border-4 border-gray-200" style={{ borderTopColor: "#FF3621" }} />
          <p className="text-sm text-gray-500">Loading Unity Gateway data…</p>
        </div>
      </div>
    );
  }

  if (!gatewayConfigured) {
    return (
      <div className="animate-fade-in space-y-5">
        {header("Governed model traffic")}
        {subTab === "services" ? (
          <CatalogPanel inventory={inventory} />
        ) : (
          <NotConfiguredBanner message={data?.message} />
        )}
      </div>
    );
  }

  if (data?.available === false || !s || s.total_requests == null) {
    const usageQueryFailed = data?.reason?.startsWith("usage_");
    return (
      <div className="animate-fade-in space-y-5">
        {header("Governed model traffic")}
        {subTab === "services" ? (
          <CatalogPanel inventory={inventory} />
        ) : (
          <SourceCapabilityNotice
            title={usageQueryFailed ? "Couldn't load Unity Gateway traffic" : "Unity Gateway traffic is not available for this source"}
            description={data?.reason_detail || "The selected source does not publish Unity Gateway usage detail."}
            requiredAggregates={usageQueryFailed ? [] : ["daily_ai_gateway"]}
          />
        )}
      </div>
    );
  }

  // After the early returns above, data is guaranteed defined, configured,
  // and has a summary.
  const d = data;
  const gs = s;

  return (
    <div className="animate-fade-in space-y-5">
      {header(`Request volume, token consumption, and cost attribution${d.table ? ` ← ${d.table}` : ""}`)}

      {/* KPI cards */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-6">
        <KpiCard label="Total Requests" value={fmtRequests(gs.total_requests)} />
        <KpiCard label="Total Tokens" value={fmtTokens(gs.total_tokens)} sub={`${fmtTokens(gs.total_input_tokens)} in / ${fmtTokens(gs.total_output_tokens)} out`} />
        <KpiCard label="Models" value={String(gs.model_count)} />
        <KpiCard label="Services" value={String(gs.route_count)} />
        <KpiCard label="Avg Latency" value={fmtLatency(gs.avg_latency_ms)} />
        <KpiCard
          label="Error Rate"
          value={`${gs.error_rate_pct.toFixed(1)}%`}
          sub={`${fmtRequests(gs.error_count)} errors`}
        />
      </div>

      {/* Cost summary */}
      {gs.total_estimated_cost_usd > 0 && (
        <div className="rounded-lg border px-4 py-3 flex items-center gap-3 text-sm" style={{ borderColor: "#E5E5E5", background: "rgba(255,54,33,0.03)" }}>
          <svg className="h-4 w-4 flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" style={{ color: "#FF3621" }}>
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
          <span className="font-medium text-gray-900">{formatCurrency(gs.total_estimated_cost_usd)}</span>
          <span className="text-gray-500">estimated total cost (token-based estimate for external models; billing-correlated for Databricks 1P models)</span>
        </div>
      )}

      {/* Sub-tab content */}
      {subTab === "overview" && (
        <div className="space-y-5">
          <div className="rounded-lg bg-white border p-5" style={{ borderColor: "#E5E5E5" }}>
            <h3 className="mb-3 text-sm font-semibold text-gray-700">Request & Token Volume</h3>
            <TimeseriesChart rows={timeseries} />
          </div>

          {models.length > 0 && (
            <div className="rounded-lg bg-white border p-5" style={{ borderColor: "#E5E5E5" }}>
              <h3 className="mb-3 text-sm font-semibold text-gray-700">Top Models by Request Count</h3>
              <ResponsiveContainer width="100%" height={Math.min(models.length * 32 + 40, 280)}>
                <BarChart
                  layout="vertical"
                  data={models.slice(0, 8)}
                  margin={{ top: 4, right: 80, left: 8, bottom: 0 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#f0f0f0" horizontal={false} />
                  <XAxis type="number" tick={{ fontSize: 11 }} tickFormatter={fmtRequests} />
                  <YAxis type="category" dataKey="model_name" tick={{ fontSize: 11 }} width={130} />
                  <Tooltip
                    contentStyle={{ fontSize: 12, borderRadius: 8 }}
                    formatter={(v: number | undefined) => [fmtRequests(v ?? 0), "Requests"]}
                  />
                  <Bar isAnimationActive={false} dataKey="request_count" name="Requests" fill="#FF3621" radius={[0, 3, 3, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      )}

      {subTab === "models" && (
        <div className="rounded-lg bg-white border p-5" style={{ borderColor: "#E5E5E5" }}>
          <div className="mb-3 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-gray-700">By Model</h3>
            <p className="text-xs text-gray-500">~ = token-based cost estimate for external models</p>
          </div>
          <ModelTable rows={models} />
        </div>
      )}

      {subTab === "routes" && (
        <div className="rounded-lg bg-white border p-5" style={{ borderColor: "#E5E5E5" }}>
          <div className="mb-3 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-gray-700">By Service</h3>
            <p className="text-xs text-gray-500">Unity Gateway services with their backing models</p>
          </div>
          <RouteTable rows={routes} />
        </div>
      )}

      {subTab === "services" && <CatalogPanel inventory={inventory} />}

      {subTab === "users" && (
        <div className="rounded-lg bg-white border p-5" style={{ borderColor: "#E5E5E5" }}>
          <div className="mb-3 flex items-center justify-between gap-3">
            <h3 className="text-sm font-semibold text-gray-700">Top Users by Request Volume</h3>
            {users.length > 0 && (
              <div className="relative">
                <svg className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-500" fill="none" viewBox="0 0 24 24" strokeWidth={2} stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                </svg>
                <input
                  type="text"
                  placeholder="Search users..."
                  value={gatewaySearch}
                  onChange={(e) => setGatewaySearch(e.target.value)}
                  className="w-44 rounded-full border border-gray-200 bg-white py-1.5 pl-9 pr-4 text-xs placeholder:text-gray-400 focus:border-[#FF3621] focus:outline-none focus:ring-1 focus:ring-[#FF3621]"
                />
              </div>
            )}
          </div>
          {users.length > 0 ? (() => {
            const filteredUsers = gatewaySearch
              ? users.filter(u => u.client_user.toLowerCase().includes(gatewaySearch.toLowerCase()))
              : users.slice(0, 10);
            return filteredUsers.length > 0 ? (
              <TopUsersTable rows={filteredUsers} />
            ) : (
              <p className="py-6 text-center text-sm text-gray-500">No users match your search.</p>
            );
          })() : (
            <p className="py-6 text-center text-sm text-gray-500">No user data available for this period.</p>
          )}
        </div>
      )}
    </div>
  );
}
