import { useState } from "react";
import {
  BADGE_BACKGROUND,
  DATABRICKS_DOMAIN,
  DATABRICKS_SYMBOL,
  organizationLogoUrl,
  type Organization,
} from "@/utils/organizations";

/**
 * A round badge: the uploaded logo, the Databricks symbol for databricks.com, or the short mark.
 * A logo that fails to load falls back to the short mark.
 */
export function OrganizationBadge({
  organization, size, scope, testId, className = "",
}: {
  organization: Organization;
  size: number;
  scope: "self" | "admin";
  testId?: string;
  className?: string;
}) {
  const uploaded = organizationLogoUrl(organization, scope);
  const [failed, setFailed] = useState<string | null>(null);
  // The Databricks symbol only for the built-in entry; an admin override shows its own logo or mark.
  const builtIn = !uploaded && organization.source === "built-in" && organization.domain === DATABRICKS_DOMAIN;
  const src = uploaded && failed !== uploaded ? uploaded : builtIn ? DATABRICKS_SYMBOL.src : null;
  const background = uploaded && src ? "#FFFFFF" : builtIn ? DATABRICKS_SYMBOL.background : BADGE_BACKGROUND;
  const scale = builtIn ? DATABRICKS_SYMBOL.scale : 100;
  return (
    <span
      data-testid={testId}
      title={`${organization.name}${organization.domain ? ` (${organization.domain})` : ""}`}
      className={`flex shrink-0 items-center justify-center overflow-hidden rounded-full font-bold text-white ${className}`}
      style={{ width: size, height: size, backgroundColor: background, fontSize: Math.max(8, Math.round(size * 0.34)) }}
    >
      {src ? (
        <img
          src={src}
          alt=""
          aria-hidden="true"
          onError={() => uploaded && setFailed(uploaded)}
          className="aspect-square object-contain"
          style={{ width: `${scale}%`, height: `${scale}%` }}
        />
      ) : (
        <span aria-hidden="true">{organization.monogram}</span>
      )}
    </span>
  );
}
