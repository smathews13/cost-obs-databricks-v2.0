import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DeploymentGate } from "../DeploymentGate";

function mockStatus(body: unknown, ok = true) {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok, json: async () => body }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("DeploymentGate", () => {
  it("replaces the app with the unsupported-install message", async () => {
    mockStatus({ path: "unsupported_git_install", supported: false, message: "Install it with the Databricks Asset Bundle" });
    render(<DeploymentGate><p>dashboard</p></DeploymentGate>);
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(screen.getByText(/Install it with the Databricks Asset Bundle/)).toBeTruthy();
    expect(screen.queryByText("dashboard")).toBeNull();
  });

  it("renders the app for supported paths and when the status cannot be read", async () => {
    mockStatus({ path: "git_update", supported: true, message: "" });
    const { unmount } = render(<DeploymentGate><p>dashboard</p></DeploymentGate>);
    await waitFor(() => expect(screen.getByText("dashboard")).toBeTruthy());
    unmount();
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    render(<DeploymentGate><p>dashboard</p></DeploymentGate>);
    expect(screen.getByText("dashboard")).toBeTruthy();
  });
});
