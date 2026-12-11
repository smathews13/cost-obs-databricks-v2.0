/**
 * Power users: the top 10% of users by spend in the period (at least one when anyone has spend).
 * `totalUsers` is the period's real user count from the summary; the ranked list from the API is capped
 * (5,000 rows), so 10% of the list alone would undercount large accounts. Matches the KPI trend's NTILE(10) = 1.
 */
export function selectPowerUsers<T extends { total_spend?: number | null }>(users: T[], totalUsers?: number | null): T[] {
  const ranked = users.filter((u) => (u.total_spend ?? 0) > 0).sort((a, b) => (b.total_spend ?? 0) - (a.total_spend ?? 0));
  if (ranked.length === 0) return [];
  const population = Math.max(ranked.length, totalUsers ?? 0);
  return ranked.slice(0, Math.min(ranked.length, Math.max(1, Math.ceil(population * 0.1))));
}
