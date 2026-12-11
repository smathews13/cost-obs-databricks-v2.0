import { describe, expect, it } from "vitest";
import { formatKpiCurrency, formatNumber } from "./formatters";

describe("KPI abbreviations", () => {
  it("compacts million-dollar KPI values", () => {
    expect(formatKpiCurrency(14_121_083)).toBe("$14.12M");
    expect(formatKpiCurrency(12)).toBe("$12");
  });

  it("compacts large workspace counts", () => {
    expect(formatNumber(5481)).toBe("5.5K");
    expect(formatNumber(4179)).toBe("4.2K");
  });
});

describe("row counts and compute time on the KPIs tab", () => {
  it("shows rows with a trillions step, not a bare B that reads like bytes", async () => {
    const { formatRowCount } = await import("./formatters");
    expect(formatRowCount(546_001_210_902_441)).toBe("546.0 T");
    expect(formatRowCount(14_335_112)).toBe("14.3 M");
    expect(formatRowCount(2_500_000_000)).toBe("2.5 B");
  });
  it("compacts long compute time so the card value fits", async () => {
    const { formatDurationSeconds } = await import("./formatters");
    expect(formatDurationSeconds(2_647_242_404.281)).toBe("30.6K days");
  });
});
