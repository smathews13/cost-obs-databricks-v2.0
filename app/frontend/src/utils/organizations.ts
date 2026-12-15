import { useQuery } from "@tanstack/react-query";

/**
 * Organization branding: the name, short mark and logo an email domain shows as.
 *
 * Nothing customer-specific ships with the app. Databricks is the only built-in
 * organization; administrators add their own domains in Settings > Branding, and
 * anyone from an unknown domain shows with an initials badge.
 */
export interface Organization {
  domain: string;
  name: string;
  monogram: string;
  logo_version: number | null;
  source: "built-in" | "admin" | "unknown";
}

export interface BrandingPayload {
  organizations: (Organization & { updated_by?: string; updated_at?: string; built_in_default?: boolean })[];
  limits: { max_organizations: number; max_logo_bytes: number; logo_types: string[] };
}

export const DATABRICKS_DOMAIN = "databricks.com";
export const DATABRICKS_SYMBOL = { src: "/brand/databricks-symbol-white.svg", background: "#ff5f46", scale: 62 };
export const BADGE_BACKGROUND = "#5F7281";

export const MY_ORGANIZATION_QUERY_KEY = ["my-organization"] as const;
export const BRANDING_QUERY_KEY = ["settings-branding"] as const;

export function emailDomain(email: string): string {
  return email.split("@").at(-1)?.trim().toLowerCase() ?? "";
}

export function monogramForDomain(domain: string): string {
  const parts = domain.split(".").filter(Boolean);
  const label = parts.length > 1 ? parts[parts.length - 2] : (parts[0] ?? "");
  const letters = label.match(/[a-z0-9]/gi) ?? [];
  const tld = parts.at(-1)?.[0] ?? "";
  return `${letters[0] ?? "E"}${letters[1] ?? (tld || "X")}`.slice(0, 4).toUpperCase();
}

export function unknownOrganization(email: string): Organization {
  const domain = emailDomain(email);
  return {
    domain,
    name: domain || "Unknown organization",
    monogram: domain ? monogramForDomain(domain) : "?",
    logo_version: null,
    source: "unknown",
  };
}

const BUILT_IN_DATABRICKS: Organization = {
  domain: DATABRICKS_DOMAIN, name: "Databricks", monogram: "DB", logo_version: null, source: "built-in",
};

/** Resolve an email against the organizations an admin listing returned. */
export function organizationForEmail(email: string, organizations: readonly Organization[] | undefined): Organization {
  const domain = emailDomain(email);
  const match = organizations?.find((org) => org.domain === domain);
  if (match) return match;
  if (domain === DATABRICKS_DOMAIN) return BUILT_IN_DATABRICKS;
  return unknownOrganization(email);
}

/** The signed-in user's own organization. Display only: a failure falls back to initials. */
export function useMyOrganization(email: string) {
  const { data } = useQuery<Organization>({
    queryKey: [...MY_ORGANIZATION_QUERY_KEY, email],
    enabled: Boolean(email),
    staleTime: 60_000,
    queryFn: async () => {
      const res = await fetch("/api/user/organization");
      if (!res.ok) throw new Error(`organization ${res.status}`);
      return res.json();
    },
  });
  return data ?? (emailDomain(email) === DATABRICKS_DOMAIN ? BUILT_IN_DATABRICKS : unknownOrganization(email));
}

/** Admin listing for Settings (Access grid and Branding). */
export function useBrandingSettings(enabled = true) {
  return useQuery<BrandingPayload>({
    queryKey: BRANDING_QUERY_KEY,
    enabled,
    queryFn: async () => {
      const res = await fetch("/api/settings/branding");
      if (!res.ok) throw new Error(`branding ${res.status}`);
      return res.json();
    },
  });
}

export function organizationLogoUrl(org: Organization, scope: "self" | "admin"): string | null {
  if (!org.logo_version) return null;
  const path = scope === "self"
    ? "/api/user/organization/logo"
    : `/api/settings/branding/organizations/${encodeURIComponent(org.domain)}/logo`;
  return `${path}?v=${org.logo_version}`;
}
