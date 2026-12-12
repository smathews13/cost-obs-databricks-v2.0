import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SettingsDialog } from "../../SettingsDialog";
import { DEFAULT_APP_SETTINGS, DEFAULT_VISIBILITY } from "../appSettings";

afterEach(() => vi.unstubAllGlobals());

function openSettings(putStatus = 200) {
  const put = vi.fn();
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    if (url === "/api/settings" && init?.method === "PUT") {
      put(JSON.parse(String(init.body)));
      return Promise.resolve(new Response("{}", { status: putStatus }));
    }
    const body = url === "/api/settings"
      ? { general: { company_name: "Saved company" }, experimental: { mask_identities: true, mask_query_text: true } }
      : url === "/api/settings/user-permissions" ? { current_role: "admin" } : {};
    return Promise.resolve(new Response(JSON.stringify(body)));
  }));
  const onSettingsChange = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SettingsDialog
        isOpen
        onClose={() => {}}
        onTabVisibilityChange={() => {}}
        onSettingsChange={onSettingsChange}
        tabVisibility={DEFAULT_VISIBILITY}
        appSettings={DEFAULT_APP_SETTINGS}
      />
    </QueryClientProvider>,
  );
  return { onSettingsChange, put };
}

describe("privacy preferences on settings save", () => {
  it("preserves server masking flags and does not send them on unrelated edits", async () => {
    const { onSettingsChange, put } = openSettings();
    fireEvent.change(await screen.findByDisplayValue("Saved company"), { target: { value: "New company" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(onSettingsChange).toHaveBeenCalledOnce());
    expect(put).toHaveBeenCalledOnce();
    expect(put.mock.calls[0][0].experimental).not.toHaveProperty("mask_identities");
    expect(put.mock.calls[0][0].experimental).not.toHaveProperty("mask_query_text");
    expect(onSettingsChange.mock.calls[0][0]).toMatchObject({ maskIdentities: true, maskQueryText: true });
  });

  it("keeps edits dirty and does not report success when the server rejects the save", async () => {
    const { onSettingsChange, put } = openSettings(503);
    fireEvent.change(await screen.findByDisplayValue("Saved company"), { target: { value: "New company" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await screen.findByText("Couldn't save settings. Try again.");
    expect(put).toHaveBeenCalledOnce();
    expect(onSettingsChange).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Save changes" })).not.toBeDisabled();
  });
});
