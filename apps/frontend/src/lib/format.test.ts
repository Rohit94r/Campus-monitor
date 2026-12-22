import { describe, expect, it } from "vitest";
import { localToIso, pct, timeAgo } from "./format";
import { qs as qs2 } from "./api";

describe("format helpers", () => {
  it("formats confidence", () => {
    expect(pct(0.9123)).toBe("91.2%");
    expect(pct(null)).toBe("-");
  });
  it("timeAgo buckets", () => {
    const now = Date.parse("2026-01-01T12:00:00Z");
    expect(timeAgo("2026-01-01T11:59:58Z", now)).toBe("just now");
    expect(timeAgo("2026-01-01T11:55:00Z", now)).toBe("5 min ago");
    expect(timeAgo(null, now)).toBe("never");
  });
  it("localToIso handles empty", () => {
    expect(localToIso("")).toBeUndefined();
    expect(localToIso("2026-01-01T10:00")).toMatch(/Z$/);
  });
  it("qs skips empty values", () => {
    expect(qs2({ a: "x", b: "", c: undefined, d: 0 })).toBe("?a=x&d=0");
  });
});
