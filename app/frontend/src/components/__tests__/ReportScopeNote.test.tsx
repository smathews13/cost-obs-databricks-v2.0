import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ReportScopeNote } from "../ReportScopeNote";

afterEach(() => vi.unstubAllGlobals());

describe("ReportScopeNote", () => {
  it("says whose access the dashboard figures use", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ static_report: { summary: "Account reporting read by the app service principal across all workspaces." } }),
    }));
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ReportScopeNote />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("report-scope").textContent).toContain("app service principal"));
  });
});
