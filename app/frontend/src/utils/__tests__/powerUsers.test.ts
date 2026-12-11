import { describe, expect, it } from "vitest";
import { selectPowerUsers } from "../powerUsers";

const u = (email: string, total_spend: number) => ({ user_email: email, total_spend });

describe("selectPowerUsers", () => {
  it("returns the top 10% by spend when no single user holds 10% of spend", () => {
    const users = Array.from({ length: 100 }, (_, i) => u(`user${i}`, 100 - i));
    const top = selectPowerUsers(users);
    expect(top).toHaveLength(10);
    expect(top[0].user_email).toBe("user0");
  });
  it("sizes the decile from the real user count when the ranked list is capped", () => {
    const capped = Array.from({ length: 5000 }, (_, i) => u(`user${i}`, 5000 - i));
    expect(selectPowerUsers(capped, 11942)).toHaveLength(1195);
  });
  it("returns one user for a tiny population and none when nobody has spend", () => {
    expect(selectPowerUsers([u("a", 5), u("b", 1)])).toHaveLength(1);
    expect(selectPowerUsers([u("a", 0)])).toHaveLength(0);
  });
});
