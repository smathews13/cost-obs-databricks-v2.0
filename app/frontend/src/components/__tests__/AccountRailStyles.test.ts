import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

describe("account rail controls", () => {
  it("keeps the settings gear the same size and shape as Ask Genie and Export", () => {
    const css = readFileSync(resolve(process.cwd(), "src/index.css"), "utf8");
    const rule = css.match(
      /\[data-testid="account-rail"\] button\[aria-label="App Settings"\]\s*\{([^}]+)\}/,
    )?.[1];

    expect(rule).toContain("width: 28px");
    expect(rule).toContain("height: 28px");
    expect(rule).toContain("border-radius: 7px");
    expect(rule).toContain("border: 1px solid var(--rail-control-border)");
  });
});
