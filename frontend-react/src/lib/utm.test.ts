import { describe, expect, it } from "vitest";
import { utmFrom } from "./utm";

describe("utmFrom", () => {
  it("reads the three campaign tags and nothing else", () => {
    expect(utmFrom("?utm_source=google&utm_medium=cpc&utm_campaign=Spring%20promo&ref=x"))
      .toEqual({ utm_source: "google", utm_medium: "cpc", utm_campaign: "Spring promo" });
  });
  it("skips empty tags and trims long ones", () => {
    const got = utmFrom("?utm_source=%20&utm_campaign=" + "a".repeat(200));
    expect(got.utm_source).toBeUndefined();
    expect(got.utm_campaign).toHaveLength(120);
  });
  it("is empty without tags", () => {
    expect(utmFrom("")).toEqual({});
  });
});
