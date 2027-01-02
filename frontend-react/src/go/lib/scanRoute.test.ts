import { describe, expect, it, vi } from "vitest";
import { directTarget, normalizeCode, routeScan, targetFor } from "./scanRoute";

describe("normalizeCode", () => {
  it("strips wedge-scanner line endings and padding", () => {
    expect(normalizeCode("  WO-00012\r\n")).toBe("WO-00012");
    expect(normalizeCode("ABC\t")).toBe("ABC");
    expect(normalizeCode("")).toBe("");
  });
});

describe("directTarget", () => {
  it("opens Teckli Go and web-app job links without a lookup", () => {
    expect(directTarget("https://shop.tekly.app/go/job/abc-123")).toEqual({ kind: "job", path: "/job/abc-123" });
    expect(directTarget("/go/part/p1")).toEqual({ kind: "part", path: "/part/p1" });
    expect(directTarget("https://shop.tekly.app/orders?open=o-9")).toEqual({ kind: "job", path: "/job/o-9" });
  });
  it("leaves plain codes and other links to the server", () => {
    expect(directTarget("WO-00012")).toBeNull();
    expect(directTarget("8901234567890")).toBeNull();
    expect(directTarget("https://shop.tekly.app/track/AbCdEf123456")).toBeNull();
    expect(directTarget("https://shop.tekly.app/orders")).toBeNull();
  });
});

describe("targetFor", () => {
  it("routes each resolve type to its screen", () => {
    expect(targetFor({ matched: true, type: "order", id: "o1", label: "WO-1" }, "x")).toEqual({ kind: "job", path: "/job/o1", label: "WO-1" });
    expect(targetFor({ matched: true, type: "product", id: "p1", label: "Screen" }, "x")).toEqual({ kind: "part", path: "/part/p1", label: "Screen" });
    expect(targetFor({ matched: true, type: "asset", id: "d1", open_order: { id: "o9", label: "WO-9" } }, "x")).toEqual({ kind: "job", path: "/job/o9", label: "WO-9" });
    expect(targetFor({ matched: true, type: "asset", id: "d1", label: "iPhone 14" }, "x")).toEqual({ kind: "asset", path: "/asset/d1", label: "iPhone 14" });
  });
  it("encodes ids and reports a miss with the code", () => {
    expect(targetFor({ matched: true, type: "order", id: "a/b" }, "x")).toMatchObject({ path: "/job/a%2Fb" });
    expect(targetFor({ matched: false, code: "NOPE" }, "NOPE")).toEqual({ kind: "none", code: "NOPE" });
  });
});

describe("routeScan", () => {
  it("sends the cleaned code to resolve and routes the answer", async () => {
    const resolve = vi.fn().mockResolvedValue({ matched: true, type: "order", id: "o7", label: "WO-7" });
    expect(await routeScan(" wo-00007\n", resolve)).toEqual({ kind: "job", path: "/job/o7", label: "WO-7" });
    expect(resolve).toHaveBeenCalledWith("wo-00007");
  });
  it("passes tracking-link QRs to resolve (the server knows the token)", async () => {
    const resolve = vi.fn().mockResolvedValue({ matched: true, type: "order", id: "o8" });
    await routeScan("https://shop/track/AbCdEf123456", resolve);
    expect(resolve).toHaveBeenCalledWith("https://shop/track/AbCdEf123456");
  });
  it("opens direct links without waiting on the network, but still reports the scan", async () => {
    const resolve = vi.fn(() => new Promise<never>(() => {}));   // never answers
    expect(await routeScan("https://x/go/job/j1?via=qr", resolve)).toEqual({ kind: "job", path: "/job/j1" });
    await Promise.resolve();
    expect(resolve).toHaveBeenCalledWith("https://x/go/job/j1?via=qr");
  });
  it("a failed background report doesn't break a direct link", async () => {
    const resolve = vi.fn().mockRejectedValue(new Error("offline"));
    expect(await routeScan("/go/job/j2", resolve)).toEqual({ kind: "job", path: "/job/j2" });
  });
  it("skips the network for empty input", async () => {
    const resolve = vi.fn();
    expect(await routeScan("   ", resolve)).toEqual({ kind: "none", code: "" });
    expect(resolve).not.toHaveBeenCalled();
  });
  it("reports an unknown code", async () => {
    expect(await routeScan("ZZZ", async () => ({ matched: false, code: "ZZZ" }))).toEqual({ kind: "none", code: "ZZZ" });
  });
  it("says what a bin label is, and passes on why a job can't be opened", async () => {
    expect((await routeScan("BIN-1", async () => ({ matched: true, type: "bin", id: "b1", label: "Shelf A" })) as any).message).toContain("bin Shelf A");
    expect(await routeScan("WO-9", async () => ({ matched: false, code: "WO-9", message: "Outside your access" }))).toEqual({ kind: "none", code: "WO-9", message: "Outside your access" });
  });
});
