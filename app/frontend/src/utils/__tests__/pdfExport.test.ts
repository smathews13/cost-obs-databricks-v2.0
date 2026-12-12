import DOMPurify from "dompurify";
import { afterEach, describe, expect, it } from "vitest";

import { SECTION_TO_TAB, type ExportSections } from "@/components/exportSections";
import { buildCostReport, type ExportData } from "../pdfExport";

const data: ExportData = {
  dateRange: { start: "2026-01-01", end: "2026-01-31" },
  workspaceFilter: { ids: ["123"], names: ["Finance <West>"] },
  summary: {
    total_dbus: 40,
    total_spend: 80,
    avg_daily_spend: 5,
    workspace_count: 1,
    days_in_range: 31,
    start_date: "2026-01-01",
    end_date: "2026-01-31",
    first_date: "2026-01-04",
    last_date: "2026-01-28",
  },
  products: {
    products: [{
      category: "SQL & Analytics",
      total_dbus: 40,
      total_spend: 80,
      workspace_count: 1,
      percentage: 100,
    }],
    total_spend: 80,
    start_date: "2026-01-01",
    end_date: "2026-01-31",
  },
  workspaces: undefined,
  skus: undefined,
  anomalies: undefined,
  pipelineObjects: undefined,
  interactiveBreakdown: undefined,
  awsCosts: undefined,
  aiml: undefined,
  apps: undefined,
  tagging: undefined,
  platformKPIs: undefined,
  query360: undefined,
  users: undefined,
  optimize: undefined,
};

describe("cost report export", () => {
  afterEach(() => localStorage.removeItem("coc-app-settings"));

  it("writes a PDF with the selected workspace label and real AutoTable rows", () => {
    localStorage.setItem("coc-app-settings", JSON.stringify({ companyName: "Example & Co" }));
    const pdf = buildCostReport(data).output();

    expect(pdf).toMatch(/^%PDF-/);
    expect(pdf).toContain("Example & Co");
    expect(pdf).toContain("Workspace filter: Finance <West>");
    expect(pdf).toContain("Total DBUs Consumed");
    expect(pdf).toContain("SQL & Analytics");
    expect(pdf).toContain("Page 1 of 1");
    expect(pdf.trimEnd()).toMatch(/%%EOF$/);
  });

  it("leaves unselected section titles and table values out of the PDF", () => {
    const sections = Object.fromEntries(
      Object.keys(SECTION_TO_TAB).map((section) => [section, section === "summary"]),
    ) as ExportSections;
    const pdf = buildCostReport(data, sections).output();

    expect(pdf).toContain("Total DBUs Consumed");
    expect(pdf).not.toContain("Top 10 Products by Spend");
    expect(pdf).not.toContain("SQL & Analytics");
  });

  it("supports the sanitizer's allowlist in the DOM test environment", () => {
    expect(DOMPurify.sanitize("<p>Cost &amp; usage</p><div>Summary</div>", {
      ALLOWED_TAGS: ["p"],
    })).toBe("<p>Cost &amp; usage</p>Summary");
  });
});
