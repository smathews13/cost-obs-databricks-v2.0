import { useQuery } from "@tanstack/react-query";

interface ScopeResponse {
  static_report?: { summary: string };
}

/** One line saying whose access the dashboard figures use (P0-03). */
export function ReportScopeNote({ className = "" }: { className?: string }) {
  const { data } = useQuery<ScopeResponse | null>({
    queryKey: ["user", "scope"],
    queryFn: async () => {
      const r = await fetch("/api/user/scope");
      return r.ok ? r.json() : null;
    },
    staleTime: 5 * 60 * 1000,
  });
  const summary = data?.static_report?.summary;
  if (!summary) return null;
  return (
    <p data-testid="report-scope" className={className}>
      {summary}
    </p>
  );
}
