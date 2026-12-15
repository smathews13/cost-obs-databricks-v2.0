/**
 * Settings > Branding: admins add their own organization; nothing customer-specific ships.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SettingsBranding } from "../SettingsBranding";
import { ToastCtx } from "../toast";
import { organizationForEmail, monogramForDomain } from "@/utils/organizations";

const fetchMock = vi.fn<typeof fetch>();
const toast = vi.fn();

const LIMITS = { max_organizations: 40, max_logo_bytes: 256 * 1024, logo_types: ["image/png", "image/jpeg", "image/webp"] };
const BUILT_IN = { domain: "databricks.com", name: "Databricks", monogram: "DB", logo_version: null, source: "built-in", updated_by: "", updated_at: "" };
const EXAMPLE = { domain: "example.com", name: "Example Games", monogram: "EG", logo_version: null, source: "admin", updated_by: "admin@example.com", updated_at: "2026-12-14" };

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockReset();
  toast.mockReset();
});

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

function renderBranding() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ToastCtx.Provider value={toast}>
        <SettingsBranding />
      </ToastCtx.Provider>
    </QueryClientProvider>
  );
}

describe("SettingsBranding", () => {
  it("lists only the built-in Databricks organization on a fresh install", async () => {
    fetchMock.mockImplementation(() => json({ organizations: [BUILT_IN], limits: LIMITS }));
    renderBranding();
    const rows = await screen.findAllByTestId("branding-organization-row");
    expect(rows).toHaveLength(1);
    expect(within(rows[0]).getByText("Databricks")).toBeVisible();
    expect(within(rows[0]).queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
  });

  it("adds an organization with the domain, name and default short mark", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    let listed = [BUILT_IN];
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      calls.push({ url, init });
      if (url === "/api/settings/branding/organizations" && init?.method === "PUT") {
        listed = [BUILT_IN, EXAMPLE];
        return json(EXAMPLE);
      }
      return json({ organizations: listed, limits: LIMITS });
    });
    renderBranding();
    await screen.findAllByTestId("branding-organization-row");
    await userEvent.type(screen.getByPlaceholderText("example.com"), "example.com");
    await userEvent.type(screen.getByPlaceholderText("Example Corp"), "Example Games");
    await userEvent.click(screen.getByRole("button", { name: "Add organization" }));

    await waitFor(() => expect(toast).toHaveBeenCalledWith("Organization added"));
    const put = calls.find((c) => c.init?.method === "PUT");
    expect(JSON.parse(String(put?.init?.body))).toEqual({ domain: "example.com", name: "Example Games" });
    expect(await screen.findByText("Example Games")).toBeVisible();
    expect(screen.getByRole("button", { name: "Upload logo" })).toBeVisible();
  });

  it("refuses SVG and oversized logos before uploading", async () => {
    fetchMock.mockImplementation(() => json({ organizations: [BUILT_IN, EXAMPLE], limits: LIMITS }));
    renderBranding();
    await userEvent.click(await screen.findByRole("button", { name: "Upload logo" }));
    const input = screen.getByTestId("branding-logo-input") as HTMLInputElement;

    await userEvent.upload(input, new File(["<svg/>"], "logo.svg", { type: "image/svg+xml" }), { applyAccept: false });
    expect(toast).toHaveBeenCalledWith("Use a PNG, JPEG or WebP image. SVG is not accepted.");

    await userEvent.click(screen.getByRole("button", { name: "Upload logo" }));
    await userEvent.upload(input, new File([new Uint8Array(300 * 1024)], "big.png", { type: "image/png" }));
    expect(toast).toHaveBeenCalledWith("Choose an image no larger than 256 KB.");
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
  });
});

describe("SettingsBranding — Databricks override", () => {
  it("lets an admin give Databricks a logo and reset it to the built-in", async () => {
    const override = { ...BUILT_IN, name: "Databricks Field", monogram: "DBF", source: "admin", built_in_default: true, updated_by: "admin@example.com" };
    fetchMock.mockImplementation(() => json({ organizations: [override], limits: LIMITS }));
    renderBranding();
    const row = (await screen.findAllByTestId("branding-organization-row"))[0];
    expect(within(row).getByRole("button", { name: "Upload logo" })).toBeVisible();
    expect(within(row).getByRole("button", { name: "Reset" })).toBeVisible();
    expect(within(row).getByText("DBF")).toBeVisible();
  });
});

describe("organizationForEmail", () => {
  it("uses admin organizations, the built-in Databricks entry, then initials", () => {
    expect(organizationForEmail("pat@example.com", [EXAMPLE as never]).name).toBe("Example Games");
    expect(organizationForEmail("sam@databricks.com", []).name).toBe("Databricks");
    const unknown = organizationForEmail("lee@studio.example", []);
    expect([unknown.name, unknown.monogram, unknown.source]).toEqual(["studio.example", "ST", "unknown"]);
    expect(monogramForDomain("example.com")).toBe("EX");
  });
});
