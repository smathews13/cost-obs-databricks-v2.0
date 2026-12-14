import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../../App";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("report access", () => {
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
