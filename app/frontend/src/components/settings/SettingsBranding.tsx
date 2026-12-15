import { useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Callout, DangerOutlineButton, Group, MONO, PrimaryButton, Row, SecondaryButton, T, TextInput } from "./dubois";
import { useToast } from "./toast";
import {
  BRANDING_QUERY_KEY,
  MY_ORGANIZATION_QUERY_KEY,
  monogramForDomain,
  useBrandingSettings,
  type Organization,
} from "@/utils/organizations";
import { OrganizationBadge } from "@/components/OrganizationBadge";

const LOGO_TYPES = ["image/png", "image/jpeg", "image/webp"];
const DEFAULT_MAX_LOGO_BYTES = 256 * 1024;

async function send(url: string, init: RequestInit): Promise<unknown> {
  const res = await fetch(url, init);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((body as { detail?: string }).detail || `Request failed (${res.status})`);
  return body;
}

const organizationUrl = (domain: string) => `/api/settings/branding/organizations/${encodeURIComponent(domain)}`;

/**
 * Settings > Branding: the name, short mark and logo each email domain shows as.
 * Same approach as Player Insights Agent: only Databricks is built in, and nothing
 * customer-specific ships with the app.
 */
export function SettingsBranding() {
  const toast = useToast();
  const queryClient = useQueryClient();
  const { data, isLoading, isError } = useBrandingSettings();
  const [domain, setDomain] = useState("");
  const [name, setName] = useState("");
  const [monogram, setMonogram] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [uploadFor, setUploadFor] = useState<string | null>(null);
  const maxLogoBytes = data?.limits.max_logo_bytes ?? DEFAULT_MAX_LOGO_BYTES;

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: BRANDING_QUERY_KEY });
    queryClient.invalidateQueries({ queryKey: MY_ORGANIZATION_QUERY_KEY });
  };
  const resetForm = () => { setDomain(""); setName(""); setMonogram(""); setEditing(null); };

  const save = useMutation({
    mutationFn: () => send("/api/settings/branding/organizations", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain, name, monogram: monogram || undefined }),
    }),
    onSuccess: () => { refresh(); toast(editing ? "Organization updated" : "Organization added"); resetForm(); },
    onError: (e) => toast(e instanceof Error ? e.message : "Save failed"),
  });

  const remove = useMutation({
    mutationFn: (target: string) => send(organizationUrl(target), { method: "DELETE" }),
    onSuccess: () => { refresh(); toast("Organization removed"); resetForm(); },
    onError: (e) => toast(e instanceof Error ? e.message : "Remove failed"),
  });

  const uploadLogo = useMutation({
    mutationFn: ({ target, file }: { target: string; file: File }) =>
      send(`${organizationUrl(target)}/logo`, { method: "PUT", headers: { "Content-Type": file.type }, body: file }),
    onSuccess: () => { refresh(); toast("Logo uploaded"); },
    onError: (e) => toast(e instanceof Error ? e.message : "Upload failed"),
  });

  const removeLogo = useMutation({
    mutationFn: (target: string) => send(`${organizationUrl(target)}/logo`, { method: "DELETE" }),
    onSuccess: () => { refresh(); toast("Logo removed"); },
    onError: (e) => toast(e instanceof Error ? e.message : "Remove failed"),
  });

  const chooseLogo = (target: string) => { setUploadFor(target); fileRef.current?.click(); };
  const onFile = (file: File | undefined) => {
    const target = uploadFor;
    if (fileRef.current) fileRef.current.value = "";
    if (!file || !target) return;
    if (!LOGO_TYPES.includes(file.type)) { toast("Use a PNG, JPEG or WebP image. SVG is not accepted."); return; }
    if (file.size > maxLogoBytes) { toast(`Choose an image no larger than ${Math.round(maxLogoBytes / 1024)} KB.`); return; }
    uploadLogo.mutate({ target, file });
  };

  const startEdit = (org: Organization) => {
    setEditing(org.domain); setDomain(org.domain); setName(org.name); setMonogram(org.monogram);
  };

  const organizations = data?.organizations ?? [];
  const busy = save.isPending || remove.isPending || uploadLogo.isPending || removeLogo.isPending;
  const preview: Organization = {
    domain: domain.trim().toLowerCase(),
    name: name.trim() || domain.trim() || "New organization",
    monogram: (monogram.trim() || (domain.includes(".") ? monogramForDomain(domain.trim().toLowerCase()) : "?")).toUpperCase().slice(0, 4),
    logo_version: null,
    source: "admin",
  };

  return (
    <div>
      <p style={{ fontSize: 12.5, color: T.textSecondary, marginBottom: 12 }}>
        The name and logo people see next to their email in the user menu and the Access list. Only Databricks is
        built in. Add your organization's email domain, save its name, then upload its logo. Branding is display
        only: it never grants access or changes report scope.
      </p>

      <input
        ref={fileRef}
        type="file"
        accept={LOGO_TYPES.join(",")}
        className="hidden"
        data-testid="branding-logo-input"
        onChange={(e) => onFile(e.target.files?.[0])}
      />

      <Group label="Organizations">
        {isLoading && <Row first label="Loading organizations..." />}
        {isError && (
          <div style={{ padding: 12 }}>
            <Callout tone="warning">Organizations could not be read. People still show with initials.</Callout>
          </div>
        )}
        {organizations.map((org, index) => { const stored = org.source === "admin"; return (
          <div
            key={org.domain}
            data-testid="branding-organization-row"
            className="flex items-center justify-between gap-4"
            style={{ padding: "10px 16px", borderTop: index === 0 ? "none" : `1px solid ${T.borderRow}` }}
          >
            <div className="flex min-w-0 items-center gap-3">
              <OrganizationBadge organization={org} size={32} scope="admin" />
              <div className="min-w-0">
                <div style={{ fontSize: 13, fontWeight: 500, color: T.text }} className="truncate">{org.name}</div>
                <div style={{ fontSize: 12, color: T.textSecondary }}>
                  <span style={{ fontFamily: MONO }}>{org.domain}</span>
                  {" · "}{org.monogram}
                  {org.source === "built-in" && " · built in"}
                </div>
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <SecondaryButton onClick={() => startEdit(org)} disabled={busy}>Edit</SecondaryButton>
              {stored && (
                org.logo_version
                  ? <SecondaryButton onClick={() => removeLogo.mutate(org.domain)} disabled={busy}>Remove logo</SecondaryButton>
                  : <SecondaryButton onClick={() => chooseLogo(org.domain)} disabled={busy}>Upload logo</SecondaryButton>
              )}
              {stored && org.logo_version && (
                <SecondaryButton onClick={() => chooseLogo(org.domain)} disabled={busy}>Replace logo</SecondaryButton>
              )}
              {stored && (
                <DangerOutlineButton onClick={() => remove.mutate(org.domain)} disabled={busy}>
                  {org.built_in_default ? "Reset" : "Remove"}
                </DangerOutlineButton>
              )}
            </div>
          </div>
        ); })}
      </Group>

      <Group label={editing ? `Edit ${editing}` : "Add an organization"}>
        <Row first label="Email domain" helper="For example example.com. People whose email ends in this domain show as this organization."
          control={<TextInput value={domain} onChange={setDomain} placeholder="example.com" mono disabled={Boolean(editing)} />} />
        <Row label="Organization name" helper="Up to 120 characters."
          control={<TextInput value={name} onChange={setName} placeholder="Example Corp" />} />
        <Row label="Short mark" helper="1 to 4 characters, shown when there is no logo. Leave empty to use the domain's initials."
          control={<TextInput value={monogram} onChange={setMonogram} placeholder={preview.monogram} width={120} />} />
        <div className="flex items-center justify-between gap-4" style={{ padding: "12px 16px", borderTop: `1px solid ${T.borderRow}` }}>
          <div className="flex items-center gap-2" style={{ fontSize: 12, color: T.textSecondary }}>
            <OrganizationBadge organization={preview} size={28} scope="admin" /> Preview
          </div>
          <div className="flex items-center gap-2">
            {editing && <SecondaryButton onClick={resetForm} disabled={busy}>Cancel</SecondaryButton>}
            <PrimaryButton onClick={() => save.mutate()} disabled={busy || !domain.trim() || !name.trim()}>
              {editing ? "Save" : "Add organization"}
            </PrimaryButton>
          </div>
        </div>
      </Group>

      <p style={{ fontSize: 12, color: T.textSecondary }}>
        Logos are PNG, JPEG or WebP up to {Math.round(maxLogoBytes / 1024)} KB. SVG is not accepted, because an SVG can
        carry script and these images are shown to everyone who opens the app. Up to {data?.limits.max_organizations ?? 40} organizations.
      </p>
    </div>
  );
}
