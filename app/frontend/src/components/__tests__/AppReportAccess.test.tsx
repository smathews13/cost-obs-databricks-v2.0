import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { focusManager } from "@tanstack/react-query";
import { createPortal } from "react-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../../App";

vi.mock("@/context/PricingContext", () => ({
  PricingProvider: () => (
    <>
      <button>Report</button>
      {createPortal(<input aria-label="Draft" />, document.body)}
    </>
  ),
}));

afterEach(() => {
  cleanup();
  focusManager.setFocused(undefined);
  vi.unstubAllGlobals();
});

describe("report access", () => {
  const user = { email: "reader@example.com", role: "consumer", capabilities: { can_view_dashboards: true } };

  it.each(["network", "503"])("hides reports and preserves drafts through a %s retry", async (failure) => {
    const fetchMock = vi.fn(async () => Response.json(user));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    const report = await screen.findByText("Report");
    const draft = screen.getByLabelText("Draft");
    fireEvent.change(draft, { target: { value: "unsaved" } });
    if (failure === "network") fetchMock.mockRejectedValueOnce(new TypeError("offline"));
    else fetchMock.mockResolvedValueOnce(new Response(null, { status: 503 }));
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    expect(await screen.findByText(/Rechecking report access/)).toBeVisible();
    expect(report).not.toBeVisible();
    expect(draft).not.toBeVisible();
    await waitFor(() => expect(report).toBeVisible(), { timeout: 2500 });
    expect(screen.getByLabelText("Draft")).toHaveValue("unsaved");
  });

  it.each(["restricted", "403", "503"])("discards state on denial or exhausted retry: %s", async (failure) => {
    const fetchMock = vi.fn(async () => failure === "restricted"
      ? Response.json({ ...user, role: "restricted" })
      : new Response(null, { status: Number(failure) }));
    fetchMock.mockResolvedValueOnce(Response.json(user));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    const report = await screen.findByText("Report");
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await waitFor(() => expect(report).not.toBeInTheDocument(), { timeout: 2500 });
    expect(screen.queryByLabelText("Draft")).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(failure === "503" ? 3 : 2);
  });

  it("only requests the caller's role until report access has been granted", async () => {
    const fetchMock = vi.fn(async () => Response.json({
      email: "reader@example.com",
      role: "restricted",
      capabilities: { can_view_dashboards: false },
    }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);

    await screen.findByText(/you don’t have report access/i);
    await waitFor(() => expect(fetchMock.mock.calls).toEqual([
      ["/api/user/me", { cache: "no-store" }],
    ]));
  });
});
